"""Shared helpers for the golden-image scripts. Python 3 standard library only.

Every path that touches a device goes through a root prefix so the same code
runs on the build machine ("/") and on a fake tree in the unit tests. Nothing
in this module prints file contents; reports carry paths, names and hashes.
"""
import base64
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
SEAL_IN_PROGRESS = 'etc/woow-image/seal-in-progress.json'
# The canary: a random marker that build.py writes into the places where build
# secrets live (a Podman secret, an env file, the journal, a container's
# environment in Podman's database, a root file). seal.py deletes all of them;
# capture.py and verify.py prove the marker is nowhere in the image. The record
# keeps the marker reversed, so the record itself never contains it.
CANARY_RECORD = 'etc/woow-image/canary.json'
CANARY_PREFIX = 'WOOW-SEAL-CANARY-'
CANARY_PATTERN = re.compile(r'^' + CANARY_PREFIX + r'[0-9a-f]{32}$')
# A root-created file that lets first boot continue after it found images that
# were not in the golden image (lab use; see golden-image.md). Seal removes it.
ALLOW_NEW_IMAGES = 'etc/woow-image/allow-new-images'
SYSTEM_STATE = 'var/lib/woow-image'
FIRST_BOOT_RUNNING = SYSTEM_STATE + '/first-boot-running'
FIRST_BOOT_DONE = SYSTEM_STATE + '/first-boot.done'
FIRST_BOOT_STEPS = SYSTEM_STATE + '/first-boot'
HANDOVER = SYSTEM_STATE + '/handover'
# User-level markers, relative to the service account's home.
USER_STATE = '.local/state/woow-image'
USER_RUNNING = USER_STATE + '/first-boot-running'
USER_DONE = USER_STATE + '/first-boot-user.done'
USER_STEPS = USER_STATE + '/steps'
ACCOUNT_MARKERS = '.config/woow-image/accounts'
# What a start of the disk leaves behind (besides a machine-id, SSH host keys and
# journal folders named after the machine). seal.py removes all of it, so a sealed
# disk carries none; capture.py refuses a disk that does: its first boot made its
# own identity and secrets, which an image would hand to every device.
BOOT_TRACES = (FIRST_BOOT_DONE, FIRST_BOOT_RUNNING, FIRST_BOOT_STEPS, HANDOVER)
USER_BOOT_TRACES = (USER_DONE, USER_RUNNING, USER_STEPS)
# Build-time files that must never be inside a finished image.
NOT_IN_IMAGE = (BUILD_MARKER, SEAL_IN_PROGRESS, CANARY_RECORD, ALLOW_NEW_IMAGES)
# journald keeps one folder per machine, named after its machine-id, and one per
# journal namespace, named '<machine-id>.<namespace>'.
JOURNAL_MACHINE_FOLDER = re.compile(r'^[0-9a-fA-F]{32}(\.[^/]+)?$')
# A fake tree used by tests must carry this file at its top.
TEST_ROOT_MARKER = '.woow-image-test-root'
FORBIDDEN_TEST_ROOTS = {'/', '/home', '/etc', '/var', '/usr', '/root', '/boot', '/opt', '/srv', '/tmp'}

GATE_DROPIN = '05-woow-first-boot-gate.conf'
ACCOUNT_DROPIN = '10-woow-account-gate.conf'
SYSTEM_ACCOUNT_MARKERS = '/etc/woow-image/accounts'


def account_gate_text(scope, gate):
    """The account gate drop-in of an account-gated unit (first-boot-plan.json account_gated): the unit starts only
    once the gate's .ready marker exists. seal.py writes it for every gated unit; woow-release.py components writes
    the same text before it installs a gated unit."""
    marker = ('%h/' + ACCOUNT_MARKERS if scope == 'user' else SYSTEM_ACCOUNT_MARKERS) + '/' + gate['id'] + '.ready'
    return (f'[Unit]\n# Needs {gate["account"]}. Create the marker after configuring it, then start the unit.\n'
            f'ConditionPathExists={marker}\n')

# Unattended upgrades on a delivered device (decided 2026-12-28): Ubuntu's apt-daily and apt-daily-upgrade stay on,
# but never during first boot. In run 52235406336 an upgrade ran during boot 1 and needrestart restarted
# woow-first-boot.service mid-run (it resumed from its step records). seal.py writes two things, which verify.py
# static compares with these texts:
# - the hold: a drop-in that orders both services after the first-boot units. A start of either (by its timer or by
#   hand) during first boot waits for the first-boot jobs and runs as soon as they have finished: held, never
#   skipped, and the timers keep their schedule. On later boots the first-boot units are skipped by their condition
#   at once, so nothing waits.
# - a needrestart override: an upgrade never restarts the first-boot units (first boot installs packages itself, and
#   an upgrade may still run while a failed first boot is resumed by hand). Resuming from the step records stays the
#   safety net.
UPGRADE_HOLD_UNITS = ('apt-daily.service', 'apt-daily-upgrade.service')
UPGRADE_TIMERS = ('apt-daily.timer', 'apt-daily-upgrade.timer')
UPGRADE_HOLD_DROPIN = '05-woow-first-boot-hold.conf'
FIRST_BOOT_SERVICES = ('woow-first-boot-identity.service', 'woow-first-boot.service')
UPGRADE_HOLD_TEXT = ('[Unit]\n# Golden image: unattended upgrades wait until the first-boot jobs of this boot have '
                     'finished, then run\n# (ordering only: a start is held, never skipped; later boots do not wait).\n'
                     'After=' + ' '.join(FIRST_BOOT_SERVICES) + '\n')
NEEDRESTART_CONF = 'etc/needrestart/conf.d/woow-image.conf'
# The units needrestart must never restart: the first-boot units and the first-login check.
NEEDRESTART_KEPT_UNITS = ('woow-first-boot-identity.service', 'woow-first-boot.service', 'woow-first-login-check.service')
NEEDRESTART_TEXT = ('# Golden image: needrestart never restarts the first-boot units (a restart would interrupt\n'
                    '# first boot). Normal Ubuntu security updates and daemon restarts stay as they are.\n'
                    '$nrconf{override_rc}->{qr(^woow-first-(?:boot|boot-identity|login-check)\\.service)} = 0;\n')


# Release setting "ssh" in first-boot-plan.json (decided 2026-12-27): delivered
# devices have no SSH. seal.py masks both units in the sealed tree, first boot
# creates no host keys. The openssh-server package stays installed.
SSH_UNITS = ('ssh.service', 'ssh.socket')
SSH_SETTINGS = ('off', 'on')
# GPT type of the EFI system partition: the only FAT partition the image may carry.
ESP_TYPE = 'C12A7328-F81F-11D2-BA4B-00A0C93EC93B'
# GPT type of a BIOS boot partition (GRUB's core image on a GPT disk): copied as it is.
BIOS_BOOT_TYPE = '21686148-6449-6E6F-744E-656564454649'

# The service account's user manager (user@<uid>.service, started by linger at boot) has to start while
# the initial password of login option A must still be changed (first-boot.py: chage -d 0). Ubuntu's
# systemd-user PAM service (Debian's /usr/lib/pam.d/systemd-user) includes common-account, where pam_unix
# answers 'new password required', and systemd then refuses to start the user manager: after any reboot
# before the first desktop login no account service would run (found by the VM end-to-end run). build.py
# writes a local /etc/pam.d/systemd-user, which PAM reads instead of the vendor file: the vendor file whole
# and in order, with two lines in front of the common-account include that give the service account alone
# pam_unix no_pass_expiry (upstream systemd ships systemd-user with that option for this reason). An
# expired account is still refused; every other account keeps the vendor checks. The service keeps its
# name: pam_systemd knows the user manager by the PAM service name systemd-user. The local file is only
# needed until the initial password has been changed: first-boot.py login-check removes it then, and the
# vendor file applies again (with its later updates and any account module added to common-account).
PAM_SYSTEMD_USER = 'etc/pam.d/systemd-user'
PAM_SYSTEMD_USER_VENDOR = 'usr/lib/pam.d/systemd-user'
USER_MANAGER_PAM_HEAD = '# Written by build.py (install-first-boot) from /' + PAM_SYSTEMD_USER_VENDOR + '.\n'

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
# Optional deny list of this machine's own names (host names, nicknames, domains), comma-separated in
# this environment variable. It is local only: read at every check, never written into the repository,
# matched case-insensitively as plain text and reported by its position in the list, never by value.
HOST_DENYLIST_ENV = 'WOOW_HOST_DENYLIST'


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


def write_json(path, data, mode=0o600, root=None):
    """Atomic, private by default; never follows an existing symlink.

    With root, refuses when the parent directory resolves outside root.
    """
    path = Path(path)
    if root is not None and not inside(root, path):
        raise Refusal(f'Refusing to write outside the root: {path}')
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


def test_root_problem(root):
    """Why root is not a usable test tree, or None when it is one.

    A test tree is not a system directory, carries the test marker file, and has
    no symlinked top-level entries (a symlinked etc/ or home/ could send writes
    to the real system).
    """
    resolved = real_root(root)
    marker = resolved / TEST_ROOT_MARKER
    if str(resolved) in FORBIDDEN_TEST_ROOTS:
        return f'{resolved} is a system directory, never a test tree'
    if marker.is_symlink() or not marker.is_file():
        return f'{resolved} has no {TEST_ROOT_MARKER} file'
    linked = sorted(child.name for child in resolved.iterdir() if child.is_symlink())
    if linked:
        return f'{resolved} has symlinked top-level entries ({", ".join(linked)})'
    return None


def is_test_root(root):
    """A test tree: not a system directory, explicitly marked, no symlinked top level."""
    return test_root_problem(root) is None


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


def resolve_in_root(root, path, limit=40):
    """Where path leads inside root, following symlinks the way the device sees them.

    An absolute link target starts at root and '..' never climbs above it, so the
    result is always inside root. None when the path does not exist, is not under
    root, or its links loop or chain more than limit times.
    """
    base = Path(root)
    try:
        parts = list(Path(path).relative_to(base).parts)
    except ValueError:
        return None
    current, hops = base, 0
    while parts:
        part = parts.pop(0)
        if part in ('', '.'):
            continue
        if part == '..':
            current = current.parent if current != base else base
            continue
        candidate = current / part
        if candidate.is_symlink():
            hops += 1
            if hops > limit:
                return None
            target = os.readlink(candidate)
            if target.startswith('/'):
                current = base
            parts = [p for p in Path(target).parts if p != '/'] + parts
            continue
        if not os.path.lexists(candidate):
            return None
        current = candidate
    return current


def ssh_setting(plan=None, seal=None):
    """'off' (delivered devices have no SSH, the default) or 'on'.

    The seal record wins, because it says what seal.py did to this disk; then the
    release setting in first-boot-plan.json. Anything but exactly 'on' is 'off'.
    """
    if isinstance(seal, dict) and seal.get('ssh') in SSH_SETTINGS:
        return seal['ssh']
    setting = plan.get('ssh') if isinstance(plan, dict) else None
    value = setting.get('delivered_devices') if isinstance(setting, dict) else None
    return 'on' if value == 'on' else 'off'


def ssh_masked(root, unit):
    """True when the unit is masked in the tree itself: /etc/systemd/system/<unit> links to /dev/null."""
    path = under(root, 'etc/systemd/system/' + unit)
    return path.is_symlink() and os.readlink(path) == '/dev/null'


def exists(path):
    return os.path.lexists(path)


def tool_path(name):
    """A system program; also found in /usr/sbin and /sbin, which a normal user's PATH may lack."""
    return shutil.which(name) or shutil.which(name, path='/usr/sbin:/sbin') or name


def write_new_file(path, data, mode):
    """Create path with exactly these bytes and mode; refuses an existing file or symlink."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        os.fchmod(fd, mode)  # the umask must not change it
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)


def remove(path):
    """Remove a file, symlink or directory tree without following symlinks."""
    path = Path(path)
    if path.is_symlink() or path.is_file() or (exists(path) and not path.is_dir()):
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def children_to_remove(path, keep=()):
    """Entries of a real directory, except the names in keep."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        return []
    return [child for child in sorted(path.iterdir()) if child.name not in keep]


def remove_contents(path, keep=()):
    count = 0
    for child in children_to_remove(path, keep):
        remove(child)
        count += 1
    return count


def zero_file(path, chunk=16 * 1024 * 1024):
    """Overwrite a regular file with zeros in place (same size, same blocks)."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise Refusal(f'Not a regular file: {path}')
    left = path.stat().st_size
    zeros = bytes(min(chunk, left) or 1)
    with path.open('r+b', buffering=0) as stream:
        while left:
            count = stream.write(zeros[:min(len(zeros), left)])
            left -= count
        os.fsync(stream.fileno())


def is_zero_after(path, offset=4096, chunk=16 * 1024 * 1024):
    """True when every byte of a regular file after offset is zero."""
    with Path(path).open('rb') as stream:
        stream.seek(offset)
        while True:
            data = stream.read(chunk)
            if not data:
                return True
            if data.strip(b'\0'):
                return False


def has_password_hash(field):
    """True when a shadow password field holds a (possibly locked) hash."""
    value = field.lstrip('!')
    return bool(value) and value != '*'


def password_change_pending(root, user):
    """True while the account's password must be changed (shadow 'last change' 0, login option A; an empty
    field also counts, as it always did for the banner: the initial password may still be in use); False
    once it has been changed; None when the account has no shadow entry."""
    shadow = under(root, 'etc/shadow')
    for line in shadow.read_text().splitlines() if shadow.is_file() else []:
        fields = line.split(':')
        if fields[0] == user and len(fields) > 2:
            return fields[2] in ('', '0')
    return None


def user_manager_pam(vendor_text, account):
    """The local /etc/pam.d/systemd-user: the vendor file, where pam_unix no_pass_expiry alone decides the
    account check of the service account (see PAM_SYSTEMD_USER); every other account keeps common-account."""
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', account or ''):
        raise Refusal(f'unexpected service account name {account!r}; /{PAM_SYSTEMD_USER} was not written.')
    lines = vendor_text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.split('#', 1)[0].split() == ['@include', 'common-account']]
    if len(hits) != 1:
        raise Refusal(f'/{PAM_SYSTEMD_USER_VENDOR} should include common-account exactly once (found '
                      f'{len(hits)}); /{PAM_SYSTEMD_USER} was not written.')
    lines.insert(hits[0], (
        f'# {account}: the initial password must be changed at the first desktop login (chage -d 0). The user\n'
        '# manager is no login and starts anyway; an expired account is still refused. Others: common-account.\n'
        f'account [success=ignore default=1] pam_succeed_if.so quiet user = {account}\n'
        'account [success=done default=die] pam_unix.so no_pass_expiry\n'))
    return USER_MANAGER_PAM_HEAD + ''.join(lines)


def user_manager_pam_state(root, account):
    """State of the local systemd-user PAM file of a tree, for verify.py and first-boot.py login-check.

    'absent'     no local file: PAM reads the vendor file
    'current'    written by build.py and equal to what build.py renders from the vendor file now
    'drift'      written by build.py, but no longer what it renders from the vendor file (the vendor file
                 was updated after the build, or the local file was edited): it hides that change
    'foreign'    a local file build.py did not write (build.py refuses to replace one)
    'no-vendor'  a file of build.py, but the vendor file is missing or not renderable
    """
    local, vendor = under(root, PAM_SYSTEMD_USER), under(root, PAM_SYSTEMD_USER_VENDOR)
    if not os.path.lexists(local):
        return 'absent'
    if local.is_symlink() or not local.is_file():
        return 'foreign'
    text = local.read_text(errors='replace')
    if not text.startswith(USER_MANAGER_PAM_HEAD):
        return 'foreign'
    if vendor.is_symlink() or not vendor.is_file():
        return 'no-vendor'
    try:
        expected = user_manager_pam(vendor.read_text(errors='replace'), account)
    except Refusal:
        return 'no-vendor'
    return 'current' if text == expected else 'drift'


def fstab_swaps(root):
    """Swap sources listed in <root>/etc/fstab."""
    path = under(root, 'etc/fstab')
    found = []
    for line in path.read_text().splitlines() if path.is_file() else []:
        fields = line.split()
        if len(fields) >= 3 and not fields[0].startswith('#') and fields[2] == 'swap':
            found.append(fields[0])
    return found


GROW_THRESHOLD_SECTORS = 4096  # 2 MiB: more unused space after the root partition than alignment + backup GPT


def root_partition(root, source):
    """Sysfs facts (512-byte sectors) for the partition that holds /, or None."""
    name = Path(source).name
    part = under(root, 'sys/class/block/' + name)
    if not source.startswith('/dev/') or not (part / 'partition').is_file():
        return None
    disk_dir = Path(os.path.realpath(part)).parent
    try:
        facts = {'source': source, 'disk': disk_dir.name, 'number': int((part / 'partition').read_text()),
                 'start': int((part / 'start').read_text()), 'size': int((part / 'size').read_text()),
                 'disk_size': int((disk_dir / 'size').read_text())}
    except (OSError, ValueError):
        return None
    facts['unused_after'] = facts['disk_size'] - facts['start'] - facts['size']
    facts['growable'] = facts['unused_after'] > GROW_THRESHOLD_SECTORS
    return facts


def canary_needle(record):
    """The canary bytes from a seal or capture record, or None."""
    reversed_text = (record or {}).get('needle_reversed') if isinstance(record, dict) else None
    if not isinstance(reversed_text, str):
        return None
    needle = reversed_text[::-1]
    return needle.encode() if CANARY_PATTERN.match(needle) else None


def canary_patterns(needle):
    """Byte strings that reveal the canary: as written, and base64 as Podman's secret store keeps it."""
    if not needle:
        return []
    return [needle, base64.b64encode(needle[:48])]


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


def host_denylist(environ=None):
    """Entries of the local deny list (WOOW_HOST_DENYLIST, comma-separated); blank entries are ignored."""
    raw = (os.environ if environ is None else environ).get(HOST_DENYLIST_ENV) or ''
    return [entry.strip() for entry in raw.split(',') if entry.strip()]


def host_detail_findings(text, extra=()):
    """Names of what must not leave this machine and is present in text, never the values themselves.

    Host-detail patterns, secret patterns (tokens and private keys, SECRET_PATTERNS), literal extra
    values (reported by their label) and the entries of the local deny list (reported as
    'local-denylist-<n>', n counted from 1 in WOOW_HOST_DENYLIST).
    """
    found = sorted(name for name, pattern in HOST_DETAIL_PATTERNS.items() if pattern.search(text))
    data = text.encode('utf-8', 'replace')
    found += sorted(name for name, pattern in SECRET_PATTERNS.items() if pattern.search(data))
    for label, value in extra:
        if value and value in text:
            found.append(label)
    folded = text.casefold()
    found += [f'local-denylist-{number}' for number, entry in enumerate(host_denylist(), 1) if entry.casefold() in folded]
    return found


def quadlet_services(qdir):
    """Map Quadlet files to the systemd service names systemd generates for them."""
    services = {}
    for path in sorted(Path(qdir).glob('*.container')) if Path(qdir).is_dir() else []:
        text = path.read_text(errors='replace')
        name = re.search(r'^ContainerName=(.+)$', text, re.M)
        services[path.stem + '.service'] = name[1].strip() if name else path.stem
    return services


# The MCP edge (build component mcp-edge) passes /<product>/private_<token>/mcp to each MCP product's admin; the
# token is the product's own MCP token, which its admin issues at its first start (mcp-admin-core initial_token)
# into /data/config.json of its volume. seal.py records salted fingerprints of the build machine's tokens,
# first-boot.py (mcp-edge-tokens) and verify.py dynamic compare the device's: never a value.
MCP_ADMIN_SUFFIX = '-mcp-admin'
MCP_ADMIN_CONFIG = '/data/config.json'
MCP_EDGE_UNIT = 'woow-mcp-edge.container'


def mcp_admin_containers(qdir):
    """Container names of the MCP admins installed as Quadlets in qdir (<product>-mcp-admin)."""
    return sorted(name for name in quadlet_services(qdir).values() if name.endswith(MCP_ADMIN_SUFFIX))


def mcp_token_state(config_text):
    """('present', token), ('revoked', None) or ('missing', None) from the text of an MCP admin's config.json."""
    try:
        data = json.loads(config_text or '')
    except ValueError:
        return 'missing', None
    if not isinstance(data, dict):
        return 'missing', None
    token = data.get('mcp_auth_token')
    if data.get('mcp_auth_revoked') is True and not token:
        return 'revoked', None
    return ('present', token) if isinstance(token, str) and token else ('missing', None)


def token_fingerprint(salt, token):
    """A salted SHA-256 of a token: comparable between the build machine and devices of one image, never the value."""
    return sha256_bytes((str(salt) + ':' + str(token)).encode())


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
