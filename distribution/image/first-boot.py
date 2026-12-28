#!/usr/bin/env python3
"""First boot of a device flashed from the WOOW golden image.

identity     (root, before the login screen) first marks the seal record
             'booted' (capture.py refuses a booted disk from then on), then new
             machine-id check, grow the root partition onto a larger disk, SSH
             host keys only when the release keeps SSH (default: no SSH, the
             units stay masked and no keys are made), self-signed certificate,
             hostname, a new password for the service account. Refuses unless
             the disk carries a sealed golden image.
run          (root) RustDesk password, then the user phase through runuser with
             a temporary sudo grant, then opens the system first-boot gates.
user-phase   (service account) new device record, then the release installer
             actions from first-boot-plan.json: new Podman secrets, fresh
             databases and accounts from the preinstalled images, no pulls.
             Refuses unless the identity phase already marked the disk booted.
login-check  (root, timer) hides the initial password after it was changed.
status       prints the markers.

Every step leaves a marker, so a failed or interrupted first boot resumes at the
first unfinished step on the next boot or manual start.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

PLAN = lib.IMAGE_DIR / 'first-boot-plan.json'
HANDOVER = lib.HANDOVER
SUDOERS = 'etc/sudoers.d/woow-first-boot'
# sudo skips files whose name contains a dot, so the checked rule is copied here and renamed into place.
SUDOERS_STAGED = 'etc/sudoers.d/.woow-first-boot.partial'
GDM_BANNER = 'etc/dconf/db/gdm.d/01-woow-initial-login'
GDM_PROFILE = 'etc/dconf/profile/gdm'
ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'


def new_password():
    return '-'.join(''.join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(4))


class Failure(Exception):
    """A step failed; its marker is not written and the next start resumes there."""


FIRST_BOOT_STATES = ('sealed', 'booted')


def unsealed_problem(root, seal, states=FIRST_BOOT_STATES):
    """Why this disk is not a flashed golden image in one of these seal states, or None.

    'sealed' is a flashed device before its first boot; 'booted' is written by the
    identity phase as its first act, so a resumed first boot sees 'booted'.
    """
    # The build machine first: before it is sealed it has no seal record either, and the refusal should
    # say what the machine is (checklist F11), not only what it lacks.
    for marker in (lib.BUILD_MARKER, lib.SEAL_IN_PROGRESS):
        if lib.exists(lib.under(root, marker)):
            return marker + ' exists: this is the build machine, not a flashed device'
    state = seal.get('state')
    if not seal:
        return 'no golden-image seal record (/' + lib.SEAL_RECORD + '); first boot runs only on a flashed device'
    if state == 'sealed' and state not in states:
        return ("the seal record still says 'sealed': the identity phase has not started on this disk, and the "
                'user phase runs only after it, during the first boot of a flashed device')
    if state not in states:
        why = ': seal.py did not finish on this disk' if state == 'in-progress' else ''
        return (f'the seal record (/{lib.SEAL_RECORD}) says {state!r}, not ' + ' or '.join(map(repr, states)) + why +
                '; first boot runs only on a flashed device made from a sealed golden image')
    return None


class FirstBoot:
    def __init__(self, root='/', runner=None, plan=None, home=None, uid=None, gid=None, sleep=time.sleep,
                 release_loader=None, monotonic=time.monotonic):
        self.root = Path(root)
        self.runner = runner or lib.Runner()
        self.plan = plan or lib.load_json(PLAN)
        image_path = lib.under(self.root, 'etc/woow-image/image.json')
        self.image = lib.load_json(image_path) if image_path.is_file() else {}
        seal_path = lib.under(self.root, lib.SEAL_RECORD)
        self.seal = lib.load_json(seal_path) if seal_path.is_file() else {}
        self.user = self.image.get('service_user') or self.seal.get('service_user')
        if home is None and self.user:
            entry = pwd.getpwnam(self.user)
            home, uid, gid = entry.pw_dir, entry.pw_uid, entry.pw_gid
        self.home = Path(home) if home else None  # absolute path on the device
        self.uid, self.gid = uid, gid
        self.sleep, self.monotonic = sleep, monotonic
        self.release_loader = release_loader or self.load_release
        self.system_state = lib.under(self.root, lib.SYSTEM_STATE)

    # -- markers --------------------------------------------------------------
    def device(self, path):
        return lib.under(self.root, path)

    def user_path(self, rel):
        return lib.under(self.root, str(self.home).lstrip('/') + '/' + rel)

    def done(self, scope, step_id):
        base = self.system_state / 'first-boot' if scope == 'system' else self.user_path(lib.USER_STATE + '/steps')
        return (base / (step_id + '.json')).is_file()

    def mark(self, scope, step_id, detail=None):
        base = self.system_state / 'first-boot' if scope == 'system' else self.user_path(lib.USER_STATE + '/steps')
        lib.write_json(base / (step_id + '.json'), {'step': step_id, 'completed_utc': lib.utc_now(), **(detail or {})})

    def step(self, scope, step_id, function):
        if self.done(scope, step_id):
            return 'done'
        detail = function()
        self.mark(scope, step_id, detail if isinstance(detail, dict) else None)
        return 'ran'

    # -- identity phase (root) ----------------------------------------------------
    def machine_id(self):
        path = self.device('etc/machine-id')
        value = path.read_text().strip() if path.is_file() else ''
        build = (self.seal.get('build_identity') or {}).get('machine_id_sha256')
        if not value or lib.sha256_bytes(value.encode()) == build:
            path.write_text('')
            self.runner.run(['systemd-machine-id-setup'])
            value = path.read_text().strip() if path.is_file() else ''
        if not value or lib.sha256_bytes(value.encode()) == build:
            raise Failure('machine-id is empty or still the build machine identity')
        return {'machine_id_sha256': lib.sha256_bytes(value.encode())}

    def ssh_host_keys(self):
        etc_ssh = self.device('etc/ssh')
        build = set((self.seal.get('build_identity') or {}).get('ssh_host_key_sha256', []))
        for pub in sorted(etc_ssh.glob('ssh_host_*_key.pub')):
            fields = pub.read_bytes().split()
            if len(fields) > 1 and lib.sha256_bytes(fields[1]) in build:
                for path in (pub, pub.with_suffix('')):
                    if lib.exists(path):
                        path.unlink()
        if not list(etc_ssh.glob('ssh_host_*_key')):
            self.runner.run(['ssh-keygen', '-A'])
        hashes = sorted(lib.sha256_bytes(p.read_bytes().split()[1]) for p in etc_ssh.glob('ssh_host_*_key.pub')
                        if len(p.read_bytes().split()) > 1)
        if build & set(hashes):
            raise Failure('SSH host keys are still the build machine keys')
        return {'ssh_host_keys': len(hashes)}

    def require_sealed(self, states=FIRST_BOOT_STATES):
        problem = unsealed_problem(self.root, self.seal, states)
        if problem:
            raise lib.Refusal(problem + '. Nothing was changed.')

    def mark_booted(self):
        """The first write of every first boot: the seal record says 'booted' from now on.

        capture.py and capture.py verify refuse a disk whose record is not exactly
        'sealed', so a sealed build disk that was started by mistake can never become
        an image: its new identities and secrets would be on every flashed device.
        """
        if self.seal.get('state') == 'booted':
            return 'done'
        record = dict(self.seal, state='booted', booted_utc=lib.utc_now())
        # Readable by the service account: its user phase checks the state.
        lib.write_json(self.device(lib.SEAL_RECORD), record, mode=0o644, root=self.root)
        self.seal = record
        return 'ran'

    def grow_root(self):
        """Use a larger disk: move the backup GPT to the end, grow the root partition and ext4.

        A disk of the same size as the image is left alone. Failures are recorded,
        never fatal: the device works with the image size and the steps can be run
        by hand (see the guide).
        """
        found = self.runner.run(['findmnt', '-n', '-o', 'SOURCE', '/'], check=False, capture=True)
        part = lib.root_partition(self.root, (found.stdout or '').strip())
        if part is None:
            return {'grown': False, 'reason': 'the root file system is not on a plain partition'}
        unused = part['unused_after'] * 512 // 1024 ** 2
        if not part['growable']:
            return {'grown': False, 'unused_mib': unused}
        disk = '/dev/' + part['disk']
        problems = []
        moved = self.runner.run(['sgdisk', '-e', disk], check=False, capture=True)
        if moved.returncode:
            problems.append(f'sgdisk -e exit {moved.returncode}')
        grown = self.runner.run(['growpart', disk, str(part['number'])], check=False, capture=True)
        if grown.returncode not in (0, 1):  # 1 = nothing to grow
            problems.append(f'growpart exit {grown.returncode}')
        else:
            resized = self.runner.run(['resize2fs', part['source']], check=False, capture=True)
            if resized.returncode:
                problems.append(f'resize2fs exit {resized.returncode}')
        return {'grown': not problems and grown.returncode == 0, 'unused_mib_before': unused, 'problems': problems}

    def dconf_update(self):
        # The login screen (user gdm) reads the compiled database; root phases run with umask 077.
        self.runner.run(['sh', '-c', 'umask 022 && exec dconf update'], check=False)

    def snakeoil(self):
        if self.device('usr/sbin/make-ssl-cert').exists() and not self.device('etc/ssl/private/ssl-cert-snakeoil.key').exists():
            self.runner.run(['make-ssl-cert', 'generate-default-snakeoil', '--force-overwrite'])

    def hostname(self):
        placeholder = self.seal.get('placeholder_hostname', 'woow-sealed')
        current = self.device('etc/hostname').read_text().strip() if self.device('etc/hostname').is_file() else ''
        if current and current != placeholder:
            return {'hostname': current}
        machine = self.device('etc/machine-id').read_text().strip()
        name = f'{self.plan.get("hostname_prefix", "woow")}-{machine[:6]}'
        self.device('etc/hostname').write_text(name + '\n')
        hosts = self.device('etc/hosts')
        if hosts.is_file():
            lines = hosts.read_text().splitlines()
            lines = [f'127.0.1.1\t{name}' if line.startswith('127.0.1.1') else line for line in lines]
            if not any(line.startswith('127.0.1.1') for line in lines):
                lines.append(f'127.0.1.1\t{name}')
            hosts.write_text('\n'.join(lines) + '\n')
        self.runner.run(['hostnamectl', 'set-hostname', name], check=False)
        return {'hostname': name}

    def handover(self):
        path = self.device(HANDOVER + '/device-handover.json')
        return lib.load_json(path) if path.is_file() else {}

    def save_handover(self, data):
        directory = self.device(HANDOVER)
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o700)
        lib.write_json(directory / 'device-handover.json', data, mode=0o600)

    def service_account(self):
        account = self.plan.get('account', {})
        if account.get('mode') != 'expire-random':
            return {'mode': account.get('mode')}
        password = new_password()
        # Password only on stdin, never in argv or the journal.
        self.runner.run(['chpasswd'], input=f'{self.user}:{password}\n')
        self.runner.run(['chage', '-d', '0', self.user])
        hostname = self.device('etc/hostname').read_text().strip()
        data = self.handover()
        data.update({'service_user': self.user, 'hostname': hostname, 'initial_password': password,
                     'initial_password_set_utc': lib.utc_now(), 'must_change_at_first_login': True})
        self.save_handover(data)
        if account.get('show_on_login_screen'):
            profile = self.device(GDM_PROFILE)
            if not profile.exists():
                profile.parent.mkdir(parents=True, exist_ok=True)
                profile.write_text('user-db:user\nsystem-db:gdm\nfile-db:/usr/share/gdm/greeter-dconf-defaults\n')
                profile.chmod(0o644)  # read by the gdm user
            banner = self.device(GDM_BANNER)
            banner.parent.mkdir(parents=True, exist_ok=True)
            banner.parent.chmod(0o755)
            text = (f'WOOW device {hostname}. First login: user {self.user}, initial password {password}. '
                    'You must choose a new password at the first login.')
            banner.write_text("[org/gnome/login-screen]\nbanner-message-enable=true\n"
                              f"banner-message-text='{text}'\n")
            # Source file private; the compiled login-screen database must stay readable
            # by gdm, so local programs can read the banner until the password is changed.
            banner.chmod(0o600)
            self.dconf_update()
            marker = self.device(HANDOVER + '/initial-password-shown')
            marker.write_text(lib.utc_now() + '\n')
        return {'mode': 'expire-random', 'shown_on_login_screen': bool(account.get('show_on_login_screen'))}

    def identity(self):
        if self.device(lib.FIRST_BOOT_DONE).exists():
            return {'skipped': 'first boot already done'}
        self.require_sealed()
        # Before any identity exists: from here on this disk is never an image source.
        results = {'booted': self.mark_booted()}
        identity = self.plan.get('identity', {})
        results['machine-id'] = self.step('system', 'machine-id', self.machine_id)
        if identity.get('grow_root', True):
            results['grow-root'] = self.step('system', 'grow-root', self.grow_root)
        if lib.ssh_setting(self.plan, self.seal) == 'on':
            results['ssh-host-keys'] = self.step('system', 'ssh-host-keys', self.ssh_host_keys)
        else:
            # Release setting (decided 2026-12-27): seal masked ssh.service and ssh.socket. First boot
            # creates no host keys and never unmasks SSH; golden-image.md shows how to turn it on later.
            results['ssh'] = 'off'
        if identity.get('snakeoil_certificate', True):
            results['snakeoil'] = self.step('system', 'snakeoil', self.snakeoil)
        results['hostname'] = self.step('system', 'hostname', self.hostname)
        results['service-account'] = self.step('system', 'service-account', self.service_account)
        return results

    # -- run phase (root) ---------------------------------------------------------
    def rustdesk(self):
        if not self.device('usr/bin/rustdesk').exists():
            return {'installed': False}
        build = set((self.seal.get('build_identity') or {}).get('rustdesk_id_sha256', []))
        device_id = ''
        for _ in range(30):
            result = self.runner.run(['rustdesk', '--get-id'], check=False, capture=True)
            device_id = (result.stdout or '').strip()
            if device_id:
                break
            self.sleep(2)
        if not device_id:
            raise Failure('RustDesk did not report an ID')
        if lib.sha256_bytes(device_id.encode()) in build:
            raise Failure('RustDesk still has the build machine ID')
        data = self.handover()
        data['rustdesk_id'] = device_id
        if self.plan.get('identity', {}).get('rustdesk_password', True):
            password = new_password()
            # RustDesk accepts the permanent password only as an argument; this runs
            # once, as root, before anyone has an account on the device.
            self.runner.run(['rustdesk', '--password', password])
            data['rustdesk_password'] = password
        self.save_handover(data)
        return {'installed': True}

    def wait_user_manager(self):
        bus = self.device(f'run/user/{self.uid}/bus')
        self.runner.run(['systemctl', 'start', f'user@{self.uid}.service'], check=False)
        deadline = self.monotonic() + self.plan.get('user_manager_wait_seconds', 300)
        while not lib.exists(bus):
            if self.monotonic() > deadline:
                raise Failure('the service account user manager did not start')
            self.sleep(2)

    def grant_temporary_sudo(self):
        """Install the temporary rule only after visudo accepted it in a private temporary file.

        No unchecked file is ever in /etc/sudoers.d: the checked bytes are copied to a
        name sudo skips (it contains a dot), then renamed into place with mode 0440.
        """
        text = f'# Temporary: removed when first boot ends.\n{self.user} ALL=(ALL) NOPASSWD: ALL\n'.encode()
        self.system_state.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix='sudoers-check-', dir=self.system_state))
        try:
            candidate = folder / Path(SUDOERS).name
            lib.write_new_file(candidate, text, 0o440)
            checked = self.runner.run(['visudo', '-cf', str(candidate)], check=False)
            if checked.returncode:
                raise Failure(f'visudo rejected the temporary sudo rule (exit {checked.returncode}); nothing was installed')
            staged, sudoers = self.device(SUDOERS_STAGED), self.device(SUDOERS)
            staged.parent.mkdir(parents=True, exist_ok=True)
            if lib.exists(staged):
                staged.unlink()
            lib.write_new_file(staged, candidate.read_bytes(), 0o440)
            os.replace(staged, sudoers)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def user_phase_via_runuser(self):
        sudoers = self.device(SUDOERS)
        try:
            self.grant_temporary_sudo()
            self.wait_user_manager()
            script = Path(self.image.get('tools_dir', '/usr/local/lib/woow-image')) / 'first-boot.py'
            env = ['env', f'HOME={self.home}', f'XDG_RUNTIME_DIR=/run/user/{self.uid}',
                   f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{self.uid}/bus']
            result = self.runner.run(['runuser', '-u', self.user, '--', *env, 'python3', '-I', script, 'user-phase'], check=False)
            if result.returncode:
                raise Failure(f'user phase failed (exit {result.returncode}); see its logs in the service account state')
        finally:
            for path in (sudoers, self.device(SUDOERS_STAGED)):
                if lib.exists(path):
                    path.unlink()

    def unit_load_state(self, unit):
        """systemd's LoadState of a system unit ('loaded', 'not-found', ...); None when systemctl cannot say."""
        shown = self.runner.run(['systemctl', 'show', '--property', 'LoadState', '--value', unit], check=False,
                                capture=True)
        return (shown.stdout or '').strip() or None if shown.returncode == 0 else None

    def open_system_gates(self):
        """Removes the first-boot gate of the system units seal.py gated and starts them. The seal record names
        every gated system unit of the image tools, also those of packages this image does not install (legacy
        gateway units, or a CI-scoped build): systemd reports those not-found, and they are not asked to start."""
        units = self.seal.get('first_boot_gated_system_units', [])
        for unit in units:
            dropin = self.device(f'etc/systemd/system/{unit}.d/{lib.GATE_DROPIN}')
            if lib.exists(dropin):
                dropin.unlink()
        self.runner.run(['systemctl', 'daemon-reload'], check=False)
        missing = [unit for unit in units if self.unit_load_state(unit) == 'not-found']
        start = [unit for unit in units if unit not in missing]
        if start:
            # Units that still wait for an account keep their account gate and stay off.
            self.runner.run(['systemctl', 'start', '--no-block', *start], check=False)
        return {'started': start, 'not_installed': missing}

    def run(self):
        if self.device(lib.FIRST_BOOT_DONE).exists():
            return {'skipped': 'first boot already done'}
        self.require_sealed()
        results = self.identity()
        running = self.device(lib.FIRST_BOOT_RUNNING)
        running.parent.mkdir(parents=True, exist_ok=True)
        running.write_text(lib.utc_now() + '\n')
        try:
            results['rustdesk'] = self.step('system', 'rustdesk', self.rustdesk)
            results['user-phase'] = self.step('system', 'user-phase', self.user_phase_via_runuser)
            results['open-system-gates'] = self.step('system', 'open-system-gates', self.open_system_gates)
        finally:
            if lib.exists(running):
                running.unlink()
        lib.write_json(self.device(lib.FIRST_BOOT_DONE), {'schema_version': lib.SCHEMA, 'completed_utc': lib.utc_now(),
                                                          'release': self.image.get('release'), 'steps': results}, mode=0o644)
        self.runner.run(['systemctl', 'disable', 'woow-first-boot-identity.service', 'woow-first-boot.service'], check=False)
        return results

    # -- user phase (service account) ------------------------------------------------
    @staticmethod
    def load_release(repo):
        spec = importlib.util.spec_from_file_location('woow_release', Path(repo) / 'distribution/installer/woow-release.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def user_repo(self):
        return self.home / self.image.get('user_repo', '.local/share/woow-image/repo')

    def device_record(self, release):
        path = Path(release.STATE) / 'device.json'
        if path.is_file():
            return {'address': json.loads(path.read_text())['address']}
        deadline = self.monotonic() + self.plan.get('network_wait_seconds', 900)
        while True:
            try:
                address = release.device_address(None)
                break
            except (SystemExit, OSError, subprocess.CalledProcessError, ValueError, KeyError, IndexError):
                if self.monotonic() > deadline:
                    raise Failure('no LAN IPv4 address; connect the network and restart woow-first-boot.service')
                self.sleep(10)
        release.save_json(path, {'device_id': str(uuid.uuid4()), 'release': release.RELEASE, 'address': address})
        return {'address': address}

    def release_step(self, entry, number, address):
        command = ['python3', self.user_repo() / 'distribution/installer/woow-release.py', entry['release_action']]
        if entry.get('address'):
            command += ['--address', address]
        # extra installer options of the plan entry (a CI-scoped image names its packages: --apps ...)
        command += [str(arg) for arg in entry.get('args', [])]
        logs = self.user_path(lib.USER_STATE + '/logs')
        logs.mkdir(parents=True, exist_ok=True)
        log_path = logs / f'{number:02d}-{entry["id"]}.log'
        with open(log_path, 'a') as log:
            os.chmod(log_path, 0o600)
            self.runner.log = log
            try:
                result = self.runner.run(command, check=False, timeout=self.plan.get('step_timeout_seconds', 5400))
            except subprocess.TimeoutExpired:
                raise Failure(entry['id'] + ' timed out')
            finally:
                self.runner.log = None
        if result.returncode:
            raise Failure(f'{entry["id"]} failed (exit {result.returncode}); private log {log_path}')

    def mcp_config(self, container):
        """The text of an MCP admin's config.json (podman exec), '' when it cannot be read; never printed."""
        result = self.runner.run(['podman', 'exec', container, 'cat', lib.MCP_ADMIN_CONFIG], check=False, capture=True)
        return (result.stdout or '') if result.returncode == 0 else ''

    def mcp_edge_tokens(self):
        """The MCP edge's path tokens are this device's own (build component mcp-edge; idempotent).

        The edge passes /<product>/private_<token>/mcp to each MCP product; the token is the product's own MCP token,
        which its admin issues at its first start, here on the fresh volume the mcp step created. Waits until every
        installed MCP admin has one (or was revoked on purpose), then records each as a fingerprint salted with the
        seal record's salt, never a value: devices of one image and the build machine stay comparable (checklist
        H15). A token equal to a build-machine token stops first boot: the product kept the build machine's volume.
        A token still missing after the wait is recorded, and verify.py dynamic fails it."""
        qdir = self.user_path('.config/containers/systemd')
        if not (qdir / lib.MCP_EDGE_UNIT).is_file():
            return {'edge': 'not-installed', 'products': {}}
        record = self.seal.get('mcp_path_tokens') if isinstance(self.seal.get('mcp_path_tokens'), dict) else {}
        salt = record.get('salt')
        build = set((record.get('build_fingerprints') or {}).values()) if salt else set()
        deadline = self.monotonic() + self.plan.get('mcp_token_wait_seconds', 600)
        products = {}
        for container in lib.mcp_admin_containers(qdir):
            while True:
                state, token = lib.mcp_token_state(self.mcp_config(container))
                if state != 'missing' or self.monotonic() > deadline:
                    break
                self.sleep(5)
            entry = {'state': state}
            if token is not None and salt:
                entry['fingerprint'] = lib.token_fingerprint(salt, token)
                entry['build_value'] = entry['fingerprint'] in build
            products[container] = entry
        cloned = sorted(name for name, entry in products.items() if entry.get('build_value'))
        if cloned:
            raise Failure('the MCP token of ' + ', '.join(cloned) + ' is the build machine\'s: its volume came with the '
                          'image. Rotate the token in the product\'s Tokens page and restart woow-first-boot.service')
        return {'edge': 'installed', 'salted': bool(salt), 'products': products,
                'missing': sorted(name for name, entry in products.items() if entry['state'] == 'missing')}

    def account_gates(self):
        written = 0
        for gate in self.plan.get('account_gated', []):
            if gate['scope'] != 'user':
                continue
            dropin = self.user_path(f'.config/systemd/user/{gate["unit"]}.d/{lib.ACCOUNT_DROPIN}')
            if not dropin.exists():
                dropin.parent.mkdir(parents=True, exist_ok=True)
                marker = '%h/' + lib.ACCOUNT_MARKERS + '/' + gate['id'] + '.ready'
                dropin.write_text(f'[Unit]\n# Needs {gate["account"]}.\nConditionPathExists={marker}\n')
                written += 1
        return written

    def open_user_gates(self):
        unit_dir = self.user_path('.config/systemd/user')
        removed = 0
        for dropin in sorted(unit_dir.glob('*.d/' + lib.GATE_DROPIN)) if unit_dir.is_dir() else []:
            dropin.unlink()
            removed += 1
        self.runner.run(['systemctl', '--user', 'daemon-reload'], check=False)
        self.runner.run(['systemctl', '--user', 'start', 'default.target'], check=False)
        return {'gates_removed': removed}

    def images_unchanged(self):
        expected = set(self.seal.get('images', []))
        result = self.runner.run(['podman', 'images', '--no-trunc', '--format', '{{.ID}}'], check=False, capture=True)
        actual = {line.removeprefix('sha256:') for line in (result.stdout or '').split()}
        return {'new_images': sorted(actual - expected) if expected else [], 'checked': bool(expected)}

    def user_phase(self):
        # Only on a flashed device whose identity phase has started: never on the build
        # machine, an unsealed disk or a sealed disk that has not booted.
        self.require_sealed(states=('booted',))
        if self.user_path(lib.USER_DONE).exists():
            return {'skipped': 'user phase already done'}
        running = self.user_path(lib.USER_RUNNING)
        running.parent.mkdir(parents=True, exist_ok=True)
        running.write_text(lib.utc_now() + '\n')
        results = {}
        try:
            release = self.release_loader(self.user_repo())
            results['device-record'] = self.step('user', 'device-record', lambda: self.device_record(release))
            address = json.loads((Path(release.STATE) / 'device.json').read_text())['address']
            for number, entry in enumerate(self.plan['user_steps'], 1):
                if entry.get('builtin') == 'device-record':
                    continue
                if entry.get('builtin') == 'mcp-edge-tokens':
                    results[entry['id']] = self.step('user', entry['id'], self.mcp_edge_tokens)
                    continue
                if entry.get('builtin'):
                    raise Failure(f'unknown builtin first-boot step {entry["builtin"]!r}')
                results[entry['id']] = self.step('user', entry['id'], lambda e=entry, n=number: self.release_step(e, n, address))
            self.account_gates()
            # Checked before any service starts: a failure here leaves the services off
            # and names the way out instead of looping on every start.
            pulled = self.images_unchanged()
            if pulled['new_images'] and not lib.exists(lib.under(self.root, lib.ALLOW_NEW_IMAGES)):
                raise Failure('the release steps pulled images that are not in the golden image ('
                              + ', '.join(i[:12] for i in pulled['new_images']) + '); the services stay off. Remove them '
                              'with podman rmi and restart woow-first-boot.service, or accept them by creating '
                              '/' + lib.ALLOW_NEW_IMAGES + ' as root and restarting woow-first-boot.service.')
            results['open-user-gates'] = self.step('user', 'open-user-gates', self.open_user_gates)
            after = self.images_unchanged()
        finally:
            if lib.exists(running):
                running.unlink()
        lib.write_json(self.user_path(lib.USER_DONE), {'schema_version': lib.SCHEMA, 'completed_utc': lib.utc_now(),
                                                       'steps': results, 'images_unchanged': not after['new_images'],
                                                       'new_images_accepted': pulled['new_images'],
                                                       'new_images_after_start': sorted(set(after['new_images']) - set(pulled['new_images']))})
        return results

    # -- after the first login ----------------------------------------------------------
    def login_check(self):
        """After the initial password has been changed (login option A): hide it on the login screen and
        remove build.py's local systemd-user PAM file, so the vendor file applies again with its later
        updates (imagelib.py, PAM_SYSTEMD_USER). Both stay while the password must still be changed."""
        marker = self.device(HANDOVER + '/initial-password-shown')
        if lib.password_change_pending(self.root, self.user) is not False:
            return {'banner': 'kept until the initial password is changed' if marker.exists() else 'not shown',
                    'user_manager_pam': 'kept until the initial password is changed'}
        result = {'user_manager_pam': self.remove_user_manager_pam(), 'banner': 'not shown'}
        if marker.exists():
            banner = self.device(GDM_BANNER)
            if lib.exists(banner):
                banner.unlink()
            self.dconf_update()
            data = self.handover()
            data.update({'initial_password': None, 'initial_password_changed_seen_utc': lib.utc_now(),
                         'must_change_at_first_login': False})
            self.save_handover(data)
            marker.unlink()
            result['banner'] = 'removed'
        self.runner.run(['systemctl', 'disable', 'woow-first-login-check.timer'], check=False)
        return result

    def remove_user_manager_pam(self):
        """Only build.py's own file goes, and only while the vendor file is there to take over."""
        state = lib.user_manager_pam_state(self.root, self.user)
        if state in ('current', 'drift'):
            self.device(lib.PAM_SYSTEMD_USER).unlink()
            return 'removed' + (' (it differed from the vendor file rendering)' if state == 'drift' else '')
        return {'absent': 'absent', 'foreign': 'kept: not written by build.py',
                'no-vendor': 'kept: /' + lib.PAM_SYSTEMD_USER_VENDOR + ' is missing'}[state]

    def status(self):
        def markers(base):
            return sorted(p.stem for p in base.glob('*.json')) if base.is_dir() else []
        report = {'first_boot_done': self.device(lib.FIRST_BOOT_DONE).exists(), 'seal_state': self.seal.get('state'),
                  'system_steps': markers(self.system_state / 'first-boot')}
        if self.home is not None:
            report['user_done'] = self.user_path(lib.USER_DONE).exists()
            report['user_steps'] = markers(self.user_path(lib.USER_STATE + '/steps'))
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('phase', choices=['identity', 'run', 'user-phase', 'login-check', 'status'])
    args = parser.parse_args(argv)
    # Root-phase files are private; the release installer manages its own umask.
    os.umask(0o022 if args.phase == 'user-phase' else 0o077)
    if args.phase in ('identity', 'run', 'login-check') and os.geteuid() != 0:
        print('This phase runs as root from its systemd unit.', file=sys.stderr)
        return 2
    if args.phase == 'user-phase':
        home = Path.home()
        boot = FirstBoot(home=home, uid=os.getuid(), gid=os.getgid())
    else:
        boot = FirstBoot()
    try:
        result = {'identity': boot.identity, 'run': boot.run, 'user-phase': boot.user_phase,
                  'login-check': boot.login_check, 'status': boot.status}[args.phase]()
    except (Failure, lib.Refusal, subprocess.CalledProcessError) as error:
        print('first boot step failed: ' + str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
