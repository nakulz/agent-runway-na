"""Guard the CI, CLA and release trust boundaries from a fresh checkout."""

from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github' / 'workflows'
CHECKOUT = re.compile(r'actions/checkout@[0-9a-f]{40}')
CLA_ACTION = re.compile(r'contributor-assistant/github-action@[0-9a-f]{40}')
RELEASE_CONDITION = (
    "github.repository == 'datacraftdevelopment/agent-runway' && "
    "github.ref == 'refs/heads/main'"
)


def load_workflows():
    # macOS supplies Ruby's YAML parser. Parse YAML structure without loading Ruby objects.
    paths = sorted(set(WORKFLOWS.glob('*.yml')) | set(WORKFLOWS.glob('*.yaml')))
    command = 'puts JSON.generate(ARGV.to_h { |path| [File.basename(path), YAML.safe_load(File.read(path))] })'
    parsed = subprocess.run(
        ['ruby', '-rjson', '-ryaml', '-e', command, *map(str, paths)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(parsed.stdout)


class WorkflowPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflows = load_workflows()

    def assert_app_policy(self, workflow):
        self.assertEqual(set(workflow['on']), {'push', 'pull_request'})
        self.assertEqual(workflow['on']['push'], {'branches': ['main']})
        self.assertEqual(workflow['on']['pull_request'], None)
        self.assertEqual(workflow['permissions'], {'contents': 'read'})
        self.assertEqual(set(workflow['jobs']), {'build'})
        job = workflow['jobs']['build']
        self.assertEqual(job.get('permissions', workflow['permissions']), {'contents': 'read'})
        self.assertEqual(job['runs-on'], 'macos-15')
        self.assertNotIn('environment', job)
        self.assertNotIn('secrets.', json.dumps(workflow))
        actions = [step for step in job['steps'] if 'uses' in step]
        self.assertEqual(len(actions), 1)
        self.assertRegex(actions[0]['uses'], rf'^{CHECKOUT.pattern}$')
        self.assertIs(actions[0]['with']['persist-credentials'], False)

    def assert_cla_policy(self, workflow):
        self.assertEqual(workflow['on'], {
            'issue_comment': {'types': ['created']},
            'pull_request_target': {
                'branches': ['main'],
                'types': ['opened', 'closed', 'synchronize'],
            },
        })
        self.assertEqual(workflow['permissions'], {})
        self.assertEqual(set(workflow['jobs']), {'cla'})
        job = workflow['jobs']['cla']
        self.assertEqual(job['permissions'], {
            'actions': 'write', 'contents': 'write', 'pull-requests': 'write', 'statuses': 'write',
        })
        self.assertEqual(job['runs-on'], 'ubuntu-latest')
        self.assertTrue(job['if'].startswith("github.ref == 'refs/heads/main' && ("))
        self.assertEqual(len(job['steps']), 1, 'CLA should only run the pinned API action')
        step = job['steps'][0]
        self.assertRegex(step['uses'], rf'^{CLA_ACTION.pattern}$')
        self.assertNotIn('run', step)
        self.assertEqual(step['with']['branch'], 'cla-signatures')

    def assert_release_policy(self, workflow):
        self.assertEqual(workflow['on'], {'workflow_dispatch': None})
        self.assertEqual(workflow['permissions'], {})
        self.assertEqual(set(workflow['jobs']), {'release'})
        job = workflow['jobs']['release']
        self.assertEqual(' '.join(job['if'].split()), RELEASE_CONDITION)
        self.assertEqual(job['permissions'], {'contents': 'write'})
        self.assertEqual(job['runs-on'], 'macos-15')
        self.assertEqual(job['environment'], 'release')
        actions = [step for step in job['steps'] if 'uses' in step]
        self.assertEqual(len(actions), 1)
        self.assertRegex(actions[0]['uses'], rf'^{CHECKOUT.pattern}$')
        self.assertNotIn('ref', actions[0]['with'])
        self.assertNotIn('repository', actions[0]['with'])

    def test_checked_in_workflows_are_scoped_and_pinned(self):
        self.assertEqual(set(self.workflows), {'app.yml', 'cla.yml', 'release.yml'})
        self.assert_app_policy(self.workflows['app.yml'])
        self.assert_cla_policy(self.workflows['cla.yml'])
        self.assert_release_policy(self.workflows['release.yml'])

    def test_sparkle_is_locked_to_a_revision_from_the_reviewed_repository(self):
        resolved = json.loads((ROOT / 'app' / 'Package.resolved').read_text())
        self.assertEqual(len(resolved['pins']), 1)
        pin = resolved['pins'][0]
        self.assertEqual(pin['identity'], 'sparkle')
        self.assertEqual(pin['kind'], 'remoteSourceControl')
        self.assertEqual(pin['location'], 'https://github.com/sparkle-project/Sparkle')
        self.assertRegex(pin['state']['revision'], r'^[0-9a-f]{40}$')

    def test_rejects_a_mutable_action_ref(self):
        workflow = deepcopy(self.workflows['app.yml'])
        workflow['jobs']['build']['steps'][0]['uses'] = 'actions/checkout@v5'
        with self.assertRaises(AssertionError):
            self.assert_app_policy(workflow)

    def test_rejects_write_access_to_the_pr_build(self):
        workflow = deepcopy(self.workflows['app.yml'])
        workflow['jobs']['build']['permissions'] = {'contents': 'write'}
        with self.assertRaises(AssertionError):
            self.assert_app_policy(workflow)

    def test_rejects_pr_source_checkout_in_the_privileged_cla_job(self):
        workflow = deepcopy(self.workflows['cla.yml'])
        checkout = deepcopy(self.workflows['app.yml']['jobs']['build']['steps'][0])
        checkout['with'].update(
            repository='${{ github.event.pull_request.head.repo.full_name }}',
            ref='${{ github.event.pull_request.head.sha }}',
        )
        workflow['jobs']['cla']['steps'].append(checkout)
        with self.assertRaisesRegex(AssertionError, 'pinned API action'):
            self.assert_cla_policy(workflow)

    def test_rejects_a_release_job_enabled_on_a_fork(self):
        workflow = deepcopy(self.workflows['release.yml'])
        workflow['jobs']['release']['if'] = "github.ref == 'refs/heads/main'"
        with self.assertRaises(AssertionError):
            self.assert_release_policy(workflow)
