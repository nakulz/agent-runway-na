"""The post-build check's environment in strict mode, seen from inside a real child process: the build and cache
variables it needs arrive, synthetic GitHub, model-provider, signing and SSH credentials don't."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runway import db, strict
from runway.runner import LocalRunner

KEPT = {
    'PIP_CACHE_DIR': '/tmp/rw-dummy/pip', 'XDG_CACHE_HOME': '/tmp/rw-dummy/cache', 'DEVELOPER_DIR': '/tmp/rw-dummy/xcode',
    'CLANG_MODULE_CACHE_PATH': '/tmp/rw-dummy/clang', 'GOCACHE': '/tmp/rw-dummy/go', 'LC_ALL': 'en_US.UTF-8',
    # public CA bundles, for HTTPS to package indexes
    'SSL_CERT_FILE': '/tmp/rw-dummy/cacert.pem', 'NODE_EXTRA_CA_CERTS': '/tmp/rw-dummy/extra.pem',
}
# This repository's own signing and release inputs (app/make-app.sh, .github/workflows/release.yml): the secret or
# where it is.
SIGNING = {
    'SPARKLE_KEY_FILE': '/tmp/rw-dummy/sparkle.key', 'SPARKLE_PRIVATE_KEY': 'dummy', 'RUNWAY_CERT_P12': 'ZHVtbXk=',
    'RUNWAY_CERT_PASSWORD': 'dummy', 'CERT_P12': 'ZHVtbXk=', 'RUNWAY_NOTARY_KEY': '/tmp/rw-dummy/AuthKey.p8',
    'RUNWAY_NOTARY_KEY_P8': 'dummy', 'NOTARY_KEY_P8': 'dummy', 'RUNWAY_NOTARY_KEY_ID': 'dummy',
    'RUNWAY_NOTARY_ISSUER': 'dummy', 'RUNWAY_SIGN_IDENTITY': 'Developer ID Application: Dummy',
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
    **SIGNING,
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

    def test_runway_json_can_never_add_a_signing_input(self):
        cfg = {'check_env': list(SIGNING)}
        with mock.patch.dict(os.environ, SIGNING):
            got = self.child_env(strict.check_env(os.environ, cfg))
        self.assertEqual(sorted(n for n in SIGNING if n in got), [])

    def test_without_strict_mode_the_check_inherits_as_before(self):
        with mock.patch.dict(os.environ, DROPPED):
            got = self.child_env(None)
        self.assertEqual(got.get('GITHUB_TOKEN'), 'ghp_dummy')
        self.assertEqual(got.get('SSH_AUTH_SOCK'), '/tmp/rw-dummy/agent.sock')


class BaseConfig(unittest.TestCase):
    """runway.json from origin's base: absent is {} (strict mode off); a base that can't be read, or a runway.json
    that isn't a JSON object, is an error, never taken for absent."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git('init', '-q')
        (self.repo / 'README.md').write_text('x\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'base')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.r = {'path': str(self.repo), 'base': 'main'}

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@localhost',
                                 '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', *args],
                                check=True, capture_output=True, text=True)
        return result.stdout.strip()

    def base_has(self, text):
        (self.repo / 'runway.json').write_bytes(text if isinstance(text, bytes) else text.encode())
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'runway.json')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')

    def test_absent_is_empty_and_set_is_read(self):
        self.assertEqual(LocalRunner().base_config(self.r), {})
        self.base_has('{"strict_unattended": true}\n')
        self.assertEqual(LocalRunner().base_config(self.r), {'strict_unattended': True})

    def test_policy_and_changed_paths_use_the_remote_tracking_branch(self):
        self.git('tag', 'origin/main')
        self.base_has('{"strict_unattended": true}')
        (self.repo / 'README.md').write_text('new text')
        self.git('commit', '-qam', 'ordinary change')
        runner = LocalRunner()
        self.assertEqual(runner.base_config(self.r), {'strict_unattended': True})
        self.assertEqual(runner.changed_paths(self.repo, 'main'), ['README.md'])

    def test_a_missing_remote_tracking_ref_is_an_error_even_with_a_same_named_tag(self):
        self.git('tag', 'refs/remotes/origin/main')
        self.git('update-ref', '-d', 'refs/remotes/origin/main')
        runner = LocalRunner()
        with self.assertRaises(db.RunwayError):
            runner.base_config(self.r)
        self.assertIsNone(runner.changed_paths(self.repo, 'main'))

    def test_a_missing_base_tree_is_an_error(self):
        tree = self.git('rev-parse', 'HEAD^{tree}')
        (self.repo / '.git' / 'objects' / tree[:2] / tree[2:]).unlink()
        self.assertEqual(self.git('rev-parse', '--verify', 'refs/remotes/origin/main^{commit}'),
                         self.git('rev-parse', 'HEAD'))
        with self.assertRaisesRegex(db.RunwayError, 'tree'):
            LocalRunner().base_config(self.r)

    def test_an_unreadable_base_or_a_broken_file_is_an_error(self):
        cases = {'no base': lambda: self.git('update-ref', '-d', 'refs/remotes/origin/main'),
                 'not JSON': lambda: self.base_has('{"strict_unattended": tru\n'),
                 'not an object': lambda: self.base_has('[true]\n'),
                 'not UTF-8': lambda: self.base_has(b'{"strict_unattended": "\xff"}\n')}
        for name, break_it in cases.items():
            with self.subTest(name):
                break_it()
                with self.assertRaises(db.RunwayError):
                    LocalRunner().base_config(self.r)
                self.assertEqual(LocalRunner().config(self.r), {})         # elsewhere it still reads as unset
                self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')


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
