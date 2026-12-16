import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runway import actions, db, status, take, tickets
from runway.loop import Loop
from runway.runner import LocalRunner


class FakeRunner:
    """Runs nothing: a test decides when a run ends and what it wrote."""

    def __init__(self, home):
        self.home = Path(home)
        self.live = set()
        self.started = []
        self.check_ok = True
        self.changes = True
        # These tests are about slots, engines and reviews: tickets with no touches may run side by side here.
        # The overlap rule itself is tested in test_parallel.py.
        self.cfg = {'check_cmd': 'python3 -m unittest -q', 'parallel_without_touches': True}
        self.pushed = []
        self.removed = []

    def run_dir(self, run_id):
        d = self.home / 'runs' / str(run_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def worktree(self, repo, ticket, run_id, ref, branch=None):
        wt = self.home / 'wt' / f'{ticket}-{run_id}'
        wt.mkdir(parents=True, exist_ok=True)
        return wt

    def has_ref(self, repo, ref):
        return True

    def rev(self, repo, ref):
        return 'base0000000000000000000000000000000000000'

    def start(self, name, workdir, line):
        self.live.add(name)
        self.started.append((name, line))

    def alive(self, name):
        return name in self.live

    def stop(self, name):
        self.live.discard(name)

    def check(self, workdir, cmd, env=None):
        self.checks = getattr(self, 'checks', []) + [env]
        return self.check_ok, 'ran the tests'

    def changed_paths(self, workdir, base, sha='HEAD', since=None):
        # Strict-mode tests point this at a real local git fixture and ask the real runner, so additions, renames and
        # history are what git reports.
        self.screened = getattr(self, 'screened', []) + [sha]
        return LocalRunner().changed_paths(self.git_dir, base, sha, since=since)

    def commit(self, workdir, message):
        return 'a1b2c3d4e5f6a7b8c9d0' if self.changes else None

    def push(self, workdir, branch, sha=None):
        self.pushed.append(branch)
        self.pushed_shas = getattr(self, 'pushed_shas', []) + [sha]

    def head(self, workdir):
        return 'a1b2c3d4e5f6a7b8c9d0'

    def remove(self, repo, workdir):
        self.removed.append(workdir)

    def config(self, repo):
        return self.cfg

    def base_config(self, repo):
        if getattr(self, 'cfg_error', None):
            from runway.db import RunwayError
            raise RunwayError(self.cfg_error)
        return self.cfg


class FakeGitHub:
    def __init__(self):
        self.prs = {}
        self.checks_state = [{'name': 'test', 'state': 'SUCCESS'}]
        self.merged = []

    def create_pr(self, path, base, branch, title, body):
        self.bodies = getattr(self, 'bodies', {})
        n = len(self.prs) + 1
        self.bodies[n] = body
        self.prs[n] = {'number': n, 'state': 'OPEN', 'headRefOid': 'a1b2c3d4e5f6a7b8c9d0', 'files': [{'path': 'tally/x.py'}]}
        return n

    def pr(self, path, number):
        return self.prs[number]

    def checks(self, path, number):
        return self.checks_state

    def merge(self, path, number, head, method='merge'):
        self.merged.append(number)
        self.prs[number]['state'] = 'MERGED'


class LoopTest(unittest.TestCase):
    engines = ('claude', 'codex')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['RUNWAY_HOME'] = self.tmp.name
        self.con = db.connect()
        for kind in ('claude', 'codex'):
            self.con.execute('UPDATE agents SET signed_in=? WHERE kind=?', (int(kind in self.engines), kind))
        self.con.execute("INSERT INTO repos(name, path, base) VALUES ('demo', '/tmp/demo', 'main')")
        self.runner, self.gh = FakeRunner(self.tmp.name), FakeGitHub()
        self.loop = Loop(self.con, runner=self.runner, github=self.gh, log=lambda *_: None)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()
        os.environ.pop('RUNWAY_HOME', None)

    def file(self, **kw):
        t = {'title': 'Count lines', 'risk': 'low', 'risk_reason': 'new module', 'acceptance': ['A1: it counts']}
        t.update(kw)
        return tickets.file_batch(self.con, 'demo', [t])[0]

    def live_runs(self, tid):
        return self.con.execute('SELECT * FROM runs WHERE ticket=? AND ended_at IS NULL ORDER BY id', (tid,)).fetchall()

    def live_run(self, tid, role=None):
        for r in self.live_runs(tid):
            if role is None or r['role'] == role:
                return r
        return None

    def finish(self, tid, filename, payload, log='', role=None):
        run = self.live_run(tid, role)
        d = db.run_dir(self.con, run)
        if payload is not None:
            (d / filename).write_text(json.dumps(payload))
        (d / 'log').write_text(log)
        self.runner.live.discard(run['tmux'])
        return run

    def build_done(self, tid):
        return self.finish(tid, 'outcome.json', {'status': 'done', 'summary': 'built it'})

    def review(self, tid, role, verdict='pass', risk='low', sha='a1b2c3d'):
        payload = {'verdict': verdict, 'risk': risk, 'sha': sha, 'findings': []}
        if role == 'function':
            payload.update(check='pass', lines=[{'line': 'A1: it counts', 'pass': verdict == 'pass',
                                                 'evidence': 'ran it'}])
        return self.finish(tid, 'review.json', payload, role=role)

    def both_reviews(self, tid, **kw):
        self.review(tid, 'code', **kw)
        self.review(tid, 'function', **kw)

    def state(self, tid):
        return db.ticket(self.con, tid)['state']

    def to_review(self, tid):
        self.loop.tick()
        self.build_done(tid)
        self.loop.tick()  # settles the build (commit, check, push, PR), then starts both reviews


class TwoEngines(LoopTest):
    def test_low_risk_ticket_runs_to_merged_after_both_reviews(self):
        tid = self.file()
        self.loop.tick()
        build = self.live_run(tid)
        self.assertEqual((self.state(tid), build['kind'], build['agent']), ('building', 'build', 'claude'))
        self.assertIn('--permission-mode dontAsk', self.runner.started[0][1])
        self.build_done(tid)
        self.loop.tick()
        t = db.ticket(self.con, tid)
        self.assertEqual((t['state'], t['pr'], t['branch']), ('reviewing', 1, f'rw/{tid}'))
        reviews = {r['role']: r for r in self.live_runs(tid)}
        self.assertEqual(set(reviews), {'code', 'function'})
        self.assertEqual(reviews['code']['agent'], 'codex')       # the code review prefers the other engine
        self.assertEqual(reviews['code']['sha'], 'a1b2c3d4e5f6a7b8c9d0')
        self.review(tid, 'code')
        self.loop.tick()
        self.assertEqual(self.state(tid), 'reviewing')           # one pass isn't enough
        self.assertEqual(self.gh.merged, [])
        self.review(tid, 'function')
        self.loop.tick()
        t = db.ticket(self.con, tid)
        self.assertEqual((t['state'], t['review']), ('done', 'Codex: pass'))
        self.assertTrue(t['function_review'].endswith(': pass'))
        self.assertEqual(self.gh.merged, [1])
        prompts = [(db.run_dir(self.con, r) / 'prompt.md').read_text()
                   for r in self.con.execute("SELECT * FROM runs WHERE kind='review' ORDER BY role")]
        self.assertIn('code reviewer, in a fresh session', prompts[0])
        self.assertIn('Walk each Acceptance line', prompts[1])

    def test_not_low_risk_waits_for_the_person(self):
        tid = self.file(risk='not_low', risk_reason=None)
        self.to_review(tid)
        self.both_reviews(tid)
        self.loop.tick()
        t = db.ticket(self.con, tid)
        q = json.loads(t['question'])
        self.assertEqual((t['state'], q['kind'], q['go_label'], q['reason']), ('needs_you', 'merge', 'Merge',
                                                                               'not_low_risk'))
        self.assertEqual(self.gh.merged, [])

    def test_a_review_can_raise_risk_never_lower(self):
        tid = self.file()
        self.to_review(tid)
        self.review(tid, 'code', risk='not_low')
        self.review(tid, 'function')
        self.loop.tick()
        t = db.ticket(self.con, tid)
        self.assertEqual((t['risk'], t['state'], t['review']), ('not_low', 'needs_you', 'Codex: pass, risk raised'))

    def test_pending_checks_wait(self):
        self.gh.checks_state = [{'name': 'test', 'state': 'IN_PROGRESS'}]
        tid = self.file()
        self.to_review(tid)
        self.both_reviews(tid)
        self.loop.tick()
        self.assertEqual(self.state(tid), 'merging')
        self.gh.checks_state = [{'name': 'test', 'state': 'SUCCESS'}]
        self.loop.tick()
        self.assertEqual(self.state(tid), 'done')

    def test_a_failing_function_review_stops_the_code_review_and_spends_the_fix_pass(self):
        tid = self.file()
        self.to_review(tid)
        code = self.live_run(tid, 'code')
        self.review(tid, 'function', verdict='fail')
        self.loop.tick()
        self.assertEqual(self.con.execute('SELECT outcome FROM runs WHERE id=?', (code['id'],)).fetchone()[0],
                         'cancelled')
        t = db.ticket(self.con, tid)
        self.assertEqual((t['state'], t['fix_passes']), ('building', 1))
        self.assertIn('failed the function review', t['note'])
        self.assertIn('A1: it counts: ran it', t['note'])
        self.build_done(tid)
        self.loop.tick()
        self.review(tid, 'code', verdict='fail')
        self.loop.tick()
        t = db.ticket(self.con, tid)
        q = json.loads(t['question'])
        self.assertEqual((t['state'], q['kind'], q['reason']), ('needs_you', 'failed', 'code_review_failed_twice'))

    def test_review_of_another_commit_fails(self):
        tid = self.file()
        self.to_review(tid)
        self.review(tid, 'code', sha='deadbee')
        self.loop.tick()
        self.assertEqual(db.ticket(self.con, tid)['fix_passes'], 1)

    def test_worker_question_goes_to_the_person(self):
        tid = self.file()
        self.loop.tick()
        self.finish(tid, 'outcome.json', {'status': 'needs_you', 'question': 'Which date format?',
                                          'recommended': 'Mon 26 Oct'})
        self.loop.tick()
        t = db.ticket(self.con, tid)
        q = json.loads(t['question'])
        self.assertEqual((t['state'], q['kind'], q['short'], q['go_label'], q['reason']),
                         ('needs_you', 'question', 'Which date format?', 'Use recommended', 'worker_question'))

    def test_usage_limit_with_two_engines_moves_any_tickets_to_the_other(self):
        tid = self.file()
        self.loop.tick()
        self.finish(tid, 'outcome.json', None, log='Claude AI usage limit reached|1999999999')
        other = self.file(title='Second')
        self.loop.tick()
        self.assertEqual(db.ticket(self.con, tid)['fix_passes'], 0)
        rest = self.con.execute("SELECT resting_until FROM agents WHERE kind='claude'").fetchone()['resting_until']
        self.assertGreater(rest, db.now())
        self.assertEqual({self.live_run(tid)['agent'], self.live_run(other)['agent']}, {'codex'})

    def test_nothing_changed_is_a_failure(self):
        self.runner.changes = False
        tid = self.file()
        self.loop.tick()
        self.build_done(tid)
        self.loop.tick()
        t = db.ticket(self.con, tid)
        self.assertEqual(t['fix_passes'], 1)
        self.assertIn('changed nothing', t['note'])

    def test_failed_check_records_its_reason(self):
        self.runner.check_ok = False
        tid = self.file()
        for _ in range(2):
            self.loop.tick()
            self.build_done(tid)
            self.loop.tick()
        q = json.loads(db.ticket(self.con, tid)['question'])
        self.assertEqual(q['reason'], 'check_failed_twice')

    def test_blockers_slots_and_pause(self):
        a = self.file(title='A')
        b = tickets.file_batch(self.con, 'demo', [{'title': 'B', 'acceptance': ['x'], 'blocked_by': [a]}])[0]
        c, d = self.file(title='C'), self.file(title='D')
        self.loop.tick()
        live = {r['ticket'] for r in self.con.execute('SELECT ticket FROM runs WHERE ended_at IS NULL')}
        self.assertEqual(live, {a, c})
        self.assertEqual(self.state(b), 'queued')
        self.assertEqual(self.state(d), 'queued')
        from runway import actions
        actions.pause(self.con, None, '1h')
        self.build_done(a)
        self.loop.tick()
        self.assertEqual(self.state(a), 'reviewing')
        self.assertIsNone(self.live_run(a))
        self.assertEqual(self.state(d), 'queued')


class StrictMode(LoopTest):
    """runway.json's strict_unattended (base branch): a change to a workflow, Runway policy or a credential file goes
    to the owner before the post-build check or the push; anything else proceeds, its check in a cleaned environment.
    What changed comes from real git on a local fixture: origin/main is the base, the worker's commits sit on top."""

    BASE = {'tally/x.py': 'x = 1\n', 'notes/deploy.yml': 'steps: []\n', '.github/workflows/ci.yml': 'on: push\n',
            'runway.json': '{}\n'}

    def setUp(self):
        super().setUp()
        self.runner.cfg = dict(self.runner.cfg, strict_unattended=True)
        self.fixtures = 0
        self.fresh_fixture()
        # The build's commit is the fixture's real HEAD, so what is screened and pushed is a commit git knows.
        self.runner.commit = lambda workdir, message: self.fixture_head() if self.runner.changes else None
        self.runner.head = lambda workdir: self.fixture_head()

    def fixture_head(self):
        res = subprocess.run(['git', '-C', str(self.runner.git_dir), 'rev-parse', 'HEAD'], capture_output=True,
                             text=True)
        return res.stdout.strip() if res.returncode == 0 else 'a1b2c3d4e5f6a7b8c9d0'

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.runner.git_dir), '-c', 'user.name=t', '-c', 'user.email=t@localhost',
                        '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', *args],
                       check=True, capture_output=True)

    def worker_adds_raw_name(self, name, message='odd name'):
        """A commit adding a file whose name is the raw bytes `name` (not UTF-8), made with git's plumbing because
        the Mac's file system won't take such a name."""
        repo = os.fsencode(str(self.runner.git_dir))
        blob = subprocess.run([b'git', b'-C', repo, b'hash-object', b'-w', b'--stdin'], input=b'dummy\n',
                              check=True, capture_output=True).stdout.strip()
        subprocess.run([b'git', b'-C', repo, b'update-index', b'--add', b'--cacheinfo', b'100644,' + blob + b',' + name],
                       check=True, capture_output=True)
        self.git('commit', '-q', '-m', message)

    def fresh_fixture(self):
        self.fixtures += 1
        self.runner.git_dir = Path(self.tmp.name) / f'repo{self.fixtures}'
        self.runner.git_dir.mkdir()
        self.git('init', '-q')
        self.worker_writes(self.BASE, 'base')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')

    def worker_writes(self, files=None, message='work', moves=()):
        for path, text in (files or {}).items():
            p = self.runner.git_dir / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        for src, dst in moves:
            (self.runner.git_dir / dst).parent.mkdir(parents=True, exist_ok=True)
            self.git('mv', src, dst)
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)

    def build(self, tid):
        self.loop.tick()
        self.build_done(tid)
        self.loop.tick()

    def assert_held(self, tid, *paths):
        t = db.ticket(self.con, tid)
        q = json.loads(t['question'])
        self.assertEqual((t['state'], q['reason'], q['go_label'], q['no_label']),
                         ('needs_you', 'strict_hold', 'Try again', 'Drop it'))
        for p in paths:
            self.assertIn(p, q['text'])
        self.assertEqual(self.con.execute("SELECT outcome FROM runs WHERE ticket=? AND kind='build' ORDER BY id DESC",
                                          (tid,)).fetchone()[0], 'needs_you')
        return q

    def test_a_normal_change_proceeds_with_a_clean_check_environment(self):
        dummies = {'GITHUB_TOKEN': 'ghp_dummy', 'ANTHROPIC_API_KEY': 'sk-ant-dummy', 'SSH_AUTH_SOCK': '/tmp/dummy.sock',
                   'PIP_CACHE_DIR': '/tmp/pip-cache'}
        self.worker_writes({'tally/x.py': 'x = 2\n', 'tally/new.py': 'y = 1\n'})
        tid = self.file()
        with mock.patch.dict(os.environ, dummies):
            self.build(tid)
        self.assertEqual(self.state(tid), 'reviewing')
        self.assertEqual(self.runner.pushed, [f'rw/{tid}'])
        self.assertEqual(self.runner.pushed_shas, [self.fixture_head()])
        (env,) = self.runner.checks
        self.assertEqual(env['PIP_CACHE_DIR'], '/tmp/pip-cache')
        self.assertIn('PATH', env)
        for name in ('GITHUB_TOKEN', 'ANTHROPIC_API_KEY', 'SSH_AUTH_SOCK'):
            self.assertNotIn(name, env)

    def test_fork_policy_waits_for_owner_on_a_green_low_risk_ticket(self):
        policy_file = Path(__file__).resolve().parents[1] / 'runway.json'
        policy = json.loads(policy_file.read_text())
        self.assertIs(policy['strict_unattended'], True)
        self.assertEqual(policy['check_cmd'], 'scripts/check')
        self.runner.cfg.update(policy)
        self.gh.checks_state = [{'name': 'build', 'state': 'SUCCESS'}]
        self.worker_writes({'tally/x.py': 'x = 2\n'})
        tid = self.file()
        self.to_review(tid)
        sha = self.fixture_head()
        self.gh.prs[1]['headRefOid'] = sha
        self.both_reviews(tid, sha=sha)
        self.loop.tick()

        ticket = db.ticket(self.con, tid)
        question = json.loads(ticket['question'])
        self.assertEqual((ticket['state'], ticket['risk'], question['go_label']), ('needs_you', 'low', 'Merge'))
        self.assertIn("the repo's runway.json turns auto-merge off", question['text'])
        self.assertEqual(self.gh.merged, [])

    def test_adding_a_workflow_is_held_before_the_check_and_the_push(self):
        self.worker_writes({'tally/x.py': 'x = 2\n', '.github/workflows/release.yml': 'on: push\n'})
        tid = self.file()
        self.build(tid)
        q = self.assert_held(tid, '.github/workflows/release.yml')
        self.assertNotIn('tally/x.py', q['text'])
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed, self.gh.prs), ([], [], {}))

    def test_renames_into_or_out_of_a_workflow_are_held(self):
        cases = {'into': ([('notes/deploy.yml', '.github/workflows/deploy.yml')], '.github/workflows/deploy.yml'),
                 'out of': ([('.github/workflows/ci.yml', 'notes/ci.yml')], '.github/workflows/ci.yml')}
        for name, (moves, held) in cases.items():
            with self.subTest(name):
                self.fresh_fixture()
                self.worker_writes(moves=moves)
                tid = self.file(title=f'Rename {name}')
                self.build(tid)
                self.assert_held(tid, held)
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed), ([], []))

    def test_runway_policy_and_credential_files_are_held(self):
        cases = {'runway.json': {'runway.json': '{"auto_merge": true}\n'},
                 '.claude/settings.json': {'.claude/settings.json': '{}\n'},
                 'config/.env': {'config/.env': 'TOKEN=dummy\n'},
                 '.env.local': {'.env.local': 'TOKEN=dummy\n'},
                 '.envrc': {'.envrc': 'export BUILD_MODE=local\n'},
                 'config/.envrc.local': {'config/.envrc.local': 'export BUILD_MODE=local\n'},
                 'deploy/id_ed25519': {'deploy/id_ed25519': 'dummy\n'},
                 'signing/dist.p12': {'signing/dist.p12': 'dummy\n'}}
        for path, files in cases.items():
            with self.subTest(path):
                self.fresh_fixture()
                self.worker_writes(files)
                tid = self.file(title=f'Touch {path}')
                self.build(tid)
                self.assert_held(tid, path)
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed), ([], []))

    def test_protected_content_removed_before_the_tip_is_still_held(self):
        cases = {'.github/workflows/sneak.yml': 'on: pull_request_target\n', 'config/.env': 'TOKEN=dummy\n'}
        for path, text in cases.items():
            with self.subTest(path):
                self.fresh_fixture()
                self.worker_writes({path: text, 'tally/x.py': 'x = 2\n'}, 'add it')
                self.git('rm', '-q', path)
                self.git('commit', '-q', '-m', 'and take it out again')       # the tip's tree diff is clean
                tid = self.file(title=f'Slip {path} through')
                self.build(tid)
                self.assert_held(tid, path)
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed), ([], []))

    def test_the_push_names_the_commit_that_was_screened_even_if_the_check_moves_head(self):
        self.worker_writes({'tally/x.py': 'x = 2\n'})
        screened = self.fixture_head()

        def check_that_commits(workdir, cmd, env=None):
            self.worker_writes({'.github/workflows/sneak.yml': 'on: push\n'}, 'made during the check')
            return True, 'ok'
        self.runner.check = check_that_commits
        tid = self.file()
        self.build(tid)
        self.assertNotEqual(self.fixture_head(), screened)                    # the check did move HEAD
        self.assertEqual((self.runner.screened, self.runner.pushed_shas), ([screened], [screened]))
        t = db.ticket(self.con, tid)
        self.assertEqual((t['state'], t['sha']), ('reviewing', screened))

    def test_an_ordinary_name_that_is_not_utf8_does_not_break_the_screen(self):
        self.worker_adds_raw_name(b'notes/caf\xe9.txt')
        tid = self.file()
        self.build(tid)
        self.assertEqual((self.state(tid), self.runner.pushed), ('reviewing', [f'rw/{tid}']))

    def test_a_protected_name_that_is_not_utf8_is_held(self):
        self.worker_adds_raw_name(b'conf\xe9/.env')
        tid = self.file()
        self.build(tid)
        self.assert_held(tid, 'conf\\xe9/.env')
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed), ([], []))

    def test_an_unreadable_base_config_holds_rather_than_reads_as_off(self):
        self.runner.cfg = {k: v for k, v in self.runner.cfg.items() if k != 'strict_unattended'}
        self.runner.cfg_error = 'origin/main can\'t be read'
        self.worker_writes({'tally/x.py': 'x = 2\n'})
        tid = self.file()
        self.build(tid)
        self.assert_held(tid, 'could not read runway.json', 'origin/main')
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed, self.gh.prs), ([], [], {}))

    def test_invalid_strict_settings_are_held_before_the_check_and_push(self):
        cases = {'check_env': 3, 'protected_paths': ['deploy/**', 7], 'strict_unattended': 'true'}
        for field, value in cases.items():
            with self.subTest(field=field):
                self.fresh_fixture()
                self.runner.cfg = {'strict_unattended': True, field: value}
                self.worker_writes({'tally/x.py': 'x = 2\n'})
                tid = self.file(title=f'Invalid {field}')
                self.build(tid)
                self.assert_held(tid, f'{field} must be')
                self.loop.tick()
                self.assert_held(tid, f'{field} must be')
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed, self.gh.prs), ([], [], {}))

    def test_invalid_base_policy_also_holds_a_commit_given_back_by_the_owner(self):
        self.runner.cfg = dict(self.runner.cfg, check_env=3)
        self.runner.changes = False
        tid = self.file()
        db.update_ticket(self.con, tid, taken=1, owner_sha=self.fixture_head())
        self.build(tid)
        self.assert_held(tid, 'check_env must be')
        self.loop.tick()
        self.assert_held(tid, 'check_env must be')
        self.assertEqual((getattr(self.runner, 'checks', []), self.runner.pushed), ([], []))

    def test_runway_json_can_protect_more_paths(self):
        self.runner.cfg = dict(self.runner.cfg, protected_paths=['deploy/**'])
        self.worker_writes({'deploy/prod.sh': 'echo hi\n'})
        tid = self.file()
        self.build(tid)
        self.assert_held(tid, 'deploy/prod.sh')

    def test_when_git_cannot_tell_what_changed_it_is_held(self):
        self.runner.git_dir = Path(self.tmp.name) / 'not-a-repo'
        self.runner.git_dir.mkdir()
        tid = self.file()
        self.build(tid)
        self.assert_held(tid, 'could not list')
        self.assertEqual(self.runner.pushed, [])

    def test_a_later_attempt_on_the_same_ticket_is_held_too(self):
        self.worker_writes({'tally/x.py': 'x = 2\n'})
        tid = self.file()
        self.build(tid)
        self.assertEqual((self.state(tid), self.runner.pushed), ('reviewing', [f'rw/{tid}']))
        self.review(tid, 'function', verdict='fail')
        self.loop.tick()                                             # the fix pass starts on the pushed branch
        self.assertEqual((self.state(tid), db.ticket(self.con, tid)['fix_passes']), ('building', 1))
        self.worker_writes({'.github/workflows/ci.yml': 'on: [push, pull_request_target]\n'}, 'fix pass')
        self.build_done(tid)
        self.loop.tick()
        self.assert_held(tid, '.github/workflows/ci.yml')
        self.assertEqual(self.runner.pushed, [f'rw/{tid}'])          # the first push only
        actions.answer(self.con, tid, 'go')                          # try again: still the owner's, held again
        self.build(tid)
        self.assert_held(tid, '.github/workflows/ci.yml')
        self.assertEqual((len(self.runner.checks), self.runner.pushed), (1, [f'rw/{tid}']))
        stops = self.con.execute("SELECT COUNT(*) FROM stops WHERE ticket=? AND reason='strict_hold'",
                                 (tid,)).fetchone()[0]
        self.assertEqual(stops, 2)

    def test_without_strict_mode_nothing_changes(self):
        self.runner.cfg = {k: v for k, v in self.runner.cfg.items() if k != 'strict_unattended'}
        self.worker_writes({'.github/workflows/release.yml': 'on: push\n'})
        tid = self.file()
        self.build(tid)
        self.assertEqual((self.state(tid), self.runner.pushed, self.runner.checks),
                         ('reviewing', [f'rw/{tid}'], [None]))      # inherited environment, as before


def sh(*args, cwd):
    return subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=t', '-c', 'user.email=t@localhost', '-c',
                           'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class GitRunner(LocalRunner):
    """Real git: worktrees, commits, runway.json from origin's base, the screen, pushes to a bare origin. Workers are
    never started; a test ends one by writing its outcome."""

    def __init__(self):
        super().__init__()
        self.live = set()

    def start(self, name, workdir, line):
        self.live.add(name)

    def alive(self, name):
        return name in self.live

    def stop(self, name):
        self.live.discard(name)

    def capacity(self):
        return None


class StrictTakeBack(unittest.TestCase):
    """A first build held in strict mode has no PR, so the owner finishes it the normal way: take it back, give it back.
    What they give back is theirs (its protected changes intact); only what later unattended runs add on top is
    screened. All real git, with strict mode set in runway.json on origin's base branch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        os.environ['RUNWAY_HOME'] = str(root / 'home')
        self.origin, clone = root / 'origin.git', root / 'app'
        sh('init', '-q', '--bare', '-b', 'main', str(self.origin), cwd=root)
        sh('clone', '-q', str(self.origin), str(clone), cwd=root)
        (clone / 'runway.json').write_text('{"strict_unattended": true, "check_cmd": "true"}\n')
        (clone / 'README.md').write_text('app\n')
        sh('add', '-A', cwd=clone)
        sh('commit', '-q', '-m', 'base', cwd=clone)
        sh('push', '-q', 'origin', 'HEAD:refs/heads/main', cwd=clone)
        self.con = db.connect()
        self.con.execute("INSERT INTO repos(name, path, base) VALUES ('app', ?, 'main')", (str(clone),))
        self.runner, self.gh = GitRunner(), FakeGitHub()
        self.loop = Loop(self.con, runner=self.runner, github=self.gh, log=lambda *_: None)
        self.tid = tickets.file_batch(self.con, 'app', [{'title': 'Pin the CI', 'risk': 'not_low',
                                                         'acceptance': ['A1: the workflow is pinned']}])[0]

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()
        os.environ.pop('RUNWAY_HOME', None)

    def build(self, files):
        """Start a build, let the worker write `files` into its worktree and say done, then settle it."""
        self.loop.tick()
        run = self.con.execute("SELECT * FROM runs WHERE ticket=? AND kind='build' AND ended_at IS NULL",
                               (self.tid,)).fetchone()
        for path, text in files.items():
            (Path(run['dir']) / path).parent.mkdir(parents=True, exist_ok=True)
            (Path(run['dir']) / path).write_text(text)
        (db.run_dir(self.con, run) / 'outcome.json').write_text('{"status": "done", "summary": "built it"}')
        self.runner.live.discard(run['tmux'])
        self.loop.tick()
        return run

    def on_origin(self):
        return sh('ls-remote', '--heads', str(self.origin), f'rw/{self.tid}', cwd=self.tmp.name)

    def held(self):
        t = db.ticket(self.con, self.tid)
        return t['state'] == 'needs_you' and json.loads(t['question'])['reason'] == 'strict_hold'

    def give_back_the_held_first_build(self):
        run = self.build({'.github/workflows/ci.yml': 'on: push\n'})
        self.assertTrue(self.held())
        self.assertEqual((self.on_origin(), self.gh.prs), ('', {}))           # nothing pushed, no PR
        self.assertIn(f'runway give {self.tid}', json.loads(db.ticket(self.con, self.tid)['question'])['text'])
        wt, branch = take.take(self.con, self.tid, runner=self.runner)
        self.assertEqual(wt, run['dir'])                                      # the held commit, in its worktree
        (Path(wt) / '.github/workflows/ci.yml').write_text('on: [push]\n')    # the owner finishes it by hand
        sh('commit', '-q', '-am', 'pin it', cwd=wt)
        head = take.give(self.con, self.tid, runner=self.runner)
        self.assertTrue(self.on_origin().startswith(head))
        return head

    def test_a_held_first_build_finished_by_the_owner_and_given_back_reaches_a_pr(self):
        head = self.give_back_the_held_first_build()
        self.build({})                                                        # nothing missing: changes nothing
        t = db.ticket(self.con, self.tid)
        self.assertEqual((t['state'], t['pr'], t['sha']), ('reviewing', 1, head))
        self.assertTrue(self.on_origin().startswith(head))
        self.assertIn('.github/workflows/ci.yml', sh('show', '--name-only', '--format=', head, cwd=self.origin))

    def test_what_a_later_run_adds_on_top_of_the_owners_commits_is_still_screened(self):
        head = self.give_back_the_held_first_build()
        self.build({'runway.json': '{"strict_unattended": false}\n'})          # a run trying to turn it off
        self.assertTrue(self.held())
        self.assertIn('runway.json', json.loads(db.ticket(self.con, self.tid)['question'])['text'])
        self.assertNotIn('ci.yml', json.loads(db.ticket(self.con, self.tid)['question'])['text'])
        self.assertTrue(self.on_origin().startswith(head))                    # still only the owner's push
        self.assertEqual(self.gh.prs, {})


class OneEngine:
    """Runway works fully on one engine (Joe, 2026-10-25): both reviews run on it, in fresh sessions, and count."""

    def test_low_risk_ticket_auto_merges_after_two_same_engine_reviews(self):
        (engine,) = self.engines
        name = {'claude': 'Claude Code', 'codex': 'Codex'}[engine]
        tid = self.file()
        self.loop.tick()
        self.assertEqual(self.live_run(tid)['agent'], engine)
        self.build_done(tid)
        self.loop.tick()
        reviews = {r['role']: r['agent'] for r in self.live_runs(tid)}
        self.assertEqual(reviews, {'code': engine, 'function': engine})
        ids = [r['id'] for r in self.live_runs(tid)]
        build = self.con.execute("SELECT id, session_id FROM runs WHERE kind='build'").fetchone()
        self.assertNotIn(build['id'], ids)                          # each review is its own fresh run
        self.both_reviews(tid)
        self.loop.tick()
        t = db.ticket(self.con, tid)
        self.assertEqual(t['state'], 'done')
        self.assertEqual(t['review'], f'{name} (fresh session): pass')
        self.assertEqual(self.gh.merged, [1])

    def test_status_shows_only_this_engine(self):
        from runway import status
        self.assertEqual([a['kind'] for a in status.snapshot(self.con)['agents']], list(self.engines))

    def test_filing_for_the_missing_engine_is_refused(self):
        missing = 'codex' if self.engines == ('claude',) else 'claude'
        with self.assertRaisesRegex(db.RunwayError, 'not set up on this Mac'):
            self.file(agent=missing)
        self.file(agent=self.engines[0])
        self.file(agent='any')

    def test_a_usage_limit_parks_the_ticket_until_the_reset(self):
        from runway import status
        tid = self.file()
        self.loop.tick()
        self.finish(tid, 'outcome.json', None, log='usage limit reached|1999999999')
        self.loop.tick()
        t = db.ticket(self.con, tid)
        self.assertEqual((t['state'], t['fix_passes']), ('queued', 0))   # parked, not failed
        self.assertIsNone(self.live_run(tid))                          # no failover: nothing else to run on
        snap = status.snapshot(self.con)
        self.assertIsNotNone(snap['agents'][0]['resting_until'])
        self.assertIn('usage limit to reset at', snap['tickets'][0]['summary'])
        self.con.execute('UPDATE agents SET resting_until=NULL')
        self.loop.tick()
        self.assertEqual(self.live_run(tid)['agent'], self.engines[0])


class ClaudeOnly(OneEngine, LoopTest):
    engines = ('claude',)


class CodexOnly(OneEngine, LoopTest):
    engines = ('codex',)


class NoEngine(LoopTest):
    engines = ()

    def test_nothing_can_be_filed(self):
        with self.assertRaisesRegex(db.RunwayError, 'no engine is signed in'):
            self.file()


if __name__ == '__main__':
    unittest.main()
