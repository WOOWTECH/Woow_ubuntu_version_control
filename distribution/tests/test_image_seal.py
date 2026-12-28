import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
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
build = load('golden_build_for_verify', 'build.py')  # scoped_first_boot_plan: the plan a CI-scoped image installs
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


# Debian's systemd-user PAM service, as Ubuntu 24.04 ships it in /usr/lib/pam.d
VENDOR_SYSTEMD_USER_PAM = ('# This file is part of systemd.\n'
                           '@include common-account\n\n'
                           'session  required pam_selinux.so close\n'
                           'session  required pam_loginuid.so\n'
                           'session  required pam_limits.so\n'
                           '@include common-session-noninteractive\n'
                           'session  optional pam_keyinit.so force revoke\n'
                           'session  optional pam_systemd.so\n')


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
    # Ubuntu enables its unattended upgrade timers (package apt); they stay enabled in the image
    (Path(root) / 'etc/systemd/system/timers.target.wants').mkdir(parents=True)
    for timer in lib.UPGRADE_TIMERS:
        os.symlink('/usr/lib/systemd/system/' + timer, Path(root) / 'etc/systemd/system/timers.target.wants' / timer)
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
    # the openssh-server package (kept) and its socket enabled, as on the build machine
    write(root, 'usr/sbin/sshd', 'program')
    write(root, 'usr/lib/systemd/system/ssh.service', '[Service]\nExecStart=/usr/sbin/sshd -D\n')
    write(root, 'usr/lib/systemd/system/ssh.socket', '[Socket]\nListenStream=0.0.0.0:22\n')
    (Path(root) / 'etc/systemd/system/sockets.target.wants').mkdir(parents=True, exist_ok=True)
    os.symlink('/usr/lib/systemd/system/ssh.socket', Path(root) / 'etc/systemd/system/sockets.target.wants/ssh.socket')
    write(root, 'etc/sudoers.d/woow-image-build', 'woow ALL=(ALL) NOPASSWD: ALL\n')
    write(root, 'etc/gdm3/custom.conf', '[daemon]\nAutomaticLoginEnable=true\nAutomaticLogin=woow\n')
    write(root, 'etc/woow-image/image.json', json.dumps({'release': 'test-release', 'repo_commit': 'c' * 40, 'lock_sha256': 'd' * 64,
                                                        'user_repo': USER_REPO}))
    write(root, 'etc/systemd/system/woowtech-piweb-gateway.service', '[Service]\nExecStart=/bin/true\n')
    # what build.py install-first-boot puts on the build machine
    for unit in ('woow-first-boot-identity.service', 'woow-first-boot.service', 'woow-first-login-check.timer'):
        write(root, 'etc/systemd/system/' + unit, (IMAGE / 'systemd' / unit).read_text())
    write(root, 'usr/local/lib/woow-image/first-boot.py', '# installed copy\n')
    # build.py's local systemd-user PAM file for login option A, rendered from the vendor file
    write(root, lib.PAM_SYSTEMD_USER_VENDOR, VENDOR_SYSTEMD_USER_PAM)
    write(root, lib.PAM_SYSTEMD_USER, lib.user_manager_pam(VENDOR_SYSTEMD_USER_PAM, 'woow'))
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
    write(root, home + '/.config/systemd/user/pi-web.service', '[Service]\nExecStart=/bin/true\n')
    build_components(root, home)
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


# build.py's repository copy at the build commit (image.json user_repo), which seal keeps
USER_REPO = '.local/share/woow-image/repo'
COMPONENT_UNITS = {
    'woow-mcp-edge.container': '[Container]\nContainerName=woow-mcp-edge\nImage=localhost/woow-release/nextcloud-gateway:696695300a3c\n'
                               'Pull=never\nVolume=%h/.config/woow-mcp-edge/nginx.conf:/etc/nginx/nginx.conf:ro,Z\n',
    'headscale-ngrok.container': '[Container]\nContainerName=headscale-ngrok\nImage=localhost/woow-release/headscale-ngrok:206ed87b377f\n'
                                 'Pull=never\nSecret=headscale-ngrok-authtoken,type=env,target=NGROK_AUTHTOKEN\n',
    'apporo-cockpit-tunnel.container': '[Container]\nContainerName=apporo-cockpit-tunnel\n'
                                       'Image=localhost/woow-release/woow-cf-tunnel:d01b1c14c9b1\nPull=never\n'
                                       'Volume=%h/.config/apporo-cockpit-tunnel/token:/run/apporo-tunnel-token:ro\n',
}


def locked_images():
    """The lock's image reference of each component container, as the units in COMPONENT_UNITS name it."""
    return {re.search('^ContainerName=(.+)$', text, re.M)[1]: re.search('^Image=(.+)$', text, re.M)[1]
            for text in COMPONENT_UNITS.values()}


def build_components(root, home, steps=None):
    """What the five component steps leave on the build machine (woowtechbot left out: not in the materials), and
    build.py's build record naming them done."""
    units = home + '/.config/systemd/user'
    for name, text in COMPONENT_UNITS.items():
        write(root, home + '/.config/containers/systemd/' + name, text)
    # the release lock in the repository copy: verify.py static compares the component units with it
    write(root, f'{home}/{USER_REPO}/distribution/releases/test-release/lock.json',
          json.dumps({'containers': {name: {'image': image, 'image_id': 'e' * 64} for name, image in locked_images().items()}}))
    for unit in ('podman-hc-watchdog.service', 'podman-hc-watchdog.timer', 'podman-hc-watchdog.path'):
        write(root, units + '/' + unit, '[Unit]\n')
    for unit, target in verify.WATCHDOG_UNITS.items():
        (Path(root) / units / target).mkdir(parents=True, exist_ok=True)
        os.symlink('../' + unit, Path(root) / units / target / unit)
    write(root, home + '/' + verify.WATCHDOG_PROGRAM, '#!/usr/bin/python3\n')
    write(root, home + '/.config/woow-mcp-edge/nginx.conf', 'events {}\n')  # rendered per device: seal removes it
    write(root, home + '/.config/woow-mcp-edge/woow-mcp-edge.env', 'EDGE_REMOTE_PEERS=\n')
    # what the watchdog keeps in its state folder after its runs during the build (seal empties the folder)
    watchdog = home + '/.local/state/podman-hc-watchdog/'
    write(root, watchdog + 'incidents/20261228-0101/processes.txt', 'build processes\n')
    write(root, watchdog + 'backup/20261228-0100/podman-hc-watchdog.timer', '[Timer]\n')
    write(root, watchdog + 'status.json', '{"orphans": [], "containers": ["app"]}\n')
    write(root, watchdog + 'actions.log', '2026-12-28T01:01:00 app: healthcheck timer created (every 30s)\n')
    write(root, watchdog + 'lock', '')
    write(root, watchdog + 'reexec-times', '1798416000.0\n')
    write(root, home + '/.local/state/woow-release/test-release/components.json',
          json.dumps({'mcp-edge': {'state': 'running'}, 'hc-watchdog': {'state': 'enabled'},
                      'headscale-ngrok': {'state': 'account-gated', 'image': 'present'},
                      'apporo-ingress': {'state': 'account-gated', 'image': 'present'},
                      'woowtechbot': {'state': 'not-in-materials', 'internal_only': False}}))
    write(root, lib.SYSTEM_STATE + '/build-record.json',
          json.dumps({'release': 'test-release', 'steps': steps or {step: 'done' for step in verify.COMPONENT_STEPS}}))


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
        # delivered devices have no SSH: both units masked in the tree, the package stays
        for unit in ('ssh.service', 'ssh.socket'):
            self.assertEqual(os.readlink(r / 'etc/systemd/system' / unit), '/dev/null', unit)
        for kept in ('usr/sbin/sshd', 'usr/lib/systemd/system/ssh.socket', 'usr/lib/systemd/system/ssh.service',
                     'etc/ssh/sshd_config'):
            self.assertTrue((r / kept).is_file(), kept)
        self.assertTrue(report['ssh'].startswith('off: ssh.service and ssh.socket are masked'))
        record = json.loads((r / lib.SEAL_RECORD).read_text())
        self.assertEqual(record['state'], 'sealed')
        self.assertEqual(record['ssh'], 'off')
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

    def test_seal_removes_the_components_per_machine_state_and_verify_checks_them(self):
        self.sealer().run()
        h = self.root / self.home
        for gone in ('.config/woow-mcp-edge/nginx.conf', '.config/woow-mcp-edge/woow-mcp-edge.env'):
            self.assertFalse(lib.exists(h / gone), gone)
        # everything the watchdog wrote during the build (status, actions log, lock, incidents, backups); the folder stays
        self.assertEqual(list((h / '.local/state/podman-hc-watchdog').iterdir()), [])
        for kept in COMPONENT_UNITS:
            self.assertTrue((h / '.config/containers/systemd' / kept).is_file(), kept)
        self.assertTrue((h / '.config/systemd/user/timers.target.wants/podman-hc-watchdog.timer').is_symlink())
        for unit, gate in (('headscale-ngrok.service', 'headscale-ngrok'), ('apporo-cockpit-tunnel.service', 'apporo-tunnel')):
            self.assertIn(gate + '.ready', (h / '.config/systemd/user' / (unit + '.d') / lib.ACCOUNT_DROPIN).read_text())
        record = json.loads((self.root / lib.SEAL_RECORD).read_text())
        self.assertRegex(record['mcp_path_tokens']['salt'], '^[0-9a-f]{32}$')
        self.assertEqual(record['mcp_path_tokens']['build_fingerprints'], {})  # a test tree runs no MCP admin
        self.assertTrue(record['mcp_path_tokens']['edge_installed'])
        self.assertEqual((record['internal_only'], record['internal_only_components']), (False, []))
        checks = {c['name']: c for c in verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['checks']}
        for name in ('component-hc-watchdog', 'component-mcp-edge', 'component-account-gated', 'component-woowtechbot',
                     'mcp-path-token-record', 'removed:component-build-state'):
            self.assertEqual(checks[name]['status'], 'pass', (name, checks[name]['detail']))
        self.assertIn('not in this image', checks['component-woowtechbot']['detail'])
        # a watchdog record of the build machine left in the image fails
        write(self.root, self.home + '/.local/state/podman-hc-watchdog/status.json', '{}\n')
        checks = {c['name']: c for c in verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['checks']}
        self.assertEqual(checks['removed:component-build-state']['status'], 'fail')

    def test_verify_static_needs_the_mcp_path_token_record_of_this_seal(self):
        self.sealer().run()
        sealed = self.root / lib.SEAL_RECORD
        record = json.loads(sealed.read_text())

        def check():
            return {c['name']: c for c in verify.static_checks(
                verify.Context(self.root, user='woow', home=self.home))['checks']}['mcp-path-token-record']
        self.assertEqual(check()['status'], 'pass')
        for tokens in (None, {}, {'salt': ''}, {'salt': 'not-hex' * 5}, {'salt': '7' * 31}, 'salt'):
            with self.subTest(tokens=tokens):
                changed = dict(record)
                if tokens is None:
                    del changed['mcp_path_tokens']
                else:
                    changed['mcp_path_tokens'] = tokens
                sealed.write_text(json.dumps(changed))
                found = check()
                self.assertEqual(found['status'], 'fail')
                self.assertIn('no MCP path token salt', found['detail'])

    def test_verify_static_fails_each_missing_component_piece(self):
        self.sealer().run()
        h = self.root / self.home
        context = lambda: verify.Context(self.root, user='woow', home=self.home)

        def status(name):
            return {c['name']: c for c in verify.static_checks(context())['checks']}[name]['status']
        link = h / '.config/systemd/user/default.target.wants/podman-hc-watchdog.path'
        link.unlink()
        self.assertEqual(status('component-hc-watchdog'), 'fail')
        os.symlink('../podman-hc-watchdog.path', link)
        edge = h / '.config/containers/systemd/woow-mcp-edge.container'
        edge.write_text(edge.read_text().replace('Pull=never\n', ''))
        self.assertEqual(status('component-mcp-edge'), 'fail')
        # pinned, but not to the image the lock records
        edge.write_text(COMPONENT_UNITS['woow-mcp-edge.container'].replace(
            'Image=localhost/woow-release/nextcloud-gateway:696695300a3c', 'Image=docker.io/nginxinc/nginx-unprivileged:1.29.3'))
        self.assertEqual(status('component-mcp-edge'), 'fail')
        edge.write_text(COMPONENT_UNITS['woow-mcp-edge.container'])
        tunnel = h / '.config/containers/systemd/apporo-cockpit-tunnel.container'
        tunnel.write_text(COMPONENT_UNITS['apporo-cockpit-tunnel.container'].replace(':d01b1c14c9b1', ':latest'))
        self.assertEqual(status('component-account-gated'), 'fail')
        tunnel.write_text(COMPONENT_UNITS['apporo-cockpit-tunnel.container'])
        # without the release lock in the repository copy the images cannot be compared
        lock = h / USER_REPO / 'distribution/releases/test-release/lock.json'
        saved = lock.read_text()
        lock.unlink()
        checks = {c['name']: c for c in verify.static_checks(context())['checks']}
        for name in ('component-mcp-edge', 'component-account-gated'):
            self.assertEqual(checks[name]['status'], 'fail', name)
            self.assertIn('the release lock in the repository copy cannot be read', checks[name]['detail'])
        lock.write_text(saved)
        gate = h / '.config/systemd/user/apporo-cockpit-tunnel.service.d' / lib.ACCOUNT_DROPIN
        text = gate.read_text()
        gate.write_text('[Unit]\n')
        self.assertEqual(status('component-account-gated'), 'fail')
        gate.write_text(text)
        self.assertTrue(verify.static_checks(context())['passed'])
        # a component step the build did not finish fails, unless a CI scope left it out
        record = self.root / lib.SYSTEM_STATE / 'build-record.json'
        steps = {step: 'done' for step in verify.COMPONENT_STEPS}
        record.write_text(json.dumps({'steps': dict(steps, **{'component-woowtechbot': 'pending-new-lock: x'})}))
        self.assertEqual(status('build-step:component-woowtechbot'), 'fail')
        record.write_text(json.dumps({'steps': dict(steps, **{'component-woowtechbot': 'outside-ci-scope'})}))
        self.assertEqual(status('build-step:component-woowtechbot'), 'fail')  # not a CI-scoped image
        meta = self.root / 'etc/woow-image/image.json'
        meta.write_text(json.dumps(dict(json.loads(meta.read_text()), ci_scope='stage2')))
        names = {c['name'] for c in verify.static_checks(context())['checks']}
        self.assertFalse({'component-woowtechbot', 'build-step:component-woowtechbot'} & names)
        record.unlink()  # no build record at all: every component is missing
        failed = verify.static_checks(context())['failed']
        self.assertEqual(sorted(n for n in failed if n.startswith('build-step:')),
                         sorted('build-step:' + step for step in verify.COMPONENT_STEPS))

    def test_the_internal_only_mark_travels_from_image_json_to_the_seal_record_and_must_agree(self):
        meta = self.root / 'etc/woow-image/image.json'
        reason = 'contains the Google Antigravity runtime; internal use only'
        meta.write_text(json.dumps(dict(json.loads(meta.read_text()), internal_only=True,
                                        internal_only_components=['woowtechbot'], internal_only_reason=reason)))
        write(self.root, self.home + '/.config/containers/systemd/woowtechbot.container',
              '[Container]\nContainerName=woowtechbot\nImage=localhost/woow-release/woowtechbot:d7a4b1a4ed6d\nPull=never\n')
        report = self.sealer().run()
        record = json.loads((self.root / lib.SEAL_RECORD).read_text())
        self.assertEqual((record['internal_only'], record['internal_only_components'], record['internal_only_reason']),
                         (True, ['woowtechbot'], reason))
        self.assertTrue(any(w.startswith('INTERNAL-ONLY image: contains woowtechbot') for w in report['warnings']))
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        check = {c['name']: c for c in verify.static_checks(context())['checks']}['component-woowtechbot']
        self.assertEqual(check['status'], 'pass')
        self.assertIn('INTERNAL-ONLY', check['detail'])
        (self.root / self.home / '.config/containers/systemd/woowtechbot.container').unlink()
        check = {c['name']: c for c in verify.static_checks(context())['checks']}['component-woowtechbot']
        self.assertEqual(check['status'], 'fail')

    def test_seal_fingerprints_the_build_machines_mcp_tokens_never_their_values(self):
        tokens = {'emqx-mcp-admin': json.dumps({'mcp_auth_token': 'e' * 64, 'admin_password': 'p'}),
                  'n8n-mcp-admin': json.dumps({'mcp_auth_revoked': True, 'mcp_auth_token': ''})}
        for container in tokens:
            write(self.root, f'{self.home}/.config/containers/systemd/{container}.container',
                  f'[Container]\nContainerName={container}\n')

        class Admins:
            dry_run, calls = False, []

            def run(self, args, check=True, input=None, env=None, capture=False, timeout=None, cwd=None):
                args = [str(a) for a in args]
                self.calls.append(args)
                container = args[args.index('exec') + 1] if 'exec' in args else None
                return subprocess.CompletedProcess(args, 0 if container in tokens else 1, tokens.get(container, ''), '')
        sealer = self.sealer(runner=Admins())
        sealer.system = True  # as on the build machine: the admins answer through podman exec as the account
        record = sealer.mcp_path_tokens()
        self.assertRegex(record['salt'], '^[0-9a-f]{32}$')
        self.assertEqual(record['build_fingerprints'], {'emqx-mcp-admin': lib.token_fingerprint(record['salt'], 'e' * 64)})
        self.assertNotIn('e' * 64, json.dumps(record))
        execs = [c for c in Admins.calls if 'exec' in c]
        self.assertEqual([c[c.index('exec') + 1:] for c in execs],
                         [['emqx-mcp-admin', 'cat', '/data/config.json'], ['n8n-mcp-admin', 'cat', '/data/config.json']])
        self.assertTrue(all(c[:4] == ['runuser', '-u', 'woow', '--'] for c in execs))
        self.assertNotEqual(sealer.mcp_path_tokens()['salt'], record['salt'])  # a new salt for every image

    def test_sealed_tree_passes_static_verification(self):
        self.sealer().run()
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        failed = [c for c in result['checks'] if c['status'] == 'fail']
        self.assertEqual(failed, [])
        self.assertTrue(result['passed'])
        checks = {c['name']: c for c in result['checks']}
        for name in ('not-booted', 'no-allow-new-images', 'journal-empty', 'snapd-device-identity',
                     'package-absent:popularity-contest', 'ssh-masked', 'ssh-package-kept', 'removed:native-pi-update-history'):
            self.assertEqual(checks[name]['status'], 'pass', name)

    def test_verify_static_checks_the_user_manager_pam_file_against_the_vendor_file(self):
        # The local /etc/pam.d/systemd-user of build.py (login option A) must be in the image and equal to
        # what build.py renders from the vendor file; a vendor update after the build is a warning, because
        # the local file hides it on every device until the initial password is changed.
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)

        def pam():
            return next(c for c in verify.static_checks(context())['checks'] if c['name'] == verify.PAM_CHECK)

        self.assertEqual(pam()['status'], 'pass')
        vendor = self.root / lib.PAM_SYSTEMD_USER_VENDOR
        vendor.write_text(VENDOR_SYSTEMD_USER_PAM + 'session  optional pam_umask.so\n')  # a later vendor update
        check = pam()
        self.assertEqual(check['status'], 'warn')
        self.assertIn('no longer what build.py renders', check['detail'])
        self.assertTrue(verify.static_checks(context())['passed'])  # a warning, not a failure
        vendor.write_text(VENDOR_SYSTEMD_USER_PAM)
        local = self.root / lib.PAM_SYSTEMD_USER
        local.write_text(local.read_text().replace('no_pass_expiry', 'no_pass_expiry debug'))  # edited by hand
        self.assertEqual(pam()['status'], 'warn')
        local.write_text('account required pam_permit.so\n')  # not build.py's
        self.assertEqual(pam()['status'], 'fail')
        local.unlink()
        check = pam()
        self.assertEqual(check['status'], 'fail')
        self.assertIn('the image needs the file for first boot', check['detail'])

    def test_a_ci_scoped_build_is_marked_in_the_seal_record_and_warned_by_verify(self):
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        self.sealer().run()
        checks = {c['name']: c for c in verify.static_checks(context())['checks']}
        self.assertEqual(checks['ci-scoped-image']['status'], 'pass')
        self.assertNotIn('ci_scope', json.loads((self.root / lib.SEAL_RECORD).read_text()))
        # a build made with build.py --ci-scope (image.json names the scope), on a new build tree
        self.root = Path(self.tmp.name) / 'scoped'
        self.home = build_tree(self.root)
        meta = self.root / 'etc/woow-image/image.json'
        meta.write_text(json.dumps(dict(json.loads(meta.read_text()), ci_scope='stage1')))
        self.sealer().run()
        self.assertEqual(json.loads((self.root / lib.SEAL_RECORD).read_text())['ci_scope'], 'stage1')
        result = verify.static_checks(context())
        check = next(c for c in result['checks'] if c['name'] == 'ci-scoped-image')
        self.assertEqual(check['status'], 'warn')
        self.assertIn('never shippable', check['detail'])
        self.assertIn('ci-scoped-image', result['warnings'])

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
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertTrue(result['passed'], result['failed'])
        checks = {c['name']: c for c in result['checks']}
        self.assertEqual(checks['snapd-device-identity']['status'], 'warn')
        self.assertIn('private-keys-v1 (not empty)', checks['snapd-device-identity']['detail'])
        self.assertIn('/var/lib/snapd/state.json', checks['snapd-device-identity']['detail'])
        self.assertIn('open blocker for an external release, accepted for internal images',
                      checks['snapd-device-identity']['detail'])
        # names only: never a value
        text = json.dumps(result)
        for value in ('fake-serial', 'fake device key'):
            self.assertNotIn(value, text)
        # a state.json without a serial is no finding
        write(self.root, 'var/lib/snapd/state.json', '{"data": {}}')
        (self.root / 'var/lib/snapd/device/private-keys-v1/abc').unlink()
        checks = {c['name']: c for c in verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['checks']}
        self.assertEqual(checks['snapd-device-identity']['status'], 'pass')
        # snapd is the only open release blocker left
        manifest = json.loads((IMAGE / 'seal-manifest.json').read_text())
        self.assertEqual([b['id'] for b in manifest['open_release_blockers']], ['snapd-device-identity'])

    def test_popularity_contest_on_the_sealed_tree_fails_verification(self):
        # build.py purges it (opt-in usage reports with a per-machine host ID); any trace fails the static check
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        name = 'package-absent:popularity-contest'
        status = self.root / 'var/lib/dpkg/status'
        other = 'Package: base-files\nStatus: install ok installed\nVersion: 13ubuntu10\n'
        write(self.root, 'var/lib/dpkg/status', other)
        self.assertTrue(verify.static_checks(context())['passed'])
        traces = {
            'etc/popularity-contest.conf': 'MY_HOSTID="0123456789abcdef0123456789abcdef"\nPARTICIPATE="no"\n',
            'etc/cron.daily/popularity-contest': '#!/bin/sh\n',
            'usr/sbin/popularity-contest': '#!/usr/bin/perl\n',
            'etc/cron.d/popularity-contest': '# cron\n',
        }
        for rel, text in traces.items():
            path = write(self.root, rel, text)
            result = verify.static_checks(context())
            self.assertIn(name, result['failed'], rel)
            detail = next(c['detail'] for c in result['checks'] if c['name'] == name)
            self.assertIn('/' + rel, detail)
            self.assertIn('rebuild and seal again', detail)
            self.assertNotIn('0123456789abcdef', json.dumps(result))  # names only
            path.unlink()
        for state, fails in (('install ok installed', True), ('deinstall ok config-files', True),
                             ('install reinstreq half-installed', True), ('purge ok not-installed', False)):
            status.write_text(other + '\nPackage: popularity-contest\nStatus: ' + state + '\nVersion: 1.77ubuntu1\n')
            result = verify.static_checks(context())
            self.assertEqual(name in result['failed'], fails, state)
            if fails:
                self.assertIn('dpkg status "' + state + '"', next(c['detail'] for c in result['checks'] if c['name'] == name))
        # dpkg can list a package in more than one stanza (one per architecture): a stanza other than
        # 'not-installed' counts in any position, here configuration files left behind
        purged = '\nPackage: popularity-contest\nStatus: purge ok not-installed\nArchitecture: amd64\n'
        left = '\nPackage: popularity-contest\nStatus: deinstall ok config-files\nArchitecture: i386\nVersion: 1.77ubuntu1\n'
        for order, stanzas in (('not-installed first', (purged, left)), ('config-files first', (left, purged))):
            status.write_text(other + ''.join(stanzas))
            result = verify.static_checks(context())
            self.assertIn(name, result['failed'], order)
            self.assertIn('dpkg status "deinstall ok config-files"',
                          next(c['detail'] for c in result['checks'] if c['name'] == name), order)
        status.write_text(other + purged + purged.replace('amd64', 'i386'))
        self.assertTrue(verify.static_checks(context())['passed'])  # not-installed in every stanza
        status.write_text(other)
        self.assertTrue(verify.static_checks(context())['passed'])

    def test_piweb_must_replace_its_preview_keys_before_every_start(self):
        # A known previewModeId skips Pi Web's password and origin checks. The image carries the build
        # machine's values, so the kept Pi Web launcher must replace them before every start (Pi Web 0.25.0+).
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        name = 'piweb-preview-key-rotation'
        check = lambda: next(c for c in verify.static_checks(context())['checks'] if c['name'] == name)
        self.assertEqual(check()['status'], 'warn')  # no Pi Web in this tree: nothing to look at
        self.assertIn('no Pi Web launcher at ~/.local/share/pi-agent/piweb/', check()['detail'])
        package = self.home + '/.local/share/pi-agent/piweb/lib/node_modules/@agegr/pi-web'
        rotating = ('const { preparePreviewSecrets } = require("./rotate-preview-secrets");\n'
                    'function start(nextDir) {\n  if (!preparePreviewSecrets(nextDir)) return;\n  spawnNext();\n}\n')
        launcher = write(self.root, package + '/bin/pi-web.js', rotating)
        helper = write(self.root, package + '/bin/rotate-preview-secrets.js', 'module.exports = {};\n')
        fake_id = 'not-a-real-preview-id-0000'
        write(self.root, package + '/.next/server/preview-props.json', json.dumps({'previewModeId': fake_id}))
        result = verify.static_checks(context())
        self.assertTrue(result['passed'], result['failed'])
        self.assertEqual(check()['status'], 'pass')
        self.assertIn('before every start', check()['detail'])
        self.assertNotIn(fake_id, json.dumps(result))  # the keys themselves are never read or shown
        imported = 'const { preparePreviewSecrets } = require("./rotate-preview-secrets");\n'
        older = {'no rotation (before 0.25.0)': 'function start(nextDir) {\n  spawnNext();\n}\n',
                 'imported but never called': imported + 'spawnNext();\n',
                 # only a call in the code rotates: comments are removed and strings emptied before the search
                 'call commented out with //': imported + 'function start(nextDir) {\n'
                                               '  // if (!preparePreviewSecrets(nextDir)) return;\n  spawnNext();\n}\n',
                 'call inside a /* */ comment': imported + '/*\nfunction start(nextDir) {\n'
                                                '  if (!preparePreviewSecrets(nextDir)) return;\n}\n*/\nspawnNext();\n',
                 'call commented out after an unclosed /*': imported + 'spawnNext();\n/*\n'
                                                            'if (!preparePreviewSecrets(nextDir)) return;\n',
                 'call only in strings': imported + 'const help = `\n  if (!preparePreviewSecrets(nextDir)) return;\n`;\n'
                                         'console.log("; preparePreviewSecrets(nextDir);");\nspawnNext();\n',
                 'only a definition': 'function preparePreviewSecrets(nextDir) {\n  return true;\n}\nspawnNext();\n',
                 'only a method of that name': 'class Rotator {\n  preparePreviewSecrets(nextDir) {\n    return true;\n'
                                               '  }\n}\nspawnNext();\n'}
        for case, text in older.items():
            launcher.write_text(text)
            result = verify.static_checks(context())
            self.assertIn(name, result['failed'], case)
            self.assertIn('needs Pi Web 0.25.0 or later', check()['detail'], case)
        # comment and string markers elsewhere do not hide a real call statement
        for case, text in {'a /* and a // inside strings and comments first':
                           'const docs = "https://docs.example.test/*"; // see /* there\n' + rotating,
                           'the guard on one line': imported + 'function start(nextDir) { '
                                                    'if (!preparePreviewSecrets(nextDir)) return; spawnNext(); }\n',
                           'a plain call statement': imported + 'preparePreviewSecrets(nextDir);\nspawnNext();\n',
                           'an awaited call statement': imported + 'async function start(nextDir) {\n'
                                                        '  await preparePreviewSecrets(nextDir);\n}\n'}.items():
            launcher.write_text(text)
            self.assertEqual(check()['status'], 'pass', case)
        launcher.write_text(rotating)
        helper.unlink()
        self.assertIn(name, verify.static_checks(context())['failed'])  # the call has nothing to call
        os.symlink('/opt/pi-web/rotate-preview-secrets.js', helper)  # leads to a missing file inside the tree
        self.assertIn(name, verify.static_checks(context())['failed'])
        write(self.root, 'opt/pi-web/rotate-preview-secrets.js', 'module.exports = {};\n')
        self.assertEqual(check()['status'], 'pass')  # followed inside the tree, as the device sees it
        # a versioned install: the package folder is a link to its versioned folder next to it
        versioned = self.root / (package + '-0.25.0')
        (self.root / package).rename(versioned)
        os.symlink(versioned.name, self.root / package)
        self.assertEqual(check()['status'], 'pass')
        (self.root / package).unlink()  # an absolute link starts at the root of the device's disk, not this machine
        os.symlink('/' + package + '-0.25.0', self.root / package)
        self.assertEqual(check()['status'], 'pass')
        (versioned / 'bin/pi-web.js').write_text(older['no rotation (before 0.25.0)'])
        self.assertIn(name, verify.static_checks(context())['failed'])

    def test_piweb_rotation_call_needs_the_start_of_a_statement(self):
        # Why the regex has its statement-start anchor: the same-line lookahead alone cannot tell a
        # definition whose brace is on the next line, an export or a method of another object from a call.
        anchor = [line for line in verify.PIWEB_ROTATION_CALL.pattern.split('\n') if 'where a statement starts' in line]
        self.assertEqual(len(anchor), 1)
        unanchored = re.compile(verify.PIWEB_ROTATION_CALL.pattern.replace(anchor[0], ''), re.M | re.X)
        looks_like_a_call = {
            'definition, brace on the next line': 'function preparePreviewSecrets(nextDir)\n{\n  return true;\n}\n',
            'exported definition, brace on the next line': 'export function preparePreviewSecrets(nextDir)\n{\n}\n',
            'async definition, brace on the next line': 'async function preparePreviewSecrets(nextDir)\n{\n}\n',
            'assigned function expression': 'const rotate = function preparePreviewSecrets(nextDir)\n{\n};\n',
            'method of another object': 'if (!rotator.preparePreviewSecrets(nextDir)) return;\n'}
        for case, text in looks_like_a_call.items():
            code = verify.js_code(text)
            self.assertIsNotNone(unanchored.search(code), case)  # without the anchor these would pass
            self.assertIsNone(verify.PIWEB_ROTATION_CALL.search(code), case)
        for case, text in {'the guard of Pi Web 0.25.0': 'if (!preparePreviewSecrets(nextDir)) return;\n',
                           'after another statement': 'spawnPrep(); preparePreviewSecrets(nextDir);\n',
                           'first in a block': 'function start(nextDir) {preparePreviewSecrets(nextDir);}\n'}.items():
            self.assertIsNotNone(verify.PIWEB_ROTATION_CALL.search(verify.js_code(text)), case)

    def test_ssh_is_masked_in_the_tree_and_verify_static_requires_it(self):
        self.sealer().run()
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        units = self.root / 'etc/systemd/system'
        result = verify.static_checks(context())
        self.assertTrue(result['passed'], result['failed'])
        checks = {c['name']: c for c in result['checks']}
        self.assertEqual(checks['ssh-masked']['status'], 'pass')
        self.assertIn('ssh.service and ssh.socket link to /dev/null', checks['ssh-masked']['detail'])
        # the enable link stays: unmasking later restores the package's own state
        self.assertEqual(os.readlink(units / 'sockets.target.wants/ssh.socket'), '/usr/lib/systemd/system/ssh.socket')
        for unit in ('ssh.socket', 'ssh.service'):
            mask = units / unit
            mask.unlink()
            result = verify.static_checks(context())
            self.assertIn('ssh-masked', result['failed'], unit)
            self.assertIn('not masked: ' + unit, next(c['detail'] for c in result['checks'] if c['name'] == 'ssh-masked'))
            mask.symlink_to('/usr/lib/systemd/system/' + unit)  # enabled or linked, not masked
            self.assertIn('ssh-masked', verify.static_checks(context())['failed'], unit)
            mask.unlink()
            mask.symlink_to('/dev/null')
        self.assertTrue(verify.static_checks(context())['passed'])
        # the package must stay so an engineer can turn SSH on for one device: a warning, not a failure
        (self.root / 'usr/sbin/sshd').unlink()
        result = verify.static_checks(context())
        self.assertTrue(result['passed'], result['failed'])
        check = next(c for c in result['checks'] if c['name'] == 'ssh-package-kept')
        self.assertEqual(check['status'], 'warn')
        self.assertIn('/usr/sbin/sshd', check['detail'])

    def test_ssh_masks_are_links_never_systemctl_and_replace_a_local_unit_copy(self):
        write(self.root, 'etc/systemd/system/ssh.service', '[Service]\nExecStart=/usr/sbin/sshd -D -o local\n')
        calls = []

        class Recorder:
            dry_run = False

            def run(self, args, **kw):
                calls.append([str(a) for a in args])
                raise AssertionError('seal of a test tree runs no command')

        self.sealer(runner=Recorder()).run()
        for unit in ('ssh.service', 'ssh.socket'):
            self.assertEqual(os.readlink(self.root / 'etc/systemd/system' / unit), '/dev/null', unit)
        self.assertEqual(calls, [])
        # on the build machine too: the masks are written into the tree, never by systemctl, so the
        # SSH session that runs seal keeps working until the power-off
        (self.root / 'etc/systemd/system/ssh.socket').unlink()
        sealer = self.sealer(runner=Recorder())
        sealer.system = True
        sealer.ssh_off('off')
        self.assertEqual(os.readlink(self.root / 'etc/systemd/system/ssh.socket'), '/dev/null')
        self.assertEqual(sealer.actions['ssh-off'], ['/etc/systemd/system/ssh.socket'])
        self.assertEqual(calls, [])

    def test_services_that_write_identity_files_when_they_stop_are_stopped_before_the_removal(self):
        # Found by the VM end-to-end run: seal removed these files, then the power-off let
        # systemd-random-seed save a new seed and NetworkManager write its state, so the captured
        # image carried both and verify.py static failed (removed:systemd-seeds, removed:network-identity).
        written_on_stop = {
            'systemd-random-seed.service': ['var/lib/systemd/random-seed'],
            'NetworkManager.service': ['var/lib/NetworkManager/NetworkManager.state',
                                       'var/lib/NetworkManager/seen-bssids', 'var/lib/NetworkManager/timestamps'],
        }
        root = self.root
        for rels in written_on_stop.values():
            for rel in rels:
                write(root, rel, 'build machine\n')

        class Machine:
            """A build machine where these two services write their files when they stop."""
            dry_run = False

            def __init__(self):
                self.active = set(written_on_stop)

            def stop(self, units):
                for unit in units:
                    if unit in self.active:
                        self.active.discard(unit)
                        for rel in written_on_stop[unit]:
                            write(root, rel, 'written when the service stopped\n')

            def run(self, args, **kw):
                args = [str(a) for a in args]
                if args[:2] == ['systemctl', 'stop']:
                    self.stop(args[2:])
                return subprocess.CompletedProcess(args, 0, '', '')

        machine = Machine()
        sealer = self.sealer(runner=machine)
        sealer.system = True
        sealer.stop_services()  # the order of Sealer.run: stop the services, then remove the files
        sealer.apply_entries()
        machine.stop(sorted(machine.active))  # the power-off after sealing stops whatever still runs
        for rels in written_on_stop.values():
            for rel in rels:
                self.assertFalse(lib.exists(root / rel), rel)

    def test_ssh_release_setting(self):
        plan = json.loads((IMAGE / 'first-boot-plan.json').read_text())
        self.assertEqual(plan['ssh']['delivered_devices'], 'off')  # decided 2026-12-27: no SSH by default
        self.assertNotIn('ssh_host_keys', plan['identity'])
        for wrong in ('no', '', None, True, 'OFF'):
            changed = dict(plan, ssh={'delivered_devices': wrong})
            with self.assertRaises(lib.Refusal) as refused:
                self.sealer(plan=changed).run()
            self.assertIn("ssh.delivered_devices must be 'off' or 'on'", str(refused.exception))
            self.assertEqual((self.root / 'etc/machine-id').read_text().strip(), BUILD_ID)  # nothing changed
        self.assertEqual((lib.ssh_setting(None, None), lib.ssh_setting({}, {}), lib.ssh_setting(plan, None)),
                         ('off', 'off', 'off'))
        self.assertEqual(lib.ssh_setting(dict(plan, ssh={'delivered_devices': 'on'}), {'ssh': 'off'}), 'off')  # seal wins
        self.assertEqual(lib.ssh_setting(plan, {'ssh': 'on'}), 'on')
        # 'on' keeps SSH: no masks, recorded, and verify static says so with a warning
        report = self.sealer(plan=dict(plan, ssh={'delivered_devices': 'on'})).run()
        self.assertFalse(lib.exists(self.root / 'etc/systemd/system/ssh.socket'))
        self.assertFalse(lib.exists(self.root / 'etc/systemd/system/ssh.service'))
        self.assertTrue(report['ssh'].startswith('on:'))
        self.assertEqual(json.loads((self.root / lib.SEAL_RECORD).read_text())['ssh'], 'on')
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertTrue(result['passed'], result['failed'])
        check = next(c for c in result['checks'] if c['name'] == 'ssh-masked')
        self.assertEqual(check['status'], 'warn')
        self.assertIn("release setting ssh 'on'", check['detail'])

    def test_shared_pi_runtime_is_kept_and_its_update_history_removed(self):
        pi = self.home + '/.local/share/pi-agent'
        vendor = write(self.root, pi + '/shared-runtime/node_modules/jose/dist/node/esm/key/import.js', VENDOR_EXAMPLE)
        write(self.root, pi + '/shared-runtime/src/runtime.mjs', 'export {}\n')
        write(self.root, pi + '/.shared-helper-history/change-AbCdEf/plan.json', '{"steps": []}')
        write(self.root, pi + '/.shared-helper-history/change-AbCdEf/before-helper.mjs', 'old helper\n')
        write(self.root, pi + '/.shared-runtime-completed-XyZ123/update/helpers.json', '{}')
        before = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertIn('removed:native-pi-update-history', before['failed'])
        report = self.sealer().run()
        self.assertTrue(report['kept']['native-pi-shared-runtime'])
        self.assertEqual(report['actions']['native-pi-update-history'], 2)
        self.assertFalse(lib.exists(self.root / pi / '.shared-helper-history'))
        self.assertFalse(lib.exists(self.root / pi / '.shared-runtime-completed-XyZ123'))
        self.assertEqual(vendor.read_text(), VENDOR_EXAMPLE)  # the runtime stays as it is
        result = verify.static_checks(verify.Context(self.root, user='woow', home=self.home))
        self.assertTrue(result['passed'], result['failed'])
        self.assertIn('~/.local/share/pi-agent/shared-runtime', verify.kept_program_dirs(
            verify.Context(self.root, user='woow', home=self.home)))
        # a new history folder left after sealing fails the check
        write(self.root, pi + '/.shared-runtime-completed-later/update/helpers.json', '{}')
        self.assertIn('removed:native-pi-update-history',
                      verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['failed'])

    def test_a_symlinked_kept_program_tree_is_skipped_at_its_target_next_to_the_link(self):
        # node -> node-v22.12.0-linux-x64 is the usual layout of a versioned install.
        pi = self.root / self.home / '.local/share/pi-agent'
        real = 'node-v22.12.0-linux-x64'
        write(pi, real + '/lib/node_modules/npm/docs/config.md', VENDOR_EXAMPLE)
        os.symlink(real, pi / 'node')
        self.sealer().run()
        self.assertTrue((pi / real / 'lib/node_modules/npm/docs/config.md').is_file())
        context = lambda: verify.Context(self.root, user='woow', home=self.home)
        result = verify.static_checks(context())
        self.assertTrue(result['passed'], result['failed'])
        self.assertIn('~/.local/share/pi-agent/' + real, verify.kept_program_dirs(context()))
        # an absolute link is read inside the tree, the way the device sees it
        (pi / 'node').unlink()
        os.symlink('/' + self.home + '/.local/share/pi-agent/' + real, pi / 'node')
        self.assertTrue(verify.static_checks(context())['passed'])
        # the canary is still searched for in the target
        left = write(pi, real + '/lib/left-behind.txt', 'build data ' + NEEDLE + '\n')
        self.assertEqual(verify.static_checks(context())['failed'], ['canary-not-in-kept-files'])
        left.unlink()
        # a link never hides anything else: a folder elsewhere, the parent, a removed folder, a loop
        write(self.root, self.home + '/.local/share/someapp/bundle/docs.md', VENDOR_EXAMPLE)
        write(pi, 'data/notes.md', VENDOR_EXAMPLE)
        for target in ('../someapp/bundle', '..', '.', 'data', 'node', '/' + self.home + '/.local/share/someapp/bundle',
                       '../../../../../../../../' + self.home + '/.local/share/someapp/bundle'):
            (pi / 'node').unlink()
            os.symlink(target, pi / 'node')
            result = verify.static_checks(context())
            detail = next(c['detail'] for c in result['checks'] if c['name'] == 'secret-scan')
            for rel in ('~/.local/share/someapp/bundle/docs.md', '~/.local/share/pi-agent/data/notes.md'):
                self.assertIn(rel + ' [private-key]', detail, target)
            self.assertEqual(verify.kept_program_dirs(context()), [], target)
        # links are read inside the tree: '..' stops at its top, a loop resolves to nothing
        self.assertEqual(lib.resolve_in_root(self.root, pi / 'node'), self.root / self.home / '.local/share/someapp/bundle')
        (pi / 'node').unlink()
        os.symlink('node', pi / 'node')
        self.assertIsNone(lib.resolve_in_root(self.root, pi / 'node'))
        self.assertIsNone(lib.resolve_in_root(self.root, self.outside / 'keep.txt'))  # not under the root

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
        self.assertEqual(report['actions']['ssh-off'], ['/etc/systemd/system/ssh.service', '/etc/systemd/system/ssh.socket'])
        self.assertFalse(lib.exists(self.root / 'etc/systemd/system/ssh.service'))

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



TCP_HEADER = '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n'


def tcp_line(local, remote, state):
    return f'   0: {local} {remote} {state} 00000000:00000000 00:00000000 00000000     0        0 1 1 0 100 0 0 10 0\n'


class DynamicSshTests(unittest.TestCase):
    """verify.py dynamic on a flashed device after its first boot: SSH stays off (release setting)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'device'
        self.seal = {'state': 'booted', 'service_user': 'woow', 'uid': 1000, 'service_home': '/home/woow', 'ssh': 'off',
                     'images': ['a' * 64], 'build_identity': {'ssh_host_key_sha256': [lib.sha256_bytes(b'AAAABUILD')]}}
        write(self.root, lib.SEAL_RECORD, json.dumps(self.seal))
        (self.root / 'etc/ssh').mkdir(parents=True)
        write(self.root, 'etc/ssh/sshd_config', 'PasswordAuthentication no\n')
        for unit in ('ssh.service', 'ssh.socket'):
            (self.root / 'etc/systemd/system').mkdir(parents=True, exist_ok=True)
            os.symlink('/dev/null', self.root / 'etc/systemd/system' / unit)
        # Cockpit listens on 9090; this device is a client of some other machine's SSH (remote port 22)
        write(self.root, 'proc/net/tcp', TCP_HEADER + tcp_line('00000000:2382', '00000000:0000', '0A') +
              tcp_line('0A0200C0:D2F0', '076433C6:0016', '01'))  # 192.0.2.10 -> 198.51.100.7:22
        write(self.root, 'proc/net/tcp6', TCP_HEADER + tcp_line('00000000000000000000000000000000:2382',
                                                                '00000000000000000000000000000000:0000', '0A'))

    def checks(self):
        class Quiet:
            def run(self, args, **kw):
                return subprocess.CompletedProcess(args, 0, '', '')

        ctx = verify.Context(self.root, user='woow', home='home/woow', runner=Quiet())
        return {c['name']: c for c in verify.dynamic_checks(ctx, http=lambda url: 200)['checks']}

    def test_ssh_off_device_passes_the_ssh_checks(self):
        checks = self.checks()
        for name in ('ssh-masked', 'no-ssh-listener', 'ssh-host-keys-absent'):
            self.assertEqual(checks[name]['status'], 'pass', name)
        self.assertEqual(checks['no-ssh-listener']['detail'], 'nothing listens on TCP port 22')
        self.assertNotIn('ssh-host-keys-new', checks)
        self.assertEqual(verify.listening_tcp_ports(self.root), {9090})

    def test_a_listener_on_port_22_or_an_unmasked_unit_fail_and_host_keys_warn(self):
        tcp6 = self.root / 'proc/net/tcp6'
        tcp6.write_text(tcp6.read_text() + tcp_line('00000000000000000000000000000000:0016',
                                                    '00000000000000000000000000000000:0000', '0A'))
        self.assertEqual(self.checks()['no-ssh-listener']['status'], 'fail')
        tcp6.write_text(TCP_HEADER)
        (self.root / 'proc/net/tcp').write_text(TCP_HEADER + tcp_line('00000000:0016', '00000000:0000', '0A'))
        self.assertEqual(self.checks()['no-ssh-listener']['status'], 'fail')
        (self.root / 'proc/net/tcp').unlink()
        tcp6.unlink()
        self.assertEqual(self.checks()['no-ssh-listener']['status'], 'warn')  # nothing to read: not a pass
        (self.root / 'etc/systemd/system/ssh.socket').unlink()
        check = self.checks()['ssh-masked']
        self.assertEqual((check['status'], check['detail']), ('fail', 'not masked: ssh.socket'))
        write(self.root, 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 AAAANEW device\n')
        # an openssh-server update creates keys on the device while both units stay masked: a warning
        check = self.checks()['ssh-host-keys-absent']
        self.assertEqual(check['status'], 'warn')
        self.assertIn('1 host key files, none of them a build machine key: made on this device', check['detail'])

    def test_each_unit_without_its_mask_fails(self):
        units = self.root / 'etc/systemd/system'
        for missing in (('ssh.socket',), ('ssh.service',), ('ssh.service', 'ssh.socket')):
            for unit in missing:
                (units / unit).unlink()
            check = self.checks()['ssh-masked']
            self.assertEqual((check['status'], check['detail']), ('fail', 'not masked: ' + ', '.join(missing)), missing)
            for unit in missing:
                os.symlink('/dev/null', units / unit)
        # a local unit file instead of the mask is not a mask either
        (units / 'ssh.service').unlink()
        write(self.root, 'etc/systemd/system/ssh.service', '[Service]\nExecStart=/usr/sbin/sshd -D\n')
        check = self.checks()['ssh-masked']
        self.assertEqual((check['status'], check['detail']), ('fail', 'not masked: ssh.service'))

    def test_a_build_machine_host_key_on_the_device_fails(self):
        # capture refuses a disk with host keys, so this needs a copy by hand; ssh-keygen -A would keep the key
        write(self.root, 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 AAAABUILD build\n')
        check = self.checks()['ssh-host-keys-absent']
        self.assertEqual(check['status'], 'fail')
        self.assertIn('host public keys from the build machine: 1 of 1;', check['detail'])
        self.assertNotIn('AAAABUILD', check['detail'])
        write(self.root, 'etc/ssh/ssh_host_rsa_key.pub', 'ssh-rsa AAAANEWRSA device\n')  # one more, made here
        check = self.checks()['ssh-host-keys-absent']
        self.assertEqual((check['status'], check['detail'].split(';')[0]),
                         ('fail', 'host public keys from the build machine: 1 of 2'))
        (self.root / 'etc/ssh/ssh_host_ed25519_key.pub').unlink()
        check = self.checks()['ssh-host-keys-absent']
        self.assertEqual(check['status'], 'warn')  # only keys made on this device are left
        self.assertIn('none of them a build machine key', check['detail'])

    def test_a_release_that_keeps_ssh_checks_for_new_host_keys(self):
        write(self.root, lib.SEAL_RECORD, json.dumps(dict(self.seal, ssh='on')))
        write(self.root, 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 AAAANEW device\n')
        checks = self.checks()
        self.assertEqual(checks['ssh-host-keys-new']['status'], 'pass')
        for name in ('ssh-masked', 'no-ssh-listener', 'ssh-host-keys-absent'):
            self.assertNotIn(name, checks)
        write(self.root, 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 AAAABUILD build\n')
        self.assertEqual(self.checks()['ssh-host-keys-new']['status'], 'fail')  # still the build machine key


class DynamicUserManagerPamTests(unittest.TestCase):
    """verify.py dynamic: build.py's local systemd-user PAM file until the initial password is changed."""

    setUp = DynamicSshTests.setUp  # the same flashed device after its first boot
    checks = DynamicSshTests.checks

    def device(self, last_change, local=True):
        write(self.root, 'etc/shadow', f'root:*:20000:0:99999:7:::\nwoow:$y$j9T$salt$hash:{last_change}:0:99999:7:::\n')
        write(self.root, lib.PAM_SYSTEMD_USER_VENDOR, VENDOR_SYSTEMD_USER_PAM)
        path = self.root / lib.PAM_SYSTEMD_USER
        if local:
            write(self.root, lib.PAM_SYSTEMD_USER, lib.user_manager_pam(VENDOR_SYSTEMD_USER_PAM, 'woow'))
        elif path.exists():
            path.unlink()
        return self.checks()[verify.PAM_CHECK]

    def test_the_file_is_needed_until_the_initial_password_is_changed(self):
        self.assertEqual(self.device('0')['status'], 'pass')
        check = self.device('0', local=False)
        self.assertEqual(check['status'], 'fail')
        self.assertIn('will not start after a reboot', check['detail'])
        check = self.device('20500', local=False)  # login-check removed it after the change
        self.assertEqual(check['status'], 'pass')
        self.assertIn('vendor file applies again', check['detail'])
        self.assertEqual(self.device('20500')['status'], 'pass')  # removal pending: the timer runs every 2 minutes

    def test_drift_and_foreign_files_warn_on_the_device(self):
        self.device('0')
        (self.root / lib.PAM_SYSTEMD_USER_VENDOR).write_text(VENDOR_SYSTEMD_USER_PAM + 'session optional pam_env.so\n')
        self.assertEqual(self.checks()[verify.PAM_CHECK]['status'], 'warn')
        (self.root / lib.PAM_SYSTEMD_USER).write_text('account required pam_permit.so\n')
        self.assertEqual(self.checks()[verify.PAM_CHECK]['status'], 'warn')


class DynamicCiScopeTests(unittest.TestCase):
    """verify.py dynamic on a device flashed from a CI-scoped image (build.py --ci-scope, CI virtual machines only):
    what the scope does not install is named, never failed; every other device is checked as before."""

    setUp = DynamicSshTests.setUp  # the same flashed device after its first boot
    PLAN = lib.load_json(IMAGE / 'first-boot-plan.json')

    def scoped(self, scope, image=True, seal=True, plan=True):
        """Record the scope the way build.py (image.json, the installed plan) and seal.py (the seal record) do."""
        if image:
            write(self.root, 'etc/woow-image/image.json', json.dumps({'release': 'r', 'ci_scope': scope}))
        if seal:
            write(self.root, lib.SEAL_RECORD, json.dumps(dict(self.seal, ci_scope=scope)))
        return build.scoped_first_boot_plan(self.PLAN, scope) if plan else self.PLAN

    def checks(self, plan=None, secrets='', secrets_exit=0, down=()):
        asked = []

        class Device:
            def run(self, args, **kw):
                if args[:3] == ['podman', 'secret', 'ls']:
                    return subprocess.CompletedProcess(args, secrets_exit, secrets, '')
                return subprocess.CompletedProcess(args, 0, '', '')

        def http(url):
            name = next(n for n, u in verify.HTTP.items() if u == url)
            asked.append(name)
            return 'URLError' if name in down else 200

        ctx = verify.Context(self.root, user='woow', home='home/woow', runner=Device(), plan=plan or self.PLAN)
        return {c['name']: c for c in verify.dynamic_checks(ctx, http=http)['checks']}, asked

    def test_a_device_of_a_normal_image_answers_on_every_entry_point(self):
        checks, asked = self.checks(secrets='app-db\n', down=('litellm',))
        self.assertEqual(asked, list(verify.HTTP))
        self.assertEqual((checks['http-entry-points']['status'], checks['http-entry-points']['detail']),
                         ('fail', 'litellm=URLError'))
        self.assertEqual(checks['ci-scoped-image']['status'], 'pass')
        self.assertEqual(checks['podman-secrets-created']['status'], 'pass')
        self.assertFalse([name for name, c in checks.items() if 'outside_ci_scope' in c])
        checks, _ = self.checks()  # no service secret on a device that installs every application
        self.assertEqual(checks['podman-secrets-created']['status'], 'fail')

    def test_stage2_asks_only_for_the_applications_of_its_scope(self):
        plan = self.scoped('stage2')
        checks, asked = self.checks(plan, secrets='emqx-dashboard\nn8n-db\n')
        self.assertEqual(asked, ['cockpit', 'emqx', 'n8n', 'pi-web'])
        check = checks['http-entry-points']
        self.assertEqual((check['status'], check['outside_ci_scope']), ('pass', ['ha', 'nextcloud', 'odoo', 'litellm']))
        self.assertEqual(check['detail'], 'not asked, outside CI scope stage2: ha, nextcloud, odoo, litellm')
        self.assertEqual(checks['ci-scoped-image']['status'], 'warn')
        self.assertEqual(checks['podman-secrets-created']['status'], 'pass')
        self.assertNotIn('outside_ci_scope', checks['podman-secrets-created'])
        # an application of the scope, Cockpit and Pi Web still have to answer; its packages need their secrets
        for down in ('emqx', 'n8n', 'cockpit', 'pi-web'):
            check = self.checks(plan, secrets='emqx-dashboard\n', down=(down,))[0]['http-entry-points']
            self.assertEqual(check['status'], 'fail', down)
            self.assertTrue(check['detail'].startswith(down + '=URLError; not asked'), check['detail'])
        self.assertEqual(self.checks(plan)[0]['podman-secrets-created']['status'], 'fail')

    def test_stage1_installs_no_application(self):
        plan = self.scoped('stage1')
        checks, asked = self.checks(plan)
        self.assertEqual(asked, ['cockpit', 'pi-web'])
        self.assertEqual(checks['http-entry-points']['outside_ci_scope'],
                         ['ha', 'emqx', 'n8n', 'nextcloud', 'odoo', 'litellm'])
        check = checks['podman-secrets-created']
        self.assertEqual((check['status'], check['outside_ci_scope']), ('pass', [verify.NO_APPLICATION]))
        self.assertIn('CI scope stage1 installs no application', check['detail'])
        self.assertEqual(self.checks(plan, secrets_exit=125)[0]['podman-secrets-created']['status'], 'fail')
        self.assertEqual(self.checks(plan, down=('pi-web',))[0]['http-entry-points']['status'], 'fail')

    def test_a_scope_that_the_records_do_not_agree_on_changes_nothing(self):
        for missing in ('image', 'seal', 'plan'):
            with self.subTest(missing=missing):
                self.setUp()
                plan = self.scoped('stage2', **{missing: False})
                checks, asked = self.checks(plan, secrets='emqx-dashboard\n')
                self.assertEqual(asked, list(verify.HTTP))
                self.assertEqual(checks['ci-scoped-image']['status'], 'warn')
                self.assertIn('do not name the same one', checks['ci-scoped-image']['detail'])
                self.assertFalse([name for name, c in checks.items() if 'outside_ci_scope' in c])
        self.setUp()
        self.scoped('stage1')
        checks, asked = self.checks(self.scoped('stage2', image=False, seal=False))  # stage1 records, stage2 plan
        self.assertEqual(asked, list(verify.HTTP))
        self.assertEqual(checks['podman-secrets-created']['status'], 'fail')

    def test_an_apps_step_without_apps_installs_every_application(self):
        plan = self.scoped('stage2')
        plan['user_steps'] = [dict(s, args=[]) if s.get('release_action') == 'apps' else s for s in plan['user_steps']]
        checks, asked = self.checks(plan, secrets='x\n')
        self.assertEqual(asked, list(verify.HTTP))
        self.assertNotIn('outside_ci_scope', checks['http-entry-points'])


class DynamicComponentTests(unittest.TestCase):
    """verify.py dynamic for the build components on a device after its first boot."""

    SALT = '7' * 32

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'device'
        home = 'home/woow'
        self.home = self.root / home
        seal_record = {'state': 'booted', 'service_user': 'woow', 'uid': 1000, 'service_home': '/home/woow',
                       'ssh': 'off', 'images': ['a' * 64],
                       'mcp_path_tokens': {'salt': self.SALT,
                                           'build_fingerprints': {'emqx-mcp-admin': lib.token_fingerprint(self.SALT, 'b' * 64)}}}
        write(self.root, lib.SEAL_RECORD, json.dumps(seal_record))
        write(self.root, 'etc/woow-image/image.json', json.dumps({'release': 'test-release'}))
        build_components(self.root, home)
        for product in ('emqx', 'n8n'):
            write(self.root, f'{home}/.config/containers/systemd/{product}-mcp-admin.container',
                  f'[Container]\nContainerName={product}-mcp-admin\n')
        self.tokens = {'emqx-mcp-admin': 'e' * 64, 'n8n-mcp-admin': 'f' * 64}
        write(self.root, f'{home}/{lib.USER_STEPS}/mcp-edge-tokens.json', json.dumps(
            {'products': {name: {'state': 'present', 'fingerprint': lib.token_fingerprint(self.SALT, token)}
                          for name, token in self.tokens.items()}}))
        self.units = {'podman-hc-watchdog.timer': ('active', 'yes'), 'podman-hc-watchdog.path': ('active', 'yes'),
                      'headscale-ngrok.service': ('inactive', 'no'), 'apporo-cockpit-tunnel.service': ('inactive', 'no')}
        # systemctl show besides ActiveState and ConditionResult: LoadState (default loaded), ConditionTimestampMonotonic
        # (default: evaluated on this boot; '0': never) and DropInPaths (a gated unit carries its account gate)
        self.loads, self.stamps = {}, {}
        self.dropins = {unit: ['/usr/lib/systemd/user/service.d/10-timeout-abort.conf',
                               str(self.home / '.config/systemd/user' / (unit + '.d') / lib.ACCOUNT_DROPIN)]
                        for unit in ('headscale-ngrok.service', 'apporo-cockpit-tunnel.service')}

    def checks(self, plan=None):
        test = self

        class Device:
            def run(self, args, **kw):
                args = [str(a) for a in args]
                if args[:3] == ['systemctl', '--user', 'show']:
                    unit = args[-1]
                    active, condition = test.units.get(unit, ('inactive', ''))
                    shown = {'LoadState': test.loads.get(unit, 'loaded'), 'ActiveState': active,
                             'ConditionResult': condition, 'ConditionTimestampMonotonic': test.stamps.get(unit, '8123456'),
                             'DropInPaths': ' '.join(test.dropins.get(unit, []))}
                    asked = [a.removeprefix('--property=') for a in args if a.startswith('--property=')]
                    return subprocess.CompletedProcess(args, 0, ''.join(f'{k}={shown[k]}\n' for k in asked), '')
                if args[:2] == ['podman', 'exec']:
                    token = test.tokens.get(args[2])
                    if token is None:
                        return subprocess.CompletedProcess(args, 125, '', 'no such container')
                    return subprocess.CompletedProcess(args, 0, json.dumps({'mcp_auth_token': token}), '')
                return subprocess.CompletedProcess(args, 0, '', '')

        ctx = verify.Context(self.root, user='woow', home='home/woow', runner=Device(),
                             plan=plan or lib.load_json(IMAGE / 'first-boot-plan.json'))
        return {c['name']: c for c in verify.dynamic_checks(ctx, http=lambda url: 200)['checks']}

    def test_a_device_with_every_component_passes_and_names_what_waits_for_an_account(self):
        checks = self.checks()
        for name in ('component-hc-watchdog', 'component-mcp-edge-tokens', 'component-account-gated',
                     'component-woowtechbot'):
            self.assertEqual(checks[name]['status'], 'pass', (name, checks[name]['detail']))
            self.assertNotIn('outside_ci_scope', checks[name])
        for step in verify.COMPONENT_STEPS:
            self.assertNotIn('build-step:' + step, checks)
        gated = checks['component-account-gated']['detail']
        self.assertIn('headscale-ngrok.service inactive, its account gate loaded; skipped by its account gate on this '
                      'boot (condition no); waits for', gated)
        self.assertIn('create ~/.config/woow-image/accounts/apporo-tunnel.ready', gated)
        self.assertIn('2 MCP products, each with its own token', checks['component-mcp-edge-tokens']['detail'])
        self.assertNotIn('e' * 64, json.dumps(checks))

    def test_each_component_problem_fails(self):
        self.units['podman-hc-watchdog.path'] = ('inactive', 'yes')
        self.assertEqual(self.checks()['component-hc-watchdog']['status'], 'fail')
        self.units['podman-hc-watchdog.path'] = ('active', 'yes')
        self.tokens['emqx-mcp-admin'] = 'b' * 64  # the build machine's token
        check = self.checks()['component-mcp-edge-tokens']
        self.assertEqual(check['status'], 'fail')
        self.assertIn("emqx-mcp-admin: the MCP token is the build machine's", check['detail'])
        self.tokens['emqx-mcp-admin'] = 'e' * 64
        del self.tokens['n8n-mcp-admin']
        self.assertIn('n8n-mcp-admin has no MCP token', self.checks()['component-mcp-edge-tokens']['detail'])
        self.tokens['n8n-mcp-admin'] = 'a' * 64  # rotated on the device since first boot: still its own
        check = self.checks()['component-mcp-edge-tokens']
        self.assertEqual(check['status'], 'pass')
        self.assertIn('rotated since first boot: n8n-mcp-admin', check['detail'])
        (self.home / lib.USER_STEPS / 'mcp-edge-tokens.json').unlink()
        self.assertIn('did not record the step mcp-edge-tokens', self.checks()['component-mcp-edge-tokens']['detail'])
        self.units['headscale-ngrok.service'] = ('active', 'yes')  # running without its account
        check = self.checks()['component-account-gated']
        self.assertEqual(check['status'], 'fail')
        self.assertIn('headscale-ngrok.service runs without its account', check['detail'])
        write(self.root, 'home/woow/.config/woow-image/accounts/headscale-ngrok.ready', '')
        self.assertEqual(self.checks()['component-account-gated']['status'], 'pass')
        self.units['headscale-ngrok.service'] = ('failed', 'yes')
        self.assertIn('its account is set up', self.checks()['component-account-gated']['detail'])

    def test_a_gated_unit_systemd_never_tried_to_start_is_named_so_and_its_gate_must_be_loaded(self):
        # ConditionResult=no with ConditionTimestampMonotonic=0: systemd never evaluated the condition (CI stage 2:
        # headscale-ngrok's Network=headscale.network has no network unit without Headscale, so nothing starts it)
        self.stamps['headscale-ngrok.service'] = '0'
        check = self.checks()['component-account-gated']
        self.assertEqual(check['status'], 'pass', check['detail'])
        self.assertIn('headscale-ngrok.service inactive, its account gate loaded; not attempted on this boot: systemd '
                      'never evaluated its condition', check['detail'])
        self.assertNotIn('headscale-ngrok.service inactive, its account gate loaded; skipped', check['detail'])
        self.assertIn('apporo-cockpit-tunnel.service inactive, its account gate loaded; skipped by its account gate',
                      check['detail'])
        # the loaded unit must carry the account gate, whether or not systemd tried to start it
        self.dropins['headscale-ngrok.service'] = self.dropins['headscale-ngrok.service'][:1]
        check = self.checks()['component-account-gated']
        self.assertEqual(check['status'], 'fail')
        self.assertIn('headscale-ngrok.service: the loaded unit does not carry its account gate', check['detail'])
        self.dropins['headscale-ngrok.service'] = []
        self.assertEqual(self.checks()['component-account-gated']['status'], 'fail')
        self.dropins['headscale-ngrok.service'] = [str(self.home / '.config/systemd/user/headscale-ngrok.service.d'
                                                       / lib.ACCOUNT_DROPIN)]
        self.assertEqual(self.checks()['component-account-gated']['status'], 'pass')
        # a Quadlet the generator did not turn into a unit
        self.loads['apporo-cockpit-tunnel.service'] = 'not-found'
        check = self.checks()['component-account-gated']
        self.assertEqual(check['status'], 'fail')
        self.assertIn('apporo-cockpit-tunnel.service is not-found', check['detail'])

    def test_woowtechbot_is_on_the_device_exactly_when_the_image_says_so(self):
        write(self.root, 'etc/woow-image/image.json', json.dumps({'release': 'test-release',
                                                                  'internal_only_components': ['woowtechbot']}))
        self.assertEqual(self.checks()['component-woowtechbot']['status'], 'fail')
        write(self.root, 'home/woow/.config/containers/systemd/woowtechbot.container', '[Container]\nContainerName=woowtechbot\n')
        check = self.checks()['component-woowtechbot']
        self.assertEqual(check['status'], 'pass')
        self.assertIn('INTERNAL-ONLY device', check['detail'])

    def test_a_ci_device_names_the_mcp_products_and_the_private_tunnel_image_it_leaves_out(self):
        steps = {step: 'done' for step in verify.COMPONENT_STEPS}
        steps['component-woowtechbot'] = 'outside-ci-scope'
        write(self.root, lib.SYSTEM_STATE + '/build-record.json', json.dumps({'steps': steps}))
        record = self.home / '.local/state/woow-release/test-release/components.json'
        record.write_text(json.dumps(dict(json.loads(record.read_text()),
                                          **{'apporo-ingress': {'state': 'account-gated', 'image': 'not-in-this-build'}})))
        for product in ('emqx', 'n8n'):
            (self.home / f'.config/containers/systemd/{product}-mcp-admin.container').unlink()
        # not a CI-scoped image: an image left out is a failure, and so is an edge without MCP products
        checks = self.checks()
        self.assertEqual(checks['component-account-gated']['status'], 'fail')
        self.assertEqual(checks['component-mcp-edge-tokens']['status'], 'fail')
        self.assertEqual(checks['build-step:component-woowtechbot']['status'], 'fail')  # 'outside-ci-scope' needs a CI scope
        write(self.root, 'etc/woow-image/image.json', json.dumps({'release': 'test-release', 'ci_scope': 'stage2'}))
        write(self.root, lib.SEAL_RECORD, json.dumps(dict(json.loads((self.root / lib.SEAL_RECORD).read_text()),
                                                          ci_scope='stage2')))
        plan = build.scoped_first_boot_plan(lib.load_json(IMAGE / 'first-boot-plan.json'), 'stage2')
        checks = self.checks(plan)
        gated, tokens = checks['component-account-gated'], checks['component-mcp-edge-tokens']
        self.assertEqual((gated['status'], gated['outside_ci_scope']),
                         ('pass', ['apporo-cockpit-tunnel image (private material)']))
        self.assertEqual((tokens['status'], tokens['outside_ci_scope']), ('pass', [verify.NO_MCP_PRODUCT]))
        self.assertFalse({'component-woowtechbot', 'build-step:component-woowtechbot'} & set(checks))
        # woowtechbot is named outside the CI scope like the other private images, never asked for
        left = checks['build-components']
        self.assertEqual((left['status'], left['outside_ci_scope']), ('pass', ['woowtechbot (internal-only image)']))
        # a full image names nothing outside a scope
        self.assertNotIn('build-components', self.checks())


class UpgradeHoldTests(unittest.TestCase):
    """Unattended upgrades on a delivered device: on, but held until first boot has finished; needrestart never
    restarts the first-boot units (run 52235406336: an upgrade during boot 1 restarted woow-first-boot.service)."""

    setUp = SealTests.setUp

    def sealed(self):
        seal.Sealer(self.root, 'woow', home=self.home, uid=os.getuid(), gid=os.getgid()).run()
        return lambda: {c['name']: c for c in verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['checks']}

    def test_seal_writes_the_hold_and_the_needrestart_override_and_verify_static_checks_both(self):
        checks = self.sealed()
        for unit in lib.UPGRADE_HOLD_UNITS:
            text = (self.root / 'etc/systemd/system' / (unit + '.d') / lib.UPGRADE_HOLD_DROPIN).read_text()
            self.assertIn('\nAfter=woow-first-boot-identity.service woow-first-boot.service\n', text)
            self.assertNotIn('Condition', text)  # held, never skipped: the timers keep their schedule
        self.assertIn('override_rc', (self.root / lib.NEEDRESTART_CONF).read_text())
        for name in ('upgrade-hold', 'needrestart-first-boot', 'upgrade-timers-enabled'):
            self.assertEqual(checks()[name]['status'], 'pass', name)
        self.assertTrue(verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['passed'])
        def units():
            return self.root / 'etc/systemd/system'

        def hold():
            return units() / 'apt-daily-upgrade.service.d' / lib.UPGRADE_HOLD_DROPIN
        for name, change, check in (
                ('hold missing', lambda: hold().unlink(), 'upgrade-hold'),
                ('hold without the first-boot unit', lambda: hold().write_text(lib.UPGRADE_HOLD_TEXT.replace(' woow-first-boot.service', '')), 'upgrade-hold'),
                ('hold as a link', lambda: (hold().unlink(), hold().symlink_to(self.root / 'etc/hostname')), 'upgrade-hold'),
                ('needrestart override missing', lambda: (self.root / lib.NEEDRESTART_CONF).unlink(), 'needrestart-first-boot'),
                ('needrestart override changed', lambda: (self.root / lib.NEEDRESTART_CONF).write_text(
                    lib.NEEDRESTART_TEXT.replace('= 0;', '= 1;')), 'needrestart-first-boot'),
                ('timer not enabled', lambda: (units() / 'timers.target.wants/apt-daily-upgrade.timer').unlink(), 'upgrade-timers-enabled'),
                ('timer masked', lambda: (units() / 'apt-daily.timer').symlink_to('/dev/null'), 'upgrade-timers-enabled')):
            with self.subTest(name):
                self.setUp()
                checks = self.sealed()
                change()
                found = checks()[check]
                self.assertEqual(found['status'], 'fail', found)
                self.assertFalse(verify.static_checks(verify.Context(self.root, user='woow', home=self.home))['passed'])

    @unittest.skipUnless(shutil.which('perl'), 'needs perl, which needrestart is written in')
    def test_needrestart_reads_the_override_as_never_restart_for_the_first_boot_units_only(self):
        conf = Path(self.tmp.name) / 'woow-image.conf'
        conf.write_text(lib.NEEDRESTART_TEXT)
        names = [*lib.NEEDRESTART_KEPT_UNITS, 'woowtech-piweb-gateway.service', 'ssh.service', 'woow-first-bootx.service']
        # needrestart's own lookup: the first override_rc pattern that matches the unit gives its default
        program = ('our %nrconf = (override_rc => {qr(^bluetooth) => 0}); do $ARGV[0]; die $@ if $@; shift @ARGV; '
                   'for my $u (@ARGV) { my $o = 1; for my $re (keys %{$nrconf{override_rc}}) '
                   '{ if ($u =~ /$re/) { $o = $nrconf{override_rc}->{$re}; last } } print "$u $o\\n" }')
        out = subprocess.run(['perl', '-we', program, str(conf), *names], capture_output=True, text=True, check=True).stdout
        self.assertEqual(dict(line.split() for line in out.splitlines()),
                         {**{u: '0' for u in lib.NEEDRESTART_KEPT_UNITS}, 'woowtech-piweb-gateway.service': '1',
                          'ssh.service': '1', 'woow-first-bootx.service': '1'})

    def test_verify_dynamic_needs_the_timers_active_again_and_the_hold_loaded(self):
        device = DynamicSshTests.setUp
        device(self)
        shown = {'apt-daily.timer': 'ActiveState=active\nUnitFileState=enabled\n',
                 'apt-daily-upgrade.timer': 'ActiveState=active\nUnitFileState=enabled\n'}
        for unit in lib.UPGRADE_HOLD_UNITS:
            shown[unit] = ('After=network-online.target woow-first-boot-identity.service woow-first-boot.service\n'
                           f'DropInPaths=/etc/systemd/system/{unit}.d/{lib.UPGRADE_HOLD_DROPIN}\n')

        class Device:
            def run(self, args, **kw):
                if args[:2] == ['systemctl', 'show']:
                    return subprocess.CompletedProcess(args, 0, shown.get(args[-1], ''), '')
                return subprocess.CompletedProcess(args, 0, '', '')

        def checks():
            ctx = verify.Context(self.root, user='woow', home='home/woow', runner=Device())
            return {c['name']: c for c in verify.dynamic_checks(ctx, http=lambda url: 200)['checks']}
        found = checks()
        self.assertEqual(found['upgrade-timers-active']['status'], 'pass')
        self.assertEqual(found['upgrade-hold-loaded']['status'], 'pass')
        good = dict(shown)
        for name, unit, text, check in (
                ('timer still held', 'apt-daily-upgrade.timer', 'ActiveState=inactive\nUnitFileState=enabled\n', 'upgrade-timers-active'),
                ('timer disabled', 'apt-daily.timer', 'ActiveState=active\nUnitFileState=disabled\n', 'upgrade-timers-active'),
                ('nothing shown', 'apt-daily.timer', '', 'upgrade-timers-active'),
                ('not ordered after first boot', 'apt-daily-upgrade.service',
                 f'After=network-online.target\nDropInPaths=/etc/systemd/system/apt-daily-upgrade.service.d/{lib.UPGRADE_HOLD_DROPIN}\n',
                 'upgrade-hold-loaded'),
                ('hold drop-in not loaded', 'apt-daily.service',
                 'After=woow-first-boot-identity.service woow-first-boot.service\nDropInPaths=\n', 'upgrade-hold-loaded')):
            with self.subTest(name):
                shown.clear()
                shown.update(good, **{unit: text})
                found = checks()[check]
                self.assertEqual(found['status'], 'fail', found)
                self.assertIn(unit, found['detail'])


class AcceptanceChecklistTests(unittest.TestCase):
    def test_both_languages_carry_the_same_item_ids(self):
        import re
        docs = IMAGE.parent / 'docs'
        ids = {}
        for name in ('golden-image-acceptance.md', 'golden-image-acceptance.zh-TW.md'):
            ids[name] = re.findall(r'^\| ([A-K][0-9]+b?) \|', (docs / name).read_text(), re.M)
        self.assertEqual(ids['golden-image-acceptance.md'], ids['golden-image-acceptance.zh-TW.md'])
        english = ids['golden-image-acceptance.md']
        self.assertEqual(len(english), len(set(english)))
        for item in ('B9', 'C5', 'D7', 'D8', 'F15', 'F16'):  # popularity-contest and SSH off
            self.assertIn(item, english)


class DynamicNativeCliTests(unittest.TestCase):
    """verify.py dynamic: Claude Code and Codex on the device are the versions build.py recorded in image.json."""

    setUp = DynamicSshTests.setUp  # the same flashed device after its first boot

    def checks(self, versions=None):
        home = self.root / 'home/woow'
        versions = versions or {}

        class Versions:
            def run(self, args, **kw):
                name = Path(args[0]).name
                if args[1:] == ['--version'] and str(Path(args[0]).parent) == str(home / verify.NATIVE_BIN):
                    if name in versions:
                        return subprocess.CompletedProcess(args, 0, versions[name] + ' (Fake Code)\n', '')
                    return subprocess.CompletedProcess(args, 127, '', 'not found')
                return subprocess.CompletedProcess(args, 0, '', '')

        ctx = verify.Context(self.root, user='woow', home='home/woow', runner=Versions())
        return {c['name']: c for c in verify.dynamic_checks(ctx, http=lambda url: 200)['checks']}

    def test_native_cli_versions_follow_image_json(self):
        self.assertEqual(self.checks()['native-cli-versions']['status'], 'warn')  # an image without the record
        write(self.root, 'etc/woow-image/image.json', json.dumps({'native_clis': {'claude': '2.1.346', 'codex': '0.177.4'}}))
        check = self.checks({'claude': '2.1.346', 'codex': '0.177.4'})['native-cli-versions']
        self.assertEqual((check['status'], check['detail']), ('pass', 'claude 2.1.346, codex 0.177.4'))
        check = self.checks({'claude': '2.1.296', 'codex': '0.177.4'})['native-cli-versions']
        self.assertEqual((check['status'], check['detail']), ('fail', 'claude 2.1.296 (release 2.1.346)'))
        check = self.checks({'claude': '2.1.346'})['native-cli-versions']
        self.assertEqual((check['status'], check['detail']), ('fail', 'codex not found (release 0.177.4)'))
        write(self.root, 'etc/woow-image/image.json', json.dumps({'native_clis': {'../../bin/sh': '1.0.0'}}))
        self.assertEqual(self.checks()['native-cli-versions']['status'], 'warn')

    def test_a_missing_or_other_record_fails_when_the_release_pins_cli_versions(self):
        # The release's provenance.json in the service account's repository copy is the reference, not image.json.
        repo = '.local/share/woow-image/repo'
        provenance = f'home/woow/{repo}/distribution/releases/2026.12.27-rc1/provenance.json'
        pins = {'claude': {'version': '2.1.346'}, 'codex': {'version': '0.177.4'}}
        write(self.root, provenance, json.dumps({'native': {'cli_pins': {'packages': pins}}}))
        image = {'release': '2026.12.27-rc1', 'user_repo': repo}
        good = {'claude': '2.1.346', 'codex': '0.177.4'}
        write(self.root, 'etc/woow-image/image.json', json.dumps(image))
        check = self.checks(good)['native-cli-versions']
        self.assertEqual((check['status'], check['detail']),
                         ('fail', 'image.json records no native CLI versions; release 2026.12.27-rc1 pins '
                                  'claude 2.1.346, codex 0.177.4'))
        for recorded in ({'claude': '2.1.296', 'codex': '0.162.1'}, {'claude': '2.1.346'}, {'native_clis': 'x'}):
            write(self.root, 'etc/woow-image/image.json', json.dumps(dict(image, native_clis=recorded)))
            with self.subTest(recorded=recorded):
                check = self.checks(good)['native-cli-versions']
                self.assertEqual(check['status'], 'fail')
                self.assertIn('release 2026.12.27-rc1 pins claude 2.1.346, codex 0.177.4', check['detail'])
        write(self.root, 'etc/woow-image/image.json', json.dumps(dict(image, native_clis=good)))
        check = self.checks(good)['native-cli-versions']
        self.assertEqual((check['status'], check['detail']), ('pass', 'claude 2.1.346, codex 0.177.4'))
        self.assertEqual(self.checks(dict(good, claude='2.1.296'))['native-cli-versions']['status'], 'fail')
        # a release that pins no CLI keeps the installer's own: no record is only a warning then
        write(self.root, provenance, json.dumps({'native': {}}))
        write(self.root, 'etc/woow-image/image.json', json.dumps(image))
        self.assertEqual(self.checks()['native-cli-versions']['status'], 'warn')
        # the provenance path is built from image.json only with plain names: each of these would reach the
        # same provenance.json, but is not read (no record is then only a warning, as before)
        write(self.root, provenance, json.dumps({'native': {'cli_pins': {'packages': pins}}}))
        for changed in ({'release': '../releases/2026.12.27-rc1'}, {'user_repo': str(self.root / 'home/woow' / repo)},
                        {'user_repo': repo + '/../repo'}):
            write(self.root, 'etc/woow-image/image.json', json.dumps(dict(image, **changed)))
            with self.subTest(changed=changed):
                self.assertEqual(self.checks()['native-cli-versions']['status'], 'warn')


if __name__ == '__main__':
    unittest.main()
