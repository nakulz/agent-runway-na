import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / 'app'
OFFICIAL_REPO = 'datacraftdevelopment/agent-runway'
OFFICIAL_ORIGIN = f'https://github.com/{OFFICIAL_REPO}.git'
FORK_REPO = 'nakulz/agent-runway-na'
FORK_ORIGIN = f'https://github.com/{FORK_REPO}.git'


class ReleasePolicyTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        tmp = temp_dir.name
        self.repo = Path(tmp) / 'checkout'
        self.app = self.repo / 'app'
        self.app.mkdir(parents=True)
        for name in ('make-app.sh', 'VERSION', 'sparkle-public-key'):
            shutil.copyfile(APP / name, self.app / name)

        for name in ('LICENSE', 'bin/runway', 'runway/__init__.py',
                     'plugin/fixture', 'app/Tests/RunwayCoreTests/Fixtures/sample-status.json'):
            self.write(self.repo / name, '')

        self.tools = Path(tmp) / 'tools'
        self.env = {
            'PATH': f'{self.tools}{os.pathsep}{os.environ["PATH"]}',
            'HOME': tmp,
            'TMPDIR': tmp,
            'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_ALLOW_PROTOCOL': 'file',
            'RUNWAY_RELEASE_CHECK_CMD': 'true',  # Avoid rerunning the suite inside the fixture.
        }
        self.git('-c', 'init.defaultBranch=main', 'init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-qm', 'Initial fixture')
        self.git('remote', 'add', 'origin', FORK_ORIGIN)

    def write(self, path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.repo, env=self.env, capture_output=True, check=True)

    def release(self, *args, **env):
        return subprocess.run(
            ['bash', 'app/make-app.sh', '--release', *args],
            cwd=self.repo, env=self.env | env, capture_output=True, text=True, timeout=30,
        )

    def assert_refused(self, result, requirement):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(f'refusing to release: publishing requires {requirement}', result.stderr)

    def test_fork_cannot_publish_even_with_upstream_destination(self):
        result = self.release(RUNWAY_RELEASE_REPO=OFFICIAL_REPO)
        self.assert_refused(result, f'origin to be {OFFICIAL_REPO}')

    def test_origin_rewrite_does_not_turn_fork_into_official_checkout(self):
        self.git('config', f'url.{OFFICIAL_ORIGIN}.insteadOf', FORK_ORIGIN)
        self.assert_refused(self.release(), f'origin to be {OFFICIAL_REPO}')

    def test_official_checkout_cannot_publish_to_a_fork(self):
        self.git('remote', 'set-url', 'origin', OFFICIAL_ORIGIN)
        result = self.release(RUNWAY_RELEASE_REPO=FORK_REPO)
        self.assert_refused(result, f'destination {OFFICIAL_REPO}')

    def test_official_origin_cannot_push_tags_to_a_fork(self):
        self.git('remote', 'set-url', 'origin', OFFICIAL_ORIGIN)
        self.git('config', '--add', 'remote.origin.pushurl', OFFICIAL_ORIGIN)
        self.git('config', '--add', 'remote.origin.pushurl', FORK_ORIGIN)
        self.assert_refused(self.release(), f'origin to push to {OFFICIAL_REPO}')

    def test_official_origin_passes_repository_check(self):
        for origin in (OFFICIAL_ORIGIN, f'git@github.com:{OFFICIAL_REPO}.git',
                       f'ssh://git@github.com/{OFFICIAL_REPO}'):
            with self.subTest(origin=origin):
                self.git('remote', 'set-url', 'origin', origin)
                result = self.release()
                self.assertIn('RUNWAY_SIGN_IDENTITY is not set', result.stderr)

    def test_fork_can_request_a_non_publishing_release(self):
        result = self.release('--no-publish')
        self.assertIn('RUNWAY_SIGN_IDENTITY is not set', result.stderr)

    def test_fork_dry_run_embeds_official_sparkle_settings(self):
        products = self.tools / 'products'
        for name in ('Runway', 'Sparkle.framework/Versions/B/Autoupdate',
                     'Sparkle.framework/Versions/B/Updater.app/fixture'):
            self.write(products / name, '')

        tools = {
            'swift': 'if [ "${!#}" = --show-bin-path ]; then echo "${0%/*}/products"; fi',
            'codesign': 'exit 0',
            'install_name_tool': 'exit 0',
            'ditto': 'if [ "$1" = -c ]; then touch "$5"; else cp -R "$1" "$2"; fi',
            'hdiutil': 'touch "${!#}"',
            'gh': 'if [ "$1" = auth ]; then exit 0; fi\nexit 1',
            'sign_update': """echo 'sparkle:edSignature="FIXTURE" length="0"'""",
        }
        for name, script in tools.items():
            tool = self.tools / name
            self.write(tool, f'#!/usr/bin/env bash\n{script}\n')
            tool.chmod(0o755)

        result = self.release('--dry-run', RUNWAY_RELEASE_REPO=FORK_REPO,
                              SPARKLE_SIGN_UPDATE=str(self.tools / 'sign_update'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Dry run done', result.stdout)
        with (self.app / 'build/Runway.app/Contents/Info.plist').open('rb') as info_file:
            info = plistlib.load(info_file)
        self.assertEqual(info['SUFeedURL'],
                         f'https://github.com/{OFFICIAL_REPO}/releases/latest/download/appcast.xml')
        self.assertEqual(info['SUPublicEDKey'], (APP / 'sparkle-public-key').read_text().strip())
        self.assertIs(info['SUEnableAutomaticChecks'], True)
        self.assertEqual(info['SUScheduledCheckInterval'], 86400)
