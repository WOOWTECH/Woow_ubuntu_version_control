#!/usr/bin/env python3
"""Seal (generalize) the golden-image build machine right before capture.

Stops the services, removes every per-device identity, login, service secret,
log and history listed in seal-manifest.json, keeps the images and unit files,
adds first-boot and account gates, holds unattended upgrades until first boot has
finished (and keeps needrestart off the first-boot units), enables the first-boot units, masks SSH for
delivered devices (release setting "ssh" in first-boot-plan.json, default off)
and writes the seal record. It runs only on the machine that build.py marked as
the build machine (--root /), or on a fake tree marked for tests. --dry-run
lists the actions and changes nothing.

SSH is masked in the tree itself (links to /dev/null), never through systemctl:
an SSH session that runs seal keeps working until the power-off, but the sealed
disk and every device made from it start without SSH. Seal is therefore the
last step that may run over SSH on the build machine.

Deleting a file does not erase its old disk blocks; capture.py takes care of
that by copying ext4 file systems with e2image (free blocks become zeros). Swap
files are kept files, so seal overwrites them with zeros itself.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import subprocess
import sys

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

MANIFEST = lib.IMAGE_DIR / 'seal-manifest.json'
PLAN = lib.IMAGE_DIR / 'first-boot-plan.json'
UNIT_DIR = lib.IMAGE_DIR / 'systemd'
IN_PROGRESS = lib.SEAL_IN_PROGRESS
ROTATED = re.compile(r'(\.\d+|\.gz|\.xz|\.zst|\.old)$')
FIRST_BOOT_UNITS = ('woow-first-boot-identity.service', 'woow-first-boot.service', 'woow-first-login-check.timer')
CLOUD_INIT_DISABLED = 'Disabled by the WOOW golden-image seal: flashed devices are not provisioned by cloud-init.\n'


def public_key_sha256(path):
    """Hash of the key blob of an OpenSSH public key file (the comment is ignored)."""
    fields = Path(path).read_bytes().split()
    return lib.sha256_bytes(fields[1] if len(fields) > 1 else b''.join(fields))


def gate_text(scope):
    running, done = ((lib.USER_RUNNING, lib.USER_DONE) if scope == 'user' else
                     ('/' + lib.FIRST_BOOT_RUNNING, '/' + lib.FIRST_BOOT_DONE))
    prefix = '%h/' if scope == 'user' else ''
    return ('[Unit]\n# Golden image: start only during or after this device\'s first boot.\n'
            f'ConditionPathExists=|{prefix}{running}\nConditionPathExists=|{prefix}{done}\n')


# shared with woow-release.py components, which writes the same gate before it installs a gated unit
account_gate_text = lib.account_gate_text


def build_machine_problem(marker, progress, current_machine_id, user):
    """None when seal may run on the system root, otherwise the reason it may not.

    The build marker is always required and must carry this machine's machine-id
    hash. The only exception is resuming a seal that already emptied the
    machine-id on this machine: then the in-progress record must name the same
    build machine as the marker. A production machine always has a machine-id.
    """
    if not isinstance(marker, dict):
        return ('This machine is not marked as the golden-image build machine (no ' + lib.BUILD_MARKER +
                '). Seal refuses to touch it.')
    if marker.get('service_user') not in (None, user):
        return 'The build marker names a different service account.'
    expected = marker.get('machine_id_sha256')
    if not expected:
        return 'The build marker has no machine-id hash. Not sealing.'
    if current_machine_id == expected:
        return None
    resumed = ((progress or {}).get('build_identity') or {}).get('machine_id_sha256') if isinstance(progress, dict) else None
    if current_machine_id is None and resumed == expected:
        return None
    return 'The build-machine marker belongs to another machine-id. Not sealing.'


class Sealer:
    def __init__(self, root, user, home=None, runner=None, dry_run=False, manifest=None, plan=None, uid=None, gid=None,
                 proc_swaps=None):
        self.root = Path(root)
        self.user = user
        self.dry_run = dry_run
        self.runner = runner or lib.Runner(dry_run=dry_run)
        self.manifest = manifest or lib.load_json(MANIFEST)
        self.plan = plan or lib.load_json(PLAN)
        self.system = lib.is_system_root(root)
        self.proc_swaps = proc_swaps
        if home is None:
            entry = pwd.getpwnam(user)
            home, uid, gid = entry.pw_dir, entry.pw_uid, entry.pw_gid
        self.home_rel = str(home).strip('/')
        self.home = self.root / self.home_rel
        self.uid, self.gid = uid, gid
        self.actions = {}
        self.warnings = []

    # -- safety -----------------------------------------------------------------
    def authorize(self, confirmed):
        if self.system:
            marker_path = lib.under(self.root, lib.BUILD_MARKER)
            progress_path = lib.under(self.root, IN_PROGRESS)
            marker = lib.load_json(marker_path) if marker_path.is_file() else None
            progress = lib.load_json(progress_path) if progress_path.is_file() else None
            problem = build_machine_problem(marker, progress, lib.machine_id_sha256(self.root), self.user)
            if problem:
                raise lib.Refusal(problem)
            if os.geteuid() != 0:
                raise lib.Refusal('Seal must run with sudo on the build machine.')
            if not confirmed:
                raise lib.Refusal('Sealing is destructive; repeat with --yes-seal-this-build-machine.')
            return 'build-machine'
        problem = lib.test_root_problem(self.root)
        if problem is None:
            return 'test-tree'
        raise lib.Refusal('--root must be / on the marked build machine, or a test tree (' + problem + '). Nothing was changed.')

    def ssh_mode(self):
        """The release setting for SSH on delivered devices: 'off' (the default) or 'on'."""
        setting = self.plan.get('ssh', {'delivered_devices': 'off'})
        value = setting.get('delivered_devices') if isinstance(setting, dict) else None
        if value not in lib.SSH_SETTINGS:
            raise lib.Refusal("first-boot-plan.json: ssh.delivered_devices must be 'off' or 'on', not "
                              f'{value!r}. Nothing was changed.')
        return value

    def check_inside(self, path):
        """Every write stays inside the root, also when a parent folder is a symlink."""
        if not lib.inside(self.root, path):
            raise lib.Refusal(f'Refusing to write {self.rel_text(path)}: its folder resolves outside the root.')

    # -- helpers ------------------------------------------------------------------
    def rel(self, path):
        text = '/' + str(Path(path).relative_to(self.root))
        home = '/' + self.home_rel
        return '~' + text[len(home):] if text == home or text.startswith(home + '/') else text

    def rel_text(self, path):
        try:
            return self.rel(path)
        except ValueError:
            return str(path)

    def act(self, entry_id, path, action, keep=()):
        if not lib.inside(self.root, path):
            self.warnings.append(f'skipped {self.rel(path)}: parent resolves outside the root')
            return
        if action == 'remove' and not lib.exists(path):
            return
        if action == 'remove-contents' and not lib.children_to_remove(path, keep):
            return
        if action == 'truncate' and (Path(path).is_symlink() or not Path(path).is_file() or Path(path).stat().st_size == 0):
            return
        if action == 'remove-if-regular-file' and (Path(path).is_symlink() or not Path(path).is_file()):
            return
        self.actions.setdefault(entry_id, []).append(self.rel(path))
        if self.dry_run:
            return
        if action in ('remove', 'remove-if-regular-file'):
            lib.remove(path)
        elif action == 'remove-contents':
            lib.remove_contents(path, keep)
        elif action == 'truncate':
            lib.truncate(path)

    def as_user(self, args, check=False, capture=False):
        env = ['env', f'HOME=/{self.home_rel}', f'XDG_RUNTIME_DIR=/run/user/{self.uid}',
               f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{self.uid}/bus']
        return self.runner.run(['runuser', '-u', self.user, '--', *env, *args], check=check, capture=capture)

    def write_file(self, path, text, mode=0o644, owner_user=False, entry_id='write'):
        self.check_inside(path)
        self.actions.setdefault(entry_id, []).append(self.rel(path))
        if self.dry_run:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_text(text)
        path.chmod(mode)
        if owner_user and self.system:
            os.chown(path, self.uid, self.gid)
            os.chown(path.parent, self.uid, self.gid)

    def entry(self, entry_id):
        return next((e for e in self.manifest['remove'] if e['id'] == entry_id), None)

    # -- record -------------------------------------------------------------------
    def user_units(self):
        units = dict.fromkeys(lib.quadlet_services(self.home / '.config/containers/systemd'))
        unit_dir = self.home / '.config/systemd/user'
        if unit_dir.is_dir():
            for path in sorted(unit_dir.glob('*.service')):
                units[path.name] = None
        never = set(self.manifest['first_boot_gate'].get('never_gate_user_units', []))
        return [u for u in units if u not in never and not u.startswith('woow-first-boot')]

    def identity_hashes(self):
        etc_ssh = lib.under(self.root, 'etc/ssh')
        keys = sorted(public_key_sha256(p) for p in etc_ssh.glob('ssh_host_*_key.pub')) if etc_ssh.is_dir() else []
        rustdesk = []
        for pattern in ('/root/.config/rustdesk/*.toml', '~/.config/rustdesk/*.toml'):
            for path in lib.expand(self.root, pattern, self.home_rel):
                match = re.search(r"^id\s*=\s*['\"]([^'\"]+)['\"]", path.read_text(errors='replace'), re.M) if path.is_file() else None
                if match:
                    rustdesk.append(lib.sha256_bytes(match[1].encode()))
        addresses = []
        if self.system:
            result = self.runner.run(['ip', '-j', '-4', 'addr', 'show'], check=False, capture=True)
            try:
                for link in json.loads(result.stdout or '[]'):
                    for info in link.get('addr_info', []):
                        if info.get('local') and not info['local'].startswith('127.'):
                            addresses.append(lib.sha256_bytes(info['local'].encode()))
            except ValueError:
                self.warnings.append('could not read the build IPv4 addresses')
        return {'machine_id_sha256': lib.machine_id_sha256(self.root), 'ssh_host_key_sha256': keys,
                'rustdesk_id_sha256': sorted(set(rustdesk)), 'ipv4_sha256': sorted(set(addresses))}

    def image_ids(self):
        if self.system:
            result = self.as_user(['podman', 'images', '--no-trunc', '--format', '{{.ID}}'], capture=True)
            return sorted({line.removeprefix('sha256:') for line in (result.stdout or '').split()})
        index = self.home / '.local/share/containers/storage/overlay-images/images.json'
        return sorted(i['id'] for i in json.loads(index.read_text())) if index.is_file() else []

    def quadlet_digests(self):
        qdir = self.home / '.config/containers/systemd'
        return {p.name: lib.sha256_file(p) for p in sorted(qdir.iterdir()) if p.is_file()} if qdir.is_dir() else {}

    def mcp_path_tokens(self):
        """Salted fingerprints of the build machine's MCP tokens (the path tokens the MCP edge passes), never values.

        Read from each running MCP admin before the services stop; seal then removes them with the volumes.
        first-boot.py (mcp-edge-tokens) and verify.py dynamic refuse a device token with one of these fingerprints.
        The salt is new for every image and travels in the seal record."""
        salt = secrets.token_hex(16)
        fingerprints = {}
        qdir = self.home / '.config/containers/systemd'
        if self.system:
            for container in lib.mcp_admin_containers(qdir):
                result = self.as_user(['podman', 'exec', container, 'cat', lib.MCP_ADMIN_CONFIG], capture=True)
                state, token = lib.mcp_token_state(result.stdout if result.returncode == 0 else '')
                if token is not None:
                    fingerprints[container] = lib.token_fingerprint(salt, token)
        return {'salt': salt, 'build_fingerprints': fingerprints,
                'edge_installed': (qdir / lib.MCP_EDGE_UNIT).is_file()}

    def canary(self):
        path = lib.under(self.root, lib.CANARY_RECORD)
        try:
            data = lib.load_json(path) if path.is_file() and not path.is_symlink() else None
        except ValueError:
            data = None
        if not data or lib.canary_needle(data) is None:
            self.warnings.append('no canary from build.py (plant-canary step): capture.py refuses without --allow-no-canary')
            return None
        return {key: data.get(key) for key in ('needle_reversed', 'locations', 'planted_utc')}

    # -- steps ----------------------------------------------------------------------
    def stop_services(self):
        if not self.system:
            return
        units = self.user_units()
        timers = sorted(p.name for p in (self.home / '.config/systemd/user').glob('*.timer'))
        if timers:
            self.as_user(['systemctl', '--user', 'stop', *timers])
        if units:
            self.as_user(['systemctl', '--user', 'stop', *units])
        self.as_user(['podman', 'stop', '--all', '--time', '90'])
        self.as_user(['podman', 'rm', '--all', '--force'])
        system_units = list(self.manifest['first_boot_gate']['system_units']) + ['rustdesk.service', 'tailscaled.service', 'cockpit.service', 'cockpit.socket']
        # Services that write a removed file when they stop (the entropy seed, the NetworkManager
        # state): stopped now, before the removal, or the power-off after sealing writes the file
        # again and every device starts with the build machine's copy.
        system_units += [unit for entry in self.manifest['remove'] for unit in entry.get('stop_before_removal', [])]
        self.runner.run(['systemctl', 'stop', *system_units], check=False)

    def podman_secrets_and_volumes(self):
        if self.system:
            listed = self.as_user(['podman', 'secret', 'ls', '--noheading', '--format', '{{.ID}}'], capture=True)
            ids = (listed.stdout or '').split()
            self.actions['podman-secrets'] = [f'{len(ids)} secrets']
            if ids:
                self.as_user(['podman', 'secret', 'rm', *ids], check=True)
            volumes = self.as_user(['podman', 'volume', 'ls', '--quiet'], capture=True)
            names = (volumes.stdout or '').split()
            self.actions['podman-volumes'] = [f'{len(names)} volumes']
            if names:
                self.as_user(['podman', 'volume', 'rm', '--force', *names], check=True)

    def stop_user_manager(self):
        """End every process of the service account (Podman pause process, sockets)
        so files such as Podman's database are removed while nothing holds them."""
        if self.system:
            self.runner.run(['systemctl', 'stop', f'user@{self.uid}.service'], check=False)

    def apply_entries(self):
        for entry in self.manifest['remove']:
            if 'special' in entry:
                continue
            if entry.get('podman') and self.system:
                continue  # removed through Podman so its database stays consistent
            for pattern in entry['paths']:
                for path in lib.expand(self.root, pattern, self.home_rel):
                    self.act(entry['id'], path, entry['action'], entry.get('except', ()))

    def bind_dirs(self):
        for rel in lib.quadlet_bind_dirs(self.home / '.config/containers/systemd'):
            path = self.home / rel
            if path.resolve() == self.home.resolve():
                self.warnings.append('a Quadlet mounts the whole home directory read-write; not emptied')
                continue
            self.act('app-bind-data', path, 'remove-contents')

    def netplan(self):
        """Only the standard 'NetworkManager manages everything' file stays."""
        if not self.entry('network-profiles'):
            return
        spec = self.manifest['netplan_default']
        directory = lib.under(self.root, 'etc/netplan')
        target = lib.under(self.root, spec['path'])
        standard = target.is_file() and not target.is_symlink() and target.read_text() == spec['content']
        for path in sorted(directory.iterdir()) if directory.is_dir() and not directory.is_symlink() else []:
            if path == target and standard:
                continue
            self.act('network-profiles', path, 'remove')
        if directory.is_dir() and not standard:
            self.write_file(target, spec['content'], mode=int(spec.get('mode', '0600'), 8), entry_id='network-profiles')

    def cloud_init(self):
        if not self.entry('cloud-init'):
            return
        etc_cloud = lib.under(self.root, 'etc/cloud')
        if not etc_cloud.is_dir():
            return
        disabled = etc_cloud / 'cloud-init.disabled'
        if disabled.is_symlink() or not disabled.is_file():
            self.write_file(disabled, CLOUD_INIT_DISABLED, entry_id='cloud-init')
        self.act('cloud-init', lib.under(self.root, 'var/lib/cloud'), 'remove-contents')

    def active_swaps(self):
        text = self.proc_swaps
        if text is None and self.system:
            text = Path('/proc/swaps').read_text() if Path('/proc/swaps').exists() else ''
        return [line.split()[0] for line in (text or '').splitlines()[1:] if line.strip()]

    def clear_swap(self):
        """Swap files are kept files whose blocks hold build memory: zero them."""
        if not self.entry('swap-contents'):
            return
        sources = sorted(set(lib.fstab_swaps(self.root)) | set(self.active_swaps()))
        for source in sources:
            path = lib.under(self.root, source)
            if not source.startswith('/') or source.startswith('/dev/') or '=' in source:
                self.warnings.append(f'swap {source} is a device, not a file; capture.py refuses swap partitions')
                continue
            if not lib.inside(self.root, path) or path.is_symlink() or not path.is_file():
                self.warnings.append(f'swap file {source} is missing or not a regular file; not cleared')
                continue
            self.actions.setdefault('swap-contents', []).append(source)
            if self.dry_run:
                continue
            if self.system:
                self.runner.run(['swapoff', source], check=False)
                if source in self.active_swaps():
                    raise lib.Refusal(f'swapoff {source} failed; free memory and run seal again (it resumes).')
            lib.zero_file(path)
            if self.system:
                self.runner.run(['mkswap', source], check=False, capture=True)

    def hostname(self):
        name = self.manifest['placeholder_hostname']
        target = lib.under(self.root, 'etc/hostname')
        if not target.is_file() or target.read_text().strip() != name:
            self.write_file(target, name + '\n')
        hosts = lib.under(self.root, 'etc/hosts')
        if hosts.is_file():
            lines = hosts.read_text().splitlines()
            new = [f'127.0.1.1\t{name}' if line.startswith('127.0.1.1') else line for line in lines]
            if not any(line.startswith('127.0.1.1') for line in lines):
                new.append(f'127.0.1.1\t{name}')
            if new != lines:
                self.write_file(hosts, '\n'.join(new) + '\n')

    def gdm_autologin_off(self):
        conf = lib.under(self.root, 'etc/gdm3/custom.conf')
        if not conf.is_file():
            return
        text = conf.read_text()
        fixed = re.sub(r'^(\s*AutomaticLoginEnable\s*=\s*)\S+', r'\1false', text, flags=re.M | re.I)
        fixed = re.sub(r'^(\s*TimedLoginEnable\s*=\s*)\S+', r'\1false', fixed, flags=re.M | re.I)
        if fixed != text:
            self.write_file(conf, fixed)

    def lock_accounts(self):
        """Lock the service account and every account with a password hash, without a hash."""
        shadow = lib.under(self.root, 'etc/shadow')
        if not shadow.is_file():
            return
        lines = shadow.read_text().splitlines()
        targets = []
        for line in lines:
            fields = line.split(':')
            if len(fields) < 2:
                continue
            if lib.has_password_hash(fields[1]) or (fields[0] == self.user and fields[1] not in ('!', '*', '!*')):
                targets.append(fields[0])
        if targets:
            self.actions.setdefault('password-hashes', []).extend(targets)
        if self.system:
            if not self.dry_run:
                for account in targets:
                    # '!' is a locked account without any hash; first boot sets a new password.
                    self.runner.run(['usermod', '-p', '!', account])
        elif targets:
            changed = []
            for line in lines:
                fields = line.split(':')
                if len(fields) > 1 and fields[0] in targets:
                    fields[1] = '!'
                changed.append(':'.join(fields))
            self.check_inside(shadow)
            if not self.dry_run:
                shadow.write_text('\n'.join(changed) + '\n')
                shadow.chmod(0o640)
        # The tools keep the previous file as a backup; it still holds the hashes.
        for backup in ('etc/shadow-', 'etc/gshadow-'):
            self.act('password-hashes', lib.under(self.root, backup), 'remove')

    def gates(self):
        user_dir = self.home / '.config/systemd/user'
        for unit in self.user_units():
            self.write_file(user_dir / (unit + '.d') / lib.GATE_DROPIN, gate_text('user'), owner_user=True)
        system_dir = lib.under(self.root, 'etc/systemd/system')
        for unit in self.manifest['first_boot_gate']['system_units']:
            self.write_file(system_dir / (unit + '.d') / lib.GATE_DROPIN, gate_text('system'))
        for gate in self.plan['account_gated']:
            if gate['scope'] == 'user':
                self.write_file(user_dir / (gate['unit'] + '.d') / lib.ACCOUNT_DROPIN, account_gate_text('user', gate), owner_user=True)
            else:
                self.write_file(system_dir / (gate['unit'] + '.d') / lib.ACCOUNT_DROPIN, account_gate_text('system', gate))

    def upgrade_hold(self):
        """Unattended upgrades wait for first boot, and needrestart never restarts the first-boot units
        (imagelib UPGRADE_HOLD_TEXT, NEEDRESTART_TEXT; verify.py static and dynamic check both)."""
        system_dir = lib.under(self.root, 'etc/systemd/system')
        for unit in lib.UPGRADE_HOLD_UNITS:
            self.write_file(system_dir / (unit + '.d') / lib.UPGRADE_HOLD_DROPIN, lib.UPGRADE_HOLD_TEXT,
                            entry_id='upgrade-hold')
        self.write_file(lib.under(self.root, lib.NEEDRESTART_CONF), lib.NEEDRESTART_TEXT, entry_id='upgrade-hold')

    def enable_first_boot(self):
        if self.system:
            self.actions.setdefault('enable', []).extend(FIRST_BOOT_UNITS)
            if not self.dry_run:
                self.runner.run(['systemctl', 'enable', *FIRST_BOOT_UNITS])
            return
        for unit in FIRST_BOOT_UNITS:
            source = UNIT_DIR / unit
            wanted = re.findall(r'^WantedBy=(.+)$', source.read_text(), re.M)
            for target in (wanted[0].split() if wanted else []):
                link = lib.under(self.root, f'etc/systemd/system/{target}.wants/{unit}')
                self.check_inside(link)
                self.actions.setdefault('enable', []).append(self.rel(link))
                if not self.dry_run and not lib.exists(link):
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to('/etc/systemd/system/' + unit)

    def ssh_off(self, mode):
        """Delivered devices have no SSH (release setting, decided 2026-12-27).

        Masks ssh.service and ssh.socket in the tree itself, as links to /dev/null,
        also on the build machine: never through systemctl, so the SSH session that
        runs seal keeps working until the power-off. The openssh-server package
        stays installed, so an engineer can turn SSH on for one device later
        (golden-image.md). A local copy of either unit is replaced by the mask.
        """
        if mode != 'off':
            return
        for unit in lib.SSH_UNITS:
            if lib.ssh_masked(self.root, unit):
                continue
            link = lib.under(self.root, 'etc/systemd/system/' + unit)
            self.check_inside(link)
            self.actions.setdefault('ssh-off', []).append(self.rel(link))
            if self.dry_run:
                continue
            link.parent.mkdir(parents=True, exist_ok=True)
            if lib.exists(link):
                lib.remove(link)
            link.symlink_to('/dev/null')

    def kept(self):
        report = {}
        for item in self.manifest['keep']:
            report[item['id']] = all(any(lib.exists(p) for p in lib.expand(self.root, pattern, self.home_rel))
                                     for pattern in item['paths'])
        return report

    def run(self, confirmed=False):
        mode = self.authorize(confirmed)
        ssh = self.ssh_mode()
        image_meta = lib.under(self.root, 'etc/woow-image/image.json')
        image = lib.load_json(image_meta) if image_meta.is_file() else {}
        progress = lib.under(self.root, IN_PROGRESS)
        sealed = lib.under(self.root, lib.SEAL_RECORD)
        if progress.is_file():
            record = lib.load_json(progress)  # resuming: the identities may already be gone
        elif sealed.is_file() and lib.load_json(sealed).get('state') == 'sealed':
            record = lib.load_json(sealed)  # sealing again keeps the original build identity hashes
            record.update({'images': self.image_ids(), 'quadlets': self.quadlet_digests()})
        else:
            record = {'schema_version': lib.SCHEMA, 'state': 'in-progress', 'started_utc': lib.utc_now(),
                      'release': image.get('release'), 'repo_commit': image.get('repo_commit'),
                      'lock_sha256': image.get('lock_sha256'), 'service_user': self.user, 'uid': self.uid,
                      'service_home': '/' + self.home_rel,
                      'build_identity': self.identity_hashes(), 'images': self.image_ids(),
                      'quadlets': self.quadlet_digests(), 'placeholder_hostname': self.manifest['placeholder_hostname'],
                      'canary': self.canary(), 'mcp_path_tokens': self.mcp_path_tokens(),
                      # build.py's INTERNAL-ONLY mark (image.json): capture.py copies it into the image manifest and
                      # prints it, flash prints it again
                      'internal_only': bool(image.get('internal_only')),
                      'internal_only_components': list(image.get('internal_only_components') or []),
                      'internal_only_reason': image.get('internal_only_reason')}
            if record['internal_only']:
                self.warnings.append('INTERNAL-ONLY image: contains ' + ', '.join(record['internal_only_components']) +
                                     ' (never publish it or hand it to customers)')
            if image.get('ci_scope'):
                # build.py --ci-scope: capture.py copies it into the image manifest, and flash refuses the image
                record['ci_scope'] = image['ci_scope']
            if not self.dry_run:
                lib.write_json(progress, record, mode=0o644, root=self.root)
        self.stop_services()
        if not self.dry_run:
            self.podman_secrets_and_volumes()
        self.stop_user_manager()
        self.apply_entries()
        self.bind_dirs()
        self.netplan()
        self.cloud_init()
        self.clear_swap()
        self.hostname()
        self.gdm_autologin_off()
        self.lock_accounts()
        self.gates()
        self.upgrade_hold()
        self.enable_first_boot()
        self.ssh_off(ssh)
        record.update({'state': 'sealed', 'sealed_utc': lib.utc_now(), 'ssh': ssh,
                       'first_boot_gated_user_units': self.user_units(),
                       'first_boot_gated_system_units': self.manifest['first_boot_gate']['system_units'],
                       'account_gated_units': [g['unit'] for g in self.plan['account_gated']],
                       'removed': {k: len(v) for k, v in sorted(self.actions.items())}})
        kept = self.kept()
        if not self.dry_run:
            lib.write_json(sealed, record, mode=0o644, root=self.root)
            for marker in (lib.under(self.root, lib.BUILD_MARKER), progress, lib.under(self.root, lib.CANARY_RECORD)):
                if lib.exists(marker):
                    marker.unlink()
        self.logs()
        if self.system and not self.dry_run:
            self.runner.run(['sync'])
        report = {'schema_version': lib.SCHEMA, 'tool': 'golden-image-seal', 'mode': mode, 'dry_run': self.dry_run,
                  'actions': self.actions if self.dry_run else {k: len(v) for k, v in self.actions.items()},
                  'kept': kept, 'warnings': self.warnings, 'canary_recorded': bool(record.get('canary')),
                  'ssh': ('off: ssh.service and ssh.socket are masked; after the power-off this disk and every '
                          'device made from it start without SSH' if ssh == 'off' else
                          'on: release setting keeps SSH; first boot creates new host keys'),
                  'next': 'power off, boot the live USB, run verify.py static, then capture.py capture'}
        if self.dry_run:
            report['commands'] = [' '.join(c) for c in self.runner.calls]
        return report

    def logs(self):
        if self.system and not self.dry_run:
            # Stop persistent logging so the shutdown after sealing writes to RAM only.
            self.runner.run(['journalctl', '--relinquish-var'], check=False)
            self.runner.run(['systemctl', 'stop', 'rsyslog.service'], check=False)
        base = lib.under(self.root, 'var/log')
        if not base.is_dir():
            return
        # journald keeps a folder per machine named after its machine-id, and one per
        # journal namespace ('<machine-id>.<namespace>'): the build machine's
        # machine-id must not travel as a folder name either.
        journal = base / 'journal'
        if journal.is_dir() and not journal.is_symlink():
            for child in sorted(journal.iterdir()):
                if lib.JOURNAL_MACHINE_FOLDER.match(child.name):
                    self.act('logs', child, 'remove')
        for path in sorted(base.rglob('*'), reverse=True):
            if path.is_symlink() or not path.is_file():
                continue
            if 'journal' in path.relative_to(base).parts or ROTATED.search(path.name):
                self.act('logs', path, 'remove')
            else:
                self.act('logs', path, 'truncate')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default='/', help='/ on the build machine, or a marked test tree')
    parser.add_argument('--user', help='Image service account (default: the one recorded by build.py)')
    parser.add_argument('--home', help='Home of the service account inside a test tree (for example home/woow)')
    parser.add_argument('--dry-run', action='store_true', help='List the actions; change nothing')
    parser.add_argument('--yes-seal-this-build-machine', dest='confirmed', action='store_true')
    parser.add_argument('--poweroff', action='store_true', help='Power off after a successful seal')
    args = parser.parse_args(argv)
    user = args.user
    if not user:
        marker = lib.under(args.root, lib.BUILD_MARKER)
        user = lib.load_json(marker).get('service_user') if marker.is_file() else None
    if not user:
        print('REFUSED: name the service account with --user.', file=sys.stderr)
        return 2
    try:
        sealer = Sealer(args.root, user, home=args.home, dry_run=args.dry_run, uid=None if args.home is None else os.getuid(),
                        gid=None if args.home is None else os.getgid())
        report = sealer.run(confirmed=args.confirmed or args.dry_run or not lib.is_system_root(args.root))
    except (lib.Refusal, KeyError) as error:
        print('REFUSED: ' + str(error), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    if args.poweroff and not args.dry_run and lib.is_system_root(args.root):
        subprocess.run(['systemctl', 'poweroff'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
