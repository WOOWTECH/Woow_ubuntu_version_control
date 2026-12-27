import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

IMAGE = Path(__file__).resolve().parents[1] / 'image'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, IMAGE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


seal = load('golden_seal', 'seal.py')
verify = load('golden_verify', 'verify.py')
lib = seal.lib

BUILD_ID = '0123456789abcdef0123456789abcdef'
NEEDLE = 'WOOW-SEAL-CANARY-' + '0123456789abcdef' * 2
STANDARD_NETPLAN = ('# Let NetworkManager manage all devices on this system\nnetwork:\n  version: 2\n'
                    '  renderer: NetworkManager\n')
# Assembled at run time so secret scanners do not mistake this fake key for a real one.
FAKE_KEY = '-----BEGIN OPENSSH ' + 'PRIVATE KEY-----\nAAAA\n-----END OPENSSH ' + 'PRIVATE KEY-----\n'


def write(root, rel, text='', mode=None):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mode is not None:
        path.chmod(mode)
    return path


def build_tree(root):
    """A small build machine: identities, logins, app secrets and data, images and units."""
    write(root, lib.TEST_ROOT_MARKER)
    write(root, 'etc/machine-id', BUILD_ID + '\n')
    write(root, 'etc/hostname', 'build-box\n')
    write(root, 'etc/hosts', '127.0.0.1\tlocalhost\n127.0.1.1\tbuild-box\n')
    write(root, 'etc/shadow', 'root:*:19000:0:99999:7:::\nwoow:$6$salt$hash:19000:0:99999:7:::\n'
                              'helper:!$6$old$lockedhash:19000:0:99999:7:::\n')
    write(root, 'etc/shadow-', 'root:*:19000:0:99999:7:::\nwoow:$6$older$hash:19000:0:99999:7:::\n')
    write(root, 'etc/gshadow', 'sudo:*::woow\n')
    write(root, 'etc/fstab', 'UUID=abc / ext4 defaults 0 1\n/swap.img none swap sw 0 0\n')
    (Path(root) / 'swap.img').write_bytes(b'SWAPHEADER' + b'build memory page ' * 1000)
    write(root, 'etc/netplan/01-network-manager-all.yaml', STANDARD_NETPLAN, mode=0o644)
    write(root, 'etc/netplan/50-cloud-init.yaml', 'network:\n  version: 2\n  ethernets: {}\n', mode=0o600)
    write(root, 'etc/netplan/90-NM-1d2c.yaml', 'network:\n  version: 2\n  wifis:\n    NM-1d2c:\n'
                                              '      access-points:\n        office: {}\n', mode=0o600)
    write(root, 'etc/cloud/cloud.cfg', 'users: [default]\n')
    write(root, 'var/lib/cloud/instance/user-data.txt', 'installer account\n')
    write(root, lib.CANARY_RECORD, json.dumps({'needle_reversed': NEEDLE[::-1], 'planted_utc': 'x', 'locations': ['test']}))
    write(root, 'var/tmp/woow-image-canary', NEEDLE + '\n')
    write(root, 'etc/ssh/ssh_host_ed25519_key', FAKE_KEY)
    write(root, 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 AAAAC3NzaBUILDKEY build\n')
    write(root, 'etc/ssh/sshd_config', 'PasswordAuthentication yes\n')
    write(root, 'etc/sudoers.d/woow-image-build', 'woow ALL=(ALL) NOPASSWD: ALL\n')
    write(root, 'etc/gdm3/custom.conf', '[daemon]\nAutomaticLoginEnable=true\nAutomaticLogin=woow\n')
    write(root, 'etc/woow-image/image.json', json.dumps({'release': 'test-release', 'repo_commit': 'c' * 40, 'lock_sha256': 'd' * 64}))
    write(root, 'etc/systemd/system/woowtech-piweb-gateway.service', '[Service]\nExecStart=/bin/true\n')
    # what build.py install-first-boot puts on the build machine
    for unit in ('woow-first-boot-identity.service', 'woow-first-boot.service', 'woow-first-login-check.timer'):
        write(root, 'etc/systemd/system/' + unit, (IMAGE / 'systemd' / unit).read_text())
    write(root, 'usr/local/lib/woow-image/first-boot.py', '# installed copy\n')
    write(root, 'var/lib/tailscale/tailscaled.state', '{"private": "node key"}')
    write(root, 'root/.config/rustdesk/RustDesk.toml', "id = '123456789'\npassword = 'x'\n")
    write(root, 'var/log/syslog', 'build log line\n' * 50)
    write(root, 'var/log/journal/abc/system.journal', 'binary')
    write(root, 'var/log/apt/history.log.1.gz', 'old')
    home = 'home/woow'
    write(root, home + '/.bash_history', 'sudo something\n')
    write(root, home + '/.ssh/authorized_keys', 'ssh-ed25519 AAAA operator\n')
    write(root, home + '/.claude.json', '{}')
    write(root, home + '/.config/rustdesk/RustDesk2.toml', 'x')
    write(root, home + '/.config/app/app.env', 'APP_DB_PWD=not-a-real-secret\n')
    write(root, home + '/.config/app/conf/settings.yaml', 'theme: light\n')
    write(root, home + '/.config/containers/systemd/app.container',
          '[Container]\nContainerName=app\nImage=localhost/app:1\nVolume=%h/.local/share/app/data:/data:Z\n'
          'Volume=%h/.config/app/conf:/conf:ro,Z\n')
    write(root, home + '/.config/containers/systemd/headscale-ngrok.container', '[Container]\nContainerName=headscale-ngrok\n')
    write(root, home + '/.config/systemd/user/pi-web.service', '[Service]\nExecStart=/bin/true\n')
    write(root, home + '/.config/systemd/user/podman-hc-watchdog.service', '[Service]\nExecStart=/bin/true\n')
    write(root, home + '/.local/share/app/data/db.sqlite', 'rows')
    write(root, home + '/.local/state/woow-release/test-release/device.json', '{"address": "198.51.100.7"}')
    write(root, home + '/.local/state/woow-release/test-release/piweb-password', 'pw')
    write(root, home + '/.local/state/woow-release/test-release/sources/Woow_x/install.sh', '#!/bin/sh\n')
    storage = home + '/.local/share/containers/storage'
    write(root, storage + '/overlay-images/images.json', json.dumps([{'id': 'a' * 64}]))
    write(root, storage + '/overlay-layers/layers.json', '[]')
    write(root, storage + '/overlay/l/x', '')
    write(root, storage + '/secrets/secrets.json', json.dumps({'secrets': {'id1': {'name': 'app-db'}}}))
    write(root, storage + '/secrets/filedriver/secretsdata.json', json.dumps({'id1': 'c2VjcmV0'}))
    write(root, storage + '/volumes/app-data/_data/file', 'volume data')
    write(root, storage + '/db.sql', 'sqlite pages WOOW_IMAGE_CANARY=' + NEEDLE)
    write(root, home + '/.config/woow-image-canary/canary.env', 'WOOW_IMAGE_CANARY=' + NEEDLE + '\n')
    write(root, home + '/.config/app/nginx/htpasswd', 'admin:not-a-real-hash\n')
    write(root, home + '/.config/pulse/cookie', 'cookie')
    write(root, home + '/.local/state/woow-mcp-edge/backups/old.conf', 'old')
    write(root, home + '/.cache/woow-release/richdocuments.tar.gz', 'office archive')
    write(root, home + '/.cache/thumbnails/x.png', 'thumb')
    return home


class SealTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'root'
        self.outside = Path(self.tmp.name) / 'outside'
        self.home = build_tree(self.root)
        write(self.outside, 'keep.txt', 'must survive')
        (self.root / self.home / '.cache').parent.mkdir(parents=True, exist_ok=True)
        (self.root / self.home / '.cache').mkdir(exist_ok=True)
        os.symlink(self.outside, self.root / self.home / '.cache' / 'escape')

    def sealer(self, **kw):
        return seal.Sealer(self.root, 'woow', home=self.home, uid=os.getuid(), gid=os.getgid(), **kw)

    def test_seal_removes_identities_secrets_and_history_but_keeps_images_and_units(self):
        report = self.sealer().run()
        r, h = self.root, self.root / self.home
        self.assertEqual(report['mode'], 'test-tree')
        self.assertEqual((r / 'etc/machine-id').read_text(), '')
        self.assertEqual(list((r / 'etc/ssh').glob('ssh_host_*')), [])
        self.assertTrue((r / 'etc/ssh/sshd_config').is_file())
        self.assertEqual((r / 'etc/hostname').read_text().strip(), 'woow-sealed')
        self.assertIn('127.0.1.1\twoow-sealed', (r / 'etc/hosts').read_text())
        shadow = (r / 'etc/shadow').read_text()
        self.assertIn('woow:!:', shadow)
        self.assertIn('helper:!:', shadow)
        self.assertNotIn('$6$', shadow)
        self.assertFalse(lib.exists(r / 'etc/shadow-'))
        self.assertEqual(sorted(p.name for p in (r / 'etc/netplan').iterdir()), ['01-network-manager-all.yaml'])
        self.assertEqual((r / 'etc/netplan/01-network-manager-all.yaml').read_text(), STANDARD_NETPLAN)
        self.assertTrue((r / 'etc/cloud/cloud-init.disabled').is_file())
        self.assertEqual(list((r / 'var/lib/cloud').iterdir()), [])
        swap_file = r / 'swap.img'
        self.assertEqual(swap_file.stat().st_size, 10 + 18 * 1000)
        self.assertEqual(swap_file.read_bytes().strip(b'\0'), b'')
        self.assertTrue((h / '.cache/woow-release/richdocuments.tar.gz').is_file())
        self.assertEqual(sorted(p.name for p in (h / '.cache').iterdir()), ['woow-release'])
        self.assertIn('AutomaticLoginEnable=false', (r / 'etc/gdm3/custom.conf').read_text())
        for gone in ('etc/sudoers.d/woow-image-build', self.home + '/.bash_history', self.home + '/.claude.json',
                     self.home + '/.config/app/app.env', self.home + '/.local/state/woow-release/test-release/device.json',
                     self.home + '/.local/state/woow-release/test-release/piweb-password',
                     'var/log/journal/abc/system.journal', 'var/log/apt/history.log.1.gz',
                     self.home + '/.local/share/containers/storage/db.sql', self.home + '/.config/woow-image-canary',
                     self.home + '/.config/app/nginx/htpasswd', self.home + '/.config/pulse/cookie',
                     self.home + '/.local/state/woow-mcp-edge/backups', 'var/tmp/woow-image-canary', lib.CANARY_RECORD):
            self.assertFalse(lib.exists(r / gone), gone)
        for emptied in ('var/lib/tailscale', 'root/.config/rustdesk', self.home + '/.config/rustdesk', self.home + '/.ssh',
                        self.home + '/.local/share/app/data', self.home + '/.local/share/containers/storage/volumes'):
            self.assertEqual(list((r / emptied).iterdir()), [], emptied)
        self.assertEqual((r / 'var/log/syslog').stat().st_size, 0)
        self.assertFalse(lib.exists(h / '.local/share/containers/storage/secrets/secrets.json'))
        # kept: images, unit files, read-only configuration, release sources
        for kept in ('.local/share/containers/storage/overlay-images/images.json', '.config/containers/systemd/app.container',
                     '.config/systemd/user/pi-web.service', '.config/app/conf/settings.yaml',
                     '.local/state/woow-release/test-release/sources/Woow_x/install.sh'):
            self.assertTrue((h / kept).is_file(), kept)
        # symlinks are removed, never followed
        self.assertTrue((self.outside / 'keep.txt').is_file())
        # gates and first-boot units
        gate = h / '.config/systemd/user/app.service.d' / lib.GATE_DROPIN
        self.assertIn('first-boot-user.done', gate.read_text())
        self.assertTrue((h / '.config/systemd/user/pi-web.service.d' / lib.GATE_DROPIN).is_file())
        self.assertFalse((h / '.config/systemd/user/podman-hc-watchdog.service.d').exists())
        self.assertIn('/var/lib/woow-image/first-boot.done',
                      (r / 'etc/systemd/system/woowtech-piweb-gateway.service.d' / lib.GATE_DROPIN).read_text())
        account = h / '.config/systemd/user/headscale-ngrok.service.d' / lib.ACCOUNT_DROPIN
        self.assertIn('.config/woow-image/accounts/headscale-ngrok.ready', account.read_text())
        for unit in ('woow-first-boot-identity.service', 'woow-first-boot.service'):
            self.assertTrue((r / 'etc/systemd/system/multi-user.target.wants' / unit).is_symlink())
        record = json.loads((r / lib.SEAL_RECORD).read_text())
        self.assertEqual(record['state'], 'sealed')
        self.assertEqual(record['build_identity']['machine_id_sha256'], lib.sha256_bytes(BUILD_ID.encode()))
        self.assertEqual(len(record['build_identity']['ssh_host_key_sha256']), 1)
        self.assertEqual(record['build_identity']['rustdesk_id_sha256'], [lib.sha256_bytes(b'123456789')])
        self.assertEqual(record['images'], ['a' * 64])
        self.assertIn('app.container', record['quadlets'])
        self.assertNotIn('podman-hc-watchdog.service', record['first_boot_gated_user_units'])
        self.assertFalse(lib.exists(r / 'etc/woow-image/seal-in-progress.json'))
        self.assertEqual(record['canary']['needle_reversed'], NEEDLE[::-1])
        self.assertTrue(report['canary_recorded'])
        self.assertNotIn(NEEDLE, (r / lib.SEAL_RECORD).read_text())

    def test_sealed_tree_passes_static_verification(self):
        self.sealer().run()
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        failed = [c for c in result['checks'] if c['status'] == 'fail']
        self.assertEqual(failed, [])
        self.assertTrue(result['passed'])

    def test_unsealed_tree_fails_static_verification(self):
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertFalse(result['passed'])
        for name in ('seal-record', 'machine-id-empty', 'ssh-host-keys-absent', 'removed:app-env-files',
                     'podman-secrets-empty', 'service-account-locked', 'secret-scan', 'netplan-reset',
                     'cloud-init-off', 'swap-cleared', 'no-password-hashes', 'removed:podman-database',
                     'no-build-marker:canary.json'):
            self.assertIn(name, result['failed'])

    def test_verify_finds_the_canary_in_a_kept_file(self):
        self.sealer().run()
        kept = self.root / self.home / '.config/app/conf/settings.yaml'
        kept.write_text('theme: light\nleft: ' + NEEDLE + '\n')
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertIn('canary-not-in-kept-files', result['failed'])
        kept.write_text('theme: light\n')
        # base64, as Podman's secret store keeps secret values
        import base64
        leftover = self.root / self.home / '.local/share/containers/storage/secrets/filedriver/secretsdata.json'
        leftover.parent.mkdir(parents=True, exist_ok=True)
        leftover.write_text(json.dumps({'id9': base64.b64encode(NEEDLE.encode()).decode()}))
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertIn('canary-not-in-kept-files', result['failed'])

    def test_verify_fails_without_a_canary(self):
        (self.root / lib.CANARY_RECORD).unlink()
        report = self.sealer().run()
        self.assertFalse(report['canary_recorded'])
        self.assertTrue(any('canary' in w for w in report['warnings']))
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertEqual(result['failed'], ['canary-recorded'])

    def test_netplan_without_the_standard_file_gets_it_private(self):
        (self.root / 'etc/netplan/01-network-manager-all.yaml').unlink()
        self.sealer().run()
        standard = self.root / 'etc/netplan/01-network-manager-all.yaml'
        self.assertEqual(standard.read_text(), STANDARD_NETPLAN)
        self.assertEqual(standard.stat().st_mode & 0o777, 0o600)

    def test_build_machine_decision(self):
        mid = lib.sha256_bytes(BUILD_ID.encode())
        marker = {'machine_id_sha256': mid, 'service_user': 'woow'}
        progress = {'build_identity': {'machine_id_sha256': mid}}
        self.assertIsNone(seal.build_machine_problem(marker, None, mid, 'woow'))
        self.assertIsNotNone(seal.build_machine_problem(None, None, mid, 'woow'))
        self.assertIsNotNone(seal.build_machine_problem(None, progress, None, 'woow'))  # progress alone is not enough
        self.assertIsNotNone(seal.build_machine_problem(marker, None, 'f' * 64, 'woow'))
        self.assertIsNotNone(seal.build_machine_problem(marker, None, mid, 'other'))
        self.assertIsNotNone(seal.build_machine_problem({'service_user': 'woow'}, None, mid, 'woow'))
        # resuming after the machine-id was emptied: the progress record must name the same machine
        self.assertIsNone(seal.build_machine_problem(marker, progress, None, 'woow'))
        self.assertIsNotNone(seal.build_machine_problem(marker, {'build_identity': {'machine_id_sha256': 'e' * 64}}, None, 'woow'))
        self.assertIsNotNone(seal.build_machine_problem(marker, None, None, 'woow'))
        # a production machine always has a machine-id that does not match
        self.assertIsNotNone(seal.build_machine_problem(marker, progress, 'f' * 64, 'woow'))

    def test_refuses_tree_with_symlinked_top_level_folder(self):
        target = Path(self.tmp.name) / 'real-etc'
        (self.root / 'etc').rename(target)
        os.symlink(target, self.root / 'etc')
        before = sorted(str(p) for p in target.rglob('*'))
        with self.assertRaises(lib.Refusal):
            self.sealer().run()
        self.assertEqual(sorted(str(p) for p in target.rglob('*')), before)
        self.assertEqual((target / 'machine-id').read_text().strip(), BUILD_ID)

    def test_writes_never_follow_a_symlinked_parent(self):
        outside_units = self.outside / 'units'
        outside_units.mkdir()
        dropin = self.root / self.home / '.config/systemd/user/app.service.d'
        os.symlink(outside_units, dropin)
        with self.assertRaises(lib.Refusal):
            self.sealer().run()
        self.assertEqual(list(outside_units.iterdir()), [])
        self.assertTrue((self.outside / 'keep.txt').is_file())

    def test_second_seal_is_harmless_and_keeps_build_identity(self):
        self.sealer().run()
        first = json.loads((self.root / lib.SEAL_RECORD).read_text())['build_identity']
        self.sealer().run()
        again = json.loads((self.root / lib.SEAL_RECORD).read_text())['build_identity']
        self.assertEqual(first, again)

    def test_dry_run_changes_nothing(self):
        before = sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*'))
        report = self.sealer(dry_run=True).run()
        after = sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*'))
        self.assertEqual(before, after)
        self.assertEqual((self.root / 'etc/machine-id').read_text().strip(), BUILD_ID)
        self.assertIn('/etc/machine-id', report['actions']['machine-id'])
        self.assertIn('~/.bash_history', report['actions']['shell-history'])

    def test_refuses_unmarked_tree_without_touching_it(self):
        (self.root / lib.TEST_ROOT_MARKER).unlink()
        with self.assertRaises(lib.Refusal):
            self.sealer().run()
        self.assertEqual((self.root / 'etc/machine-id').read_text().strip(), BUILD_ID)

    def test_refuses_symlinked_test_marker(self):
        (self.root / lib.TEST_ROOT_MARKER).unlink()
        os.symlink(self.outside / 'keep.txt', self.root / lib.TEST_ROOT_MARKER)
        self.assertFalse(lib.is_test_root(self.root))

    def test_refuses_real_root_that_is_not_a_marked_build_machine(self):
        sealer = seal.Sealer('/', 'woow', home='home/woow', uid=os.getuid(), gid=os.getgid(), dry_run=True)
        if (Path('/') / lib.BUILD_MARKER).exists():
            self.skipTest('this machine is a marked build machine')
        with self.assertRaises(lib.Refusal):
            sealer.run(confirmed=True)
        self.assertEqual(sealer.runner.calls, [])

    def test_main_refuses_without_account(self):
        self.assertEqual(seal.main(['--root', str(self.root)]), 2)


if __name__ == '__main__':
    unittest.main()
