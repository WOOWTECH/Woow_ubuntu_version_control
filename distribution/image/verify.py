#!/usr/bin/env python3
"""Check a golden image.

static   a sealed tree before capture (the build disk mounted read-only from the
         live USB, or a fake tree in tests): no identities, logins, service
         secrets, logs or history; images, unit files, gates and first-boot
         units present.
dynamic  a flashed device after its first boot (run with sudo on the device):
         new identities, services healthy, account services still off, no
         image pulled, no build-machine address left.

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
LOG_WARN_BYTES = 64 * 1024
LOG_FAIL_BYTES = 1024 * 1024
IPV4 = re.compile(rb'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')
HTTP = {'cockpit': 'http://127.0.0.1:9090/ping', 'ha': 'http://127.0.0.1:8123/', 'emqx': 'http://127.0.0.1:18083/',
        'n8n': 'http://127.0.0.1:15678/healthz', 'nextcloud': 'http://127.0.0.1:18081/status.php',
        'odoo': 'http://127.0.0.1:18080/web/login', 'litellm': 'http://127.0.0.1:4000/health/liveliness',
        'pi-web': 'http://127.0.0.1:30141/'}


class Report:
    def __init__(self, mode):
        self.mode = mode
        self.checks = []

    def add(self, name, status, detail=''):
        self.checks.append({'name': name, 'status': status, 'detail': detail})

    def ok(self, name, condition, detail='', warn_only=False):
        self.add(name, 'pass' if condition else ('warn' if warn_only else 'fail'), detail)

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
            elif path.name == 'popularity-contest.conf':
                hit = re.search(rb'^\s*MY_HOSTID\s*=\s*"?[0-9A-Fa-f]{8,}', data, re.M) is not None
            else:
                hit = bool(data.strip())
            if hit:
                found.append(ctx.rel(path))
    return found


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


def static_checks(ctx):
    report = Report('static')
    seal = ctx.seal
    report.ok('seal-record', seal.get('state') == 'sealed', f"{lib.SEAL_RECORD} state {seal.get('state')!r}")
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
    programs = sorted({ctx.rel(p) for pattern in kept_program_trees(ctx.manifest) for p in ctx.paths(pattern)
                       if p.is_dir() and not p.is_symlink()})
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
    # Known identities without a tested reset method: warnings, and open release blockers (checklist D6).
    for blocker in ctx.manifest.get('open_release_blockers', []):
        present = blocker_findings(ctx, blocker)
        report.add(blocker['id'], 'warn' if present else 'pass',
                   ('present: ' + ', '.join(present) + '; open release blocker, no tested reset method yet (checklist D6)')
                   if present else 'not present')
    return report.result()


# -- dynamic ----------------------------------------------------------------------
def http_status(url, timeout=15):
    context = ssl._create_unverified_context() if url.startswith('https') else None
    try:
        with urllib.request.urlopen(url, timeout=timeout, context=context) as response:
            return response.status
    except Exception as error:  # report only the error type
        return type(error).__name__


def dynamic_checks(ctx, http=http_status, port_open=None):
    report = Report('dynamic')
    seal = ctx.seal
    build = seal.get('build_identity') or {}
    report.ok('seal-record-present', bool(seal), 'travels with the image')
    report.ok('seal-state-booted', seal.get('state') == 'booted', 'first boot marked the disk booted, so capture.py refuses it')
    report.ok('first-boot-done', lib.under(ctx.root, lib.FIRST_BOOT_DONE).is_file())
    report.ok('first-boot-user-done', (ctx.home / lib.USER_DONE).is_file())
    report.ok('temporary-sudo-removed', not any(lib.exists(lib.under(ctx.root, 'etc/sudoers.d/' + name))
                                                for name in ('woow-first-boot', '.woow-first-boot.partial')))
    current = lib.machine_id_sha256(ctx.root)
    report.ok('machine-id-new', bool(current) and current != build.get('machine_id_sha256'))
    etc_ssh = lib.under(ctx.root, 'etc/ssh')
    keys = []
    for pub in sorted(etc_ssh.glob('ssh_host_*_key.pub')) if etc_ssh.is_dir() else []:
        fields = pub.read_bytes().split()
        if len(fields) > 1:
            keys.append(lib.sha256_bytes(fields[1]))
    report.ok('ssh-host-keys-new', bool(keys) and not set(keys) & set(build.get('ssh_host_key_sha256', [])), f'{len(keys)} keys')
    hostname = lib.under(ctx.root, 'etc/hostname').read_text().strip() if lib.under(ctx.root, 'etc/hostname').is_file() else ''
    report.ok('hostname-set', bool(hostname) and hostname != seal.get('placeholder_hostname', 'woow-sealed'))
    if lib.under(ctx.root, 'usr/bin/rustdesk').exists():
        result = ctx.runner.run(['rustdesk', '--get-id'], check=False, capture=True)
        rid = (result.stdout or '').strip()
        report.ok('rustdesk-id-new', bool(rid) and lib.sha256_bytes(rid.encode()) not in build.get('rustdesk_id_sha256', []))
    handover = lib.under(ctx.root, lib.SYSTEM_STATE + '/handover/device-handover.json')
    report.ok('handover-private', handover.is_file() and (handover.stat().st_mode & 0o077) == 0, 'root-only handover record')

    secrets = ctx.as_user(['podman', 'secret', 'ls', '--noheading', '--format', '{{.Name}}'])
    count = len((secrets.stdout or '').split())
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
    failed = ctx.as_user(['systemctl', '--user', '--failed', '--plain', '--no-legend'])
    names = [line.split()[0] for line in (failed.stdout or '').splitlines() if line.strip()]
    report.ok('no-failed-user-units', failed.returncode == 0 and not names, ', '.join(names))
    system_failed = ctx.runner.run(['systemctl', '--failed', '--plain', '--no-legend'], check=False, capture=True)
    names = [line.split()[0] for line in (system_failed.stdout or '').splitlines() if line.strip()]
    report.ok('no-failed-system-units', not names, ', '.join(names), warn_only=True)

    statuses = {name: http(url) for name, url in HTTP.items()}
    bad = [f'{n}={s}' for n, s in statuses.items() if s != 200]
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
