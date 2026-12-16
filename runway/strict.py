"""Strict unattended runs: an opt-in, set only in runway.json as the base branch has it (`"strict_unattended": true`),
so a worker's branch can never turn it off.

With it on, the loop does two more things with a finished build:
  1. Before the post-build check or the push, it lists every path the branch changes against the base (additions,
     deletions, and both sides of a rename) and holds the ticket for the owner when one is a workflow, Runway policy
     or a known credential-file path. Nothing held is checked or pushed.
  2. The post-build check runs with an explicit environment: what build tools and caches need, never inherited
     tokens, model-provider keys, signing credentials or the SSH agent.

The gate's sensitive paths (gate.py) still decide merging; these are narrower, and stop the change earlier.
"""

import fnmatch
import re

# Paths whose change goes to the owner before anything runs or leaves the Mac. Matched whole-path, lower-cased;
# `**/` also matches at the top level.
PROTECTED = (
    # CI: what runs with the repository's tokens and secrets.
    '.github/workflows/**', '.github/actions/**',
    # Runway policy, and the permissions unattended sessions run under.
    'runway.json', '.claude/settings.json', '.claude/settings.local.json', '.claude/approvals.yml',
    '.claude/classifiers/**', '.codex/**',
    # Known credential files, anywhere in the tree.
    '**/.env', '**/.env.*', '**/.netrc', '**/_netrc', '**/.npmrc', '**/.pypirc', '**/.git-credentials',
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
NEVER = re.compile(r'TOKEN|SECRET|PASSW|PRIVATE|CREDENTIAL|API_?KEY|AUTH|SSH_|SIGN|NOTAR|^GH_|^GITHUB_|^AWS_|'
                   r'^ANTHROPIC|^OPENAI|^CLAUDE|^CODEX|^GIT_', re.I)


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
