"""This Mac as a runner: a fresh git worktree per run, the agent inside tmux so a closed app doesn't kill it.

Run files (prompt, log, exit code, outcome) live in ~/.runway/runs/<id>/, outside the worktree, so nothing of
Runway's ends up in a commit. Worktrees live in ~/.runway/worktrees/<repo>/<ticket>-<run>/.
"""

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from . import db


def git(*args, cwd, check=True):
    res = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        raise db.RunwayError(f'git {" ".join(args[:2])} failed: {(res.stderr or res.stdout).strip()[:400]}')
    return res


def raw_git(*args, cwd):
    """git with its output as bytes, for what may not be UTF-8 (paths, file contents). Never raises on failure."""
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True)


def remote_base_oid(workdir, base):
    """Get the exact remote-tracking ref, without consulting local branches or tags."""
    ref = f'refs/remotes/origin/{base}'
    result = raw_git('show-ref', '--verify', '--hash', ref, cwd=workdir)
    return result.stdout.strip().decode('ascii') if result.returncode == 0 else None


class LocalRunner:
    """Tests swap in a fake with the same methods."""

    def __init__(self, tmux='tmux'):
        self.tmux = tmux

    def capacity(self):
        """Memory, CPU and disk on this Mac right now (runway/capacity.py)."""
        from . import capacity
        return capacity.read(db.home())

    def run_dir(self, run_id):
        d = db.home() / 'runs' / str(run_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def worktree(self, repo, ticket, run_id, ref, branch=None):
        """A clean checkout of `ref` (on `branch` when building, detached when reviewing)."""
        path = Path(repo['path'])
        # The base and the ticket's branch in two fetches: on a first build the branch isn't on GitHub yet, and one
        # fetch naming both fails whole, which left the worktree on a stale copy of the base.
        git('fetch', '--quiet', 'origin', repo['base'], cwd=path, check=False)
        if branch:
            git('fetch', '--quiet', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}', cwd=path, check=False)
        wt = db.home() / 'worktrees' / repo['name'] / f'{ticket}-{run_id}'
        wt.parent.mkdir(parents=True, exist_ok=True)
        if branch:
            git('worktree', 'add', '--force', '-B', branch, str(wt), ref, cwd=path)
        else:
            git('worktree', 'add', '--force', '--detach', str(wt), ref, cwd=path)
        return wt

    def rev(self, repo, ref):
        res = git('rev-parse', '--verify', '--quiet', ref, cwd=repo['path'], check=False)
        return res.stdout.strip() or None

    def has_ref(self, repo, ref):
        return git('rev-parse', '--verify', '--quiet', ref, cwd=repo['path'], check=False).returncode == 0

    def start(self, name, workdir, line):
        res = subprocess.run([self.tmux, 'new-session', '-d', '-s', name, '-c', str(workdir), 'bash', '-lc', line],
                             capture_output=True, text=True)
        if res.returncode != 0:
            raise db.RunwayError(f'tmux could not start {name}: {res.stderr.strip()}')

    def alive(self, name):
        return subprocess.run([self.tmux, 'has-session', '-t', f'={name}'], capture_output=True).returncode == 0

    def stop(self, name):
        subprocess.run([self.tmux, 'kill-session', '-t', f'={name}'], capture_output=True)

    def check(self, workdir, cmd, timeout=900, env=None):
        """The repo's check command in the worktree. Returns (ok, the tail of its output). `env`, when given, is the
        whole environment the check gets (strict mode: runway/strict.py's check_env), nothing inherited beside it."""
        if not cmd:
            return True, 'no check command in runway.json'
        try:
            res = subprocess.run(cmd, shell=True, cwd=workdir, capture_output=True, text=True, timeout=timeout,
                                 env=env)
        except subprocess.TimeoutExpired:
            return False, f'`{cmd}` ran past {timeout // 60} minutes'
        return res.returncode == 0, (res.stdout + res.stderr).strip()[-1500:]

    def commit(self, workdir, message):
        """Commit everything the worker changed. Returns the sha, or None when it changed nothing."""
        git('add', '-A', cwd=workdir)
        if git('diff', '--cached', '--quiet', cwd=workdir, check=False).returncode == 0:
            return None
        git('-c', 'user.name=Runway', '-c', 'user.email=runway@localhost', 'commit', '-q', '-m', message, cwd=workdir)
        return git('rev-parse', 'HEAD', cwd=workdir).stdout.strip()

    def changed_paths(self, workdir, base, sha='HEAD', since=None):
        """Every path pushing `sha` would publish a change to: its diff against where it left `origin/<base>`, plus
        each outgoing commit's own paths (a merge's: what it changes against all its parents), so a file added and
        removed again before the tip still counts. Renames are split into the old and the new path.

        `since`, a commit `sha` builds on that the person already approved (what they gave back), narrows both to what
        came after it; when `sha` doesn't build on it any more, the whole branch counts again.

        Paths are read as bytes and decoded losslessly (os.fsdecode), so a name that isn't UTF-8 can't break the
        listing. None when git can't tell (strict mode then holds the change)."""
        if since and raw_git('merge-base', '--is-ancestor', since, sha, cwd=workdir).returncode == 0:
            span, commits = (since, sha), (f'{since}..{sha}',)
        else:
            base_oid = remote_base_oid(workdir, base)
            if base_oid is None:
                return None
            span, commits = (f'{base_oid}...{sha}',), (sha, '--not', base_oid)
        diff = raw_git('diff', '--name-only', '--no-renames', '-z', *span, '--', cwd=workdir)
        log = raw_git('log', '--name-only', '--no-renames', '-z', '--format=', '--diff-merges=combined', *commits,
                      '--', cwd=workdir)
        if diff.returncode != 0 or log.returncode != 0:
            return None
        names = (diff.stdout + b'\0' + log.stdout).split(b'\0')
        # Between commits git log separates with newlines; strip them off the ends (a name can only gain a match).
        return sorted({os.fsdecode(n.strip(b'\n')) for n in names if n.strip(b'\n')})

    def head(self, workdir):
        return git('rev-parse', 'HEAD', cwd=workdir).stdout.strip()

    def push(self, workdir, branch, sha=None):
        """Push `sha` (the commit the loop checked and screened; HEAD when not given) to the branch on origin."""
        git('push', '--quiet', '--force-with-lease', 'origin', f'{sha or "HEAD"}:refs/heads/{branch}', cwd=workdir)

    def remove(self, repo, workdir):
        if workdir and Path(workdir).exists():
            git('worktree', 'remove', '--force', str(workdir), cwd=repo['path'], check=False)
            shutil.rmtree(workdir, ignore_errors=True)

    def config(self, repo):
        """runway.json as the base branch has it on origin, never as a worker's branch has it; {} when it can't be
        read. Strict mode's decisions use base_config, which says when it couldn't look."""
        try:
            return self.base_config(repo)
        except db.RunwayError:
            return {}

    def base_config(self, repo):
        """runway.json as the base branch has it on origin. {} only when the base is there and has no runway.json (or
        an empty one); raises db.RunwayError when the base can't be read or its runway.json isn't a JSON object, so
        an unreadable setting is never taken for an absent one."""
        import json
        ref = f'refs/remotes/origin/{repo["base"]}'
        path = repo['path']
        sha = remote_base_oid(path, repo['base'])
        if sha is None:
            raise db.RunwayError(f'{ref} can\'t be read')
        entry = raw_git('ls-tree', '--name-only', '-z', f'{sha}^{{commit}}', '--', 'runway.json', cwd=path)
        if entry.returncode != 0:
            raise db.RunwayError(f'the tree on {ref} can\'t be read')
        if not entry.stdout:
            return {}
        res = raw_git('cat-file', 'blob', f'{sha}:runway.json', cwd=path)
        if res.returncode != 0:
            raise db.RunwayError(f'runway.json on {ref} can\'t be read')
        try:
            data = json.loads(res.stdout.decode('utf-8')) if res.stdout.strip() else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise db.RunwayError(f'runway.json on {ref} isn\'t valid JSON ({e})')
        if not isinstance(data, dict):
            raise db.RunwayError(f'runway.json on {ref} isn\'t a JSON object')
        return data


def quote(s):
    return shlex.quote(str(s))
