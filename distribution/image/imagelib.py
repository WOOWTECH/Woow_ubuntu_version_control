"""Shared helpers for the golden-image scripts. Python 3 standard library only.

Every path that touches a device goes through a root prefix so the same code
runs on the build machine ("/") and on a fake tree in the unit tests. Nothing
in this module prints file contents; reports carry paths, names and hashes.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

IMAGE_DIR = Path(__file__).resolve().parent
DISTRIBUTION = IMAGE_DIR.parent
REPO = DISTRIBUTION.parent
SCHEMA = 1

# System-level markers. The build marker exists only on the build machine;
# the seal record replaces it and travels inside the image.
BUILD_MARKER = 'etc/woow-image/build-machine.json'
SEAL_RECORD = 'etc/woow-image/seal.json'
SYSTEM_STATE = 'var/lib/woow-image'
FIRST_BOOT_RUNNING = SYSTEM_STATE + '/first-boot-running'
FIRST_BOOT_DONE = SYSTEM_STATE + '/first-boot.done'
# User-level markers, relative to the service account's home.
USER_STATE = '.local/state/woow-image'
USER_RUNNING = USER_STATE + '/first-boot-running'
USER_DONE = USER_STATE + '/first-boot-user.done'
ACCOUNT_MARKERS = '.config/woow-image/accounts'
# A fake tree used by tests must carry this file at its top.
TEST_ROOT_MARKER = '.woow-image-test-root'
FORBIDDEN_TEST_ROOTS = {'/', '/home', '/etc', '/var', '/usr', '/root', '/boot', '/opt', '/srv', '/tmp'}

GATE_DROPIN = '05-woow-first-boot-gate.conf'
ACCOUNT_DROPIN = '10-woow-account-gate.conf'

# Patterns for values that must never be inside an image or a public report.
# Matches are reported by pattern name and file path only, never by value.
SECRET_PATTERNS = {
    'private-key': re.compile(rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----'),
    'github-token': re.compile(rb'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})'),
    'anthropic-key': re.compile(rb'\bsk-ant-[A-Za-z0-9_-]{20,}'),
    'openrouter-key': re.compile(rb'\bsk-or-v1-[a-f0-9]{40,}'),
    'openai-key': re.compile(rb'\bsk-(?:proj-)?[A-Za-z0-9_-]{40,}'),
    'aws-access-key': re.compile(rb'\bAKIA[0-9A-Z]{16}\b'),
    'slack-token': re.compile(rb'\bxox[abprs]-[A-Za-z0-9-]{10,}'),
    'google-api-key': re.compile(rb'\bAIza[0-9A-Za-z_-]{35}'),
    'tailscale-key': re.compile(rb'\btskey-[a-z]+-[A-Za-z0-9-]{10,}'),
    'cloudflare-tunnel-token': re.compile(rb'\beyJhIjoi[A-Za-z0-9+/=]{40,}'),
    'jwt': re.compile(rb'\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}'),
}
# Values that identify the reference/build host and must not leave it.
HOST_DETAIL_PATTERNS = {
    'private-ipv4': re.compile(r'(?<![\d.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?![\d.])'),
    'cgnat-ipv4': re.compile(r'(?<![\d.])100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?![\d.])'),
    'email': re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}'),
    'home-path': re.compile(r'(?<![\w.-])/(?:home|Users)/[A-Za-z0-9._-]+'),
}


class Refusal(Exception):
    """A safety gate said no. Nothing was changed when this is raised."""


def utc_now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load_json(path):
    return json.loads(Path(path).read_text())


def write_json(path, data, mode=0o600):
    """Atomic, private by default; never follows an existing symlink."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise Refusal(f'Refusing to write through a symlink: {path}')
    tmp = path.with_name('.' + path.name + '.partial')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + '\n')
    tmp.chmod(mode)
    tmp.replace(path)


def real_root(root):
    return Path(os.path.realpath(root))


def is_system_root(root):
    return real_root(root) == Path('/')


def is_test_root(root):
    """A test tree: not a system directory and explicitly marked by the test."""
    resolved = real_root(root)
    return (str(resolved) not in FORBIDDEN_TEST_ROOTS and
            (resolved / TEST_ROOT_MARKER).is_file() and
            not (resolved / TEST_ROOT_MARKER).is_symlink())


def under(root, path):
    """Map an absolute device path into the root prefix."""
    return Path(root) / str(path).lstrip('/')


def inside(root, path):
    """True when the parent directory of path really lives inside root.

    The final component may be a symlink (it is removed, never followed), but a
    symlinked parent could redirect an operation outside a fake tree.
    """
    parent = Path(os.path.realpath(Path(path).parent))
    base = real_root(root)
    return parent == base or base in parent.parents


def expand(root, pattern, home):
    """Expand a manifest pattern: leading '~' is the service account home."""
    if pattern.startswith('~/') or pattern == '~':
        rel = home.strip('/') + pattern[1:]
    else:
        rel = pattern.lstrip('/')
    base = Path(root)
    if any(ch in rel for ch in '*?['):
        return sorted(base.glob(rel))
    return [base / rel]


def exists(path):
    return os.path.lexists(path)


def remove(path):
    """Remove a file, symlink or directory tree without following symlinks."""
    path = Path(path)
    if path.is_symlink() or path.is_file() or (exists(path) and not path.is_dir()):
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def remove_contents(path):
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        return 0
    count = 0
    for child in list(path.iterdir()):
        remove(child)
        count += 1
    return count


def truncate(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return False
    if path.stat().st_size == 0:
        return False
    with path.open('r+b') as stream:
        stream.truncate(0)
    return True


def os_release(root='/'):
    data = {}
    path = under(root, 'etc/os-release')
    if not path.is_file():
        path = under(root, 'usr/lib/os-release')
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition('=')
            if sep:
                data[key.strip()] = value.strip().strip('"')
    return data


def machine_id_sha256(root='/'):
    path = under(root, 'etc/machine-id')
    if not path.is_file():
        return None
    value = path.read_text().strip()
    return sha256_bytes(value.encode()) if value else None


def scan_secret_patterns(path, limit=1024 * 1024):
    """Return the names of secret patterns found in a small regular file."""
    path = Path(path)
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return []
        data = path.read_bytes()
    except OSError:
        return []
    return sorted(name for name, pattern in SECRET_PATTERNS.items() if pattern.search(data))


def host_detail_findings(text, extra=()):
    """Names of host-detail patterns (and literal extra values) present in text."""
    found = sorted(name for name, pattern in HOST_DETAIL_PATTERNS.items() if pattern.search(text))
    for label, value in extra:
        if value and value in text:
            found.append(label)
    return found


def quadlet_services(qdir):
    """Map Quadlet files to the systemd service names systemd generates for them."""
    services = {}
    for path in sorted(Path(qdir).glob('*.container')) if Path(qdir).is_dir() else []:
        text = path.read_text(errors='replace')
        name = re.search(r'^ContainerName=(.+)$', text, re.M)
        services[path.stem + '.service'] = name[1].strip() if name else path.stem
    return services


def quadlet_bind_dirs(qdir, home_marker='%h'):
    """Read-write host directories under the account home mounted by Quadlets.

    Returns paths relative to the home directory. Read-only mounts are
    configuration templates and stay; named volumes are handled by Podman.
    """
    found = set()
    for path in sorted(Path(qdir).glob('*.container')) if Path(qdir).is_dir() else []:
        for value in re.findall(r'^Volume=(.+)$', path.read_text(errors='replace'), re.M):
            parts = value.strip().split(':')
            source = parts[0]
            options = parts[2].split(',') if len(parts) > 2 else []
            if 'ro' in options or not source.startswith(home_marker + '/'):
                continue
            found.add(source[len(home_marker) + 1:].rstrip('/'))
    return sorted(found)


class Runner:
    """Runs commands; --dry-run records them instead. Never echoes input data."""

    def __init__(self, dry_run=False, log=None):
        self.dry_run = dry_run
        self.log = log
        self.calls = []

    def run(self, args, check=True, input=None, env=None, capture=False, timeout=None, cwd=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        if self.log is not None:
            self.log.write('$ ' + ' '.join(args) + '\n')
            self.log.flush()
        if self.dry_run:
            return subprocess.CompletedProcess(args, 0, '', '')
        kwargs = {'env': env, 'timeout': timeout, 'cwd': cwd, 'text': True}
        if input is not None:
            kwargs['input'] = input
        if capture:
            kwargs['capture_output'] = True
        elif self.log is not None:
            kwargs['stdout'] = self.log
            kwargs['stderr'] = subprocess.STDOUT
        result = subprocess.run(args, **kwargs)
        if check and result.returncode:
            raise subprocess.CalledProcessError(result.returncode, args[:2])
        return result
