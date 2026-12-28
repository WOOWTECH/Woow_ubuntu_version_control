import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import types
import unittest

IMAGE = Path(__file__).resolve().parents[1] / 'image'
spec = importlib.util.spec_from_file_location('golden_first_boot', IMAGE / 'first-boot.py')
fb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fb)
lib = fb.lib

BUILD_ID = '0123456789abcdef0123456789abcdef'
NEW_ID = 'fedcba9876543210fedcba9876543210'
BUILD_KEY = b'AAAAC3NzaBUILDKEY'


class FakeRunner:
    """Simulates the system commands first boot uses, inside the fake root."""

    def __init__(self, root, uid=1000):
        self.root = Path(root)
        self.uid = uid
        self.calls, self.inputs, self.log = [], [], None
        self.new_machine_id = NEW_ID
        self.rustdesk_id = '987654321'
        self.runuser_rc = 0
        self.release_rc = {}
        self.images = ['a' * 64]
        self.keygen = 0
        self.root_source = ''
        self.growpart_rc = 0
        self.visudo_rc = 0
        self.show_rc = 0
        self.mcp_configs = {}  # MCP admin container -> the text of its /data/config.json
        self.seen = []  # (command, what the disk looked like when it ran)

    def sudoers_state(self):
        files = {}
        folder = self.root / 'etc/sudoers.d'
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            files[path.name] = oct(path.stat().st_mode & 0o777)
        return files

    def run(self, args, check=True, input=None, env=None, capture=False, timeout=None, cwd=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        seal = self.root / lib.SEAL_RECORD
        self.seen.append((args[0], {'seal_state': json.loads(seal.read_text()).get('state') if seal.is_file() else None,
                                    'sudoers.d': self.sudoers_state()}))
        if input is not None:
            self.inputs.append((args[0], input))
        out, rc = '', 0
        if args[0] == 'visudo':
            candidate = Path(args[-1])
            self.seen[-1][1].update(candidate=candidate, candidate_text=candidate.read_text(),
                                    candidate_mode=oct(candidate.stat().st_mode & 0o777))
            rc = self.visudo_rc
        elif args[0] == 'systemd-machine-id-setup':
            (self.root / 'etc/machine-id').write_text(self.new_machine_id + '\n')
        elif args[:2] == ['ssh-keygen', '-A']:
            self.keygen += 1
            (self.root / 'etc/ssh').mkdir(parents=True, exist_ok=True)
            (self.root / 'etc/ssh/ssh_host_ed25519_key').write_text('private')
            (self.root / 'etc/ssh/ssh_host_ed25519_key.pub').write_text(f'ssh-ed25519 AAAANEWKEY{self.keygen} root@device\n')
        elif args[:2] == ['rustdesk', '--get-id']:
            out = self.rustdesk_id
        elif args[:2] == ['systemctl', 'show'] and args[2:5] == ['--property', 'LoadState', '--value']:
            # a unit file of the image, or not-found as systemd says for a unit no package installed
            places = ('etc/systemd/system', 'usr/lib/systemd/system', 'lib/systemd/system')
            out = 'loaded' if any((self.root / place / args[5]).is_file() for place in places) else 'not-found'
            rc = self.show_rc
        elif args[:2] == ['systemctl', 'start'] and args[2].startswith('user@'):
            bus = self.root / f'run/user/{self.uid}/bus'
            bus.parent.mkdir(parents=True, exist_ok=True)
            bus.write_text('')
        elif args[0] == 'runuser':
            rc = self.runuser_rc
        elif args[0] == 'findmnt':
            out = self.root_source
        elif args[0] == 'growpart':
            rc = self.growpart_rc
        elif args[:2] == ['podman', 'images']:
            out = '\n'.join('sha256:' + i for i in self.images)
        elif args[:2] == ['podman', 'exec'] and args[3:] == ['cat', lib.MCP_ADMIN_CONFIG]:
            out, rc = (self.mcp_configs[args[2]], 0) if args[2] in self.mcp_configs else ('', 125)
        elif len(args) > 2 and args[1].endswith('woow-release.py'):
            rc = self.release_rc.get(args[2], 0)
        if check and rc:
            raise subprocess.CalledProcessError(rc, args[:2])
        return subprocess.CompletedProcess(args, rc, out, '')

    def count(self, *prefix):
        return sum(1 for c in self.calls if c[:len(prefix)] == list(prefix))


def write(root, rel, text=''):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


class FirstBootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'root'
        self.plan = json.loads((IMAGE / 'first-boot-plan.json').read_text())
        seal = {'state': 'sealed', 'service_user': 'woow', 'uid': 1000, 'placeholder_hostname': 'woow-sealed',
                'images': ['a' * 64], 'first_boot_gated_system_units': ['woowtech-piweb-gateway.service'],
                'build_identity': {'machine_id_sha256': lib.sha256_bytes(BUILD_ID.encode()),
                                   'ssh_host_key_sha256': [lib.sha256_bytes(BUILD_KEY)],
                                   'rustdesk_id_sha256': [lib.sha256_bytes(b'123456789')], 'ipv4_sha256': []}}
        write(self.root, lib.SEAL_RECORD, json.dumps(seal))
        write(self.root, 'etc/woow-image/image.json', json.dumps({'service_user': 'woow', 'release': 'test-release',
                                                                  'tools_dir': '/usr/local/lib/woow-image',
                                                                  'user_repo': '.local/share/woow-image/repo'}))
        write(self.root, 'etc/machine-id', '')
        write(self.root, 'etc/hostname', 'woow-sealed\n')
        write(self.root, 'etc/hosts', '127.0.0.1\tlocalhost\n127.0.1.1\twoow-sealed\n')
        write(self.root, 'etc/shadow', 'woow:!$6$x:0:0:99999:7:::\n')
        write(self.root, 'usr/bin/rustdesk', '')
        (self.root / 'etc/ssh').mkdir(parents=True)
        write(self.root, 'etc/systemd/system/woowtech-piweb-gateway.service.d/' + lib.GATE_DROPIN, '[Unit]\n')
        write(self.root, 'usr/lib/systemd/system/woowtech-piweb-gateway.service', '[Service]\n')
        self.runner = FakeRunner(self.root)

    def boot(self, **kw):
        return fb.FirstBoot(self.root, runner=self.runner, plan=self.plan, home='/srv/woow', uid=1000, gid=1000,
                            sleep=lambda seconds: None, **kw)

    def test_run_gives_the_device_its_own_identities_and_finishes(self):
        self.boot().run()
        r = self.root
        self.assertTrue((r / lib.FIRST_BOOT_DONE).is_file())
        self.assertEqual((r / 'etc/machine-id').read_text().strip(), NEW_ID)
        self.assertEqual((r / 'etc/hostname').read_text().strip(), 'woow-' + NEW_ID[:6])
        self.assertIn('127.0.1.1\twoow-' + NEW_ID[:6], (r / 'etc/hosts').read_text())
        # no SSH on delivered devices (release setting, the default): no host keys are made
        self.assertEqual(list((r / 'etc/ssh').glob('ssh_host_*')), [])
        self.assertEqual(self.runner.keygen, 0)
        handover = json.loads((r / fb.HANDOVER / 'device-handover.json').read_text())
        password = handover['initial_password']
        self.assertTrue(password and handover['rustdesk_id'] == '987654321' and handover['rustdesk_password'])
        self.assertEqual((r / fb.HANDOVER / 'device-handover.json').stat().st_mode & 0o077, 0)
        # the account password travels only on stdin
        self.assertIn(('chpasswd', f'woow:{password}\n'), self.runner.inputs)
        self.assertFalse(any(password in ' '.join(c) for c in self.runner.calls))
        self.assertEqual(self.runner.count('chage', '-d', '0', 'woow'), 1)
        self.assertIn(password, (r / fb.GDM_BANNER).read_text())
        self.assertEqual((r / fb.GDM_BANNER).stat().st_mode & 0o777, 0o600)
        # gdm must be able to read the compiled database although root phases use umask 077
        self.assertIn(['sh', '-c', 'umask 022 && exec dconf update'], self.runner.calls)
        self.assertEqual(self.runner.count('dconf', 'update'), 0)
        self.assertFalse((r / fb.SUDOERS).exists())
        self.assertFalse((r / 'etc/systemd/system/woowtech-piweb-gateway.service.d' / lib.GATE_DROPIN).exists())
        self.assertEqual(self.runner.count('runuser', '-u', 'woow'), 1)
        self.assertEqual(self.runner.count('systemctl', 'start', '--no-block', 'woowtech-piweb-gateway.service'), 1)
        self.assertTrue(self.runner.count('systemctl', 'disable'))

    def test_only_gated_system_units_the_image_installs_are_started(self):
        units = ['woowtech-piweb-gateway.service', 'cockpit-apporo-pi-local.service', 'cockpit-apporo-pi-public.service']
        record = json.loads((self.root / lib.SEAL_RECORD).read_text())
        record['first_boot_gated_system_units'] = units
        write(self.root, lib.SEAL_RECORD, json.dumps(record))
        for unit in units:
            write(self.root, f'etc/systemd/system/{unit}.d/' + lib.GATE_DROPIN, '[Unit]\n')
        # an account gate drop-in alone (seal.py writes one for every account-gated unit) is no unit file
        write(self.root, 'etc/systemd/system/cockpit-apporo-pi-public.service.d/10-woow-account-gate.conf', '[Unit]\n')
        self.boot().run()
        starts = [c for c in self.runner.calls if c[:2] == ['systemctl', 'start'] and not c[-1].startswith('user@')]
        self.assertEqual(starts, [['systemctl', 'start', '--no-block', 'woowtech-piweb-gateway.service']])
        for unit in units:  # every first-boot gate is removed, installed or not
            self.assertFalse((self.root / f'etc/systemd/system/{unit}.d' / lib.GATE_DROPIN).exists())
        step = json.loads((self.root / lib.SYSTEM_STATE / 'first-boot/open-system-gates.json').read_text())
        self.assertEqual(step['started'], ['woowtech-piweb-gateway.service'])
        self.assertEqual(step['not_installed'], ['cockpit-apporo-pi-local.service', 'cockpit-apporo-pi-public.service'])
        # no gated unit installed: nothing to start
        runner = FakeRunner(self.root)
        boot = fb.FirstBoot(self.root, runner=runner, plan=self.plan, home='/srv/woow', uid=1000, gid=1000,
                            sleep=lambda seconds: None)
        (self.root / 'usr/lib/systemd/system/woowtech-piweb-gateway.service').unlink()
        self.assertEqual(boot.open_system_gates(), {'started': [], 'not_installed': units})
        self.assertEqual(runner.count('systemctl', 'start'), 0)
        # when systemctl cannot say, the unit is asked to start as before
        runner.show_rc = 1
        self.assertEqual(boot.open_system_gates()['started'], units)
        self.assertEqual(runner.count('systemctl', 'start', '--no-block'), 1)

    def test_identity_marks_the_seal_record_booted_before_anything_else(self):
        self.boot().identity()
        record = json.loads((self.root / lib.SEAL_RECORD).read_text())
        self.assertEqual(record['state'], 'booted')
        self.assertTrue(record['booted_utc'])
        self.assertEqual(record['service_user'], 'woow')  # the rest of the record is kept
        # readable by the service account (its user phase checks the state)
        self.assertEqual((self.root / lib.SEAL_RECORD).stat().st_mode & 0o777, 0o644)
        # every command, the first one included, ran after the record said 'booted'
        self.assertTrue(self.runner.seen)
        self.assertEqual({seen['seal_state'] for _, seen in self.runner.seen}, {'booted'})
        self.assertEqual(self.runner.seen[0][0], 'systemd-machine-id-setup')
        self.assertEqual(self.boot().status()['seal_state'], 'booted')

    def test_a_resumed_first_boot_accepts_the_booted_record(self):
        self.runner.runuser_rc = 1
        with self.assertRaises(fb.Failure):
            self.boot().run()
        self.assertEqual(json.loads((self.root / lib.SEAL_RECORD).read_text())['state'], 'booted')
        self.runner.runuser_rc = 0
        results = self.boot().run()
        self.assertEqual(results['booted'], 'done')
        self.assertTrue((self.root / lib.FIRST_BOOT_DONE).is_file())

    def test_temporary_sudo_is_checked_before_it_is_installed(self):
        self.boot().run()
        visudo = [seen for command, seen in self.runner.seen if command == 'visudo']
        self.assertEqual(len(visudo), 1)
        seen = visudo[0]
        # checked in a private temporary file outside /etc/sudoers.d, while nothing was installed
        self.assertNotIn(self.root / 'etc/sudoers.d', seen['candidate'].parents)
        self.assertEqual(seen['sudoers.d'], {})
        self.assertIn('woow ALL=(ALL) NOPASSWD: ALL', seen['candidate_text'])
        self.assertEqual(seen['candidate_mode'], '0o440')
        self.assertFalse(lib.exists(seen['candidate']))  # the temporary copy is gone
        self.assertFalse(lib.exists(seen['candidate'].parent))
        # while the user phase ran, only the checked rule was there, with mode 0440
        runuser = [seen for command, seen in self.runner.seen if command == 'runuser']
        self.assertEqual(runuser[0]['sudoers.d'], {'woow-first-boot': '0o440'})
        self.assertFalse((self.root / fb.SUDOERS).exists())
        self.assertFalse((self.root / fb.SUDOERS_STAGED).exists())

    def test_a_rule_visudo_rejects_is_never_installed(self):
        self.runner.visudo_rc = 1
        with self.assertRaises(fb.Failure):
            self.boot().run()
        self.assertEqual(self.runner.count('runuser'), 0)
        self.assertFalse((self.root / fb.SUDOERS).exists())
        self.assertFalse((self.root / fb.SUDOERS_STAGED).exists())
        self.assertEqual(self.runner.sudoers_state(), {})
        self.assertEqual([p.name for p in (self.root / lib.SYSTEM_STATE).iterdir() if p.name.startswith('sudoers-check-')], [])

    def test_second_run_is_a_no_op(self):
        self.boot().run()
        calls = len(self.runner.calls)
        self.assertEqual(self.boot().run(), {'skipped': 'first boot already done'})
        self.assertEqual(self.boot().identity(), {'skipped': 'first boot already done'})
        self.assertEqual(len(self.runner.calls), calls)

    def test_failed_user_phase_resumes_without_new_identities(self):
        self.runner.runuser_rc = 1
        with self.assertRaises(fb.Failure):
            self.boot().run()
        self.assertFalse((self.root / lib.FIRST_BOOT_DONE).exists())
        self.assertFalse((self.root / lib.FIRST_BOOT_RUNNING).exists())
        self.assertFalse((self.root / fb.SUDOERS).exists())
        first_password = json.loads((self.root / fb.HANDOVER / 'device-handover.json').read_text())['initial_password']
        self.runner.runuser_rc = 0
        self.boot().run()
        self.assertTrue((self.root / lib.FIRST_BOOT_DONE).is_file())
        self.assertEqual(self.runner.count('systemd-machine-id-setup'), 1)
        self.assertEqual(self.runner.count('chpasswd'), 1)
        self.assertEqual(self.runner.keygen, 0)  # SSH is off: no host keys, before or after the resume
        self.assertEqual(json.loads((self.root / fb.HANDOVER / 'device-handover.json').read_text())['initial_password'], first_password)

    def test_refuses_a_disk_that_is_not_a_sealed_image(self):
        seal_path = self.root / lib.SEAL_RECORD
        sealed = seal_path.read_text()
        for change in ('in-progress', 'missing', lib.BUILD_MARKER, lib.SEAL_IN_PROGRESS):
            seal_path.write_text(sealed)
            for marker in (lib.BUILD_MARKER, lib.SEAL_IN_PROGRESS):
                if lib.exists(self.root / marker):
                    (self.root / marker).unlink()
            if change == 'in-progress':
                seal_path.write_text(json.dumps(dict(json.loads(sealed), state='in-progress')))
            elif change == 'missing':
                seal_path.unlink()
            else:
                write(self.root, change, '{}')
            for phase in ('identity', 'run'):
                with self.assertRaises(lib.Refusal, msg=change):
                    getattr(self.boot(), phase)()
        self.assertEqual(self.runner.calls, [])
        self.assertEqual((self.root / 'etc/machine-id').read_text(), '')

    def fake_disk(self, disk_sectors, start=1050624, size=1000000):
        part = self.root / 'sys/devices/pci0/nvme0n1/nvme0n1p2'
        part.mkdir(parents=True, exist_ok=True)
        write(part, 'partition', '2\n')
        write(part, 'start', f'{start}\n')
        write(part, 'size', f'{size}\n')
        write(part.parent, 'size', f'{disk_sectors}\n')
        link = self.root / 'sys/class/block/nvme0n1p2'
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.is_symlink():
            link.symlink_to('../../devices/pci0/nvme0n1/nvme0n1p2')
        self.runner.root_source = '/dev/nvme0n1p2\n'

    def test_grows_the_root_onto_a_larger_disk(self):
        self.fake_disk(20000000)
        self.boot().identity()
        self.assertEqual(self.runner.count('sgdisk', '-e', '/dev/nvme0n1'), 1)
        self.assertEqual(self.runner.count('growpart', '/dev/nvme0n1', '2'), 1)
        self.assertEqual(self.runner.count('resize2fs', '/dev/nvme0n1p2'), 1)
        marker = json.loads((self.root / lib.SYSTEM_STATE / 'first-boot/grow-root.json').read_text())
        self.assertTrue(marker['grown'])

    def test_same_size_disk_is_left_alone_and_growth_failures_are_not_fatal(self):
        self.fake_disk(1050624 + 1000000 + 2048)
        self.boot().identity()
        self.assertEqual(self.runner.count('growpart'), 0)
        self.assertEqual(self.runner.count('sgdisk'), 0)
        self.forget_identity_steps()
        self.fake_disk(20000000)
        self.runner.growpart_rc = 2
        results = self.boot().identity()
        self.assertEqual(results['service-account'], 'ran')
        marker = json.loads((self.root / lib.SYSTEM_STATE / 'first-boot/grow-root.json').read_text())
        self.assertFalse(marker['grown'])
        self.assertIn('growpart exit 2', marker['problems'])
        self.assertEqual(self.runner.count('resize2fs'), 0)

    def forget_identity_steps(self):
        (self.root / lib.SYSTEM_STATE / 'first-boot/grow-root.json').unlink()
        for step in ('ssh-host-keys', 'snakeoil', 'hostname', 'service-account'):
            marker = self.root / lib.SYSTEM_STATE / f'first-boot/{step}.json'
            if marker.exists():
                marker.unlink()

    def test_build_machine_identity_is_never_accepted(self):
        (self.root / 'etc/machine-id').write_text(BUILD_ID + '\n')
        self.runner.new_machine_id = BUILD_ID
        with self.assertRaises(fb.Failure):
            self.boot().identity()

    def test_build_ssh_keys_are_replaced(self):
        self.set_ssh('on')  # only a release that keeps SSH makes host keys
        write(self.root, 'etc/ssh/ssh_host_ed25519_key', 'old private')
        write(self.root, 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 ' + BUILD_KEY.decode() + ' build\n')
        self.boot().identity()
        self.assertEqual(self.runner.keygen, 1)
        self.assertNotIn(BUILD_KEY.decode(), (self.root / 'etc/ssh/ssh_host_ed25519_key.pub').read_text())

    def set_ssh(self, value):
        path = self.root / lib.SEAL_RECORD
        path.write_text(json.dumps(dict(json.loads(path.read_text()), ssh=value)))

    def test_ssh_off_first_boot_creates_no_host_keys_and_never_unmasks(self):
        # seal.py masked both units in the image (links to /dev/null)
        units = self.root / 'etc/systemd/system'
        for unit in ('ssh.service', 'ssh.socket'):
            os.symlink('/dev/null', units / unit)
        for seal_value in (None, 'off'):
            if seal_value:
                self.set_ssh(seal_value)
            results = self.boot().identity()
            self.assertEqual(results['ssh'], 'off')
            self.assertNotIn('ssh-host-keys', results)
            self.assertFalse((self.root / lib.FIRST_BOOT_STEPS / 'ssh-host-keys.json').exists())
            for step in ('machine-id', 'hostname', 'service-account'):
                marker = self.root / lib.SYSTEM_STATE / f'first-boot/{step}.json'
                if marker.exists():
                    marker.unlink()
            self.set_seal_state('sealed')
        self.boot().run()
        self.assertTrue((self.root / lib.FIRST_BOOT_DONE).is_file())
        self.assertEqual(list((self.root / 'etc/ssh').glob('ssh_host_*')), [])
        self.assertEqual(self.runner.keygen, 0)
        for unit in ('ssh.service', 'ssh.socket'):
            self.assertEqual(os.readlink(units / unit), '/dev/null', unit)
        touched = [c for c in self.runner.calls if any('ssh' in a or 'unmask' in a for a in c)]
        self.assertEqual(touched, [])
        # the first-boot code never builds an unmask command at all
        source = (IMAGE / 'first-boot.py').read_text()
        self.assertNotIn("'unmask'", source)
        self.assertNotIn('"unmask"', source)

    def test_a_release_that_keeps_ssh_gets_new_host_keys(self):
        self.set_ssh('on')
        results = self.boot().identity()
        self.assertEqual(results['ssh-host-keys'], 'ran')
        self.assertEqual(self.runner.keygen, 1)
        self.assertTrue((self.root / 'etc/ssh/ssh_host_ed25519_key.pub').is_file())
        # the plan's setting counts when the seal record names none
        path = self.root / lib.SEAL_RECORD
        record = json.loads(path.read_text())
        record.pop('ssh')
        record['state'] = 'sealed'
        path.write_text(json.dumps(record))
        plan = dict(self.plan, ssh={'delivered_devices': 'on'})
        self.assertEqual(lib.ssh_setting(plan, record), 'on')
        self.assertEqual(lib.ssh_setting(self.plan, record), 'off')

    def test_each_device_gets_its_own_rustdesk_password_kept_only_in_the_handover(self):
        self.boot().run()
        [command] = [c for c in self.runner.calls if c[:2] == ['rustdesk', '--password']]
        password = command[2]
        handover = self.root / fb.HANDOVER / 'device-handover.json'
        self.assertEqual(json.loads(handover.read_text())['rustdesk_password'], password)
        self.assertGreaterEqual(len(password), 16)
        holders = [p for p in self.root.rglob('*') if p.is_file() and password in p.read_text(errors='ignore')]
        self.assertEqual(holders, [handover])  # nowhere else on the disk
        self.assertNotEqual(fb.new_password(), fb.new_password())  # random per device, never derived

    def test_cloned_rustdesk_id_is_refused(self):
        self.runner.rustdesk_id = '123456789'
        with self.assertRaises(fb.Failure):
            self.boot().run()

    def release(self):
        state = Path(self.tmp.name) / 'state'

        def save_json(path, data):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(json.dumps(data))

        return types.SimpleNamespace(STATE=state, RELEASE='test-release', save_json=save_json,
                                     device_address=lambda requested=None: '198.51.100.20')

    def user_boot(self, release):
        home = self.root / 'srv/woow'
        write(home, '.config/systemd/user/app.service.d/' + lib.GATE_DROPIN, '[Unit]\n')
        self.set_seal_state('booted')  # the identity phase ran first
        return self.boot(release_loader=lambda repo: release)

    def set_seal_state(self, state):
        path = self.root / lib.SEAL_RECORD
        path.write_text(json.dumps(dict(json.loads(path.read_text()), state=state)))

    def test_user_phase_regenerates_secrets_with_release_actions_and_opens_gates(self):
        release = self.release()
        self.user_boot(release).user_phase()
        home = self.root / 'srv/woow'
        device = json.loads((release.STATE / 'device.json').read_text())
        self.assertEqual(device['address'], '198.51.100.20')
        actions = [c[2:] for c in self.runner.calls if len(c) > 2 and c[1].endswith('woow-release.py')]
        self.assertEqual(actions, [['apps', '--address', '198.51.100.20'], ['office', '--address', '198.51.100.20'],
                                   ['native'], ['cockpit', '--address', '198.51.100.20'], ['mcp'], ['local-links'],
                                   ['backup-catalog'], ['components']])
        # the builtin step after the components: this image has no MCP edge
        tokens = json.loads((home / lib.USER_STEPS / 'mcp-edge-tokens.json').read_text())
        self.assertEqual((tokens['edge'], tokens['products']), ('not-installed', {}))
        self.assertFalse((home / '.config/systemd/user/app.service.d' / lib.GATE_DROPIN).exists())
        self.assertTrue((home / '.config/systemd/user/headscale-ngrok.service.d' / lib.ACCOUNT_DROPIN).is_file())
        self.assertTrue((home / lib.USER_DONE).is_file())
        self.assertFalse((home / lib.USER_RUNNING).exists())
        self.assertEqual(self.runner.count('systemctl', '--user', 'start', 'default.target'), 1)
        for log in (home / lib.USER_STATE / 'logs').iterdir():
            self.assertEqual(log.stat().st_mode & 0o077, 0)
        calls = len(self.runner.calls)
        self.assertEqual(self.user_boot(release).user_phase(), {'skipped': 'user phase already done'})
        self.assertEqual(len(self.runner.calls), calls)

    def test_plan_entry_options_reach_the_release_installer(self):
        # a CI-scoped image (build.py --ci-scope stage2) names its packages in the plan: --apps ...
        release = self.release()
        steps = [s for s in self.plan['user_steps'] if s.get('builtin') or s.get('release_action') in ('apps', 'native')]
        steps = [dict(s, args=['--apps', 'emqx', 'n8n']) if s.get('release_action') == 'apps' else s for s in steps]
        self.plan = dict(self.plan, user_steps=steps)
        self.user_boot(release).user_phase()
        actions = [c[2:] for c in self.runner.calls if len(c) > 2 and c[1].endswith('woow-release.py')]
        self.assertEqual(actions, [['apps', '--address', '198.51.100.20', '--apps', 'emqx', 'n8n'], ['native']])

    def edge_device(self, salt='5' * 32, build_tokens=()):
        """A device whose image has the MCP edge and two MCP admins; the seal record carries the build fingerprints."""
        home = self.root / 'srv/woow'
        qdir = home / '.config/containers/systemd'
        write(qdir, lib.MCP_EDGE_UNIT, '[Container]\nContainerName=woow-mcp-edge\n')
        for product in ('emqx', 'n8n'):
            write(qdir, f'{product}-mcp-admin.container', f'[Container]\nContainerName={product}-mcp-admin\n')
        path = self.root / lib.SEAL_RECORD
        record = {'salt': salt, 'build_fingerprints': {f'build-{n}': lib.token_fingerprint(salt, token)
                                                       for n, token in enumerate(build_tokens)}}
        path.write_text(json.dumps(dict(json.loads(path.read_text()), state='booted', mcp_path_tokens=record)))
        return self.boot()

    def test_mcp_edge_tokens_are_the_devices_own_and_recorded_without_values(self):
        boot = self.edge_device(build_tokens=('b' * 64,))
        self.runner.mcp_configs = {'emqx-mcp-admin': json.dumps({'mcp_auth_token': 'e' * 64, 'admin_password': 'p'}),
                                   'n8n-mcp-admin': json.dumps({'mcp_auth_token': '', 'mcp_auth_revoked': True})}
        result = boot.mcp_edge_tokens()
        self.assertEqual(result['edge'], 'installed')
        self.assertEqual(result['products']['emqx-mcp-admin'],
                         {'state': 'present', 'fingerprint': lib.token_fingerprint('5' * 32, 'e' * 64), 'build_value': False})
        self.assertEqual(result['products']['n8n-mcp-admin'], {'state': 'revoked'})
        self.assertEqual(result['missing'], [])
        self.assertNotIn('e' * 64, json.dumps(result))
        self.assertNotIn('"p"', json.dumps(result))
        # a token of the build machine stops first boot: that product kept the build machine's volume
        self.runner.mcp_configs['n8n-mcp-admin'] = json.dumps({'mcp_auth_token': 'b' * 64})
        with self.assertRaises(fb.Failure) as cloned:
            boot.mcp_edge_tokens()
        self.assertIn('n8n-mcp-admin is the build machine', str(cloned.exception))
        self.assertNotIn('b' * 64, str(cloned.exception))

    def test_mcp_edge_tokens_wait_for_the_first_start_and_record_one_still_missing(self):
        clock = iter(range(0, 10000, 100))
        boot = self.edge_device()
        boot.monotonic = lambda: next(clock)
        boot.plan = dict(boot.plan, mcp_token_wait_seconds=600)
        later = iter([''] * 3 + [json.dumps({'mcp_auth_token': 'c' * 64})])
        real_run = self.runner.run

        def run(args, **kw):  # emqx issues its token at its third look; n8n never answers
            if [str(a) for a in args][:3] == ['podman', 'exec', 'emqx-mcp-admin']:
                self.runner.mcp_configs['emqx-mcp-admin'] = next(later, json.dumps({'mcp_auth_token': 'c' * 64}))
            return real_run(args, **kw)
        self.runner.run = run
        result = boot.mcp_edge_tokens()
        self.assertEqual(result['products']['emqx-mcp-admin']['state'], 'present')
        self.assertEqual(result['products']['n8n-mcp-admin'], {'state': 'missing'})
        self.assertEqual(result['missing'], ['n8n-mcp-admin'])
        self.assertGreaterEqual(self.runner.count('podman', 'exec', 'emqx-mcp-admin'), 4)

    def test_an_unknown_builtin_step_stops_the_user_phase(self):
        release = self.release()
        self.plan = dict(self.plan, user_steps=[*self.plan['user_steps'], {'id': 'x', 'builtin': 'something-new'}])
        with self.assertRaises(fb.Failure) as failed:
            self.user_boot(release).user_phase()
        self.assertIn("unknown builtin first-boot step 'something-new'", str(failed.exception))

    def test_failed_release_step_resumes_at_that_step(self):
        release = self.release()
        self.runner.release_rc = {'office': 1}
        with self.assertRaises(fb.Failure):
            self.user_boot(release).user_phase()
        home = self.root / 'srv/woow'
        self.assertFalse((home / lib.USER_DONE).exists())
        self.assertFalse((home / lib.USER_RUNNING).exists())
        self.runner.release_rc = {}
        self.user_boot(release).user_phase()
        ran = [c[2] for c in self.runner.calls if len(c) > 2 and c[1].endswith('woow-release.py')]
        self.assertEqual(ran.count('apps'), 1)
        self.assertEqual(ran.count('office'), 2)
        self.assertTrue((home / lib.USER_DONE).is_file())

    def test_user_phase_refuses_unless_the_identity_phase_marked_the_disk_booted(self):
        release = self.release()
        loaded = []
        home = self.root / 'srv/woow'
        sealed = (self.root / lib.SEAL_RECORD).read_text()
        cases = {'sealed (identity phase not started)': lambda: self.set_seal_state('sealed'),
                 'in-progress': lambda: self.set_seal_state('in-progress'),
                 'no seal record': lambda: (self.root / lib.SEAL_RECORD).unlink(),
                 'build machine': lambda: (self.set_seal_state('booted'), write(self.root, lib.BUILD_MARKER, '{}')),
                 'seal running': lambda: (self.set_seal_state('booted'), write(self.root, lib.SEAL_IN_PROGRESS, '{}'))}
        for name, change in cases.items():
            (self.root / lib.SEAL_RECORD).write_text(sealed)
            for marker in (lib.BUILD_MARKER, lib.SEAL_IN_PROGRESS):
                if lib.exists(self.root / marker):
                    (self.root / marker).unlink()
            change()
            boot = self.boot(release_loader=lambda repo: loaded.append(repo) or release)
            with self.assertRaises(lib.Refusal, msg=name):
                boot.user_phase()
        self.assertEqual(loaded, [])
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(lib.exists(home))  # nothing written for the service account
        self.assertFalse(lib.exists(release.STATE))

    def test_refusals_name_the_actual_seal_state(self):
        release = self.release()
        sealed = (self.root / lib.SEAL_RECORD).read_text()

        def refusal(phase, state):
            (self.root / lib.SEAL_RECORD).write_text(sealed)
            if state is None:
                (self.root / lib.SEAL_RECORD).unlink()
            else:
                self.set_seal_state(state)
            with self.assertRaises(lib.Refusal) as refused:
                getattr(self.boot(release_loader=lambda repo: release), phase)()
            return str(refused.exception)

        for phase in ('user_phase', 'identity', 'run'):
            message = refusal(phase, 'in-progress')
            self.assertIn("says 'in-progress'", message, phase)
            self.assertIn('seal.py did not finish', message, phase)
            self.assertNotIn('no sealed golden-image record', message, phase)
            self.assertNotIn('no golden-image seal record', message, phase)
            self.assertIn("says 'Sealed'", refusal(phase, 'Sealed'), phase)
            self.assertIn('(/etc/woow-image/seal.json)', message, phase)  # the path on the device
            self.assertIn('no golden-image seal record', refusal(phase, None), phase)
        self.assertIn("not 'booted'", refusal('user_phase', 'in-progress'))
        self.assertIn("not 'sealed' or 'booted'", refusal('identity', 'in-progress'))
        self.assertIn("still says 'sealed'", refusal('user_phase', 'sealed'))
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(lib.exists(self.root / 'srv/woow'))

    def test_pulled_image_stops_before_any_service_starts_and_can_be_accepted(self):
        self.runner.images = ['a' * 64, 'b' * 64]
        release = self.release()
        with self.assertRaises(fb.Failure) as failed:
            self.user_boot(release).user_phase()
        self.assertIn(lib.ALLOW_NEW_IMAGES, str(failed.exception))
        home = self.root / 'srv/woow'
        self.assertFalse((home / lib.USER_DONE).exists())
        self.assertEqual(self.runner.count('systemctl', '--user', 'start', 'default.target'), 0)
        self.assertTrue((home / '.config/systemd/user/app.service.d' / lib.GATE_DROPIN).exists())
        # the way out named in the message: accept the images as root, then start again
        write(self.root, lib.ALLOW_NEW_IMAGES, '')
        self.user_boot(release).user_phase()
        done = json.loads((home / lib.USER_DONE).read_text())
        self.assertEqual(done['new_images_accepted'], ['b' * 64])
        self.assertFalse(done['images_unchanged'])
        self.assertEqual(self.runner.count('systemctl', '--user', 'start', 'default.target'), 1)

    def test_login_check_hides_the_initial_password_only_after_it_changed(self):
        self.boot().run()
        self.assertEqual(self.boot().login_check()['banner'], 'kept until the initial password is changed')
        self.assertTrue((self.root / fb.GDM_BANNER).exists())
        (self.root / 'etc/shadow').write_text('woow:$6$new:19500:0:99999:7:::\n')
        self.assertEqual(self.boot().login_check()['banner'], 'removed')
        self.assertFalse((self.root / fb.GDM_BANNER).exists())
        handover = json.loads((self.root / fb.HANDOVER / 'device-handover.json').read_text())
        self.assertIsNone(handover['initial_password'])

    def test_login_check_restores_the_vendor_pam_file_once_the_password_changed(self):
        # build.py's local /etc/pam.d/systemd-user lets the service account's user manager start while the
        # initial password must change (login option A). Afterwards pam_unix passes without it, and the
        # vendor file (with its later updates and any new common-account module) applies again.
        vendor = ('@include common-account\nsession optional pam_systemd.so\n')
        write(self.root, lib.PAM_SYSTEMD_USER_VENDOR, vendor)
        local = self.root / lib.PAM_SYSTEMD_USER
        write(self.root, lib.PAM_SYSTEMD_USER, lib.user_manager_pam(vendor, 'woow'))
        self.boot().run()
        result = self.boot().login_check()
        self.assertEqual(result['user_manager_pam'], 'kept until the initial password is changed')
        self.assertTrue(local.is_file())
        self.assertNotIn(['systemctl', 'disable', 'woow-first-login-check.timer'], self.runner.calls)
        (self.root / 'etc/shadow').write_text('woow:$6$new:19500:0:99999:7:::\n')
        result = self.boot().login_check()
        self.assertEqual((result['user_manager_pam'], result['banner']), ('removed', 'removed'))
        self.assertFalse(lib.exists(local))
        self.assertTrue((self.root / lib.PAM_SYSTEMD_USER_VENDOR).is_file())
        self.assertIn(['systemctl', 'disable', 'woow-first-login-check.timer'], self.runner.calls)
        # without a banner (show_on_login_screen off) the file still goes; a file of anybody else stays,
        # and so does build.py's file while the vendor file is missing (PAM would fall back to 'other')
        for text, vendor_present, expected in ((lib.user_manager_pam(vendor, 'woow') + '# edited\n', True,
                                                'removed (it differed from the vendor file rendering)'),
                                               ('account required pam_permit.so\n', True, 'kept: not written by build.py'),
                                               (lib.user_manager_pam(vendor, 'woow'), False,
                                                'kept: /usr/lib/pam.d/systemd-user is missing')):
            write(self.root, lib.PAM_SYSTEMD_USER, text)
            if not vendor_present:
                (self.root / lib.PAM_SYSTEMD_USER_VENDOR).unlink()
            result = self.boot().login_check()
            self.assertEqual((result['user_manager_pam'], result['banner']), (expected, 'not shown'))
            self.assertEqual(lib.exists(local), not expected.startswith('removed'), expected)
        # the unit runs while either the banner marker or the local PAM file is there
        unit = (IMAGE / 'systemd/woow-first-login-check.service').read_text()
        self.assertIn('ConditionPathExists=|/var/lib/woow-image/handover/initial-password-shown\n', unit)
        self.assertIn('ConditionPathExists=|/' + lib.PAM_SYSTEMD_USER + '\n', unit)

    def test_first_boot_on_the_build_machine_names_the_build_machine(self):
        # checklist F11: before sealing the build machine has no seal record either; the refusal says why
        (self.root / lib.SEAL_RECORD).unlink()
        write(self.root, lib.BUILD_MARKER, '{}')
        with self.assertRaises(lib.Refusal) as refused:
            self.boot().identity()
        self.assertIn('this is the build machine, not a flashed device', str(refused.exception))
        self.assertEqual(self.runner.calls, [])

    def test_system_phases_require_root(self):
        if os.geteuid() == 0:
            self.skipTest('running as root')
        self.assertEqual(fb.main(['identity']), 2)
        self.assertEqual(fb.main(['run']), 2)


if __name__ == '__main__':
    unittest.main()
