#!/usr/bin/env python3
"""Check a golden image.

static   a sealed tree before capture (the build disk mounted read-only from the
         live USB, or a fake tree in tests): no identities, logins, service
         secrets, logs or history; SSH masked (release setting, default no
         SSH); no popularity-contest; Pi Web replaces its Next.js preview keys
         at every start; images, unit files, gates and first-boot units present.
dynamic  a flashed device after its first boot (run with sudo on the device):
         new identities, SSH still masked with nothing listening on port 22,
         services healthy, account services still off, no image pulled, no
         build-machine address left, and the build components: the watchdog
         active, the MCP edge's path tokens this device's own (salted
         fingerprints, never values), the account-gated units off with the
         reason named, woowtechbot there exactly when the image says so. A device flashed from a CI-scoped image
         (build.py --ci-scope, CI virtual machines only) warns 'ci-scoped-image';
         the application entry points and service secrets its scope does not
         install are named in the check (outside_ci_scope), not asked for.

Reports carry check names, paths, counts and hashes only, never file contents.
Exit 0 when nothing failed, 1 when a check failed, 2 when the check was refused.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import socket
import ssl
import subprocess
import sys
import urllib.request

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

MANIFEST = lib.IMAGE_DIR / 'seal-manifest.json'
PLAN = lib.IMAGE_DIR / 'first-boot-plan.json'
FIRST_BOOT_UNITS = ('woow-first-boot-identity.service', 'woow-first-boot.service')
# Files of the openssh-server package that must stay, so SSH can be turned on for one device later.
SSH_PACKAGE_FILES = ('usr/sbin/sshd', 'usr/lib/systemd/system/ssh.socket')
# Pi Web (0.25.0 and later) replaces its Next.js preview keys with new random values before every start,
# in its launcher, and refuses to start when it cannot. A known previewModeId skips Pi Web's password and
# origin checks, so the build machine's values must never serve on a device.
PIWEB_LAUNCHER = '~/.local/share/pi-agent/piweb/lib/node_modules/@agegr/pi-web/bin/pi-web.js'
PIWEB_ROTATION_HELPER = 'rotate-preview-secrets.js'
# The native Pi Agent's command wrappers (claude, codex, pi) in the service account's home.
NATIVE_BIN = '.local/share/pi-agent/bin'
# A call statement of the rotation function in the launcher's code, searched after comments are removed
# and string contents emptied (js_code): Pi Web 0.25.0 has 'if (!preparePreviewSecrets(nextDir)) return;'.
# A plain or awaited call statement also counts; a mention in a comment or a string, the import, a
# function or method definition do not. A heuristic, not a parser: the statement-start anchor is what
# rejects a definition with its brace on the next line, an export and a method of another object, so a
# launcher that calls the function some other way fails the check and needs a look by hand.
PIWEB_ROTATION_CALL = re.compile(r'''
    (?:^|[;{}])[ \t]*                    # where a statement starts
    (?:if[ \t]*\([ \t]*![ \t]*)?         # optionally inside the launcher's guard: if (!
    (?:await[ \t]+)?
    preparePreviewSecrets[ \t]*\(        # the call
    (?![^()\n]*\)[ \t]*\{)               # not a method definition: preparePreviewSecrets(nextDir) {
''', re.M | re.X)
# JavaScript comments and string literals, matched in source order: '//' inside a string is not a
# comment, and a quote inside a comment does not start a string. An unclosed block comment runs to the end.
JS_COMMENT_OR_STRING = re.compile(r'''//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`''', re.S)
LOG_WARN_BYTES = 64 * 1024
LOG_FAIL_BYTES = 1024 * 1024
IPV4 = re.compile(rb'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')
HTTP = {'cockpit': 'http://127.0.0.1:9090/ping', 'ha': 'http://127.0.0.1:8123/', 'emqx': 'http://127.0.0.1:18083/',
        'n8n': 'http://127.0.0.1:15678/healthz', 'nextcloud': 'http://127.0.0.1:18081/status.php',
        'odoo': 'http://127.0.0.1:18080/web/login', 'litellm': 'http://127.0.0.1:4000/health/liveliness',
        'pi-web': 'http://127.0.0.1:30141/'}
# The release installer package (woow-release.py --apps) behind each application entry point of HTTP. Cockpit
# (platform) and Pi Web (native Pi Agent) have none: every image, CI-scoped or not, must answer on both.
HTTP_PACKAGES = {'ha': 'homeassistant', 'emqx': 'emqx', 'n8n': 'n8n', 'nextcloud': 'nextcloud', 'odoo': 'odoo18',
                 'litellm': 'litellm'}
# outside_ci_scope of podman-secrets-created on a device whose CI scope installs no application
NO_APPLICATION = 'every application'
# Build components (build-plan steps component-<name>, woow-release.py components). Each is checked when the build
# record says its step is done; a step outside the CI scope of a CI-scoped image is not checked; any other state
# fails (a shippable image has every component; woowtechbot's step is done also when the materials left it out).
COMPONENT_STEPS = ('component-mcp-edge', 'component-hc-watchdog', 'component-headscale-ngrok',
                   'component-apporo-ingress', 'component-woowtechbot')
WATCHDOG_UNITS = {'podman-hc-watchdog.timer': 'timers.target.wants', 'podman-hc-watchdog.path': 'default.target.wants'}
WATCHDOG_PROGRAM = '.local/bin/podman-hc-watchdog'
# account-gated units of the build components: (component step, Quadlet, gate id in first-boot-plan.json)
GATED_COMPONENTS = (('component-headscale-ngrok', 'headscale-ngrok.container', 'headscale-ngrok'),
                    ('component-apporo-ingress', 'apporo-cockpit-tunnel.container', 'apporo-tunnel'))
WOOWTECHBOT_UNIT = 'woowtechbot.container'
# outside_ci_scope of component-mcp-edge-tokens on a CI device: no CI scope installs an MCP product
NO_MCP_PRODUCT = 'MCP products (private images)'
# outside_ci_scope names of the build components a CI scope leaves out (check build-components); woowtechbot is
# named like the other private images: its image is internal only and never built or pulled in public CI
COMPONENT_OUTSIDE_NAMES = {'component-woowtechbot': 'woowtechbot (internal-only image)'}
# woow-release.py's record of the components step, below the service account's home
COMPONENTS_RECORD = '.local/state/woow-release/{release}/components.json'


class Report:
    def __init__(self, mode):
        self.mode = mode
        self.checks = []

    def add(self, name, status, detail='', **extra):
        """extra: outside_ci_scope, the parts of a check a CI-scoped device leaves out (dynamic_checks)."""
        self.checks.append({'name': name, 'status': status, 'detail': detail, **extra})

    def ok(self, name, condition, detail='', warn_only=False, **extra):
        self.add(name, 'pass' if condition else ('warn' if warn_only else 'fail'), detail, **extra)

    def result(self):
        failed = [c['name'] for c in self.checks if c['status'] == 'fail']
        return {'schema_version': lib.SCHEMA, 'tool': 'golden-image-verify', 'mode': self.mode, 'passed': not failed,
                'failed': failed, 'warnings': [c['name'] for c in self.checks if c['status'] == 'warn'],
                'checks': self.checks}


def ipv4_hashes(path, limit=1024 * 1024):
    try:
        if Path(path).is_symlink() or not Path(path).is_file() or Path(path).stat().st_size > limit:
            return set()
        data = Path(path).read_bytes()
    except OSError:
        return set()
    return {lib.sha256_bytes(m) for m in IPV4.findall(data)}


class Context:
    def __init__(self, root, user=None, home=None, runner=None, manifest=None, plan=None):
        self.root = Path(root)
        self.runner = runner or lib.Runner()
        self.manifest = manifest or lib.load_json(MANIFEST)
        self.plan = plan or lib.load_json(PLAN)
        seal_path = lib.under(self.root, lib.SEAL_RECORD)
        self.seal = lib.load_json(seal_path) if seal_path.is_file() else {}
        self.user = user or self.seal.get('service_user')
        if home is None and self.user:
            recorded = self.seal.get('service_home')
            home = (pwd.getpwnam(self.user).pw_dir if lib.is_system_root(root) else
                    recorded if isinstance(recorded, str) and recorded.startswith('/') else 'home/' + self.user)
        self.home_rel = str(home or '').strip('/')
        self.home = self.root / self.home_rel
        self.uid = self.seal.get('uid')

    def rel(self, path):
        text = '/' + str(Path(path).relative_to(self.root))
        home = '/' + self.home_rel
        return '~' + text[len(home):] if text == home or text.startswith(home + '/') else text

    def paths(self, pattern):
        return lib.expand(self.root, pattern, self.home_rel)

    def as_user(self, args):
        if lib.is_system_root(self.root) and os.geteuid() == 0:
            uid = self.uid if self.uid is not None else pwd.getpwnam(self.user).pw_uid
            env = ['env', f'HOME=/{self.home_rel}', f'XDG_RUNTIME_DIR=/run/user/{uid}',
                   f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus']
            args = ['runuser', '-u', self.user, '--', *env, *args]
        return self.runner.run(args, check=False, capture=True)


# -- the service account's user manager and login option A (imagelib.py, PAM_SYSTEMD_USER) ------------------
PAM_CHECK = 'service-account-manager-pam'
PAM_DETAIL = {
    'current': ("build.py's /{local}, equal to what build.py renders from /{vendor} now: the service account "
                'alone gets pam_unix no_pass_expiry, so its user manager starts while the initial password must '
                'still be changed; first-boot.py login-check removes the file once it has been changed'),
    'drift': ("build.py's /{local} is no longer what build.py renders from /{vendor} (the vendor file was updated "
              'after the build, or the local file was edited): PAM reads the local file, so that change is hidden. '
              'Review the difference; on the build machine rerun build.py step install-first-boot'),
    'foreign': '/{local} was not written by build.py; it replaces /{vendor} for every user manager',
    'no-vendor': "build.py's /{local} is there, but /{vendor} is missing or has no single common-account include",
    'absent': 'no /{local}: PAM reads /{vendor}',
}


def user_manager_pam_check(ctx, report, device=False):
    """The local systemd-user PAM file of build.py: in the image it must be there and current (drift is a
    warning); on a device it may be gone once the initial password has been changed (login-check)."""
    state = lib.user_manager_pam_state(ctx.root, ctx.user)
    detail = PAM_DETAIL[state].format(local=lib.PAM_SYSTEMD_USER, vendor=lib.PAM_SYSTEMD_USER_VENDOR)
    if state == 'current':
        report.add(PAM_CHECK, 'pass', detail)
    elif state == 'drift' or (device and state in ('foreign', 'no-vendor')):
        report.add(PAM_CHECK, 'warn', detail)
    elif state == 'absent' and device:
        pending = lib.password_change_pending(ctx.root, ctx.user)
        report.ok(PAM_CHECK, pending is False, detail + ('; the initial password has been changed, so the vendor file '
                                                          'applies again' if pending is False else
                                                          '; the initial password must still be changed, so the '
                                                          "service account's user manager will not start after a "
                                                          'reboot'))
    else:
        report.add(PAM_CHECK, 'fail', detail + ('; the image needs the file for first boot' if state == 'absent' else ''))


# -- static -----------------------------------------------------------------------
def leftover(path, action, keep=()):
    path = Path(path)
    if action == 'truncate':
        return path.is_file() and not path.is_symlink() and path.stat().st_size > 0
    if action == 'remove-contents':
        return bool(lib.children_to_remove(path, keep))
    if action == 'remove-if-regular-file':
        return path.is_file() and not path.is_symlink() and path.stat().st_size > 0
    return lib.exists(path)


def shadow_hashes(path):
    """Account names whose password field in a shadow-style file holds a hash."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return []
    return [f[0] for f in (line.split(':') for line in path.read_text(errors='replace').splitlines())
            if len(f) > 1 and lib.has_password_hash(f[1])]


def skipped(ctx, path, skip):
    rel = ctx.rel(path)
    return any(rel == entry or rel.startswith(entry + '/') for entry in skip)


def walk_files(ctx, base, skip=()):
    """Regular files under base (or base itself), never following symlinks; skipped folders are not entered."""
    base = Path(base)
    if base.is_symlink() or skipped(ctx, base, skip):
        return []
    if base.is_file():
        return [base]
    found = []
    for top, dirs, files in os.walk(base) if base.is_dir() else []:
        dirs[:] = sorted(d for d in dirs if not skipped(ctx, Path(top) / d, skip))
        for name in sorted(files):
            path = Path(top) / name
            if not path.is_symlink() and path.is_file() and not skipped(ctx, path, skip):
                found.append(path)
    return found


def files_under(ctx, base, max_bytes, skip=()):
    """Regular files up to max_bytes under base (or base itself), never following symlinks."""
    found = []
    for path in walk_files(ctx, base, skip):
        try:
            if path.stat().st_size <= max_bytes:
                found.append(path)
        except OSError:
            continue
    return found


def blocker_findings(ctx, blocker):
    """Which paths of an open release blocker carry an identity (names only, never values)."""
    found = []
    for pattern in blocker['paths']:
        for path in ctx.paths(pattern):
            if path.is_symlink() or not lib.exists(path):
                continue
            if path.is_dir():
                if any(path.iterdir()):
                    found.append(ctx.rel(path) + ' (not empty)')
                continue
            try:
                data = path.read_bytes() if path.stat().st_size <= 64 * 1024 * 1024 else b''
            except OSError:
                found.append(ctx.rel(path) + ' (unreadable)')
                continue
            if path.name == 'state.json':
                hit = b'"serial"' in data or b'"key-id"' in data
            else:
                hit = bool(data.strip())
            if hit:
                found.append(ctx.rel(path))
    return found


def dpkg_status(root, package):
    """The Status field of a package in the tree's dpkg database, or None when dpkg does not list it."""
    path = lib.under(root, 'var/lib/dpkg/status')
    if path.is_symlink() or not path.is_file():
        return None
    statuses = []
    for stanza in path.read_text(errors='replace').split('\n\n'):
        fields = dict(line.split(': ', 1) for line in stanza.splitlines()
                      if ': ' in line and not line.startswith((' ', '\t')))
        if fields.get('Package') == package and fields.get('Status'):
            statuses.append(fields['Status'])
    present = [s for s in statuses if s.split()[-1] != 'not-installed']
    return (present or statuses or [None])[0]


def package_traces(ctx, entry):
    """What shows that a package that must not ship is on the tree, or left its configuration there (names only)."""
    found = []
    status = dpkg_status(ctx.root, entry['package'])
    if status and status.split()[-1] != 'not-installed':
        found.append(f'dpkg status "{status}"')
    found += [ctx.rel(p) for pattern in entry.get('paths', []) for p in ctx.paths(pattern) if lib.exists(p)]
    return found


def listening_tcp_ports(root):
    """TCP ports in LISTEN state from /proc/net/tcp and /proc/net/tcp6, or None when neither can be read."""
    ports, readable = set(), False
    for name in ('proc/net/tcp', 'proc/net/tcp6'):
        try:
            lines = lib.under(root, name).read_text().splitlines()[1:]
        except OSError:
            continue
        readable = True
        for line in lines:
            fields = line.split()
            if len(fields) > 3 and fields[3] == '0A' and ':' in fields[1]:
                ports.add(int(fields[1].rsplit(':', 1)[1], 16))
    return ports if readable else None


def start_traces(ctx):
    """What shows that this sealed tree has started (the list capture.py refuses)."""
    found = ["seal state 'booted'"] if ctx.seal.get('state') == 'booted' else []
    found += ['/' + path for path in lib.BOOT_TRACES if lib.exists(lib.under(ctx.root, path))]
    found += ['~/' + path for path in lib.USER_BOOT_TRACES if lib.exists(ctx.home / path)]
    machine_id = lib.under(ctx.root, 'etc/machine-id')
    if machine_id.is_symlink():
        # seal.py leaves an empty regular file; a link may point at a machine-id elsewhere
        found.append('/etc/machine-id is a symlink')
    elif machine_id.is_file() and machine_id.read_text(errors='replace').strip():
        found.append('a machine-id')
    etc_ssh = lib.under(ctx.root, 'etc/ssh')
    if etc_ssh.is_dir() and any(etc_ssh.glob('ssh_host_*')):
        found.append('SSH host keys')
    if journal_machine_folders(ctx):
        found.append('journal folders named after a machine-id')
    return found


def journal_machine_folders(ctx):
    """Entries of /var/log/journal named after a machine-id, also '<machine-id>.<namespace>'."""
    journal = lib.under(ctx.root, 'var/log/journal')
    if journal.is_symlink() or not journal.is_dir():
        return []
    return sorted(p.name for p in journal.iterdir() if lib.JOURNAL_MACHINE_FOLDER.match(p.name))


def kept_program_trees(manifest):
    """Patterns of the keep entries marked "secret_scan": "skip-program-files".

    Vendor program trees (Node, Python and their packages) whose upstream
    documentation and tests carry example keys. The key-format scan skips them;
    the canary searches (here and in capture.py) still read every file in them.
    The list comes from the keep entries, so what is kept and what is skipped
    cannot drift apart.
    """
    return [pattern for entry in manifest.get('keep', []) if entry.get('secret_scan') == 'skip-program-files'
            for pattern in entry['paths']]


def kept_program_dirs(ctx):
    """The folders the key-format scan skips, by their names inside the tree.

    A kept program path that is a symlink (node -> node-v22.12.0-linux-x64, the
    usual layout of a versioned install) is followed inside the tree, the way the
    device sees it. Its target is skipped only when it is a folder next to the
    link that no remove entry names, holds or contains, so a link never hides
    other data from the scan.
    """
    removed = [r for entry in ctx.manifest.get('remove', []) for pattern in entry.get('paths', [])
               for p in ctx.paths(pattern) for r in [lib.resolve_in_root(ctx.root, p)] if r is not None]
    found = set()
    for pattern in kept_program_trees(ctx.manifest):
        for path in ctx.paths(pattern):
            if not path.is_symlink():
                if path.is_dir():
                    found.add(ctx.rel(path))
                continue
            target = lib.resolve_in_root(ctx.root, path)
            parent = lib.resolve_in_root(ctx.root, path.parent)
            if target is None or parent is None or target.parent != parent or not target.is_dir():
                continue
            if any(r == target or target in r.parents or r in target.parents for r in removed):
                continue
            found.add(ctx.rel(target))
    return sorted(found)


def js_code(text):
    """JavaScript TEXT with its comments removed and its string literals emptied; line breaks stay."""
    def blank(match):
        token = match.group(0)
        lines = '\n' * token.count('\n')
        return token[0] * 2 + lines if token[0] in '"\'`' else ' ' + lines
    return JS_COMMENT_OR_STRING.sub(blank, text)


def piweb_rotation(ctx):
    """None when the tree has no Pi Web launcher, else True when the launcher replaces the preview keys at start.

    Looks for a call statement of Pi Web's own rotation function in the launcher's code (not in a
    comment or a string), with its module next to the launcher (bin/rotate-preview-secrets.js).
    Paths are followed inside the tree only.
    """
    launcher = next((r for p in ctx.paths(PIWEB_LAUNCHER) for r in [lib.resolve_in_root(ctx.root, p)]
                     if r is not None and r.is_file()), None)
    if launcher is None:
        return None
    helper = lib.resolve_in_root(ctx.root, launcher.with_name(PIWEB_ROTATION_HELPER))
    try:
        text = launcher.read_text(errors='replace') if launcher.stat().st_size <= 1024 * 1024 else ''
    except OSError:
        text = ''
    return helper is not None and helper.is_file() and PIWEB_ROTATION_CALL.search(js_code(text)) is not None


def contains(path, needle):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return False
    return any(pattern in data for pattern in lib.canary_patterns(needle))


def podman_secret_count(ctx):
    base = ctx.home / '.local/share/containers/storage/secrets'
    count = 0
    for name in ('secrets.json', 'filedriver/secretsdata.json'):
        path = base / name
        if path.is_file():
            try:
                data = json.loads(path.read_text() or '{}')
            except ValueError:
                count += 1
                continue
            count += len(data.get('secrets', {})) if name == 'secrets.json' else len(data)
    return count


def build_record(ctx):
    """build.py's build record in the tree ({} when it is missing or not an object)."""
    path = lib.under(ctx.root, lib.SYSTEM_STATE + '/build-record.json')
    try:
        data = lib.load_json(path) if path.is_file() and not path.is_symlink() else {}
    except (ValueError, OSError):
        data = {}
    return data if isinstance(data, dict) else {}


def component_steps(ctx):
    """{step: what the build record says} for the build components ('done', 'outside-ci-scope', ...)."""
    steps = build_record(ctx).get('steps')
    steps = steps if isinstance(steps, dict) else {}
    return {step: steps.get(step, 'not in the build record') for step in COMPONENT_STEPS}


def component_record(ctx):
    """woow-release.py's record of the components step in the tree ({} when there is none)."""
    release = image_record(ctx).get('release') or ctx.seal.get('release')
    if not (isinstance(release, str) and re.fullmatch(r'[0-9A-Za-z][-0-9A-Za-z._]*', release)):
        return {}
    path = ctx.home / COMPONENTS_RECORD.format(release=release)
    try:
        data = lib.load_json(path) if path.is_file() and not path.is_symlink() else {}
    except (ValueError, OSError):
        data = {}
    return data if isinstance(data, dict) else {}


def unit_text(path):
    try:
        return Path(path).read_text(errors='replace') if Path(path).is_file() and not Path(path).is_symlink() else None
    except OSError:
        return None


def pinned(text, image):
    """True for a Quadlet text whose only Image= is image (the lock's reference) and that has Pull=never."""
    return bool(text) and bool(image) and re.findall(r'^Image=(.+)$', text, re.M) == [image] and \
        re.findall(r'^Pull=(.+)$', text, re.M) == ['never']


def release_lock_images(ctx):
    """{container: image reference} of the release lock in the service account's repository copy at the build commit
    (the file build.py built from), or None when it cannot be read."""
    path = release_repo_file(ctx, image_record(ctx), 'lock.json')
    try:
        containers = lib.load_json(path).get('containers') if path is not None and path.is_file() else None
        return {name: rec['image'] for name, rec in containers.items()} if isinstance(containers, dict) else None
    except (ValueError, OSError, AttributeError, KeyError, TypeError):
        return None


def component_checks_static(ctx, report):
    """The build components in a sealed tree: what each one installed is there, pinned, enabled or gated, and the
    INTERNAL-ONLY mark agrees with woowtechbot being in the image. A component step that is not done fails, except
    a step outside the CI scope of a CI-scoped image, which is not checked here."""
    steps = component_steps(ctx)
    scoped = bool(image_record(ctx).get('ci_scope') or ctx.seal.get('ci_scope'))
    qdir = ctx.home / '.config/containers/systemd'
    units = ctx.home / '.config/systemd/user'
    locked = release_lock_images(ctx) or {}
    for step, state in steps.items():
        if state != 'done' and not (scoped and state == 'outside-ci-scope'):
            report.add('build-step:' + step, 'fail', f'the build record says {state!r}: the image lacks this build component')

    def unpinned(unit, container):
        """Why a component's Quadlet does not run the locked image with Pull=never, or None."""
        if not locked:
            return f'{unit}: the release lock in the repository copy cannot be read, so its image cannot be compared'
        if not pinned(unit_text(qdir / unit), locked.get(container)):
            return f'{unit} missing, or not Image={locked.get(container)} with Pull=never'
        return None
    if steps['component-hc-watchdog'] == 'done':
        missing = [ctx.rel(units / unit) for unit in (*WATCHDOG_UNITS, 'podman-hc-watchdog.service')
                   if not (units / unit).is_file()]
        missing += [ctx.rel(ctx.home / WATCHDOG_PROGRAM)] if not (ctx.home / WATCHDOG_PROGRAM).is_file() else []
        disabled = [unit for unit, target in WATCHDOG_UNITS.items() if not lib.exists(units / target / unit)]
        report.ok('component-hc-watchdog', not missing and not disabled,
                  ('missing ' + ', '.join(missing) + '; ' if missing else '') +
                  ('not enabled: ' + ', '.join(disabled) if disabled else 'timer and path unit enabled, never gated'))
    if steps['component-mcp-edge'] == 'done':
        problem = unpinned(lib.MCP_EDGE_UNIT, 'woow-mcp-edge')
        report.ok('component-mcp-edge', not problem, problem or
                  'the edge runs its locked image (the lock\'s reference, Pull=never); seal removed its rendered '
                  'nginx.conf and settings, first boot renders them again')
    gated = [(step, unit, gate) for step, unit, gate in GATED_COMPONENTS if steps[step] == 'done']
    if gated:
        problems = []
        for step, unit, gate in gated:
            service = unit.removesuffix('.container') + '.service'
            dropin = units / (service + '.d') / lib.ACCOUNT_DROPIN
            problem = unpinned(unit, unit.removesuffix('.container'))
            if problem:
                problems.append(problem)
            if gate + '.ready' not in (unit_text(dropin) or ''):
                problems.append(f'{service}: no account gate naming {gate}.ready')
        report.ok('component-account-gated', not problems, '; '.join(problems) if problems else
                  ', '.join(f"{unit.removesuffix('.container')}.service (gate {gate})" for _, unit, gate in gated) +
                  ': installed on their locked images (Pull=never), account-gated; they start only on a device with '
                  'its own account and .ready marker')
    if steps['component-woowtechbot'] == 'done':
        marked = 'woowtechbot' in (image_record(ctx).get('internal_only_components') or [])
        sealed = 'woowtechbot' in (ctx.seal.get('internal_only_components') or [])
        unit = (qdir / WOOWTECHBOT_UNIT).is_file()
        consistent = marked == sealed == unit and bool(ctx.seal.get('internal_only')) == marked
        report.ok('component-woowtechbot', consistent,
                  ('INTERNAL-ONLY: the image contains woowtechbot (Google Antigravity terms); never publish it or hand '
                   'it to customers' if marked else 'not in this image: the materials did not include its image')
                  if consistent else f'image.json says {marked}, the seal record {sealed}, the Quadlet is '
                  f'{"there" if unit else "missing"}: the INTERNAL-ONLY mark must agree with the image')
    tokens = ctx.seal.get('mcp_path_tokens') if isinstance(ctx.seal.get('mcp_path_tokens'), dict) else {}
    salted = bool(re.fullmatch('[0-9a-f]{32}', str(tokens.get('salt', ''))))
    report.ok('mcp-path-token-record', salted,
              f"salt and {len(tokens.get('build_fingerprints') or {})} build-machine MCP token fingerprints recorded "
              '(never values)' if salted else 'the seal record has no MCP path token salt: rebuild with this seal.py')


def file_text(path):
    """The text of a plain file (no link), else None."""
    try:
        return path.read_text() if path.is_file() and not path.is_symlink() else None
    except (OSError, UnicodeDecodeError):
        return None


def upgrade_checks_static(ctx, report):
    """Unattended upgrades stay on, but wait for first boot; needrestart never restarts the first-boot units
    (imagelib UPGRADE_HOLD_TEXT, NEEDRESTART_TEXT, written by seal.py)."""
    system_units = lib.under(ctx.root, 'etc/systemd/system')
    wrong = [unit for unit in lib.UPGRADE_HOLD_UNITS
             if file_text(system_units / (unit + '.d') / lib.UPGRADE_HOLD_DROPIN) != lib.UPGRADE_HOLD_TEXT]
    report.ok('upgrade-hold', not wrong, ('missing or changed: ' + ', '.join(
        f'/etc/systemd/system/{u}.d/{lib.UPGRADE_HOLD_DROPIN}' for u in wrong)) if wrong else
        ', '.join(lib.UPGRADE_HOLD_UNITS) + ' wait for ' + ', '.join(lib.FIRST_BOOT_SERVICES))
    same = file_text(lib.under(ctx.root, lib.NEEDRESTART_CONF)) == lib.NEEDRESTART_TEXT
    report.ok('needrestart-first-boot', same, ('never restarts ' + ', '.join(lib.NEEDRESTART_KEPT_UNITS)) if same else
              f'/{lib.NEEDRESTART_CONF} is missing or changed: an upgrade may restart first boot')
    off = [timer for timer in lib.UPGRADE_TIMERS
           if lib.ssh_masked(ctx.root, timer) or not lib.exists(system_units / 'timers.target.wants' / timer)]
    report.ok('upgrade-timers-enabled', not off, ('not enabled: ' + ', '.join(off)) if off else
              'Ubuntu\'s unattended security upgrades stay on for delivered devices')


def static_checks(ctx):
    report = Report('static')
    seal = ctx.seal
    report.ok('seal-record', seal.get('state') == 'sealed', f"{lib.SEAL_RECORD} state {seal.get('state')!r}")
    image_meta = lib.under(ctx.root, 'etc/woow-image/image.json')
    scope = (lib.load_json(image_meta).get('ci_scope') if image_meta.is_file() else None) or seal.get('ci_scope')
    # A CI-scoped build (build.py --ci-scope, refused without --ci-throwaway-vm) is a warning here, not a
    # failure, so the CI run can verify its own image; capture.py flash refuses such an image.
    report.add('ci-scoped-image', 'warn' if scope else 'pass',
               (f'built with build.py --ci-scope {scope} for a throwaway CI virtual machine: never shippable; '
                'capture.py flash refuses it without --ci-throwaway-vm, and it must not be released') if scope else
               'not a CI-scoped build')
    for marker in (lib.BUILD_MARKER, lib.SEAL_IN_PROGRESS, lib.CANARY_RECORD):
        report.ok('no-build-marker:' + Path(marker).name, not lib.exists(lib.under(ctx.root, marker)), marker)
    if not ctx.user:
        report.add('service-account', 'fail', 'unknown service account; pass --user')
        return report.result()

    machine_id = lib.under(ctx.root, 'etc/machine-id')
    if machine_id.is_symlink():
        report.add('machine-id-empty', 'fail', 'a symlink; must be an empty regular file so every device creates its own')
    elif not machine_id.is_file():
        report.add('machine-id-empty', 'warn', 'missing; an empty file is preferred')
    else:
        report.ok('machine-id-empty', machine_id.stat().st_size == 0, 'must be an empty file so every device creates its own')
    keys = sorted(p.name for p in lib.under(ctx.root, 'etc/ssh').glob('ssh_host_*')) if lib.under(ctx.root, 'etc/ssh').is_dir() else []
    report.ok('ssh-host-keys-absent', not keys, f'{len(keys)} host key files')
    if lib.ssh_setting(ctx.plan, seal) == 'off':
        unmasked = [unit for unit in lib.SSH_UNITS if not lib.ssh_masked(ctx.root, unit)]
        report.ok('ssh-masked', not unmasked, ('not masked: ' + ', '.join(unmasked)) if unmasked else
                  'ssh.service and ssh.socket link to /dev/null: delivered devices have no SSH (release setting)')
        missing = ['/' + rel for rel in SSH_PACKAGE_FILES if not lib.exists(lib.under(ctx.root, rel))]
        report.ok('ssh-package-kept', not missing,
                  ('missing ' + ', '.join(missing) + ': turning SSH on for one device later needs openssh-server')
                  if missing else 'openssh-server stays installed, so SSH can be turned on for one device later',
                  warn_only=True)
    else:
        report.add('ssh-masked', 'warn', "release setting ssh 'on': this image keeps SSH, every device listens on port 22")
    traces = start_traces(ctx)
    report.ok('not-booted', not traces, ('started since sealing: ' + ', '.join(traces)) if traces else
              'no trace of a start since sealing (the same list capture.py refuses)')
    report.ok('no-allow-new-images', not lib.exists(lib.under(ctx.root, lib.ALLOW_NEW_IMAGES)),
              '/' + lib.ALLOW_NEW_IMAGES + ' (lab switch that accepts pulled images) must not ship')

    for entry in ctx.manifest['remove']:
        if 'special' in entry or entry.get('podman'):
            continue
        left = [ctx.rel(p) for pattern in entry['paths'] for p in ctx.paths(pattern)
                if leftover(p, entry['action'], entry.get('except', ()))]
        report.ok('removed:' + entry['id'], not left, ', '.join(left[:5]) + (f' (+{len(left) - 5})' if len(left) > 5 else ''))

    # Network profiles: only the standard NetworkManager file may stay in /etc/netplan.
    spec = ctx.manifest.get('netplan_default')
    netplan = lib.under(ctx.root, 'etc/netplan')
    if spec and netplan.is_dir():
        target = lib.under(ctx.root, spec['path'])
        extra = sorted(ctx.rel(p) for p in netplan.iterdir() if p != target)
        standard = target.is_file() and not target.is_symlink() and target.read_text() == spec['content']
        report.ok('netplan-reset', standard and not extra,
                  'only ' + spec['path'] + ' with the standard content' + (('; also ' + ', '.join(extra[:5])) if extra else ''))
    etc_cloud = lib.under(ctx.root, 'etc/cloud')
    if etc_cloud.is_dir():
        cloud_state = lib.under(ctx.root, 'var/lib/cloud')
        report.ok('cloud-init-off', (etc_cloud / 'cloud-init.disabled').is_file() and not leftover(cloud_state, 'remove-contents'),
                  'cloud-init disabled and its data (installer account, password hash) removed')
    swaps = [s for s in lib.fstab_swaps(ctx.root) if s.startswith('/') and not s.startswith('/dev/')]
    dirty_swap = [s for s in swaps if lib.under(ctx.root, s).is_file() and not lib.under(ctx.root, s).is_symlink()
                  and not lib.is_zero_after(lib.under(ctx.root, s))]
    devices = [s for s in lib.fstab_swaps(ctx.root) if s not in swaps]
    report.ok('swap-cleared', not dirty_swap and not devices,
              f'{len(swaps)} swap files checked' + (('; not zero: ' + ', '.join(dirty_swap)) if dirty_swap else '') +
              (('; swap devices: ' + ', '.join(devices)) if devices else ''))
    hashed = {name: shadow_hashes(lib.under(ctx.root, name)) for name in ('etc/shadow', 'etc/shadow-', 'etc/gshadow', 'etc/gshadow-')}
    found = [f'{name}: {", ".join(accounts)}' for name, accounts in hashed.items() if accounts]
    report.ok('no-password-hashes', not found, '; '.join(found) if found else 'no account or group carries a password hash')
    report.ok('podman-secrets-empty', podman_secret_count(ctx) == 0, f'{podman_secret_count(ctx)} secrets in the Podman store')
    volumes = ctx.home / '.local/share/containers/storage/volumes'
    names = sorted(p.name for p in volumes.iterdir() if p.is_dir()) if volumes.is_dir() else []
    report.ok('podman-volumes-empty', not names, f'{len(names)} volumes')
    bind_left = [rel for rel in lib.quadlet_bind_dirs(ctx.home / '.config/containers/systemd')
                 if (ctx.home / rel) != ctx.home and leftover(ctx.home / rel, 'remove-contents')]
    report.ok('app-data-empty', not bind_left, ', '.join(bind_left[:5]))

    journal_dir = lib.under(ctx.root, 'var/log/journal')
    journal = walk_files(ctx, journal_dir) if journal_dir.is_dir() else []
    named = journal_machine_folders(ctx)
    report.ok('journal-empty', not journal and not named,
              f'{len(journal)} files and {len(named)} folders named after a machine-id under /var/log/journal')
    log_bytes = sum(p.stat().st_size for p in lib.under(ctx.root, 'var/log').rglob('*')
                    if p.is_file() and not p.is_symlink()) if lib.under(ctx.root, 'var/log').is_dir() else 0
    report.add('logs-small', 'pass' if log_bytes <= LOG_WARN_BYTES else ('warn' if log_bytes <= LOG_FAIL_BYTES else 'fail'),
               f'{log_bytes} bytes under /var/log')

    shadow = lib.under(ctx.root, 'etc/shadow')
    entry = next((line.split(':') for line in shadow.read_text().splitlines() if line.split(':')[0] == ctx.user), None) if shadow.is_file() else None
    report.ok('service-account-locked', bool(entry) and len(entry) > 1 and entry[1].startswith(('!', '*')),
              'locked until first boot gives it a new password')
    user_manager_pam_check(ctx, report)
    hostname = lib.under(ctx.root, 'etc/hostname')
    report.ok('placeholder-hostname', hostname.is_file() and hostname.read_text().strip() == ctx.manifest['placeholder_hostname'],
              'the build hostname must not travel')
    gdm = lib.under(ctx.root, 'etc/gdm3/custom.conf')
    autologin = gdm.is_file() and re.search(r'^\s*AutomaticLoginEnable\s*=\s*true', gdm.read_text(), re.M | re.I)
    report.ok('no-automatic-login', not autologin)
    ready = [ctx.rel(p) for base in (lib.under(ctx.root, 'etc/woow-image/accounts'), ctx.home / lib.ACCOUNT_MARKERS)
             if base.is_dir() for p in base.glob('*.ready')]
    report.ok('no-account-ready-markers', not ready, ', '.join(ready))

    system_units = lib.under(ctx.root, 'etc/systemd/system')
    for unit in FIRST_BOOT_UNITS:
        report.ok('first-boot-enabled:' + unit, (system_units / unit).is_file() and
                  lib.exists(system_units / 'multi-user.target.wants' / unit))
    image_meta = lib.under(ctx.root, 'etc/woow-image/image.json')
    tools = lib.load_json(image_meta).get('tools_dir', '/usr/local/lib/woow-image') if image_meta.is_file() else '/usr/local/lib/woow-image'
    report.ok('first-boot-tools', image_meta.is_file() and lib.under(ctx.root, tools + '/first-boot.py').is_file())
    gate_missing = [u for u in seal.get('first_boot_gated_user_units', [])
                    if not (ctx.home / '.config/systemd/user' / (u + '.d') / lib.GATE_DROPIN).is_file()]
    gate_missing += [u for u in seal.get('first_boot_gated_system_units', [])
                     if not (system_units / (u + '.d') / lib.GATE_DROPIN).is_file()]
    report.ok('first-boot-gates', bool(seal.get('first_boot_gated_user_units')) and not gate_missing, ', '.join(gate_missing[:5]))
    account_missing = []
    for gate in ctx.plan['account_gated']:
        base = ctx.home / '.config/systemd/user' if gate['scope'] == 'user' else system_units
        if not (base / (gate['unit'] + '.d') / lib.ACCOUNT_DROPIN).is_file():
            account_missing.append(gate['unit'])
    report.ok('account-gates', not account_missing, ', '.join(account_missing))
    upgrade_checks_static(ctx, report)
    component_checks_static(ctx, report)

    index = ctx.home / '.local/share/containers/storage/overlay-images/images.json'
    present = {i['id'] for i in json.loads(index.read_text())} if index.is_file() else set()
    expected = set(seal.get('images', []))
    report.ok('images-present', bool(expected) and expected <= present, f'{len(expected & present)}/{len(expected)} images')
    changed = [name for name, digest in seal.get('quadlets', {}).items()
               if not (ctx.home / '.config/containers/systemd' / name).is_file()
               or lib.sha256_file(ctx.home / '.config/containers/systemd' / name) != digest]
    report.ok('quadlets-unchanged', bool(seal.get('quadlets')) and not changed, ', '.join(changed[:5]))

    scan = ctx.manifest['secret_scan']
    excluded = {ctx.rel(p) for pattern in scan.get('exclude', []) for p in ctx.paths(pattern)}
    # Folders skipped only while walking 'paths' (never for canary_extra_paths).
    walk_excluded = excluded | {ctx.rel(p) for pattern in scan.get('exclude_under_paths', []) for p in ctx.paths(pattern)}
    # Kept program trees are skipped by the key-format scan only; the canary search below still reads them.
    programs = kept_program_dirs(ctx)
    hits, searched = [], 0
    for pattern in scan['paths']:
        for base in ctx.paths(pattern):
            for path in walk_files(ctx, base, walk_excluded | set(programs)):
                searched += 1
                names = lib.scan_secret_patterns(path, scan.get('max_bytes', 1024 * 1024))
                if names:
                    hits.append(f'{ctx.rel(path)} [{",".join(names)}]')
    skipped_note = (f'; {len(programs)} kept program {"tree" if len(programs) == 1 else "trees"} not searched for '
                    'key formats (keep entries marked skip-program-files; the canary search covers them)') if programs else ''
    report.ok('secret-scan', not hits, ('; '.join(hits[:10]) + (f' (+{len(hits) - 10})' if len(hits) > 10 else ''))
              if hits else f'{searched} files searched' + skipped_note)

    # The canary planted by build.py must be gone from every kept file we can read
    # here; capture.py then proves it is not in free space either.
    needle = lib.canary_needle(seal.get('canary'))
    report.ok('canary-recorded', needle is not None,
              'seal record carries the build canary' if needle else 'no canary: rebuild with the plant-canary step')
    if needle is not None:
        bases = [(p, walk_excluded) for p in scan['paths']] + [(p, excluded) for p in scan.get('canary_extra_paths', [])]
        limit = scan.get('canary_max_bytes', 256 * 1024 * 1024)
        seen, found = set(), []
        for pattern, skip in bases:
            for base in ctx.paths(pattern):
                for path in files_under(ctx, base, limit, skip):
                    if path in seen:
                        continue
                    seen.add(path)
                    if contains(path, needle):
                        found.append(ctx.rel(path))
        report.ok('canary-not-in-kept-files', not found, f'{len(seen)} files searched' +
                  (('; found in ' + ', '.join(found[:10])) if found else ''))

    build_ips = set((seal.get('build_identity') or {}).get('ipv4_sha256', []))
    if build_ips:
        found = [ctx.rel(p) for base in (ctx.home / '.config', lib.under(ctx.root, 'etc/cockpit'), lib.under(ctx.root, 'etc/systemd/system'))
                 if base.is_dir() for p in base.rglob('*') if ipv4_hashes(p) & build_ips]
        report.ok('no-build-address', not found, ', '.join(found[:10]), warn_only=True)
    else:
        report.add('no-build-address', 'warn', 'the seal record has no build addresses to compare')
    # Packages the image must not carry (build.py purges them): a failure.
    for entry in ctx.manifest.get('packages_not_in_image', []):
        found = package_traces(ctx, entry)
        report.ok('package-absent:' + entry['id'], not found,
                  ('present: ' + ', '.join(found) + '; build.py purges it: rebuild and seal again') if found else
                  'not installed')
    # Pi Web's Next.js preview keys in the image are the build machine's; Pi Web must replace them at every start.
    rotation = piweb_rotation(ctx)
    if rotation is None:
        report.add('piweb-preview-key-rotation', 'warn', f'no Pi Web launcher at {PIWEB_LAUNCHER}: cannot check '
                   'that Pi Web replaces its Next.js preview keys before it starts')
    else:
        report.ok('piweb-preview-key-rotation', rotation,
                  'the kept Pi Web launcher replaces its Next.js preview keys with new random values before every '
                  'start, so the build machine values never serve on a device' if rotation else
                  'the kept Pi Web launcher does not replace its Next.js preview keys before it starts (needs Pi Web '
                  '0.25.0 or later): every device would keep the build machine previewModeId, which skips Pi '
                  "Web's password and origin checks")
    # Known identities without a tested reset method: warnings (checklist D6). They block an
    # external release; internal images accept them until a reset is tested on the build machine.
    for blocker in ctx.manifest.get('open_release_blockers', []):
        present = blocker_findings(ctx, blocker)
        report.add(blocker['id'], 'warn' if present else 'pass',
                   ('present: ' + ', '.join(present) + '; open blocker for an external release, accepted for internal '
                    'images until a reset is tested on the build machine (checklist D6)') if present else 'not present')
    return report.result()


# -- dynamic ----------------------------------------------------------------------
def host_key_hashes(etc_ssh):
    """Hashes of the key blobs of the SSH host public keys in etc_ssh (the same hash seal.py records)."""
    keys = []
    for pub in sorted(Path(etc_ssh).glob('ssh_host_*_key.pub')) if Path(etc_ssh).is_dir() else []:
        fields = pub.read_bytes().split()
        if len(fields) > 1:
            keys.append(lib.sha256_bytes(fields[1]))
    return keys


def http_status(url, timeout=15):
    context = ssl._create_unverified_context() if url.startswith('https') else None
    try:
        with urllib.request.urlopen(url, timeout=timeout, context=context) as response:
            return response.status
    except Exception as error:  # report only the error type
        return type(error).__name__


def release_repo_file(ctx, image, name):
    """distribution/releases/<release>/<name> in the service account's repository copy at the build commit, from
    image.json's release and user_repo (plain relative names only), or None."""
    release, repo = image.get('release'), image.get('user_repo')
    if not (isinstance(release, str) and re.fullmatch(r'[0-9A-Za-z][0-9A-Za-z._-]*', release) and
            isinstance(repo, str) and re.fullmatch(r'[0-9A-Za-z._/-]+', repo) and
            not repo.startswith('/') and '..' not in repo.split('/')):
        return None
    return ctx.home / repo / 'distribution/releases' / release / name


def release_cli_pins(ctx, image):
    """The CLI versions the release's provenance.json pins (native.cli_pins), read from the service account's
    repository copy at the build commit; {} when the release pins none, None when it cannot be read."""
    path = release_repo_file(ctx, image, 'provenance.json')
    if path is None:
        return None
    try:
        packages = lib.load_json(path).get('native', {}).get('cli_pins', {}).get('packages', {}) if path.is_file() else None
        return None if packages is None else {name: pin['version'] for name, pin in packages.items()}
    except (ValueError, OSError, AttributeError, KeyError, TypeError):
        return None


def native_cli_versions(ctx, report):
    """Claude Code and Codex on the device are the release's versions, which build.py records in image.json.

    The pinned native installer brings its own older pins; woow-release.py native replaces them with the
    release versions from committed npm lockfiles, at the build and again at first boot. A record that
    is missing or differs from the release's provenance.json fails: the versions are never taken from
    the image alone.
    """
    meta = lib.under(ctx.root, 'etc/woow-image/image.json')
    image = lib.load_json(meta) if meta.is_file() else {}
    image = image if isinstance(image, dict) else {}
    pins = image.get('native_clis') if isinstance(image.get('native_clis'), dict) else {}
    pins = {name: version for name, version in pins.items() if re.fullmatch(r'[a-z]+', str(name))}
    release = release_cli_pins(ctx, image)
    if release and pins != release:
        listed = ', '.join(f'{name} {version}' for name, version in sorted(release.items()))
        report.add('native-cli-versions', 'fail',
                   f'image.json records {"other native CLI versions" if pins else "no native CLI versions"}; '
                   f'release {image.get("release")} pins {listed}')
        return
    if not pins:
        report.add('native-cli-versions', 'warn', 'image.json records no native CLI versions')
        return
    found = {}
    for name in sorted(pins):
        run = ctx.as_user([str(ctx.home / NATIVE_BIN / name), '--version'])
        match = re.search(r'\d+\.\d+\.\d+', run.stdout or '')
        found[name] = match[0] if run.returncode == 0 and match else None
    wrong = [f'{name} {found[name] or "not found"} (release {pins[name]})' for name in sorted(pins) if found[name] != pins[name]]
    report.ok('native-cli-versions', not wrong, ', '.join(wrong) if wrong else
              ', '.join(f'{name} {version}' for name, version in sorted(pins.items())))


def image_record(ctx):
    """/etc/woow-image/image.json of the tree ({} when it is missing or not an object)."""
    meta = lib.under(ctx.root, 'etc/woow-image/image.json')
    try:
        data = lib.load_json(meta) if meta.is_file() else {}
    except (ValueError, OSError):
        data = {}
    return data if isinstance(data, dict) else {}


def ci_scope(ctx):
    """(scope, packages) of a device flashed from an image built with build.py --ci-scope, else None.

    Such an image (CI only: refused without --ci-throwaway-vm, never release eligible, capture.py flash
    refuses it without --ci-throwaway-vm) installs part of the release on purpose. The scope counts only
    when image.json, the seal record and the installed first-boot plan all name the same one; packages are
    the --apps of the plan's 'apps' steps: an empty set when the scope installs no application, None when an
    'apps' step has no --apps (every application). Any disagreement: None, and every check applies.
    """
    name = image_record(ctx).get('ci_scope')
    plan = ctx.plan if isinstance(ctx.plan, dict) else {}
    if not isinstance(name, str) or not name or name != ctx.seal.get('ci_scope') or name != plan.get('ci_scope'):
        return None
    packages = set()
    for step in plan.get('user_steps', []):
        if not isinstance(step, dict) or step.get('release_action') != 'apps':
            continue
        args = [str(a) for a in step.get('args') or []]
        if '--apps' not in args:
            return name, None
        for arg in args[args.index('--apps') + 1:]:
            if arg.startswith('-'):
                break
            packages.add(arg)
    return name, packages


def ci_scope_check(ctx, report, scope):
    """dynamic 'ci-scoped-image', as in static: a device flashed from a CI-scoped image is never a delivered one."""
    recorded = image_record(ctx).get('ci_scope') or ctx.seal.get('ci_scope')
    if not recorded:
        report.add('ci-scoped-image', 'pass', 'not a CI-scoped build')
    elif scope is not None:
        report.add('ci-scoped-image', 'warn', f'flashed from an image built with build.py --ci-scope {scope[0]} for a '
                   'throwaway CI virtual machine: never a delivered device; what the scope does not install is named '
                   'in the checks it leaves out (outside_ci_scope), not checked')
    else:
        report.add('ci-scoped-image', 'warn', f'a CI scope is recorded ({recorded!r}), but image.json, the seal record '
                   'and the first-boot plan do not name the same one: every check applies')


UNIT_STATE_PROPERTIES = ('LoadState', 'ActiveState', 'ConditionResult', 'ConditionTimestampMonotonic', 'DropInPaths')


def user_unit_state(ctx, unit):
    """What the service account's user manager shows of a unit: load and active state, the last condition result,
    whether this boot evaluated the conditions at all (ConditionResult=no is also what systemd shows for a unit it
    never tried to start: ConditionTimestampMonotonic stays 0 then), and the drop-ins the loaded unit carries."""
    shown = ctx.as_user(['systemctl', '--user', 'show', *(f'--property={name}' for name in UNIT_STATE_PROPERTIES), unit])
    values = dict(line.partition('=')[::2] for line in (shown.stdout or '').splitlines() if '=' in line)
    stamp = values.get('ConditionTimestampMonotonic', '').strip()
    return {'load': values.get('LoadState', ''), 'active': values.get('ActiveState', ''),
            'condition': values.get('ConditionResult', ''), 'attempted': stamp not in ('', '0'),
            'dropins': values.get('DropInPaths', '').split()}


def gate_detail(state):
    """How a gated unit without its account came to be off on this boot."""
    if not state['attempted']:
        return ('not attempted on this boot: systemd never evaluated its condition (nothing started it), so this '
                'boot did not exercise its account gate')
    if state['condition'] == 'no':
        return 'skipped by its account gate on this boot (condition no)'
    return f"its last condition check gave {state['condition'] or 'nothing'}"


def mcp_tokens_now(ctx):
    """{container: (state, token)} of the MCP admins installed on the device (tokens stay in memory only)."""
    found = {}
    for container in lib.mcp_admin_containers(ctx.home / '.config/containers/systemd'):
        read = ctx.as_user(['podman', 'exec', container, 'cat', lib.MCP_ADMIN_CONFIG])
        found[container] = lib.mcp_token_state(read.stdout if read.returncode == 0 else '')
    return found


def component_checks_dynamic(ctx, report, scope):
    """The build components on a device after its first boot: the watchdog's timer and path unit active, the MCP
    edge's path tokens are this device's own (present, never a build-machine value), the account-gated units off
    with the reason named, woowtechbot there exactly when the image says it is (INTERNAL-ONLY)."""
    steps = component_steps(ctx)
    qdir = ctx.home / '.config/containers/systemd'
    for step, state in steps.items():
        if state != 'done' and not (scope is not None and state == 'outside-ci-scope'):
            report.add('build-step:' + step, 'fail', f'the build record says {state!r}: the image lacks this build component')
    left_out = [COMPONENT_OUTSIDE_NAMES.get(step, step.removeprefix('component-'))
                for step, state in steps.items() if state == 'outside-ci-scope']
    if scope is not None and left_out:
        # a CI-scoped device names the components its scope does not install, never asks for them
        report.add('build-components', 'pass', f'not installed by CI scope {scope[0]}: ' + ', '.join(left_out),
                   outside_ci_scope=left_out)
    if steps['component-hc-watchdog'] == 'done':
        states = {unit: user_unit_state(ctx, unit)['active'] for unit in WATCHDOG_UNITS}
        report.ok('component-hc-watchdog', all(s == 'active' for s in states.values()),
                  ', '.join(f'{unit} {state or "unknown"}' for unit, state in states.items()))
    if steps['component-mcp-edge'] == 'done':
        tokens = ctx.seal.get('mcp_path_tokens') if isinstance(ctx.seal.get('mcp_path_tokens'), dict) else {}
        salt = tokens.get('salt')
        build = set((tokens.get('build_fingerprints') or {}).values())
        marker = ctx.home / lib.USER_STEPS / 'mcp-edge-tokens.json'
        try:
            recorded = lib.load_json(marker).get('products', {}) if marker.is_file() else None
        except (ValueError, OSError, AttributeError):
            recorded = None
        now = mcp_tokens_now(ctx)
        problems = [] if salt else ['the seal record has no MCP path token salt']
        if recorded is None:
            problems.append('first boot did not record the step mcp-edge-tokens')
        rotated = []
        for container, (state, token) in sorted(now.items()):
            if state == 'missing':
                problems.append(f'{container} has no MCP token')
            elif token is not None and salt:
                fingerprint = lib.token_fingerprint(salt, token)
                if fingerprint in build:
                    problems.append(f'{container}: the MCP token is the build machine\'s')
                elif (recorded or {}).get(container, {}).get('fingerprint') not in (None, fingerprint):
                    rotated.append(container)  # rotated on the device since first boot: still its own
        if not now and scope is not None:
            # every CI scope leaves the MCP products out (private images); a shippable image has all nine
            report.ok('component-mcp-edge-tokens', not problems, '; '.join(problems) or
                      'the edge is installed; this CI scope has no MCP product, so there is no path token to pass',
                      outside_ci_scope=[NO_MCP_PRODUCT])
        elif not now:
            report.add('component-mcp-edge-tokens', 'fail', '; '.join(['no MCP product is installed: the edge has '
                                                                     'nothing to pass', *problems]))
        else:
            report.ok('component-mcp-edge-tokens', not problems, '; '.join(problems) or
                      f'{len(now)} MCP products, each with its own token issued on this device (salted fingerprints, '
                      'none from the build machine)' + ('; rotated since first boot: ' + ', '.join(rotated)
                                                         if rotated else ''))
    gated = [(step, unit, gate) for step, unit, gate in GATED_COMPONENTS if steps[step] == 'done']
    if gated:
        record = component_record(ctx)
        problems, details, outside = [], [], []
        for step, unit, gate in gated:
            service = unit.removesuffix('.container') + '.service'
            entry = next((g for g in ctx.plan.get('account_gated', []) if g.get('id') == gate), {})
            ready = (ctx.home / lib.ACCOUNT_MARKERS / (gate + '.ready')).is_file()
            state = user_unit_state(ctx, service)
            active = state['active']
            gate_loaded = any(path.endswith(f'/{service}.d/{lib.ACCOUNT_DROPIN}') for path in state['dropins'])
            if not (qdir / unit).is_file():
                problems.append(f'{unit} is not installed')
            elif state['load'] != 'loaded':
                problems.append(f"{service} is {state['load'] or 'not loaded'}: its Quadlet gave no unit")
            elif not gate_loaded:
                problems.append(f'{service}: the loaded unit does not carry its account gate ({lib.ACCOUNT_DROPIN})')
            elif ready and active != 'active':
                problems.append(f'{service}: its account is set up ({gate}.ready) but it is {active or "unknown"}')
            elif not ready and active in ('active', 'activating'):
                problems.append(f'{service} runs without its account ({gate}.ready is missing)')
            else:
                details.append(f'{service} {active or "unknown"}' + ('' if ready else
                               f", its account gate loaded; {gate_detail(state)}; waits for "
                               f"{entry.get('account', 'its account')}; create ~/{lib.ACCOUNT_MARKERS}/{gate}.ready after "
                               'configuring it, then start it'))
            component = step.removeprefix('component-')
            if (record.get(component) or {}).get('image') == 'not-in-this-build':
                outside.append(f'{unit.removesuffix(".container")} image (private material)')
        extra = {'outside_ci_scope': outside} if outside and scope is not None else {}
        if outside and scope is None:
            problems.append('images not in this build: ' + ', '.join(outside))
        report.ok('component-account-gated', not problems, '; '.join(problems + details), **extra)
    if steps['component-woowtechbot'] == 'done':
        marked = 'woowtechbot' in (image_record(ctx).get('internal_only_components') or [])
        unit = (qdir / WOOWTECHBOT_UNIT).is_file()
        report.ok('component-woowtechbot', marked == unit,
                  ('INTERNAL-ONLY device: woowtechbot runs here (Google Antigravity terms)' if marked else
                   'not on this device: the image does not contain woowtechbot') if marked == unit else
                  f'image.json says woowtechbot {"is" if marked else "is not"} in the image, the Quadlet is '
                  f'{"there" if unit else "missing"}')


def system_unit_values(ctx, unit, *names):
    shown = ctx.runner.run(['systemctl', 'show', *(f'--property={name}' for name in names), unit], check=False, capture=True)
    return dict(line.partition('=')[::2] for line in (shown.stdout or '').splitlines() if '=' in line)


def upgrade_checks_dynamic(ctx, report):
    """After first boot: the upgrade timers are active again (they were never turned off; first boot only held the
    upgrade services), and the loaded services carry the hold (ordered after the first-boot units)."""
    timers = {timer: system_unit_values(ctx, timer, 'ActiveState', 'UnitFileState') for timer in lib.UPGRADE_TIMERS}
    off = [f"{t} {v.get('ActiveState') or '?'}/{v.get('UnitFileState') or '?'}" for t, v in timers.items()
           if v.get('ActiveState') != 'active' or v.get('UnitFileState') != 'enabled']
    report.ok('upgrade-timers-active', not off, ('not active and enabled: ' + ', '.join(off)) if off else
              'apt-daily.timer and apt-daily-upgrade.timer active and enabled after first boot')
    unheld = []
    for unit in lib.UPGRADE_HOLD_UNITS:
        values = system_unit_values(ctx, unit, 'After', 'DropInPaths')
        after, dropins = values.get('After', '').split(), values.get('DropInPaths', '').split()
        if not set(lib.FIRST_BOOT_SERVICES) <= set(after) or not any(p.endswith('/' + lib.UPGRADE_HOLD_DROPIN) for p in dropins):
            unheld.append(unit)
    report.ok('upgrade-hold-loaded', not unheld, ('loaded without the first-boot hold: ' + ', '.join(unheld)) if unheld
              else 'both upgrade services are loaded with the first-boot hold')


def dynamic_checks(ctx, http=http_status, port_open=None):
    report = Report('dynamic')
    seal = ctx.seal
    build = seal.get('build_identity') or {}
    scope = ci_scope(ctx)
    ci_scope_check(ctx, report, scope)
    report.ok('seal-record-present', bool(seal), 'travels with the image')
    report.ok('seal-state-booted', seal.get('state') == 'booted', 'first boot marked the disk booted, so capture.py refuses it')
    report.ok('first-boot-done', lib.under(ctx.root, lib.FIRST_BOOT_DONE).is_file())
    report.ok('first-boot-user-done', (ctx.home / lib.USER_DONE).is_file())
    report.ok('temporary-sudo-removed', not any(lib.exists(lib.under(ctx.root, 'etc/sudoers.d/' + name))
                                                for name in ('woow-first-boot', '.woow-first-boot.partial')))
    upgrade_checks_dynamic(ctx, report)
    current = lib.machine_id_sha256(ctx.root)
    report.ok('machine-id-new', bool(current) and current != build.get('machine_id_sha256'))
    etc_ssh = lib.under(ctx.root, 'etc/ssh')
    if lib.ssh_setting(ctx.plan, seal) == 'off':
        # Release setting (decided 2026-12-27): delivered devices have no SSH.
        unmasked = [unit for unit in lib.SSH_UNITS if not lib.ssh_masked(ctx.root, unit)]
        report.ok('ssh-masked', not unmasked, ('not masked: ' + ', '.join(unmasked)) if unmasked else
                  'ssh.service and ssh.socket link to /dev/null')
        ports = listening_tcp_ports(ctx.root)
        if ports is None:
            report.add('no-ssh-listener', 'warn', 'could not read /proc/net/tcp or /proc/net/tcp6')
        else:
            report.ok('no-ssh-listener', 22 not in ports,
                      'a program listens on TCP port 22' if 22 in ports else 'nothing listens on TCP port 22')
        host_keys = sorted(p.name for p in etc_ssh.glob('ssh_host_*')) if etc_ssh.is_dir() else []
        public = set(host_key_hashes(etc_ssh))
        from_build = public & set(build.get('ssh_host_key_sha256', []))
        # First boot creates none. An openssh-server update creates the missing keys on the device (its postinst
        # 'configure') while both units stay masked, so keys made here are a warning. A build machine key is a
        # failure: it was copied onto the device, and turning SSH on later (ssh-keygen -A) would keep it.
        if from_build:
            report.add('ssh-host-keys-absent', 'fail',
                       f'host public keys from the build machine: {len(from_build)} of {len(public)}; remove '
                       '/etc/ssh/ssh_host_* (nothing uses them while SSH is off) and find out how they got here')
        else:
            report.ok('ssh-host-keys-absent', not host_keys,
                      (f'{len(host_keys)} host key files, none of them a build machine key: made on this device (the '
                       'sealed image had none); first boot creates none, an openssh-server update does while SSH '
                       'stays masked') if host_keys else
                      'no host key files; first boot creates none while SSH is off', warn_only=True)
    else:
        keys = host_key_hashes(etc_ssh)
        report.ok('ssh-host-keys-new', bool(keys) and not set(keys) & set(build.get('ssh_host_key_sha256', [])),
                  f'{len(keys)} keys')
    hostname = lib.under(ctx.root, 'etc/hostname').read_text().strip() if lib.under(ctx.root, 'etc/hostname').is_file() else ''
    report.ok('hostname-set', bool(hostname) and hostname != seal.get('placeholder_hostname', 'woow-sealed'))
    if lib.under(ctx.root, 'usr/bin/rustdesk').exists():
        result = ctx.runner.run(['rustdesk', '--get-id'], check=False, capture=True)
        rid = (result.stdout or '').strip()
        report.ok('rustdesk-id-new', bool(rid) and lib.sha256_bytes(rid.encode()) not in build.get('rustdesk_id_sha256', []))
    handover = lib.under(ctx.root, lib.SYSTEM_STATE + '/handover/device-handover.json')
    report.ok('handover-private', handover.is_file() and (handover.stat().st_mode & 0o077) == 0, 'root-only handover record')
    user_manager_pam_check(ctx, report, device=True)
    native_cli_versions(ctx, report)

    secrets = ctx.as_user(['podman', 'secret', 'ls', '--noheading', '--format', '{{.Name}}'])
    count = len((secrets.stdout or '').split())
    if scope is not None and scope[1] == set():
        # build.py --ci-scope without an application (stage1): no package creates a service secret
        report.ok('podman-secrets-created', secrets.returncode == 0,
                  f'{count} secrets; CI scope {scope[0]} installs no application, so first boot creates no service '
                  'secret', outside_ci_scope=[NO_APPLICATION])
    else:
        report.ok('podman-secrets-created', secrets.returncode == 0 and count > 0, f'{count} secrets')
    images = ctx.as_user(['podman', 'images', '--no-trunc', '--format', '{{.ID}}'])
    actual = {line.removeprefix('sha256:') for line in (images.stdout or '').split()}
    extra = sorted(actual - set(seal.get('images', [])))
    accepted = lib.exists(lib.under(ctx.root, lib.ALLOW_NEW_IMAGES))
    report.ok('no-image-pulled', images.returncode == 0 and bool(seal.get('images')) and not extra,
              ', '.join(i[:12] for i in extra) + (' (accepted by /' + lib.ALLOW_NEW_IMAGES + ')' if extra and accepted else ''),
              warn_only=accepted)

    services = lib.quadlet_services(ctx.home / '.config/containers/systemd')
    gates = {g['unit']: g for g in ctx.plan['account_gated']}

    def configured(gate):
        base = ctx.home / lib.ACCOUNT_MARKERS if gate['scope'] == 'user' else lib.under(ctx.root, 'etc/woow-image/accounts')
        return (base / (gate['id'] + '.ready')).is_file()

    listing = ctx.as_user(['podman', 'ps', '-a', '--format', 'json'])
    try:
        containers = {name: c for c in json.loads(listing.stdout or '[]') for name in c.get('Names', [])}
    except ValueError:
        containers = {}
    not_running, unhealthy, gated_running = [], [], []
    for unit, name in services.items():
        if unit.split('@')[0].startswith(('lab1227-', 'portable-')):
            continue
        record = containers.get(name)
        running = bool(record) and record.get('State') == 'running'
        if unit in gates:
            if running and not configured(gates[unit]):
                gated_running.append(name)
            continue
        if not running:
            not_running.append(name)
        elif re.search(r'\((unhealthy|starting)\)', record.get('Status', '')):
            unhealthy.append(name)
    for unit, gate in gates.items():
        if gate['scope'] == 'system':
            active = ctx.runner.run(['systemctl', 'is-active', unit], check=False, capture=True)
            if (active.stdout or '').strip() == 'active' and not configured(gate):
                gated_running.append(unit)
    report.ok('containers-running', not not_running, ', '.join(not_running))
    report.ok('containers-healthy', not unhealthy, ', '.join(unhealthy))
    report.ok('account-services-off', not gated_running, ', '.join(gated_running))
    component_checks_dynamic(ctx, report, scope)
    failed = ctx.as_user(['systemctl', '--user', '--failed', '--plain', '--no-legend'])
    names = [line.split()[0] for line in (failed.stdout or '').splitlines() if line.strip()]
    report.ok('no-failed-user-units', failed.returncode == 0 and not names, ', '.join(names))
    system_failed = ctx.runner.run(['systemctl', '--failed', '--plain', '--no-legend'], check=False, capture=True)
    names = [line.split()[0] for line in (system_failed.stdout or '').splitlines() if line.strip()]
    report.ok('no-failed-system-units', not names, ', '.join(names), warn_only=True)

    # A CI-scoped device answers for the applications its scope installs (and Cockpit and Pi Web); the others
    # are named, not asked. Every other device answers on every entry point.
    outside = ([name for name, package in HTTP_PACKAGES.items() if package not in scope[1]]
               if scope is not None and scope[1] is not None else [])
    statuses = {name: http(url) for name, url in HTTP.items() if name not in outside}
    bad = [f'{n}={s}' for n, s in statuses.items() if s != 200]
    if outside:
        report.ok('http-entry-points', not bad, '; '.join(filter(None, [', '.join(bad), f'not asked, outside CI scope '
                                                                       f'{scope[0]}: ' + ', '.join(outside)])),
                  outside_ci_scope=outside)
    else:
        report.ok('http-entry-points', not bad, ', '.join(bad))
    build_ips = set(build.get('ipv4_sha256', []))
    found = [ctx.rel(p) for base in (ctx.home / '.config', lib.under(ctx.root, 'etc/cockpit'))
             if base.is_dir() for p in base.rglob('*') if build_ips and ipv4_hashes(p) & build_ips]
    report.ok('no-build-address', not found, ', '.join(found[:10]))
    found_root = ctx.runner.run(['findmnt', '-n', '-o', 'SOURCE', '/'], check=False, capture=True)
    part = lib.root_partition(ctx.root, (found_root.stdout or '').strip())
    if part is None:
        report.add('root-fills-disk', 'warn', 'the root file system is not on a plain partition')
    else:
        report.ok('root-fills-disk', not part['growable'],
                  f'{part["unused_after"] * 512 // 1024 ** 2} MiB unused after the root partition', warn_only=True)
    if lib.under(ctx.root, 'usr/bin/tailscale').exists():
        status = ctx.runner.run(['tailscale', 'status', '--json'], check=False, capture=True)
        try:
            state = json.loads(status.stdout or '{}').get('BackendState')
        except ValueError:
            state = None
        report.ok('tailscale-not-joined', state in ('NeedsLogin', 'Stopped', 'NoState', None), f'state {state}', warn_only=True)
    return report.result()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=['static', 'dynamic'])
    parser.add_argument('--root', default=None, help='static: the mounted sealed tree; dynamic: / (default)')
    parser.add_argument('--user', help='Service account (default: from the seal record)')
    parser.add_argument('--home', help='Service account home inside the tree (default: its home on the device)')
    parser.add_argument('--with-release-verify', action='store_true', help='dynamic: also run woow-release.py verify as the service account')
    args = parser.parse_args(argv)
    root = args.root or '/'
    if args.mode == 'static' and args.root is None:
        print('REFUSED: give --root with the mounted sealed tree (for example the build disk mounted read-only).', file=sys.stderr)
        return 2
    if args.mode == 'dynamic' and not lib.is_system_root(root):
        print('REFUSED: dynamic checks run on the device itself (--root /).', file=sys.stderr)
        return 2
    if args.mode == 'dynamic' and os.geteuid() != 0:
        print('REFUSED: run dynamic checks with sudo.', file=sys.stderr)
        return 2
    ctx = Context(root, user=args.user, home=args.home)
    result = static_checks(ctx) if args.mode == 'static' else dynamic_checks(ctx)
    if args.mode == 'dynamic' and args.with_release_verify:
        image = lib.load_json(lib.under(root, 'etc/woow-image/image.json'))
        repo = Path('/' + ctx.home_rel) / image.get('user_repo', '.local/share/woow-image/repo')
        run = ctx.as_user(['python3', repo / 'distribution/installer/woow-release.py', 'verify'])
        result['checks'].append({'name': 'release-verify', 'status': 'pass' if run.returncode == 0 else 'fail',
                                 'detail': 'woow-release.py verify'})
        result['passed'] = result['passed'] and run.returncode == 0
    print(json.dumps(result, indent=2))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
