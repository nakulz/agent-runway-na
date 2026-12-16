"""Strict unattended runs: an opt-in, set only in runway.json as the base branch has it (`"strict_unattended": true`),
so a worker's branch can never turn it off.

With it on, the loop does two more things with a finished build:
  1. Before the post-build check or the push, it lists every path the outgoing commits touch (the branch's diff
     against the base, and each commit's own changes on the way, so a file added and removed again still counts;
     additions, deletions and both sides of a rename) and holds the ticket for the owner when one is a workflow,
     Runway policy or a known credential-file path. Nothing held is checked or pushed. What it screens is the commit
     it pushes: the push names that commit, never the worktree's HEAD. Commits the person gave back after taking the
     ticket over (runway give) are theirs: only what unattended runs add on top of them is screened.
  2. The post-build check runs with an explicit environment: what build tools and caches need, never inherited
     tokens, model-provider keys, signing credentials or the SSH agent.

When runway.json can't be read from the base branch, the loop can't tell whether strict mode is on, so it holds the
build rather than guess.

The gate's sensitive paths (gate.py) still decide merging; these are narrower, and stop the change earlier.
"""

import fnmatch
import re

from . import db

# Paths whose change goes to the owner before anything runs or leaves the Mac. Matched whole-path, lower-cased;
# `**/` also matches at the top level.
PROTECTED = (
    # CI: what runs with the repository's tokens and secrets.
    '.github/workflows/**', '.github/actions/**',
    # Runway policy, and the permissions unattended sessions run under.
    'runway.json', '.claude/settings.json', '.claude/settings.local.json', '.claude/approvals.yml',
    '.claude/classifiers/**', '.codex/**',
    # Known credential files, anywhere in the tree.
    '**/.env*', '**/.netrc', '**/_netrc', '**/.npmrc', '**/.pypirc', '**/.git-credentials',
    '**/.ssh/**', '**/.aws/**', '**/.gnupg/**', '**/.kube/**', '**/.docker/config.json',
    '**/id_rsa*', '**/id_dsa*', '**/id_ecdsa*', '**/id_ed25519*',
    '**/*.pem', '**/*.key', '**/*.p8', '**/*.p12', '**/*.pfx', '**/*.keychain', '**/*.keychain-db',
    '**/*.mobileprovision', '**/*.provisionprofile', '**/*.jks', '**/*.keystore',
    '**/credentials', '**/credentials.json',
)

# What the post-build check may inherit: the basics a shell needs, and build tool and cache locations.
CHECK_ENV = (
    'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'TMPDIR', 'TERM', 'LANG', 'TZ', '__CF_USER_TEXT_ENCODING',
    # Apple toolchains and SwiftPM.
    'DEVELOPER_DIR', 'SDKROOT', 'TOOLCHAINS', 'CLANG_MODULE_CACHE_PATH', 'SWIFTPM_CACHE_PATH',
    # Caches and per-user locations.
    'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'CCACHE_DIR',
    'PIP_CACHE_DIR', 'PYTHONPYCACHEPREFIX', 'PYTHONDONTWRITEBYTECODE', 'VIRTUAL_ENV', 'CONDA_PREFIX',
    'npm_config_cache', 'NPM_CONFIG_CACHE', 'YARN_CACHE_FOLDER', 'PNPM_HOME',
    'GOPATH', 'GOCACHE', 'GOMODCACHE', 'CARGO_HOME', 'RUSTUP_HOME', 'GRADLE_USER_HOME', 'JAVA_HOME',
    # Certificate bundles (public, for HTTPS to package indexes).
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'NODE_EXTRA_CA_CERTS',
)
CHECK_ENV_PREFIXES = ('LC_',)
# Never passed, even when runway.json's `check_env` names it: a typo or a pasted name mustn't hand over a credential.
# Signing inputs count whether they hold the secret or only say where it is: this repo's own release reads
# SPARKLE_KEY_FILE (the Sparkle key's path) and RUNWAY_CERT_P12 / CERT_P12 (the Developer ID certificate), and a key
# file's location is as good as the key to a check that can read the home directory. The public CA bundles in
# CHECK_ENV (SSL_CERT_FILE, NODE_EXTRA_CA_CERTS, ...) match none of these.
NEVER = re.compile(r'TOKEN|SECRET|PASSW|PRIVATE|CREDENTIAL|API_?KEY|AUTH|SSH_|SIGN|NOTAR|^GH_|^GITHUB_|^AWS_|'
                   r'^ANTHROPIC|^OPENAI|^CLAUDE|^CODEX|^GIT_|'
                   r'(^|_)KEYS?(_|$)|KEYCHAIN|KEYSTORE|SPARKLE|P12|PFX|(^|_)P8(_|$)|(^|_)PEM(_|$)|CERT_P|'
                   r'CERTIFICATE|IDENTITY|PROVISION', re.I)


def validate_config(cfg):
    """Validate the strict-mode options before a finished build can run its check or push."""
    if 'strict_unattended' in cfg and not isinstance(cfg['strict_unattended'], bool):
        raise db.RunwayError('strict_unattended must be a boolean')
    for field in ('protected_paths', 'check_env'):
        values = cfg.get(field, [])
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise db.RunwayError(f'{field} must be a list of strings')


def enabled(cfg):
    return cfg.get('strict_unattended') is True


def held_paths(paths, cfg):
    """The changed paths strict mode leaves to the owner: the built-in list plus runway.json's `protected_paths`."""
    patterns = [p.lower() for p in PROTECTED + tuple(cfg.get('protected_paths') or ())]
    hits = set()
    for path in paths:
        p = path.strip().lower()
        while p.startswith('./'):
            p = p[2:]
        for pat in patterns:
            if fnmatch.fnmatchcase(p, pat) or (pat.startswith('**/') and fnmatch.fnmatchcase(p, pat[3:])):
                hits.add(path)
                break
    return sorted(hits)


def shown(path):
    """A path as text for the owner and the database: git paths are decoded losslessly (os.fsdecode), so a name that
    isn't UTF-8 carries surrogates, which SQLite can't store; those bytes are shown as \\x escapes."""
    return path.encode('utf-8', 'surrogateescape').decode('utf-8', 'backslashreplace')


def check_env(environ, cfg=None):
    """The post-build check's environment: allowed names only, plus runway.json's `check_env` names, minus anything
    that looks like a credential."""
    extra = tuple((cfg or {}).get('check_env') or ())
    keep = {}
    for name, value in environ.items():
        allowed = name in CHECK_ENV or name in extra or name.startswith(CHECK_ENV_PREFIXES)
        if allowed and not NEVER.search(name):
            keep[name] = value
    keep['GIT_TERMINAL_PROMPT'] = '0'       # a check that reaches for credentials fails rather than waits
    return keep
