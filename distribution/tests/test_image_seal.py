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
# Assembled at run time (a join, which the compiler does not fold into one constant) so secret
# scanners do not mistake this fake key for a real one, in the source or in a compiled .pyc.
FAKE_KEY = ''.join(['-----BEGIN OPENSSH ', 'PRIVATE KEY-----\nAAAA\n-----END OPENSSH ', 'PRIVATE KEY-----\n'])
# What npm's config documentation shows as an example (assembled the same way).
VENDOR_EXAMPLE = ''.join(['cert and key options take PEM text, for example "-----BEGIN RSA ',
                          'PRIVATE KEY-----\\nXXXX..." (example only)\n'])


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
    write(root, 'var/log/journal/' + BUILD_ID + '/system@1.journal', 'binary')  # named after the machine-id
    write(root, 'etc/woow-image/allow-new-images', '')  # lab switch left on
    write(root, 'var/backups/woowtech-cockpit/index.html', 'saved ui')
    write(root, 'var/backups/woowtech-cockpit-source/manifest.json', '{"site": "saved"}')
    write(root, 'var/backups/dpkg.status.0', 'Package: base-files\n')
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
    write(root, home + '/.local/share/tailscale/tailscaled.state', '{"private": "node key"}')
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
        checks = {c['name']: c for c in result['checks']}
        for name in ('not-booted', 'no-allow-new-images', 'journal-empty', 'snapd-device-identity', 'popcon-host-id'):
            self.assertEqual(checks[name]['status'], 'pass', name)

    def test_seal_removes_new_scope_items(self):
        self.sealer().run()
        r, h = self.root, self.root / self.home
        # the journal folder named after the build machine-id, the lab switch, the installer backups
        self.assertFalse(lib.exists(r / 'var/log/journal' / BUILD_ID))
        self.assertFalse(lib.exists(r / lib.ALLOW_NEW_IMAGES))
        self.assertEqual(sorted(p.name for p in (r / 'var/backups').iterdir()), ['dpkg.status.0'])
        # Tailscale stays logged out: its per-user state is emptied too
        self.assertEqual(list((h / '.local/share/tailscale').iterdir()), [])
        self.assertEqual(list((r / 'var/lib/tailscale').iterdir()), [])
        record = json.loads((r / lib.SEAL_RECORD).read_text())
        self.assertEqual(record['service_home'], '/' + self.home)

    def test_verify_static_fails_on_each_new_leftover(self):
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        leftovers = {
            'journal-empty': 'var/log/journal/' + 'fedcba9876543210' * 2,
            'no-allow-new-images': lib.ALLOW_NEW_IMAGES,
            'secret-scan': self.home + '/.local/share/someapp/id_ed25519',
        }
        for check, rel in leftovers.items():
            path = self.root / rel
            if check == 'journal-empty':
                path.mkdir(parents=True)  # an empty folder is enough: its name is the machine-id
            else:
                write(self.root, rel, FAKE_KEY if check == 'secret-scan' else '')
            result = verify.static_checks(context())
            self.assertIn(check, result['failed'], rel)
            self.assertFalse(result['passed'])
            path.rmdir() if path.is_dir() else path.unlink()
            self.assertTrue(verify.static_checks(context())['passed'], rel)

    def test_secret_scan_covers_local_share_and_backups_but_not_image_layers(self):
        self.sealer().run()
        layer = self.root / self.home / '.local/share/containers/storage/overlay/l/x-key'
        write(layer.parent, layer.name, FAKE_KEY)  # upstream image content: not a build secret
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertTrue(result['passed'], result['failed'])
        write(self.root, 'var/backups/woowtech-other/key.pem', FAKE_KEY)
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertIn('secret-scan', result['failed'])
        self.assertIn('var/backups/woowtech-other/key.pem', next(c for c in result['checks'] if c['name'] == 'secret-scan')['detail'])

    def kept_program_trees(self):
        manifest = json.loads((IMAGE / 'seal-manifest.json').read_text())
        return [pattern.replace('~', self.home, 1) for pattern in verify.kept_program_trees(manifest)]

    def test_kept_program_trees_are_skipped_for_key_formats_but_not_for_the_canary(self):
        # Vendor docs and tests in the kept Pi programs carry example keys (npm's config docs,
        # aws-sdk, zod and Next.js tests, cryptography, PyJWT): a real build machine must pass.
        trees = self.kept_program_trees()
        self.assertIn(self.home + '/.local/share/pi-agent/node', trees)
        self.assertIn(self.home + '/.local/share/pi-agent/omnigent/venv', trees)
        for tree in trees:
            write(self.root, tree + '/lib/node_modules/npm/docs/config.md', VENDOR_EXAMPLE)
        report = self.sealer().run()
        self.assertTrue(report['kept']['native-pi-programs'])
        self.assertTrue(report['kept']['native-pi-runtimes'])
        for tree in trees:  # seal keeps them as they are
            self.assertEqual((self.root / tree / 'lib/node_modules/npm/docs/config.md').read_text(), VENDOR_EXAMPLE)
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        result = verify.static_checks(context())
        self.assertTrue(result['passed'], result['failed'])
        detail = next(c['detail'] for c in result['checks'] if c['name'] == 'secret-scan')
        self.assertIn(f'{len(trees)} kept program trees not searched for key formats', detail)
        # The same text anywhere else under ~/.local/share is still found: another app, a Pi folder
        # that is not a kept program tree, a sibling whose name only starts like a kept tree.
        for rel in ('/.local/share/someapp/notes.md', '/.local/share/pi-agent/share/notes.md',
                    '/.local/share/pi-agent/node-extra/notes.md', '/.local/share/pi-agent/omnigent/notes.md'):
            path = write(self.root, self.home + rel, VENDOR_EXAMPLE)
            result = verify.static_checks(context())
            self.assertIn('secret-scan', result['failed'], rel)
            detail = next(c['detail'] for c in result['checks'] if c['name'] == 'secret-scan')
            self.assertIn('~' + rel + ' [private-key]', detail)
            self.assertNotIn('XXXX', detail)  # names only, never the text
            path.unlink()
        self.assertTrue(verify.static_checks(context())['passed'])
        # The canary is still searched for in every kept program tree.
        for tree in trees:
            path = write(self.root, tree + '/lib/left-behind.txt', 'build data ' + NEEDLE + '\n')
            result = verify.static_checks(context())
            self.assertEqual(result['failed'], ['canary-not-in-kept-files'], tree)
            path.unlink()
        self.assertTrue(verify.static_checks(context())['passed'])

    def test_only_program_trees_under_local_share_are_skipped(self):
        # A guard for the manifest: a skip mark on configuration (Quadlets, env files) would hide secrets.
        manifest = json.loads((IMAGE / 'seal-manifest.json').read_text())
        marked = [e for e in manifest['keep'] if 'secret_scan' in e]
        self.assertTrue(marked)
        removed = [p for e in manifest['remove'] for p in e.get('paths', [])]
        for entry in marked:
            self.assertEqual(entry['secret_scan'], 'skip-program-files', entry['id'])
            for pattern in entry['paths']:
                self.assertTrue(pattern.startswith('~/.local/share/pi-agent/'), pattern)
                self.assertFalse(any(ch in pattern for ch in '*?['), pattern)
                for other in removed:  # never a folder seal empties, never inside one, never around one
                    self.assertFalse(other == pattern or other.startswith(pattern + '/') or pattern.startswith(other + '/'),
                                     (pattern, other))
        self.assertIn('~/.local/share', manifest['secret_scan']['paths'])

    def test_seal_removes_journal_namespace_folders_and_verify_flags_them(self):
        namespace = 'var/log/journal/' + BUILD_ID + '.fakens'
        write(self.root, namespace + '/system.journal', 'binary')
        write(self.root, 'var/log/journal/remote/keep-folder-name', 'x')
        self.sealer().run()
        self.assertFalse(lib.exists(self.root / namespace))
        self.assertTrue((self.root / 'var/log/journal/remote').is_dir())  # not a machine-id: only its files go
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        self.assertTrue(verify.static_checks(context())['passed'])
        for name in ('fedcba9876543210' * 2 + '.fakens', 'FEDCBA9876543210' * 2 + '.a.b'):
            folder = self.root / 'var/log/journal' / name
            folder.mkdir()
            result = verify.static_checks(context())
            self.assertIn('not-booted', result['failed'], name)
            self.assertIn('journal-empty', result['failed'], name)
            folder.rmdir()
        self.assertTrue(verify.static_checks(context())['passed'])

    def test_a_symlinked_machine_id_is_a_trace_of_a_start(self):
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        machine_id = self.root / 'etc/machine-id'
        machine_id.unlink()
        write(self.root, 'var/lib/dbus/machine-id', 'fedcba9876543210' * 2 + '\n')
        for target in ('../var/lib/dbus/machine-id', 'missing-target'):
            machine_id.symlink_to(target)
            result = verify.static_checks(context())
            self.assertIn('not-booted', result['failed'], target)
            self.assertIn('machine-id-empty', result['failed'], target)
            detail = next(c['detail'] for c in result['checks'] if c['name'] == 'not-booted')
            self.assertIn('/etc/machine-id is a symlink', detail)
            self.assertNotIn('fedcba98', json.dumps(result))
            machine_id.unlink()
        machine_id.write_text('')
        (self.root / 'var/lib/dbus/machine-id').unlink()
        self.assertTrue(verify.static_checks(context())['passed'])

    def test_verify_static_refuses_a_tree_that_started_after_sealing(self):
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        traces = {
            lib.FIRST_BOOT_DONE: '{}',
            lib.FIRST_BOOT_RUNNING: '',
            lib.FIRST_BOOT_STEPS + '/machine-id.json': '{}',
            lib.HANDOVER + '/device-handover.json': '{}',
            self.home + '/' + lib.USER_DONE: '{}',
            self.home + '/' + lib.USER_RUNNING: '',
            self.home + '/' + lib.USER_STEPS + '/apps.json': '{}',
            'etc/ssh/ssh_host_ed25519_key.pub': 'ssh-ed25519 AAAANEW device\n',
        }
        for rel, text in traces.items():
            existed = {p for p in (self.root / rel).parents if p.exists()}
            path = write(self.root, rel, text)
            result = verify.static_checks(context())
            self.assertIn('not-booted', result['failed'], rel)
            path.unlink()
            for folder in path.parents:
                if folder in existed:
                    break
                folder.rmdir()  # an empty first-boot folder is a trace too: remove what this case made
        (self.root / 'etc/machine-id').write_text('fedcba9876543210' * 2 + '\n')
        self.assertIn('not-booted', verify.static_checks(context())['failed'])
        (self.root / 'etc/machine-id').write_text('')
        record = self.root / lib.SEAL_RECORD
        sealed = record.read_text()
        record.write_text(json.dumps(dict(json.loads(sealed), state='booted')))
        result = verify.static_checks(context())
        self.assertIn('not-booted', result['failed'])
        self.assertIn('seal-record', result['failed'])
        record.write_text(sealed)
        self.assertTrue(verify.static_checks(context())['passed'])

    def test_open_release_blockers_are_warnings(self):
        self.sealer().run()
        write(self.root, 'var/lib/snapd/device/private-keys-v1/abc', 'fake device key')
        write(self.root, 'var/lib/snapd/state.json', '{"data": {"auth": {"device": {"serial": "fake-serial"}}}}')
        write(self.root, 'etc/popularity-contest.conf', 'MY_HOSTID="0123456789abcdef0123456789abcdef"\nPARTICIPATE="no"\n')
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertTrue(result['passed'], result['failed'])
        checks = {c['name']: c for c in result['checks']}
        self.assertEqual(checks['snapd-device-identity']['status'], 'warn')
        self.assertIn('private-keys-v1 (not empty)', checks['snapd-device-identity']['detail'])
        self.assertIn('/var/lib/snapd/state.json', checks['snapd-device-identity']['detail'])
        self.assertEqual(checks['popcon-host-id']['status'], 'warn')
        self.assertIn('open release blocker', checks['popcon-host-id']['detail'])
        # names only: never a value
        text = json.dumps(result)
        for value in ('fake-serial', 'fake device key', '0123456789abcdef0123456789abcdef'):
            self.assertNotIn(value, text)
        # a state.json without a serial and a popcon file without a host ID are no finding
        write(self.root, 'var/lib/snapd/state.json', '{"data": {}}')
        (self.root / 'var/lib/snapd/device/private-keys-v1/abc').unlink()
        write(self.root, 'etc/popularity-contest.conf', 'PARTICIPATE="no"\n')
        checks = {c['name']: c for c in verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['checks']}
        self.assertEqual((checks['snapd-device-identity']['status'], checks['popcon-host-id']['status']), ('pass', 'pass'))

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
