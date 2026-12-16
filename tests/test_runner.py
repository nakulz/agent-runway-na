"""The post-build check's environment in strict mode, seen from inside a real child process: the build and cache
variables it needs arrive, synthetic GitHub, model-provider, signing and SSH credentials don't."""

import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runway import strict
from runway.runner import LocalRunner

KEPT = {
    'PIP_CACHE_DIR': '/tmp/rw-dummy/pip', 'XDG_CACHE_HOME': '/tmp/rw-dummy/cache', 'DEVELOPER_DIR': '/tmp/rw-dummy/xcode',
    'CLANG_MODULE_CACHE_PATH': '/tmp/rw-dummy/clang', 'GOCACHE': '/tmp/rw-dummy/go', 'LC_ALL': 'en_US.UTF-8',
}
DROPPED = {
    # GitHub
    'GITHUB_TOKEN': 'ghp_dummy', 'GH_TOKEN': 'gho_dummy', 'GH_ENTERPRISE_TOKEN': 'dummy',
    # model providers
    'ANTHROPIC_API_KEY': 'sk-ant-dummy', 'OPENAI_API_KEY': 'sk-dummy', 'CLAUDE_CODE_OAUTH_TOKEN': 'dummy',
    'CODEX_API_KEY': 'dummy',
    # signing and release
    'SPARKLE_PRIVATE_KEY': 'dummy', 'APPLE_ID_PASSWORD': 'dummy', 'NOTARY_PROFILE': 'dummy',
    'CODESIGN_IDENTITY': 'dummy', 'MATCH_PASSWORD': 'dummy', 'AWS_SECRET_ACCESS_KEY': 'dummy',
    # SSH and git
    'SSH_AUTH_SOCK': '/tmp/rw-dummy/agent.sock', 'SSH_AGENT_PID': '4242', 'GIT_ASKPASS': '/tmp/rw-dummy/askpass',
    'GIT_SSH_COMMAND': 'ssh -i /tmp/rw-dummy/key',
}
# Writes the environment it got to env.json in its working directory.
DUMP = f'{shlex.quote(sys.executable)} -c "import json, os; open(\'env.json\', \'w\').write(json.dumps(dict(os.environ)))"'


class StrictCheckEnvironment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wt = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def child_env(self, env):
        ok, output = LocalRunner().check(self.wt, DUMP, env=env)
        self.assertTrue(ok, output)
        return json.loads((self.wt / 'env.json').read_text())

    def test_the_strict_check_keeps_build_and_cache_variables_and_drops_credentials(self):
        with mock.patch.dict(os.environ, dict(KEPT, **DROPPED)):
            got = self.child_env(strict.check_env(os.environ))
            path, home = os.environ['PATH'], os.environ['HOME']
        for name, value in KEPT.items():
            self.assertEqual(got.get(name), value, name)
        self.assertEqual((got.get('PATH'), got.get('HOME')), (path, home))
        self.assertEqual(sorted(n for n in DROPPED if n in got), [])
        self.assertEqual(got.get('GIT_TERMINAL_PROMPT'), '0')

    def test_runway_json_can_add_a_name_but_never_a_credential(self):
        cfg = {'check_env': ['MY_BUILD_FLAVOUR', 'GITHUB_TOKEN', 'DEPLOY_SECRET']}
        extra = {'MY_BUILD_FLAVOUR': 'release', 'DEPLOY_SECRET': 'dummy', 'UNLISTED_THING': 'dummy'}
        with mock.patch.dict(os.environ, dict(DROPPED, **extra)):
            got = self.child_env(strict.check_env(os.environ, cfg))
        self.assertEqual(got.get('MY_BUILD_FLAVOUR'), 'release')
        for name in ('GITHUB_TOKEN', 'DEPLOY_SECRET', 'UNLISTED_THING'):
            self.assertNotIn(name, got)

    def test_without_strict_mode_the_check_inherits_as_before(self):
        with mock.patch.dict(os.environ, DROPPED):
            got = self.child_env(None)
        self.assertEqual(got.get('GITHUB_TOKEN'), 'ghp_dummy')
        self.assertEqual(got.get('SSH_AUTH_SOCK'), '/tmp/rw-dummy/agent.sock')


class HeldPaths(unittest.TestCase):
    def test_protected_paths_and_ordinary_ones(self):
        held = ['.github/workflows/ci.yml', './.github/actions/setup/action.yml', 'runway.json',
                '.claude/settings.local.json', 'app/.env', '.env.production', 'keys/id_rsa', 'certs/dev.pem',
                'home/.ssh/config', 'Signing/Dist.P12']
        ordinary = ['runway/loop.py', 'docs/runway.json.md', 'app/Sources/Runway/Theme.swift', 'environment.py',
                    '.github/ISSUE_TEMPLATE/bug.yml', 'tests/fixtures/01-count-words.md']
        self.assertEqual(strict.held_paths(held + ordinary, {}), sorted(held))

    def test_strict_mode_is_only_on_when_set_true(self):
        self.assertEqual([strict.enabled(c) for c in ({}, {'strict_unattended': 'yes'}, {'strict_unattended': True})],
                         [False, False, True])


if __name__ == '__main__':
    unittest.main()
