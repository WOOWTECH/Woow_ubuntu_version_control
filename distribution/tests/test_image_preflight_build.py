import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

IMAGE = Path(__file__).resolve().parents[1] / 'image'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, IMAGE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


preflight = load('golden_preflight_test', 'preflight.py')
build = load('golden_build_test', 'build.py')

FRESH = {'os': {'ID': 'ubuntu', 'VERSION_ID': '24.04'}, 'machine': 'x86_64', 'uid': 1000, 'free_bytes': 200 * 1024 ** 3,
         'desktop_packages': ['ubuntu-desktop-minimal'], 'markers': [], 'containers': 0, 'images': 0,
         'occupied_ports': [], 'build_marker_matches': False, 'in_sudo_group': True, 'uefi': True,
         'root_fs': {'fstype': 'ext4', 'plain_partition': True}, 'swap_partitions': [],
         'root_disk_ext_partitions': ['/dev/nvme0n1p2'],
         'root_disk_fat_partitions': [{'name': '/dev/nvme0n1p1', 'parttype': 'c12a7328-f81f-11d2-ba4b-00a0c93ec93b'}],
         'root_disk_other_partitions': []}
USED = dict(FRESH, free_bytes=16 * 1024 ** 3, markers=['existing Quadlet directory with units'], containers=55, images=60,
            occupied_ports=[9090, 8123])
MOUNTINFO = '22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw\n25 22 259:1 / /boot/efi rw - vfat /dev/nvme0n1p1 rw\n'
SWAPS = 'Filename Type Size Used Priority\n/swap.img file 4194300 0 -2\n'


def lsblk(*parts, disk='/dev/nvme0n1'):
    """'lsblk --json --list --paths --output NAME,TYPE,FSTYPE,PKNAME,PARTTYPE' output.

    Each part is (name, type, fstype, pkname) or (name, type, fstype, pkname, parttype).
    """
    devices = [{'name': disk, 'type': 'disk', 'fstype': None, 'pkname': None, 'parttype': None}]
    devices += [{'name': p[0], 'type': p[1], 'fstype': p[2], 'pkname': p[3], 'parttype': p[4] if len(p) > 4 else None}
                for p in parts]
    return json.dumps({'blockdevices': devices})


ESP = 'c12a7328-f81f-11d2-ba4b-00a0c93ec93b'
LINUX_FS = '0fc63daf-8483-4772-8e79-3d69d8477de4'
BASIC_DATA = 'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7'
BIOS_BOOT = '21686148-6449-6e6f-744e-656564454649'
MS_RESERVED = 'e3c9e316-0b5c-4db8-817d-f92df00215ae'
LINUX_SWAP = '0657fd6d-a4ab-43c4-84e5-0933c84b4f4f'
UBUNTU_DEFAULT = (('/dev/nvme0n1p1', 'part', 'vfat', '/dev/nvme0n1', ESP),
                  ('/dev/nvme0n1p2', 'part', 'ext4', '/dev/nvme0n1', LINUX_FS))


class PreflightTests(unittest.TestCase):
    def test_fresh_desktop_passes(self):
        report = preflight.evaluate(dict(FRESH))
        self.assertTrue(report['passed'])
        self.assertFalse(report['changes_made'])

    def test_used_host_is_refused_with_reasons(self):
        report = preflight.evaluate(dict(USED))
        self.assertFalse(report['passed'])
        failed = {c['name'] for c in report['checks'] if not c['ok']}
        self.assertEqual(failed, {'free-disk', 'no-woow-services', 'no-containers', 'no-images', 'profile-ports-free'})

    def test_wrong_platform_is_refused(self):
        for change in ({'os': {'ID': 'ubuntu', 'VERSION_ID': '22.04'}}, {'machine': 'aarch64'}, {'uid': 0},
                       {'desktop_packages': []}, {'in_sudo_group': False}):
            self.assertFalse(preflight.evaluate(dict(FRESH, **change))['passed'], change)

    def test_layouts_capture_cannot_prove_clean_are_refused(self):
        for change, name in (({'uefi': False}, 'uefi'),
                             ({'root_fs': {'fstype': 'btrfs', 'plain_partition': True}}, 'root-ext4-partition'),
                             ({'root_fs': {'fstype': 'ext4', 'plain_partition': False}}, 'root-ext4-partition'),
                             ({'swap_partitions': ['/dev/nvme0n1p3']}, 'no-swap-partition'),
                             ({'root_disk_ext_partitions': ['/dev/nvme0n1p2', '/dev/nvme0n1p3']}, 'one-ext-partition'),
                             ({'root_disk_ext_partitions': []}, 'one-ext-partition'),
                             ({'root_disk_ext_partitions': None}, 'one-ext-partition'),
                             ({'root_disk_fat_partitions': None}, 'fat-only-efi-partition'),
                             ({'root_disk_fat_partitions': [{'name': '/dev/nvme0n1p1', 'parttype': BASIC_DATA}]},
                              'fat-only-efi-partition'),
                             ({'root_disk_fat_partitions': [{'name': '/dev/nvme0n1p1', 'parttype': ESP},
                                                            {'name': '/dev/nvme0n1p3', 'parttype': ESP}]},
                              'fat-only-efi-partition'),
                             ({'root_disk_other_partitions': None}, 'no-other-partitions'),
                             ({'root_disk_other_partitions': [{'name': '/dev/nvme0n1p3', 'fstype': 'ntfs',
                                                              'parttype': BASIC_DATA}]}, 'no-other-partitions')):
            report = preflight.evaluate(dict(FRESH, **change))
            self.assertFalse(report['passed'], change)
            self.assertEqual({c['name'] for c in report['checks'] if not c['ok']}, {name})

    def test_a_second_ext_file_system_on_the_root_disk_is_refused(self):
        # A separate /home (or /var, /boot) would be copied by capture without the checks
        # that read the root file system only; capture.py refuses such a disk, so does preflight.
        home = ('/dev/nvme0n1p3', 'part', 'ext4', '/dev/nvme0n1')
        found = preflight.root_disk_ext_partitions(lsblk(*UBUNTU_DEFAULT, home), '/dev/nvme0n1p2')
        self.assertEqual(found, ['/dev/nvme0n1p2', '/dev/nvme0n1p3'])
        report = preflight.evaluate(dict(FRESH, root_disk_ext_partitions=found))
        self.assertFalse(report['passed'])
        detail = next(c['detail'] for c in report['checks'] if c['name'] == 'one-ext-partition')
        self.assertIn('exactly one ext2/3/4 partition', detail)
        self.assertIn('found 2 (/dev/nvme0n1p2, /dev/nvme0n1p3)', detail)
        self.assertIn('no separate /home', detail)
        # ext2 and ext3 count too; partitions on other disks (the USB stick) do not
        for fstype in ('ext2', 'ext3'):
            other = ('/dev/nvme0n1p3', 'part', fstype, '/dev/nvme0n1')
            self.assertEqual(len(preflight.root_disk_ext_partitions(lsblk(*UBUNTU_DEFAULT, other), '/dev/nvme0n1p2')), 2)
        usb = (('/dev/sda', 'disk', None, None), ('/dev/sda1', 'part', 'ext4', '/dev/sda'))
        self.assertEqual(preflight.root_disk_ext_partitions(lsblk(*UBUNTU_DEFAULT, *usb), '/dev/nvme0n1p2'),
                         ['/dev/nvme0n1p2'])
        # unknown layouts are refused, never guessed: LVM root, no root in the list, broken output
        lvm = (('/dev/nvme0n1p3', 'part', 'LVM2_member', '/dev/nvme0n1'),
               ('/dev/mapper/vg-root', 'lvm', 'ext4', '/dev/nvme0n1p3'))
        for text, source in ((lsblk(*lvm), '/dev/mapper/vg-root'), (lsblk(*UBUNTU_DEFAULT), '/dev/sdz9'),
                             ('not json', '/dev/nvme0n1p2'), ('', '/dev/nvme0n1p2'), ('[]', '/dev/nvme0n1p2')):
            self.assertIsNone(preflight.root_disk_ext_partitions(text, source), (text, source))
        report = preflight.evaluate(dict(FRESH, root_disk_ext_partitions=None))
        check = next(c for c in report['checks'] if c['name'] == 'one-ext-partition')
        self.assertIn('lsblk could not list the root disk', check['detail'])
        self.assertIs(check['ok'], False)  # an unknown layout is refused, never treated as one partition
        self.assertIs(report['passed'], False)
        self.assertIn(check['detail'], report['reasons'])

    def test_fat_only_as_the_one_efi_system_partition(self):
        # capture.py copies FAT whole, deleted files included: only the EFI system partition may be FAT.
        self.assertEqual(preflight.root_disk_fat_partitions(lsblk(*UBUNTU_DEFAULT), '/dev/nvme0n1p2'),
                         [{'name': '/dev/nvme0n1p1', 'parttype': ESP}])
        usb = (('/dev/sda', 'disk', None, None), ('/dev/sda1', 'part', 'vfat', '/dev/sda', BASIC_DATA))
        self.assertEqual(len(preflight.root_disk_fat_partitions(lsblk(*UBUNTU_DEFAULT, *usb), '/dev/nvme0n1p2')), 1)
        upper = (('/dev/nvme0n1p1', 'part', 'vfat', '/dev/nvme0n1', ESP.upper()), UBUNTU_DEFAULT[1])
        found = preflight.root_disk_fat_partitions(lsblk(*upper), '/dev/nvme0n1p2')
        self.assertTrue(preflight.evaluate(dict(FRESH, root_disk_fat_partitions=found))['passed'])
        data = ('/dev/nvme0n1p3', 'part', 'vfat', '/dev/nvme0n1', BASIC_DATA)
        cases = {'second FAT data partition': ((*UBUNTU_DEFAULT, data), '2 FAT partitions', '/dev/nvme0n1p3'),
                 'FAT root-disk data partition only': ((UBUNTU_DEFAULT[1], data), '1 FAT partition', '/dev/nvme0n1p3'),
                 'FAT without a partition type': (((*UBUNTU_DEFAULT[1:], ('/dev/nvme0n1p1', 'part', 'vfat', '/dev/nvme0n1'))),
                                                  '1 FAT partition', '/dev/nvme0n1p1'),
                 'two EFI system partitions': ((*UBUNTU_DEFAULT, ('/dev/nvme0n1p3', 'part', 'vfat', '/dev/nvme0n1', ESP)),
                                               '2 FAT partitions', None)}
        for case, (parts, count, not_esp) in cases.items():
            found = preflight.root_disk_fat_partitions(lsblk(*parts), '/dev/nvme0n1p2')
            report = preflight.evaluate(dict(FRESH, root_disk_fat_partitions=found))
            check = next(c for c in report['checks'] if c['name'] == 'fat-only-efi-partition')
            self.assertIs(check['ok'], False, case)
            self.assertIs(report['passed'], False, case)
            self.assertIn('only as one EFI system partition', check['detail'], case)
            self.assertIn(count, check['detail'], case)
            if not_esp:
                self.assertIn('not an EFI system partition: ' + not_esp, check['detail'], case)
            else:
                self.assertNotIn('not an EFI system partition', check['detail'], case)
        for text, source in ((lsblk(*UBUNTU_DEFAULT), '/dev/sdz9'), ('not json', '/dev/nvme0n1p2')):
            self.assertIsNone(preflight.root_disk_fat_partitions(text, source))
        report = preflight.evaluate(dict(FRESH, root_disk_fat_partitions=None))
        check = next(c for c in report['checks'] if c['name'] == 'fat-only-efi-partition')
        self.assertIs(check['ok'], False)
        self.assertIs(report['passed'], False)
        self.assertIn('lsblk could not list the root disk', check['detail'])
        # no FAT partition on the root disk at all is not a FAT problem (the uefi check covers booting)
        self.assertTrue(preflight.evaluate(dict(FRESH, root_disk_fat_partitions=[]))['passed'])

    def test_only_partitions_capture_can_copy_are_on_the_root_disk(self):
        # capture.py refuses every partition except ext, the one EFI system partition and a BIOS boot
        # partition, but only after the whole build: preflight refuses such a disk before anything is built.
        def other(*parts):
            return preflight.root_disk_other_partitions(lsblk(*parts), '/dev/nvme0n1p2')

        bios = ('/dev/nvme0n1p3', 'part', None, '/dev/nvme0n1', BIOS_BOOT)
        self.assertEqual(other(*UBUNTU_DEFAULT), [])
        self.assertEqual(other(*UBUNTU_DEFAULT, bios), [])  # GRUB's BIOS boot partition is copied as it is
        self.assertEqual(other(*UBUNTU_DEFAULT, ('/dev/nvme0n1p3', 'part', None, '/dev/nvme0n1', BIOS_BOOT.upper())), [])
        self.assertTrue(preflight.evaluate(dict(FRESH, root_disk_other_partitions=other(*UBUNTU_DEFAULT, bios)))['passed'])
        cases = {'exFAT data': ('exfat', BASIC_DATA, '/dev/nvme0n1p3 (exfat, type ' + BASIC_DATA + ')'),
                 'NTFS data': ('ntfs', BASIC_DATA, '/dev/nvme0n1p3 (ntfs, type ' + BASIC_DATA + ')'),
                 'swap partition': ('swap', LINUX_SWAP, '/dev/nvme0n1p3 (swap, type ' + LINUX_SWAP + ')'),
                 'LVM member': ('LVM2_member', LINUX_FS, '/dev/nvme0n1p3 (LVM2_member, type ' + LINUX_FS + ')'),
                 'LUKS': ('crypto_LUKS', LINUX_FS, '/dev/nvme0n1p3 (crypto_LUKS, type ' + LINUX_FS + ')'),
                 'Windows reserved, empty': (None, MS_RESERVED, '/dev/nvme0n1p3 (no file system, type ' + MS_RESERVED + ')'),
                 'no type at all': (None, None, '/dev/nvme0n1p3 (no file system, type unknown)')}
        for case, (fstype, parttype, shown) in cases.items():
            found = other(*UBUNTU_DEFAULT, ('/dev/nvme0n1p3', 'part', fstype, '/dev/nvme0n1', parttype))
            self.assertEqual([p['name'] for p in found], ['/dev/nvme0n1p3'], case)
            report = preflight.evaluate(dict(FRESH, root_disk_other_partitions=found))
            check = next(c for c in report['checks'] if c['name'] == 'no-other-partitions')
            self.assertIs(check['ok'], False, case)
            self.assertIs(report['passed'], False, case)
            self.assertIn('found ' + shown, check['detail'], case)
            self.assertIn('only after the whole build', check['detail'], case)
            self.assertEqual({c['name'] for c in report['checks'] if not c['ok']}, {'no-other-partitions'}, case)
        # partitions on other disks (the live USB stick, a data disk) do not count
        usb = (('/dev/sda', 'disk', None, None), ('/dev/sda1', 'part', 'exfat', '/dev/sda', BASIC_DATA))
        self.assertEqual(other(*UBUNTU_DEFAULT, *usb), [])
        # an unknown layout is refused, never guessed
        for text, source in ((lsblk(*UBUNTU_DEFAULT), '/dev/sdz9'), ('not json', '/dev/nvme0n1p2'), ('', '/dev/nvme0n1p2')):
            self.assertIsNone(preflight.root_disk_other_partitions(text, source), (text, source))
        report = preflight.evaluate(dict(FRESH, root_disk_other_partitions=None))
        check = next(c for c in report['checks'] if c['name'] == 'no-other-partitions')
        self.assertIs(check['ok'], False)
        self.assertIs(report['passed'], False)
        self.assertIn('lsblk could not list the root disk', check['detail'])
        report = preflight.evaluate(dict(FRESH))
        check = next(c for c in report['checks'] if c['name'] == 'no-other-partitions')
        self.assertEqual((check['ok'], check['detail'].rsplit('; found ', 1)[1]), (True, 'none'))

    def test_marked_build_machine_may_resume(self):
        report = preflight.evaluate(dict(FRESH, containers=52, images=39, markers=['x'], build_marker_matches=True))
        self.assertTrue(report['passed'])
        self.assertTrue(report['resuming_marked_build'])

    def test_gather_finds_markers_in_a_fake_root(self):
        with tempfile.TemporaryDirectory() as root:
            for rel in ('srv/woow/.config/containers/systemd/app.container', 'etc/woow-image/seal.json'):
                path = Path(root) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('{}')
            (Path(root) / 'etc/os-release').write_text('ID=ubuntu\nVERSION_ID="24.04"\n')

            calls = []

            def runner(args):
                calls.append(args)
                out = {'id': 'woow sudo\n', 'lsblk': lsblk(*UBUNTU_DEFAULT)}.get(args[0], '')
                return subprocess.CompletedProcess(args, 0, out, '')

            (Path(root) / 'sys/class/block/nvme0n1p2').mkdir(parents=True)
            (Path(root) / 'sys/class/block/nvme0n1p2/partition').write_text('2\n')
            (Path(root) / 'sys/firmware/efi').mkdir(parents=True)
            facts = preflight.gather(root=root, home='/srv/woow', runner=runner, port_probe=lambda port: port == 9090,
                                     mountinfo=MOUNTINFO, swaps=SWAPS + '/dev/nvme0n1p3 partition 1000 0 -3\n')
            self.assertIn(preflight.LSBLK, calls)  # read-only listing of the block devices
            self.assertEqual(facts['root_disk_ext_partitions'], ['/dev/nvme0n1p2'])
            self.assertEqual(facts['root_disk_fat_partitions'], [{'name': '/dev/nvme0n1p1', 'parttype': ESP}])
            self.assertEqual(facts['root_disk_other_partitions'], [])
            self.assertEqual(preflight.LSBLK[-1], 'NAME,TYPE,FSTYPE,PKNAME,PARTTYPE')
            self.assertEqual(facts['root_fs'], {'fstype': 'ext4', 'plain_partition': True})
            self.assertTrue(facts['uefi'])
            self.assertEqual(facts['swap_partitions'], ['/dev/nvme0n1p3'])
            self.assertEqual(facts['os']['VERSION_ID'], '24.04')
            self.assertEqual(len(facts['markers']), 2)
            self.assertEqual(facts['occupied_ports'], [9090])
            self.assertTrue(facts['in_sudo_group'])

    def test_gather_lists_a_swap_or_ntfs_partition_on_the_root_disk(self):
        # gather() hands every partition capture cannot copy to no-other-partitions, also a swap partition
        # that is not in use: /proc/swaps does not list it, so no-swap-partition cannot see it.
        def gathered(*extra):
            with tempfile.TemporaryDirectory() as root:
                (Path(root) / 'etc').mkdir()
                (Path(root) / 'etc/os-release').write_text('ID=ubuntu\nVERSION_ID="24.04"\n')
                (Path(root) / 'sys/class/block/nvme0n1p2').mkdir(parents=True)
                (Path(root) / 'sys/class/block/nvme0n1p2/partition').write_text('2\n')
                (Path(root) / 'sys/firmware/efi').mkdir(parents=True)

                def runner(args):
                    out = {'id': 'woow sudo\n', 'lsblk': lsblk(*UBUNTU_DEFAULT, *extra)}.get(args[0], '')
                    return subprocess.CompletedProcess(args, 0, out, '')

                return preflight.gather(root=root, home='/srv/woow', runner=runner, port_probe=lambda port: False,
                                        mountinfo=MOUNTINFO, swaps=SWAPS)

        def checks(facts):
            return {c['name']: c for c in preflight.evaluate(facts)['checks']}

        control = gathered()
        self.assertEqual(control['root_disk_other_partitions'], [])
        failed_before = {name for name, c in checks(control).items() if not c['ok']}
        self.assertNotIn('no-other-partitions', failed_before)
        for fstype, parttype in (('swap', LINUX_SWAP), ('ntfs', BASIC_DATA)):
            facts = gathered(('/dev/nvme0n1p3', 'part', fstype, '/dev/nvme0n1', parttype))
            self.assertEqual(facts['root_disk_other_partitions'],
                             [{'name': '/dev/nvme0n1p3', 'fstype': fstype, 'parttype': parttype}], fstype)
            self.assertEqual(facts['root_disk_ext_partitions'], ['/dev/nvme0n1p2'], fstype)
            self.assertEqual(facts['swap_partitions'], [], fstype)
            found = checks(facts)
            self.assertIs(found['no-other-partitions']['ok'], False, fstype)
            self.assertIn(f'found /dev/nvme0n1p3 ({fstype}, type {parttype})', found['no-other-partitions']['detail'], fstype)
            # only no-other-partitions changes: the other layout checks and no-swap-partition still pass
            self.assertEqual({name for name, c in found.items() if not c['ok']} - failed_before, {'no-other-partitions'},
                             fstype)


def args(**kw):
    base = dict(materials=Path('/mnt/materials/images'), address=None, brand=None, dry_run=True, plan_only=False,
                only=None, force=None, allow_pending=False, allow_dirty=False, temporary_sudo=False,
                min_free_gib=150, step_timeout=60)
    base.update(kw)
    return argparse.Namespace(**base)


class RecordingRunner:
    """Records commands and their stdin; answers 'podman images' with one image."""

    def __init__(self):
        self.dry_run = False
        self.log = None
        self.calls = []
        self.inputs = {}

    def run(self, args, check=True, input=None, env=None, capture=False, timeout=None, cwd=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        if input is not None:
            self.inputs[' '.join(args)] = input
        out = 'sha256:' + 'a' * 64 + '\n' if args[:2] == ['podman', 'images'] else ''
        return subprocess.CompletedProcess(args, 0, out, '')


# /usr/lib/pam.d/systemd-user as Ubuntu 24.04 ships it: Debian's debian/extra/pam.d/systemd-user (systemd
# 255.4), account checks from common-account; no copy in /etc/pam.d
SYSTEMD_USER_PAM = '''# This file is part of systemd.
#
# Used by systemd --user instances.

@include common-account

session  required pam_selinux.so close
session  required pam_selinux.so nottys open
session  required pam_loginuid.so
session  required pam_limits.so
@include common-session-noninteractive
session  optional pam_keyinit.so force revoke
session  optional pam_systemd.so
'''


# the real paths, before the tests point them into their folder: the service keeps the name systemd-user
REAL_PAM_PATHS = (build.USER_MANAGER_PAM, build.USER_MANAGER_PAM_VENDOR)


def hermetic_pam_files(test, module):
    """install-first-boot reads the build machine's systemd-user PAM files: tests use a fixed vendor
    copy and a local file that does not exist yet, both in the test folder."""
    local = Path(test.tmp.name) / 'etc-pam.d-systemd-user'
    vendor = Path(test.tmp.name) / 'usr-lib-pam.d-systemd-user'
    vendor.write_text(SYSTEMD_USER_PAM)
    for name, value in (('USER_MANAGER_PAM', str(local)), ('USER_MANAGER_PAM_VENDOR', str(vendor))):
        patcher = mock.patch.object(module, name, value)
        patcher.start()
        test.addCleanup(patcher.stop)
    return local, vendor


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.release = build.load_release()
        self.pam_local, self.pam_vendor = hermetic_pam_files(self, build)

    def make(self, identity=('c' * 40, False), facts=None, marked=True, runner=None, **kw):
        return build.Build(args(**kw), home=self.tmp.name, release=self.release, identity=identity, runner=runner,
                           gather=lambda: dict(facts or FRESH), marked=lambda: marked)

    def test_used_machine_cannot_be_marked_even_with_only(self):
        builder = self.make(facts=USED, marked=False, allow_pending=True, only=['mark-build-machine'], temporary_sudo=True)
        with self.assertRaises(build.lib.Refusal) as refused:
            builder.run()
        self.assertIn('Preflight refused', str(refused.exception))
        self.assertEqual(builder.runner.calls, [])
        with self.assertRaises(build.lib.Refusal):
            builder.builtin({'id': 'mark-build-machine', 'kind': 'builtin'})
        self.assertEqual(builder.runner.calls, [])

    def test_temporary_sudo_is_checked_in_a_temporary_file_before_it_is_installed(self):
        seen = []

        class Checking(RecordingRunner):
            def run(self, args, check=True, **kw):
                if [str(a) for a in args[:2]] == ['sudo', 'visudo']:
                    candidate = Path(str(args[-1]))
                    seen.append({'path': candidate, 'text': candidate.read_text(),
                                 'mode': candidate.stat().st_mode & 0o777, 'calls_before': len(self.calls)})
                return super().run(args, check=check, **kw)

        runner = Checking()
        builder = self.make(runner=runner, temporary_sudo=True)
        with mock.patch.object(build.lib, 'machine_id_sha256', return_value='e' * 64):
            builder.builtin({'id': 'mark-build-machine', 'kind': 'builtin'})
        self.assertEqual(len(seen), 1)
        check = seen[0]
        # checked in a private temporary file outside /etc/sudoers.d, which is gone afterwards
        self.assertNotIn('/etc/sudoers.d', str(check['path']))
        self.assertEqual(check['text'], f'{builder.user} ALL=(ALL) NOPASSWD: ALL\n')
        self.assertEqual(check['mode'], 0o600)
        self.assertFalse(check['path'].parent.exists())
        # nothing reached /etc/sudoers.d before visudo accepted the rule
        self.assertFalse([c for c in runner.calls[:check['calls_before']] if '/etc/sudoers.d' in ' '.join(c)])
        sudoers = [c for c in runner.calls if '/etc/sudoers.d' in ' '.join(c) or 'visudo' in c]
        self.assertEqual(sudoers, [
            ['sudo', 'visudo', '-cf', str(check['path'])],
            ['sudo', 'install', '-m', '0440', '-o', 'root', '-g', 'root', str(check['path']), build.SUDOERS_BUILD_STAGED],
            ['sudo', 'mv', '-f', build.SUDOERS_BUILD_STAGED, build.SUDOERS_BUILD]])
        self.assertTrue(Path(build.SUDOERS_BUILD_STAGED).name.startswith('.'))  # sudo never reads it
        # without the option there is no sudo rule at all
        plain = RecordingRunner()
        with mock.patch.object(build.lib, 'machine_id_sha256', return_value='e' * 64):
            self.make(runner=plain).builtin({'id': 'mark-build-machine', 'kind': 'builtin'})
        self.assertFalse([c for c in plain.calls if 'sudoers' in ' '.join(c) or 'visudo' in c])

    def test_steps_after_marking_need_the_marker(self):
        builder = self.make(marked=False, allow_pending=True, only=['desktop-extras'])
        with self.assertRaises(build.lib.Refusal) as refused, contextlib.redirect_stdout(io.StringIO()):
            builder.run()
        self.assertIn('build marker', str(refused.exception))
        self.assertEqual(builder.runner.calls, [])

    def test_plant_canary_spreads_one_marker_and_records_it_reversed(self):
        runner = RecordingRunner()
        builder = self.make(runner=runner)
        builder.plant_canary()
        names = [' '.join(c[:3]) for c in runner.calls]
        for expected in ('podman secret create', 'logger -t woow-image-canary', 'podman create --pull=never',
                         'podman rm --volumes', 'sudo tee /var/tmp/woow-image-canary', 'sudo tee /etc/woow-image/canary.json'):
            self.assertIn(expected, names)
        needle = runner.inputs['podman secret create woow-image-canary -']
        self.assertRegex(needle, build.lib.CANARY_PATTERN)
        self.assertEqual(runner.inputs['logger -t woow-image-canary'], needle + '\n')
        record = json.loads(runner.inputs['sudo tee /etc/woow-image/canary.json'])
        self.assertEqual(record['needle_reversed'], needle[::-1])
        self.assertNotIn(needle, runner.inputs['sudo tee /etc/woow-image/canary.json'])
        self.assertEqual(build.lib.canary_needle(record), needle.encode())
        env = Path(self.tmp.name) / '.config/woow-image-canary/canary.env'
        self.assertIn(needle, env.read_text())
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        create = next(c for c in runner.calls if c[:2] == ['podman', 'create'])
        self.assertIn('a' * 64, create)
        # existing system folders keep their mode (no install -d on /var/tmp)
        self.assertNotIn(['sudo', 'install', '-d', '-m', '0755', '/var/tmp'], runner.calls)
        self.assertIn(['sudo', 'mkdir', '-p', '-m', '0755', '/var/tmp'], runner.calls)

    def test_service_account_user_manager_starts_while_the_initial_password_must_change(self):
        # Found by the VM end-to-end run: after first-boot.py's chage -d 0 (login option A), Ubuntu's
        # systemd-user PAM stack refused user@1000.service on the next boot, so no account service ran.
        # A PAM service of another name made the start time out (pam_systemd knows the user manager by
        # the name systemd-user), so the exception lives in the local systemd-user file.
        self.assertEqual(REAL_PAM_PATHS, ('/etc/pam.d/systemd-user', '/usr/lib/pam.d/systemd-user'))
        runner = RecordingRunner()
        with mock.patch.object(build.subprocess, 'run',
                               return_value=subprocess.CompletedProcess([], 0, 'c' * 40 + '\n', '')):
            made = self.make(runner=runner)
            made.install_first_boot()
        pam = runner.inputs['sudo tee ' + str(self.pam_local)]
        self.assertTrue(pam.startswith(build.USER_MANAGER_PAM_HEAD))
        # Debian's file stays whole, in order; only the service account's two account lines come first
        rules = [line for line in pam.splitlines() if line.strip() and not line.startswith('#')]
        vendor_rules = [line for line in SYSTEMD_USER_PAM.splitlines() if line.strip() and not line.startswith('#')]
        self.assertEqual(rules, [f'account [success=ignore default=1] pam_succeed_if.so quiet user = {made.user}',
                                 'account [success=done default=die] pam_unix.so no_pass_expiry', *vendor_rules])
        # written before the daemon-reload; nothing renames the PAM service of user@.service
        order = [' '.join(c) for c in runner.calls]
        self.assertLess(order.index('sudo tee ' + str(self.pam_local)), order.index('sudo systemctl daemon-reload'))
        self.assertFalse([c for c in order if 'user@' in c] + [k for k in runner.inputs if 'user@' in k])
        # anything but exactly one common-account include, or an odd account name, is refused
        for text in ('session optional pam_systemd.so\n', '@include common-account\n@include common-account\n',
                     '# @include common-account\n'):
            with self.assertRaises(build.lib.Refusal):
                build.user_manager_pam(text, 'woow')
        for account in ('', 'root user', 'woow\naccount required pam_permit.so', 'Woow'):
            with self.assertRaises(build.lib.Refusal):
                build.user_manager_pam(SYSTEMD_USER_PAM, account)
        # a resumed build rewrites its own local file; a local file of anybody else is refused
        self.pam_local.write_text(pam)
        self.assertEqual(build.user_manager_pam_files(made.user), pam)
        self.pam_local.write_text('account required pam_permit.so\nsession optional pam_systemd.so\n')
        with self.assertRaises(build.lib.Refusal):
            build.user_manager_pam_files(made.user)
        self.pam_local.unlink()
        self.pam_vendor.unlink()
        with self.assertRaises(build.lib.Refusal):
            build.user_manager_pam_files(made.user)

    def test_plan_has_the_canary_before_verification(self):
        order = [row['id'] for row in self.make().view()['steps']]
        self.assertLess(order.index('release-images'), order.index('plant-canary'))
        self.assertLess(order.index('plant-canary'), order.index('release-verify'))
        extras = next(s for s in self.make().plan['steps'] if s['id'] == 'desktop-extras')
        self.assertIn('cloud-guest-utils', extras['packages'])
        self.assertIn('gdisk', extras['packages'])
        self.assertIn('reference machine baseline', extras['summary'])

    def test_plan_reuses_release_actions_and_runs_the_component_steps(self):
        view = self.make(address='198.51.100.9', brand='woowtech').view()
        steps = {row['id']: row for row in view['steps']}
        self.assertIn('woow-release.py apps --address 198.51.100.9', steps['release-apps']['commands'][0])
        self.assertTrue(steps['release-cockpit']['commands'][0].endswith('cockpit --address 198.51.100.9 --brand woowtech'))
        self.assertIn('--materials /mnt/materials/images', steps['release-images']['commands'][0])
        self.assertIsNone(steps['release-apps']['blocked'])
        # the five build components are real steps: woow-release.py components, one component each, all images
        components = [row for row in view['steps'] if row['kind'] == 'component']
        self.assertEqual([row['id'] for row in components],
                         ['component-woowtechbot', 'component-mcp-edge', 'component-hc-watchdog',
                          'component-headscale-ngrok', 'component-apporo-ingress'])
        for row in components:
            self.assertIsNone(row['blocked'], row['id'])
            self.assertEqual(len(row['commands']), 1)
            self.assertTrue(row['commands'][0].endswith('woow-release.py components --components ' +
                                                        row['id'].removeprefix('component-')), row['commands'])
        self.assertEqual([s['id'] for s in self.make().plan['steps'] if s.get('status')], [])  # none pending-new-lock
        self.assertTrue(view['release_eligible'])
        order = [row['id'] for row in view['steps']]
        self.assertLess(order.index('preflight'), order.index('mark-build-machine'))
        self.assertLess(order.index('release-verify'), order.index('install-first-boot'))
        # after every application, the MCP products and the backup catalog; before the canary and release-verify
        for row in components:
            self.assertLess(order.index('release-backup-catalog'), order.index(row['id']))
            self.assertLess(order.index(row['id']), order.index('plant-canary'))

    def test_a_component_step_is_blocked_unless_the_lock_and_the_installer_pin_it(self):
        lock = json.loads(json.dumps(self.release[1]))
        del lock['sources']['Woow_podman_mcp_edge']
        del lock['containers']['headscale-ngrok']
        builder = build.Build(args(), home=self.tmp.name, release=(self.release[0], lock, self.release[2]),
                              identity=('c' * 40, False), gather=lambda: dict(FRESH), marked=lambda: True)
        steps = {row['id']: row for row in builder.view()['steps']}
        self.assertEqual(steps['component-mcp-edge']['blocked'],
                         'repository not pinned in the release lock: Woow_podman_mcp_edge')
        self.assertEqual(steps['component-mcp-edge']['commands'], [])
        self.assertIn("containers not in the release lock: ['headscale-ngrok']", steps['component-headscale-ngrok']['blocked'])
        self.assertIsNone(steps['component-hc-watchdog']['blocked'])
        self.assertFalse(builder.view()['release_eligible'])
        unknown = build.Build(args(), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                              gather=lambda: dict(FRESH), marked=lambda: True, components={})
        self.assertEqual(unknown.blocked(next(s for s in unknown.plan['steps'] if s['id'] == 'component-mcp-edge')),
                         'not a component of woow-release.py components: mcp-edge')
        other = build.Build(args(), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                            gather=lambda: dict(FRESH), marked=lambda: True,
                            components=dict(build.release_components(),
                                            **{'mcp-edge': dict(build.release_components()['mcp-edge'], repo='Other')}))
        self.assertIn('the plan names Woow_podman_mcp_edge, woow-release.py Other',
                      other.blocked(next(s for s in other.plan['steps'] if s['id'] == 'component-mcp-edge')))

    def test_release_build_refuses_pending_steps_and_dirty_checkouts(self):
        plan = json.loads(build.PLAN.read_text())
        pending = next(s for s in plan['steps'] if s['id'] == 'component-mcp-edge')
        pending['status'] = 'pending-new-lock'
        runner = RecordingRunner()
        builder = build.Build(args(dry_run=False), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                              runner=runner, plan=plan, gather=lambda: dict(FRESH), marked=lambda: True)
        with self.assertRaises(build.lib.Refusal) as refused:
            builder.run()
        self.assertIn('component-mcp-edge (pending-new-lock: Woow_podman_mcp_edge has no pinned installer', str(refused.exception))
        self.assertEqual(runner.calls, [])
        with self.assertRaises(build.lib.Refusal):
            self.make(identity=('c' * 40, True), allow_pending=True).run()

    def test_the_internal_only_mark_follows_the_components_record(self):
        builder = self.make()
        self.assertEqual(builder.internal_only(), {'internal_only': False, 'internal_only_components': [],
                                                   'internal_only_reason': None})
        record = Path(self.tmp.name) / build.COMPONENTS_RECORD.format(release=builder.release)
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({'woowtechbot': {'state': 'not-in-materials', 'internal_only': False},
                                      'mcp-edge': {'state': 'running'}}))
        self.assertFalse(builder.internal_only()['internal_only'])
        record.write_text(json.dumps({'woowtechbot': {'state': 'running', 'internal_only': True},
                                      'mcp-edge': {'state': 'running', 'internal_only': True}}))  # not an internal-only component
        mark = builder.internal_only()
        self.assertEqual(mark['internal_only_components'], ['woowtechbot'])
        self.assertTrue(mark['internal_only'])
        self.assertIn('internal use only', mark['internal_only_reason'])

    def test_steps_are_logged_recorded_and_skipped_when_done(self):
        builder = self.make(allow_pending=True, only=['desktop-extras'])
        with contextlib.redirect_stdout(io.StringIO()):
            builder.run()
        calls = [c[:3] for c in builder.runner.calls]
        self.assertEqual(calls, [['sudo', 'apt-get', 'update'], ['sudo', 'apt-get', 'install']])
        marker = Path(self.tmp.name) / build.lib.USER_STATE / 'build/steps/desktop-extras.json'
        self.assertTrue(marker.is_file())
        log = next((Path(self.tmp.name) / build.lib.USER_STATE / 'build/logs').glob('*desktop-extras.log'))
        self.assertEqual(log.stat().st_mode & 0o077, 0)
        again = self.make(allow_pending=True, only=['desktop-extras'])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            again.run()
        self.assertEqual(again.runner.calls, [])
        self.assertIn('[done] desktop-extras', out.getvalue())

    def test_popularity_contest_is_purged_right_after_the_desktop_extras(self):
        # Opt-in usage reporting with a per-machine host ID; the image does not carry it.
        view = self.make().view()
        order = [row['id'] for row in view['steps']]
        self.assertEqual(order.index('purge-unneeded-packages'), order.index('desktop-extras') + 1)
        row = next(r for r in view['steps'] if r['id'] == 'purge-unneeded-packages')
        self.assertEqual(row['commands'], ['sudo apt-get purge -y popularity-contest'])
        self.assertIsNone(row['blocked'])
        builder = self.make(allow_pending=True, only=['purge-unneeded-packages'])
        with contextlib.redirect_stdout(io.StringIO()):
            builder.run()
        self.assertEqual(builder.runner.calls, [['sudo', 'apt-get', 'purge', '-y', 'popularity-contest']])
        # the manifest makes verify.py static fail while any of it is on the sealed tree
        manifest = json.loads((IMAGE / 'seal-manifest.json').read_text())
        self.assertEqual([e['package'] for e in manifest['packages_not_in_image']], ['popularity-contest'])
        self.assertNotIn('popcon-host-id', [b['id'] for b in manifest['open_release_blockers']])

    def test_changed_commands_invalidate_a_done_step(self):
        first = self.make(allow_pending=True, only=['release-apps'], address='198.51.100.9')
        with contextlib.redirect_stdout(io.StringIO()):
            first.run()
        moved = self.make(allow_pending=True, address='198.51.100.10')
        self.assertFalse(moved.done(next(s for s in moved.plan['steps'] if s['id'] == 'release-apps')))

    def remote_step(self, builder, package):
        return next(s for s in builder.plan['steps'] if s.get('package') == package)

    def test_remote_access_packages_are_checked_against_provenance_before_installing(self):
        builder = self.make()
        packages = builder.provenance['remote_access']['packages']
        stage = Path(self.tmp.name) / build.DOWNLOADS
        self.assertFalse({'tailscale', 'rustdesk'} & set(self.release[1]['platform_packages']))

        def fetch(item):
            return ['python3', str(build.FETCH), '--url', item['url'], '--sha256', item['sha256'], '--size',
                    str(item['size']), '--output', str(stage / Path(item['url']).name)]

        tailscale = packages['tailscale']
        self.assertEqual(tailscale['version'], '1.104.5')
        expected = []
        for item in tailscale['apt_repository']['files']:
            staged = str(stage / Path(item['url']).name)
            expected += [fetch(item), ['sudo', 'install', '-D', '-m', '0644', staged, item['path']], ['rm', '-f', staged]]
        deb = str(stage / 'tailscale_1.104.5_amd64.deb')
        expected += [['sudo', 'apt-get', 'update'], fetch(tailscale), ['sudo', 'apt-get', 'install', '-y', deb],
                     ['rm', '-f', deb]]
        step = self.remote_step(builder, 'tailscale')
        self.assertEqual((step['id'], step['kind']), ('remote-tailscale', 'remote'))
        self.assertIsNone(builder.blocked(step))
        self.assertEqual([[str(a) for a in c] for c in builder.commands(step)], expected)
        self.assertEqual([i['path'] for i in tailscale['apt_repository']['files']],
                         ['/usr/share/keyrings/tailscale-archive-keyring.gpg', '/etc/apt/sources.list.d/tailscale.list'])

        rustdesk = packages['rustdesk']
        self.assertEqual(rustdesk['version'], '1.5.1')
        deb = str(stage / 'rustdesk-1.5.1-x86_64.deb')
        step = self.remote_step(builder, 'rustdesk')
        self.assertEqual((step['id'], step['kind']), ('remote-rustdesk', 'remote'))
        self.assertEqual([[str(a) for a in c] for c in builder.commands(step)],
                         [fetch(rustdesk), ['sudo', 'apt-get', 'install', '-y', deb], ['rm', '-f', deb]])
        # nothing logs in during the build
        for package in ('tailscale', 'rustdesk'):
            flat = ' '.join(' '.join(str(a) for a in c) for c in builder.commands(self.remote_step(builder, package)))
            for word in ('tailscale up', 'tailscale login', '--password', 'authkey'):
                self.assertNotIn(word, flat)

    def test_remote_access_step_without_a_complete_pin_is_blocked(self):
        good = self.make().provenance
        tailscale = good['remote_access']['packages']['tailscale']
        keyring = tailscale['apt_repository']['files'][0]
        variants = {
            'no remote_access': {},
            'package missing': {'remote_access': {'packages': {}}},
            'plain http': dict(tailscale, url='http://pkgs.example.com/tailscale.deb'),
            'short sha256': dict(tailscale, sha256='1f972f2c'),
            'no size': {k: v for k, v in tailscale.items() if k != 'size'},
            'keyring without sha256': dict(tailscale, apt_repository={'files': [dict(keyring, sha256='')]}),
            'relative keyring path': dict(tailscale, apt_repository={'files': [dict(keyring, path='keyring.gpg')]})}
        for name, value in variants.items():
            provenance = value if name in ('no remote_access', 'package missing') else \
                {'remote_access': {'packages': {'tailscale': value}}}
            builder = build.Build(args(), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                                  gather=lambda: dict(FRESH), marked=lambda: True, provenance=provenance)
            step = self.remote_step(builder, 'tailscale')
            with self.subTest(case=name):
                self.assertTrue(builder.blocked(step).startswith('not pinned: '))
                self.assertEqual(builder.commands(step), [])
                self.assertFalse(builder.view()['release_eligible'])

    def test_a_vendor_pin_needs_a_real_size_and_repository_files_in_the_apt_folders(self):
        tailscale = self.make().provenance['remote_access']['packages']['tailscale']
        keyring, source = tailscale['apt_repository']['files']

        def builder_for(value):
            return build.Build(args(), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                               gather=lambda: dict(FRESH), marked=lambda: True,
                               provenance={'remote_access': {'packages': {'tailscale': value}}})

        refused = {
            'size true': dict(tailscale, size=True),
            'keyring size true': dict(tailscale, apt_repository={'files': [dict(keyring, size=True), source]}),
            'size as text': dict(tailscale, size=str(tailscale['size'])),
            'size zero': dict(tailscale, size=0),
            'keyring into /etc': dict(tailscale, apt_repository={'files': [dict(keyring, path='/etc/passwd'), source]}),
            'list into a subfolder': dict(tailscale, apt_repository={'files': [
                keyring, dict(source, path='/etc/apt/sources.list.d/extra/tailscale.list')]}),
            'list out by ..': dict(tailscale, apt_repository={'files': [
                keyring, dict(source, path='/etc/apt/sources.list.d/../apt.conf.d/99tailscale')]}),
            'the folder itself': dict(tailscale, apt_repository={'files': [
                keyring, dict(source, path='/etc/apt/sources.list.d')]}),
            'the parent by ..': dict(tailscale, apt_repository={'files': [
                dict(keyring, path='/usr/share/keyrings/..'), source]}),
            'trusted.gpg.d': dict(tailscale, apt_repository={'files': [
                dict(keyring, path='/etc/apt/trusted.gpg.d/tailscale.gpg'), source]}),
            'no path': dict(tailscale, apt_repository={'files': [{k: v for k, v in keyring.items() if k != 'path'},
                                                                  source]}),
            'path not text': dict(tailscale, apt_repository={'files': [dict(keyring, path=['/usr/share/keyrings/x']),
                                                                        source]})}
        for name, value in refused.items():
            builder = builder_for(value)
            step = self.remote_step(builder, 'tailscale')
            with self.subTest(case=name):
                self.assertTrue(builder.blocked(step).startswith('not pinned: tailscale: '))
                self.assertEqual(builder.commands(step), [])
        for path in ('/usr/share/keyrings/tailscale-archive-keyring.gpg', '/usr/share/keyrings//tailscale.gpg',
                     '/etc/apt/sources.list.d/tailscale.sources'):
            builder = builder_for(dict(tailscale, apt_repository={'files': [dict(keyring, path=path), source]}))
            with self.subTest(accepted=path):
                self.assertIsNone(builder.blocked(self.remote_step(builder, 'tailscale')))

    def test_nodejs_20_is_installed_from_its_vendor_pin_before_the_platform_step(self):
        # The cloudflare Pi entrance (Cockpit deploy.py) needs Node.js 20 or later at /usr/bin/node.
        builder = self.make()
        node = builder.provenance['vendor_packages']['packages']['nodejs']
        self.assertNotIn('nodejs', self.release[1]['platform_packages'])
        step = self.remote_step(builder, 'nodejs')
        self.assertEqual((step['id'], step['kind']), ('vendor-nodejs', 'vendor'))
        self.assertEqual(build.VENDOR_SECTIONS[step['kind']], 'vendor_packages')
        order = [s['id'] for s in builder.plan['steps']]
        self.assertEqual(order.index('vendor-nodejs') + 1, order.index('release-platform'))
        self.assertIsNone(builder.blocked(step))
        stage = Path(self.tmp.name) / build.DOWNLOADS
        deb = str(stage / 'nodejs_20.20.2-1nodesource1_amd64.deb')
        self.assertEqual([[str(a) for a in c] for c in builder.commands(step)],
                         [['python3', str(build.FETCH), '--url', node['url'], '--sha256', node['sha256'], '--size',
                           str(node['size']), '--output', deb],
                          ['sudo', 'apt-get', 'install', '-y', deb], ['rm', '-f', deb]])
        self.assertEqual((node['version'], node['size'], node['sha256']),
                         ('20.20.2-1nodesource1', 32213756,
                          '7bfe593d0ec3b752215aa97f360c994a8259207694ca2f830505621dc9c19cef'))
        # no NodeSource apt source or key goes onto the device
        self.assertNotIn('apt_repository', node)
        # a vendor step reads vendor_packages only: the same pin under remote_access does not count
        moved = build.Build(args(), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                            gather=lambda: dict(FRESH), marked=lambda: True,
                            provenance={'remote_access': {'packages': {'nodejs': node}}})
        self.assertEqual(moved.blocked(self.remote_step(moved, 'nodejs')),
                         'not pinned: provenance.json of release 2026.12.30-rc1 has no vendor_packages entry for nodejs')
        self.assertEqual(moved.commands(self.remote_step(moved, 'nodejs')), [])
        self.assertFalse(moved.view()['release_eligible'])

    def test_every_step_of_the_release_plan_runs_with_the_recording_runner_only(self):
        runner = RecordingRunner()
        builder = self.make(allow_pending=True, runner=runner, address='198.51.100.9', brand='apporo',
                            temporary_sudo=True)
        view = builder.view()
        blocked = {row['id'] for row in view['steps'] if row['blocked']}
        self.assertEqual(blocked, {s['id'] for s in builder.plan['steps'] if s.get('status') == 'pending-new-lock'})
        self.assertEqual(view['release'], '2026.12.30-rc1')
        host = []

        def no_host_commands(*a, **kw):
            host.append(a)
            raise AssertionError('a host command ran: ' + repr(a))

        with mock.patch.object(build.subprocess, 'run', side_effect=no_host_commands), \
                mock.patch.object(build.subprocess, 'Popen', side_effect=no_host_commands), \
                mock.patch.object(build.lib, 'machine_id_sha256', return_value='d' * 64), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            builder.run()
        self.assertEqual(host, [])
        calls = [' '.join(c) for c in runner.calls]
        for step in builder.plan['steps']:
            with self.subTest(step=step['id']):
                if step['id'] in blocked:
                    self.assertIn('[skip] ' + step['id'], out.getvalue())
                    continue
                self.assertIn('[run]  ' + step['id'], out.getvalue())
                rendered = [' '.join(str(a) for a in c) for c in builder.commands(step)]
                if rendered:  # each step's commands ran in order
                    at = calls.index(rendered[0])
                    self.assertEqual(calls[at:at + len(rendered)], rendered)
                self.assertTrue(builder.done(step))
        image = json.loads(runner.inputs['sudo tee /etc/woow-image/image.json'])
        self.assertEqual(image['native_clis'], {'claude': '2.1.346', 'codex': '0.177.4'})
        self.assertEqual(image['release'], '2026.12.30-rc1')
        cockpit = next(c for c in calls if c.endswith('woow-release.py cockpit --address 198.51.100.9 --brand apporo'))
        self.assertLess(calls.index(cockpit), calls.index('sudo tee /etc/woow-image/image.json'))
        self.assertLess(max(calls.index(c) for c in calls if 'tailscale_1.104.5_amd64.deb' in c),
                        min(calls.index(c) for c in calls if 'woow-release.py verify' in c))
        # Node.js 20 is in place before the platform step (which then leaves Ubuntu's nodejs out)
        self.assertLess(max(calls.index(c) for c in calls if 'nodejs_20.20.2-1nodesource1_amd64.deb' in c),
                        min(calls.index(c) for c in calls if 'woow-release.py platform' in c))


    def test_plan_only_main_prints_json(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build.main(['--plan-only']), 0)
        self.assertIn('steps', json.loads(out.getvalue()))


class FetchVerifiedTests(unittest.TestCase):
    """fetch-verified.py keeps a vendor file only when its size and SHA-256 equal provenance.json."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fetch = load('golden_fetch_test', 'fetch-verified.py')
        self.data = b'vendor package ' * 1000
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.output = Path(self.tmp.name) / 'downloads/package.deb'
        self.opened = []

    def opener(self, data):
        def open_url(url, timeout=None):
            self.opened.append(url)
            return io.BytesIO(data)
        return open_url

    def test_matching_file_is_kept_readable_in_a_private_folder(self):
        self.assertIsNone(self.fetch.fetch('https://example.com/p.deb', self.sha, len(self.data), self.output,
                                           opener=self.opener(self.data)))
        self.assertEqual(self.output.read_bytes(), self.data)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.output.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(p.name for p in self.output.parent.iterdir()), ['package.deb'])

    def test_any_difference_keeps_nothing(self):
        self.output.parent.mkdir(parents=True)
        self.output.write_bytes(b'left from an earlier run')
        cases = {'changed byte': (self.data[:-1] + b'X', len(self.data)),
                 'longer than recorded': (self.data + b'more', len(self.data)),
                 'shorter than recorded': (self.data[:-4], len(self.data)),
                 'wrong size recorded': (self.data, len(self.data) + 1)}
        for name, (served, size) in cases.items():
            with self.subTest(case=name):
                problem = self.fetch.fetch('https://example.com/p.deb', self.sha, size, self.output,
                                           opener=self.opener(served))
                self.assertIn('differs from provenance.json', problem)
                self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_a_download_stops_once_it_is_longer_than_recorded(self):
        reads = []

        class Endless:  # a server that never stops sending
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, n):
                reads.append(n)
                if len(reads) > 3:
                    raise AssertionError('kept downloading past the recorded size')
                return b'x' * n

        problem = self.fetch.fetch('https://example.com/p.deb', self.sha, 10, self.output,
                                   opener=lambda url, timeout=None: Endless())
        self.assertIn('differs from provenance.json', problem)
        self.assertEqual(len(reads), 1)
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_only_https_with_a_recorded_digest_is_downloaded(self):
        for url, sha, size in (('http://example.com/p.deb', self.sha, 10), ('file:///etc/passwd', self.sha, 10),
                               ('https://example.com/p.deb', 'abc', 10), ('https://example.com/p.deb', self.sha, 0)):
            with self.subTest(url=url, sha=sha, size=size):
                self.assertIsNotNone(self.fetch.fetch(url, sha, size, self.output, opener=self.opener(self.data)))
        self.assertEqual(self.opened, [])
        self.assertFalse(self.output.exists())

    def test_download_errors_keep_nothing_and_main_exits_non_zero(self):
        def failing(url, timeout=None):
            raise OSError('network down')
        self.assertEqual(self.fetch.fetch('https://example.com/p.deb', self.sha, 10, self.output, opener=failing),
                         'download failed: OSError')
        self.assertFalse(self.output.exists())
        self.assertFalse(self.output.with_name('package.deb.partial').exists())
        argv = ['--url', 'https://example.com/p.deb', '--sha256', self.sha, '--size', str(len(self.data)),
                '--output', str(self.output)]
        with mock.patch.object(self.fetch, 'fetch', return_value='size or SHA-256 differs'), \
                mock.patch.object(self.fetch.os, 'geteuid', return_value=1000), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.fetch.main(argv), 1)
        self.assertIn('REFUSED: package.deb', err.getvalue())
        with mock.patch.object(self.fetch, 'fetch') as fetch, mock.patch.object(self.fetch.os, 'geteuid', return_value=0), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.fetch.main(argv), 2)
        fetch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
