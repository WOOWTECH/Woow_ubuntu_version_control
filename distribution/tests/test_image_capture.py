import base64
import contextlib
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid
import zlib

IMAGE = Path(__file__).resolve().parents[1] / 'image'
spec = importlib.util.spec_from_file_location('golden_capture', IMAGE / 'capture.py')
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)
lib = cap.lib

MOUNTINFO = """22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw
25 22 259:1 / /boot/efi rw,relatime shared:2 - vfat /dev/nvme0n1p1 rw
40 22 8:17 / /media/usb rw,relatime shared:3 - ext4 /dev/sdb1 rw
41 22 0:45 / /run/user/1000 rw - tmpfs tmpfs rw
"""
SECTOR = 512
MIB = 1024 * 1024
LINUX = '0FC63DAF-8483-4772-8E79-3D69D8477DE4'
BASIC_DATA = 'EBD0A0A2-B9E5-4433-87C0-68B6B72699C7'
SWAP = '0657FD6D-A4AB-43C4-84E5-0933C84B4F4F'
NEEDLE = ('WOOW-SEAL-CANARY-' + '0123456789abcdef' * 2).encode()
CANARY = {'needle_reversed': NEEDLE.decode()[::-1]}
TOOLS = ('sfdisk', 'mkfs.ext4', 'mkfs.vfat', 'debugfs', 'e2image', 'e2fsck', 'zstd')


def facts(name='sda', family=None, mounts=(), swaps=(), block=True, partition=False):
    return {'device': '/dev/' + name, 'name': name, 'exists': True, 'is_block': block, 'is_partition': partition,
            'family': family if family is not None else {name: '8:0', name + '1': '8:1', name + '2': '8:2'},
            'size_bytes': 1 << 30, 'mounts': list(mounts), 'swaps': list(swaps)}


# -- a pure-Python GPT disk -------------------------------------------------------------
def gpt_header(current, backup, last_usable, entries_lba, entries_crc, disk_guid):
    header = bytearray(92)
    header[0:8] = b'EFI PART'
    struct.pack_into('<II', header, 8, 0x00010000, 92)
    struct.pack_into('<QQQQ', header, 24, current, backup, 34, last_usable)
    header[56:72] = disk_guid
    struct.pack_into('<QIII', header, 72, entries_lba, 128, 128, entries_crc)
    struct.pack_into('<I', header, 16, zlib.crc32(bytes(header)) & 0xffffffff)
    return bytes(header) + bytes(SECTOR - 92)


def make_gpt_disk(path, size, partitions):
    """partitions: (type GUID, first LBA, last LBA)."""
    last_lba = size // SECTOR - 1
    entries = bytearray(128 * 128)
    for index, (type_guid, first, last) in enumerate(partitions):
        entry = bytearray(128)
        entry[0:16] = uuid.UUID(type_guid).bytes_le
        entry[16:32] = uuid.uuid4().bytes_le
        struct.pack_into('<QQ', entry, 32, first, last)
        entries[index * 128:(index + 1) * 128] = entry
    crc = zlib.crc32(bytes(entries)) & 0xffffffff
    guid = uuid.uuid4().bytes_le
    mbr = bytearray(SECTOR)
    mbr[450] = 0xEE
    struct.pack_into('<II', mbr, 454, 1, last_lba)
    mbr[510:512] = b'\x55\xaa'
    with open(path, 'wb') as out:
        out.truncate(size)
        for offset, data in ((0, mbr), (SECTOR, gpt_header(1, last_lba, last_lba - 33, 2, crc, guid)),
                             (2 * SECTOR, entries), ((last_lba - 32) * SECTOR, entries),
                             (last_lba * SECTOR, gpt_header(last_lba, 1, last_lba - 33, last_lba - 32, crc, guid))):
            out.seek(offset)
            out.write(data)


def put(path, offset, data):
    with open(path, 'r+b') as out:
        out.seek(offset)
        out.write(data)


def fake_fat(path, start):
    boot = bytearray(SECTOR)
    boot[82:87] = b'FAT32'
    boot[510:512] = b'\x55\xaa'
    put(path, start, bytes(boot))


def fake_ext(path, start, fs_bytes, state=1, incompat=0x2C0, ro_compat=0, last_orphan=0):
    block = bytearray(1024)
    struct.pack_into('<I', block, 4, fs_bytes // 4096)
    struct.pack_into('<I', block, 24, 2)  # 4096-byte blocks
    struct.pack_into('<HH', block, 56, 0xEF53, state)
    struct.pack_into('<II', block, 96, incompat, ro_compat)
    struct.pack_into('<I', block, 232, last_orphan)
    put(path, start + 1024, bytes(block))


def plan_of(path):
    with open(path, 'rb') as stream:
        return cap.capture_plan(stream, cap.device_size(stream))


class CaptureRefusalTests(unittest.TestCase):
    def test_parsers(self):
        mounts = cap.parse_mountinfo(MOUNTINFO)
        self.assertIn(('/dev/nvme0n1p2', '/', '259:2'), mounts)
        self.assertIn(('tmpfs', '/run/user/1000', '0:45'), mounts)
        self.assertEqual(cap.parse_swaps('Filename Type Size Used Priority\n/dev/sda3 partition 1 0 -2\n/swap.img file 1 0 -3\n'),
                         ['/dev/sda3', '/swap.img'])

    def test_refuses_without_root(self):
        with self.assertRaises(lib.Refusal):
            cap.refuse_disk(facts(), euid=1000)

    def test_refuses_non_block_and_partitions(self):
        with self.assertRaises(lib.Refusal):
            cap.refuse_disk(facts(block=False), euid=0)
        with self.assertRaises(lib.Refusal):
            cap.refuse_disk(facts(name='sda1', partition=True), euid=0)

    def test_refuses_mounted_disk_or_partition(self):
        mounts = cap.parse_mountinfo(MOUNTINFO)
        with self.assertRaises(lib.Refusal) as refused:
            cap.refuse_disk(facts('nvme0n1', {'nvme0n1': '259:0', 'nvme0n1p1': '259:1', 'nvme0n1p2': '259:2'}, mounts), euid=0)
        self.assertIn('/boot/efi', str(refused.exception))
        # a mount seen only through its device number (for example an LVM or LUKS holder)
        mapped = [('/dev/mapper/vg-root', '/', '252:0')]
        with self.assertRaises(lib.Refusal):
            cap.refuse_disk(facts('sdc', {'sdc': '8:32', 'sdc1': '8:33', 'dm-0': '252:0'}, mapped), euid=0)

    def test_refuses_disk_used_as_swap(self):
        with self.assertRaises(lib.Refusal):
            cap.refuse_disk(facts(swaps=['/dev/sda2']), euid=0)

    def test_accepts_an_unused_disk(self):
        mounts = cap.parse_mountinfo(MOUNTINFO)
        cap.refuse_disk(facts('sdc', {'sdc': '8:32', 'sdc1': '8:33'}, mounts, ['/swap.img']), euid=0)

    def test_block_family_reads_partitions_and_holders(self):
        with tempfile.TemporaryDirectory() as sysfs:
            base = Path(sysfs) / 'class/block'
            for rel, dev in (('sdx', '8:48'), ('sdx/sdx1', '8:49'), ('sdx/sdx2', '8:50'), ('dm-3', '252:3')):
                (base / rel).mkdir(parents=True)
                (base / rel / 'dev').write_text(dev + '\n')
            for part in ('sdx1', 'sdx2'):
                (base / 'sdx' / part / 'partition').write_text('1\n')
            (base / 'sdx1').symlink_to(base / 'sdx/sdx1')
            (base / 'sdx/sdx2/holders').mkdir()
            (base / 'sdx/sdx2/holders/dm-3').symlink_to(base / 'dm-3')
            self.assertEqual(cap.block_family('sdx', sysfs), {'sdx': '8:48', 'sdx1': '8:49', 'sdx2': '8:50', 'dm-3': '252:3'})

    def test_refuses_existing_output_missing_directory_and_small_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / 'old.img.zst'
            existing.write_text('x')
            with self.assertRaises(lib.Refusal):
                cap.refuse_output(facts(), existing, 0)
            with self.assertRaises(lib.Refusal):
                cap.refuse_output(facts(), Path(tmp) / 'missing/new.img.zst', 0)
            with self.assertRaises(lib.Refusal):
                cap.refuse_output(facts(), Path(tmp) / 'new.img.zst', 10 ** 9)
            stat = os.stat(tmp)
            same = facts(family={'sda': f'{os.major(stat.st_dev)}:{os.minor(stat.st_dev)}'})
            with self.assertRaises(lib.Refusal):
                cap.refuse_output(same, Path(tmp) / 'new.img.zst', 0)
            cap.refuse_output(facts(family={'sdz': '250:250'}), Path(tmp) / 'new.img.zst', 0)

    def test_busy_disk_is_refused(self):
        with mock.patch.object(cap.os, 'open', side_effect=OSError(errno.EBUSY, 'busy')):
            with self.assertRaises(lib.Refusal):
                cap.open_exclusive('/dev/sdz', os.O_RDONLY)

    def test_flash_opens_the_disk_exclusively(self):
        seen = []

        def fake_open(path, flags, *rest):
            seen.append(flags)
            raise OSError(errno.EBUSY, 'busy')

        with mock.patch.object(cap.os, 'open', side_effect=fake_open):
            with self.assertRaises(lib.Refusal):
                cap.flash('unused.img.zst', '/dev/sdz', {'raw_sha256': 'x', 'raw_bytes': 1})
        self.assertTrue(seen[0] & os.O_EXCL and seen[0] & os.O_RDWR)

    def test_main_refuses_a_character_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = cap.main(['capture', '--device', '/dev/null', '--output', str(Path(tmp) / 'x.img.zst'), '--dry-run'])
            self.assertEqual(code, 2)
            self.assertIn('not a block device', err.getvalue())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_a_ci_scoped_image_is_flashed_only_onto_a_throwaway_ci_vm(self):
        # build.py --ci-scope images are never shippable: the manifest carries the scope (from the seal
        # record) and flash refuses the image unless the CI run says the target is its throwaway VM disk
        for manifest in ({}, {'ci_scope': None}):
            cap.refuse_ci_scoped(manifest)
        with self.assertRaises(lib.Refusal) as refused:
            cap.refuse_ci_scoped({'ci_scope': 'stage2'})
        self.assertIn('--ci-scope stage2', str(refused.exception))
        self.assertIn('Nothing was written', str(refused.exception))
        cap.refuse_ci_scoped({'ci_scope': 'stage2'}, ci_throwaway_vm=True)
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'woow-ci.img.zst'
            image.write_bytes(b'not really an image')
            manifest = cap.write_sidecars(image, 'r' * 64, 1, b'{}', {'release': 'r1', 'ci_scope': 'stage1'})
            self.assertEqual(manifest['ci_scope'], 'stage1')
            self.assertIsNone(cap.write_sidecars(image, 'r' * 64, 1, b'{}', {'release': 'r1'})['ci_scope'])
        # main checks the flag after the disk checks and the confirmation, before anything is written
        source = (Path(cap.__file__)).read_text()
        self.assertLess(source.index("raise lib.Refusal('--confirm-erase must repeat"),
                        source.index('refuse_ci_scoped(manifest, args.ci_throwaway_vm)'))
        self.assertLess(source.index('refuse_ci_scoped(manifest, args.ci_throwaway_vm)'),
                        source.index('print(json.dumps(flash(args.image'))

    def test_the_internal_only_mark_follows_the_seal_record_and_is_printed_by_capture_and_flash(self):
        # build.py marks an image with an internal-only component in image.json, seal.py copies it into the seal
        # record; capture copies it into the manifest, and capture and flash print it
        self.assertIsNone(cap.internal_only_mark({}))
        self.assertIsNone(cap.internal_only_mark(None))
        self.assertIsNone(cap.internal_only_mark({'internal_only_components': []}))
        mark = cap.internal_only_mark({'internal_only_components': ['woowtechbot']})
        self.assertTrue(mark.startswith('INTERNAL-ONLY: this image contains woowtechbot. '), mark)
        self.assertIn('Google Antigravity', mark)
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'woow.img.zst'
            image.write_bytes(b'not really an image')
            plain = cap.write_sidecars(image, 'r' * 64, 1, b'{}', {'release': 'r1'})
            self.assertEqual((plain['internal_only'], plain['internal_only_components']), (True, []))
            self.assertEqual(plain['internal_only_reason'], cap.INTERNAL_ONLY_WITHOUT_COMPONENTS)
            marked = cap.write_sidecars(image, 'r' * 64, 1, b'{}', {'release': 'r1',
                                                                   'internal_only_components': ['woowtechbot']})
            self.assertEqual((marked['internal_only'], marked['internal_only_components']), (True, ['woowtechbot']))
            self.assertEqual(marked['internal_only_reason'], cap.INTERNAL_ONLY)
            self.assertEqual(cap.internal_only_mark(marked), mark)
        source = Path(cap.__file__).read_text()
        flash_part = source[source.index('refuse_ci_scoped(manifest, args.ci_throwaway_vm)'):
                            source.index('print(json.dumps(flash(args.image')]
        self.assertIn('print(internal_only_mark(manifest), file=sys.stderr)', flash_part)
        self.assertEqual(source.count('print(internal_only_mark(seal), file=sys.stderr)'), 2)  # capture: dry run and real

    def test_flash_requires_repeating_the_device(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            code = cap.main(['flash', '--image', str(Path(tmp) / 'x.img.zst'), '--device', '/dev/null',
                             '--confirm-erase', '/dev/zero'])
        self.assertEqual(code, 2)


class CapturePlanTests(unittest.TestCase):
    """The copy plan: GPT and EFI copied, ext4 through e2image, everything else zeros or refused."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.disk = Path(self.tmp.name) / 'disk.img'
        self.size = 64 * MIB
        make_gpt_disk(self.disk, self.size, [(cap.ESP_TYPE, 2048, 10239), (LINUX, 10240, 129023)])
        fake_fat(self.disk, 2048 * SECTOR)
        self.ext_start = 10240 * SECTOR
        fake_ext(self.disk, self.ext_start, 118784 * SECTOR)

    def test_plan_covers_the_disk_without_gaps(self):
        plan = plan_of(self.disk)
        cursor = 0
        for segment in plan['segments']:
            self.assertEqual(segment['start'], cursor)
            cursor += segment['length']
        self.assertEqual(cursor, self.size)
        kinds = [(s['kind'], s.get('partition')) for s in plan['segments'] if s['kind'] != 'zero']
        self.assertEqual(kinds, [('raw', None), ('raw', None), ('raw', 1), ('ext', 2), ('raw', None), ('raw', None)])
        raw_bytes = sum(s['length'] for s in plan['segments'] if s['kind'] == 'raw' and 'partition' not in s)
        self.assertEqual(raw_bytes, 3 * SECTOR + 2 * 128 * 128)  # MBR, both headers, both entry tables
        ext = next(s for s in plan['segments'] if s['kind'] == 'ext')
        self.assertEqual(cap.ext_targets('/dev/sdz', plan), [(2, f'/dev/sdz?offset={ext["start"]}')])

    def test_reads_the_seal_record_without_mounting(self):
        plan = plan_of(self.disk)
        record = json.dumps({'state': 'sealed', 'release': 'r1'}).encode()

        def debugfs(args, capture_output=True):
            ok = args[:2] == ['debugfs', '-R'] and args[-1] == f'/dev/sdz?offset={self.ext_start}'
            return subprocess.CompletedProcess(args, 0 if ok else 1, record if ok else b'', b'')

        data, seal = cap.read_seal('/dev/sdz', plan, runner=debugfs)
        self.assertEqual(seal['release'], 'r1')
        self.assertEqual(data, record)

    def test_refuses_swap_luks_and_unknown_partitions(self):
        for content, word in ((b'\0' * 4086 + b'SWAPSPACE2', 'swap'), (b'LUKS\xba\xbe' + b'\0' * 100, 'LUKS'),
                              (b'\0' * 4096, 'unknown')):
            make_gpt_disk(self.disk, self.size, [(SWAP, 2048, 10239)])
            put(self.disk, 2048 * SECTOR, content)
            with self.assertRaises(lib.Refusal) as refused:
                plan_of(self.disk)
            self.assertIn(word, str(refused.exception))

    def test_refuses_ext_that_is_not_clean(self):
        for change, word in (({'state': 0}, 'not marked clean'), ({'state': 3}, 'not marked clean'),
                             ({'incompat': 0x2C4}, 'journal needs recovery'), ({'last_orphan': 12}, 'orphans'),
                             ({'ro_compat': 0x10000}, 'orphans')):
            fake_ext(self.disk, self.ext_start, 118784 * SECTOR, **change)
            with self.assertRaises(lib.Refusal) as refused:
                plan_of(self.disk)
            self.assertIn(word, str(refused.exception))

    def test_refuses_ext_larger_than_its_partition(self):
        fake_ext(self.disk, self.ext_start, 200000 * SECTOR)
        with self.assertRaises(lib.Refusal):
            plan_of(self.disk)

    def test_refuses_a_second_ext_file_system(self):
        # A separate /home, /var or /boot: the seal record and the checks for a start since
        # sealing are read from one file system only, so the other would be copied unchecked.
        make_gpt_disk(self.disk, self.size, [(cap.ESP_TYPE, 2048, 10239), (LINUX, 10240, 69631), (LINUX, 69632, 129023)])
        fake_fat(self.disk, 2048 * SECTOR)
        fake_ext(self.disk, self.ext_start, 59392 * SECTOR)
        for state in (1, 0):  # the layout is refused first, also when the second file system is not clean
            fake_ext(self.disk, 69632 * SECTOR, 59392 * SECTOR, state=state)
            with self.assertRaises(lib.Refusal) as refused:
                plan_of(self.disk)
            message = str(refused.exception)
            self.assertIn('Partitions 2, 3 each hold an ext2/3/4 file system', message)
            self.assertIn('one EFI system partition and one ext4 root partition', message)
            self.assertIn('Nothing was written', message)
        # the same disk with only one ext file system is fine
        put(self.disk, 69632 * SECTOR + 1024, bytes(1024))
        with self.assertRaises(lib.Refusal) as refused:
            plan_of(self.disk)
        self.assertIn('partition 3 (unknown content', str(refused.exception))  # an empty partition is still refused
        make_gpt_disk(self.disk, self.size, [(cap.ESP_TYPE, 2048, 10239), (LINUX, 10240, 69631)])
        fake_fat(self.disk, 2048 * SECTOR)
        fake_ext(self.disk, self.ext_start, 59392 * SECTOR)
        self.assertEqual([s['partition'] for s in plan_of(self.disk)['segments'] if s['kind'] == 'ext'], [2])

    def test_only_the_efi_system_partition_may_be_fat(self):
        # A FAT partition is copied whole, deleted files included: exactly one is allowed, the ESP.
        layouts = {
            'a second FAT data partition': ([(cap.ESP_TYPE, 2048, 10239), (LINUX, 10240, 69631), (BASIC_DATA, 69632, 129023)],
                                            [2048, 69632], '2 FAT partitions', 'partition 3 (type ' + BASIC_DATA + ')'),
            'FAT with a data type': ([(BASIC_DATA, 2048, 10239), (LINUX, 10240, 69631)], [2048], '1 FAT partition',
                                     'partition 1 (type ' + BASIC_DATA + ')'),
            'two EFI system partitions': ([(cap.ESP_TYPE, 2048, 10239), (LINUX, 10240, 69631), (cap.ESP_TYPE, 69632, 129023)],
                                          [2048, 69632], '2 FAT partitions', 'partition 3 (type ' + cap.ESP_TYPE + ')'),
        }
        for case, (parts, fats, count, named) in layouts.items():
            make_gpt_disk(self.disk, self.size, parts)
            for start in fats:
                fake_fat(self.disk, start * SECTOR)
            fake_ext(self.disk, self.ext_start, 59392 * SECTOR)
            with self.assertRaises(lib.Refusal) as refused:
                plan_of(self.disk)
            message = str(refused.exception)
            self.assertIn('The disk has ' + count, message, case)
            self.assertIn(named, message, case)
            self.assertIn('exactly one: the EFI system partition (GPT type ' + cap.ESP_TYPE + ')', message, case)
            self.assertIn('Nothing was written', message, case)
        # the default layout: one FAT EFI system partition is copied raw
        make_gpt_disk(self.disk, self.size, [(cap.ESP_TYPE, 2048, 10239), (LINUX, 10240, 69631)])
        fake_fat(self.disk, 2048 * SECTOR)
        fake_ext(self.disk, self.ext_start, 59392 * SECTOR)
        segment = next(s for s in plan_of(self.disk)['segments'] if s.get('partition') == 1)
        self.assertEqual((segment['kind'], segment['what']), ('raw', 'partition 1 EFI system partition (FAT)'))

    def test_dry_run_help_says_the_canary_check_needs_a_real_capture(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cap.main(['capture', '--help'])
        text = ' '.join(out.getvalue().split())
        self.assertIn('The canary check (searching the copied stream for the build canary) only runs during a real '
                      'capture, so a dry run cannot prove the copy clean', text)

    def test_refuses_damaged_or_missing_tables(self):
        put(self.disk, (self.size // SECTOR - 1) * SECTOR + 30, b'\xff')  # backup header
        with self.assertRaises(lib.Refusal):
            plan_of(self.disk)
        make_gpt_disk(self.disk, self.size, [(cap.ESP_TYPE, 2048, 10239)])
        put(self.disk, 2 * SECTOR + 40, b'\x01')  # primary entries
        with self.assertRaises(lib.Refusal):
            plan_of(self.disk)
        self.disk.write_bytes(b'\0' * self.size)
        with self.assertRaises(lib.Refusal) as refused:
            plan_of(self.disk)
        self.assertIn('No valid GPT', str(refused.exception))

    def test_refuses_overlapping_partitions(self):
        make_gpt_disk(self.disk, self.size, [(cap.ESP_TYPE, 2048, 10239), (LINUX, 8192, 20000)])
        with self.assertRaises(lib.Refusal):
            plan_of(self.disk)


class SinkTests(unittest.TestCase):
    def feed(self, *chunks):
        out = io.BytesIO()
        sink = cap.Sink(out, NEEDLE)
        for chunk in chunks:
            if isinstance(chunk, int):
                sink.write_zeros(chunk)
            else:
                sink.write(chunk)
        return out.getvalue()

    def test_finds_the_canary_inside_and_across_chunks(self):
        with self.assertRaises(cap.CanaryFound) as found:
            self.feed(b'a' * 100, b'b' * 10 + NEEDLE + b'c')
        self.assertEqual(found.exception.offset, 110)
        with self.assertRaises(cap.CanaryFound) as found:
            self.feed(b'a' * 100 + NEEDLE[:20], NEEDLE[20:] + b'tail')
        self.assertEqual(found.exception.offset, 100)

    def test_finds_the_base64_form(self):
        with self.assertRaises(cap.CanaryFound):
            self.feed(b'{"id1": "' + base64.b64encode(NEEDLE) + b'"}')

    def test_zero_runs_break_a_partial_match_and_clean_data_passes(self):
        data = self.feed(b'x' + NEEDLE[:20], 4096, NEEDLE[20:])
        self.assertEqual(len(data), 1 + 20 + 4096 + len(NEEDLE) - 20)


@unittest.skipUnless(shutil.which('zstd'), 'zstd not installed')
class CaptureStreamTests(unittest.TestCase):
    """GPT + EFI disk without ext4: needs only zstd."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.disk = self.dir / 'disk.img'
        make_gpt_disk(self.disk, 8 * MIB, [(cap.ESP_TYPE, 2048, 10239)])
        fake_fat(self.disk, 2048 * SECTOR)
        put(self.disk, 2048 * SECTOR + 8192, b'EFI-KEEP')
        put(self.disk, 600 * SECTOR, NEEDLE * 3)  # deleted data in unused space
        put(self.disk, 8 * MIB - 40 * SECTOR, NEEDLE)

    def test_capture_zeros_unused_space_and_verifies(self):
        plan = plan_of(self.disk)
        image = self.dir / 'woow-test.img.zst'
        # no ext4, so no seal record: this test is about the stream only
        raw_sha, size = cap.capture(self.disk, plan, image, level=1, needle=NEEDLE, check_seal=False)
        self.assertEqual(size, 8 * MIB)
        manifest = cap.write_sidecars(image, raw_sha, size, b'{"state": "sealed"}', {'release': 'r1', 'canary': CANARY},
                                      level=1, plan=plan, canary_checked=True)
        self.assertTrue(manifest['internal_only'])
        self.assertEqual(manifest['canary'], CANARY)
        self.assertIn('e2image', manifest['capture_method'])
        raw = subprocess.run(['zstd', '-dc', str(image)], capture_output=True, check=True).stdout
        self.assertNotIn(NEEDLE, raw)
        self.assertIn(b'EFI-KEEP', raw)
        self.assertEqual(raw[:SECTOR * 2], self.disk.read_bytes()[:SECTOR * 2])
        report = cap.verify_image(image)
        self.assertTrue(report['canary_absent'])
        # checksums and canary are fine, but a disk without a seal record is never a golden image
        self.assertFalse(report['passed'])
        self.assertEqual(len(report['problems']), 1, report)
        self.assertIn('No golden-image seal record', report['problems'][0])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),
                         ['disk.img', 'woow-test.img.zst', 'woow-test.img.zst.sha256', 'woow-test.manifest.json'])
        # flash onto a second "disk" (a regular file) and read it back
        target = self.dir / 'target.img'
        target.write_bytes(b'\xff' * (8 * MIB))
        self.assertTrue(cap.flash(image, str(target), manifest)['raw_sha256_matches'])
        self.assertEqual(target.read_bytes(), raw)
        with image.open('r+b') as stream:
            stream.seek(-1, 2)
            stream.write(b'\x00')
        self.assertFalse(cap.verify_image(image)['passed'])

    def test_canary_in_a_copied_region_stops_the_capture(self):
        put(self.disk, 2048 * SECTOR + 9000, NEEDLE)
        image = self.dir / 'woow-test.img.zst'
        with self.assertRaises(lib.Refusal) as refused:
            cap.capture(self.disk, plan_of(self.disk), image, level=1, needle=NEEDLE, check_seal=False)
        self.assertIn('EFI system partition', str(refused.exception))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['disk.img'])

    def test_capture_refuses_a_disk_without_a_seal_record(self):
        image = self.dir / 'woow-test.img.zst'
        with self.assertRaises(lib.Refusal) as refused:
            cap.capture(self.disk, plan_of(self.disk), image, level=1, needle=NEEDLE)
        self.assertIn('No golden-image seal record', str(refused.exception))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['disk.img'])

    def test_verify_flags_an_image_without_a_canary_check(self):
        plan = plan_of(self.disk)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(self.disk, plan, image, level=1, needle=None, check_seal=False)
        cap.write_sidecars(image, raw_sha, size, None, {}, level=1, plan=plan, canary_checked=False)
        report = cap.verify_image(image)
        self.assertFalse(report['passed'])
        self.assertIsNone(report['canary_absent'])

    def test_verify_with_a_missing_or_unusable_work_folder_reports_a_problem(self):
        plan = plan_of(self.disk)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(self.disk, plan, image, level=1, needle=NEEDLE, check_seal=False)
        cap.write_sidecars(image, raw_sha, size, None, {'canary': CANARY}, level=1, plan=plan, canary_checked=True)
        not_a_folder = self.dir / 'not-a-folder'
        not_a_folder.write_text('x')
        for work in (self.dir / 'missing', self.dir / 'missing' / 'deeper', not_a_folder):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cap.main(['verify', '--image', str(image), '--work-dir', str(work)])
            self.assertEqual(code, 1, work)  # a failed check, not a crash
            self.assertEqual(err.getvalue(), '')
            report = json.loads(out.getvalue())
            self.assertFalse(report['passed'])
            self.assertFalse(report['disk_checked'])
            self.assertTrue(report['canary_absent'])  # the stream was still read and searched
            self.assertTrue(any('work folder' in p and 'does not exist or is not a folder' in p for p in report['problems']),
                            report['problems'])
            self.assertFalse(lib.exists(self.dir / 'missing'))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),
                         ['disk.img', 'not-a-folder', 'woow-test.img.zst', 'woow-test.img.zst.sha256', 'woow-test.manifest.json'])

    @unittest.skipIf(os.geteuid() == 0, 'root may write into a read-only folder')
    def test_verify_with_a_read_only_work_folder_reports_a_problem(self):
        plan = plan_of(self.disk)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(self.disk, plan, image, level=1, needle=NEEDLE, check_seal=False)
        cap.write_sidecars(image, raw_sha, size, None, {'canary': CANARY}, level=1, plan=plan, canary_checked=True)
        work = self.dir / 'read-only'
        work.mkdir()
        work.chmod(0o500)
        self.addCleanup(work.chmod, 0o700)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cap.main(['verify', '--image', str(image), '--work-dir', str(work)])
        self.assertEqual(code, 1)  # a failed check, not a crash
        self.assertEqual(err.getvalue(), '')
        report = json.loads(out.getvalue())
        self.assertFalse(report['passed'])
        self.assertFalse(report['disk_checked'])
        self.assertTrue(report['canary_absent'])
        self.assertTrue(any(f'the work folder {work} is not writable' in p for p in report['problems']), report['problems'])
        self.assertEqual(list(work.iterdir()), [])


SEALED = {'state': 'sealed', 'release': 'r1', 'service_user': 'woow', 'uid': 1000, 'canary': CANARY}
# A freshly sealed root file system, as far as the capture checks look.
SEALED_FILES = {
    'etc/woow-image/seal.json': json.dumps(SEALED),
    'etc/machine-id': '',
    'etc/ssh/sshd_config': 'PasswordAuthentication no\n',
    'etc/passwd': 'root:x:0:0:root:/root:/bin/bash\nwoow:x:1000:1000:,,,:/home/woow:/bin/bash\n',
    'var/lib/woow-image/build-record.json': '{}',
    'var/log/journal/.keep': '',
    'home/woow/.local/state/woow-image/build/record.json': '{}',
    'keep.txt': 'KEEP-MARKER-1234567890\n',
}
# What one start of a sealed disk leaves behind (an older first boot that did not
# mark the seal record): the reviewer's "forgot the live USB" case.
STARTED = {
    'etc/machine-id': '0123456789abcdef0123456789abcdef\n',
    'etc/ssh/ssh_host_ed25519_key': 'DUMMY-HOST-KEY-OF-THE-STARTED-DISK\n',
    'etc/ssh/ssh_host_ed25519_key.pub': 'ssh-ed25519 AAAADUMMY root@woow-012345\n',
    'var/lib/woow-image/first-boot.done': '{}',
    'var/lib/woow-image/first-boot/machine-id.json': '{}',
    'var/lib/woow-image/handover/device-handover.json': '{"initial_password": "dummy-not-a-real-pass"}',
    'var/log/journal/0123456789abcdef0123456789abcdef/system.journal': 'J',
    'home/woow/.local/state/woow-image/first-boot-user.done': '{}',
}
STARTED_WORDS = ('/var/lib/woow-image/first-boot.done', '/var/lib/woow-image/first-boot,', '/var/lib/woow-image/handover',
                 'a machine-id', 'SSH host key', 'journal folders', '~/.local/state/woow-image/first-boot-user.done')


class FakeDebugfs:
    """Answers 'debugfs -R "cat|ls -p <path>" <target>' from a dict of files (path -> text).

    Paths in links are symlinks: listed with mode 120777, and 'cat' prints nothing,
    as real debugfs does for a short link (it never follows it).
    """

    def __init__(self, files, list_works=True, links=()):
        self.files = {'/' + rel.strip('/'): text.encode() for rel, text in files.items()}
        self.links = {'/' + rel.strip('/') for rel in links}
        self.list_works = list_works
        self.calls = []

    def __call__(self, args, capture_output=True):
        self.calls.append(args)
        assert args[:2] == ['debugfs', '-R'], args
        command, path = args[2].rsplit(' ', 1)
        if command == 'cat':
            out = b'' if path in self.links else self.files.get(path, b'')
        else:
            assert command == 'ls -p', command
            prefix = path.rstrip('/') + '/'
            entries = {}
            for key in self.files:
                if key.startswith(prefix):
                    rest = key[len(prefix):]
                    entries[rest.split('/')[0]] = '/' in rest
            lines = ['/2/040755/0/0/.//', '/2/040755/0/0/..//']
            lines += [f'/9/{"040755" if folder else ("120777" if prefix + name in self.links else "100644")}/0/0/'
                      f'{name}/{"" if folder else "1"}/' for name, folder in sorted(entries.items())]
            out = ('\n'.join(lines) + '\n\n').encode() if entries and self.list_works else b'\n'
        return subprocess.CompletedProcess(args, 0, out, b'')


FAKE_PLAN = {'segments': [{'kind': 'ext', 'start': 1048576, 'length': 8 * MIB, 'partition': 2, 'fs_bytes': 8 * MIB}]}


class DiskInspectionTests(unittest.TestCase):
    """The seal-state and boot-trace checks on a fake debugfs (no e2fsprogs needed)."""

    def facts(self, changes=None, remove=(), **kw):
        files = dict(SEALED_FILES, **(changes or {}))
        for rel in remove:
            files.pop(rel)
        return cap.inspect_disk('/dev/sdz', FAKE_PLAN, runner=FakeDebugfs(files, **kw))

    def test_a_freshly_sealed_disk_may_be_captured(self):
        facts = self.facts()
        self.assertIsNone(facts['problem'], facts)
        self.assertEqual((facts['state'], facts['traces'], facts['leftovers']), ('sealed', [], []))
        data, seal = cap.capturable('/dev/sdz', FAKE_PLAN, runner=FakeDebugfs(SEALED_FILES))
        self.assertEqual(seal, SEALED)
        self.assertEqual(json.loads(data), SEALED)

    def test_every_trace_of_a_start_alone_is_refused(self):
        for rel, text in STARTED.items():
            facts = self.facts({rel: text})
            self.assertEqual(len(facts['traces']), 1, rel)
            self.assertIn('started since it was sealed', facts['problem'], rel)
            with self.assertRaises(lib.Refusal, msg=rel):
                cap.capturable('/dev/sdz', FAKE_PLAN, runner=FakeDebugfs(dict(SEALED_FILES, **{rel: text})))
        facts = self.facts(STARTED)
        self.assertEqual(len(facts['traces']), len(STARTED) - 1)  # the two key files count as one finding
        for word in STARTED_WORDS:
            self.assertIn(word, facts['problem'] + ',')
        # names only: no file contents in the message
        for secret in ('dummy-not-a-real-pass', 'DUMMY-HOST-KEY', '0123456789abcdef0123456789abcdef'):
            self.assertNotIn(secret, facts['problem'])

    def test_journal_namespace_folders_and_a_symlinked_machine_id_are_traces(self):
        machine = '0123456789abcdef0123456789abcdef'
        for name in (machine + '.fakens', machine.upper() + '.a.b'):
            facts = self.facts({'var/log/journal/' + name + '/system.journal': 'J'})
            self.assertEqual(facts['traces'], ['1 journal folders named after a machine-id in /var/log/journal'], name)
            self.assertIn('started since it was sealed', facts['problem'])
        # names that are not a machine-id (with or without a suffix) are no trace
        for name in ('remote', machine[:31] + '.ns', machine + 'x', '.' + machine):
            self.assertEqual(self.facts({'var/log/journal/' + name + '/x': 'J'})['traces'], [], name)
        # a link points at a machine-id elsewhere; debugfs never follows it, so the link itself is the trace
        linked = self.facts({'etc/machine-id': '', 'var/lib/dbus/machine-id': machine + '\n'}, links=['etc/machine-id'])
        self.assertEqual(linked['traces'], ['/etc/machine-id is a symlink'])
        self.assertIn('started since it was sealed', linked['problem'])
        self.assertNotIn(machine, linked['problem'])
        # the dbus machine-id may be a link (Ubuntu links it to /etc/machine-id): no trace
        self.assertEqual(self.facts({'var/lib/dbus/machine-id': ''}, links=['var/lib/dbus/machine-id'])['traces'], [])

    def test_seal_state_must_be_exactly_sealed(self):
        booted = self.facts({'etc/woow-image/seal.json': json.dumps(dict(SEALED, state='booted'))})
        self.assertEqual(booted['traces'], [])
        self.assertIn("started since it was sealed (seal state 'booted'; found: only the state)", booted['problem'])
        for state in ('in-progress', 'Sealed', None):
            facts = self.facts({'etc/woow-image/seal.json': json.dumps(dict(SEALED, state=state))})
            self.assertIn('seal.py did not finish', facts['problem'], state)
        missing = self.facts(remove=['etc/woow-image/seal.json'])
        self.assertIn('No golden-image seal record', missing['problem'])
        for user in (None, '', 'Woow', 'woow; rm -rf', 7):
            facts = self.facts({'etc/woow-image/seal.json': json.dumps(dict(SEALED, service_user=user))})
            self.assertIn('no valid service account', facts['problem'], user)

    def test_build_time_files_are_refused(self):
        for rel in lib.NOT_IN_IMAGE:
            facts = self.facts({rel: '{}'})
            self.assertEqual(facts['leftovers'], ['/' + rel])
            self.assertIn('Build-time files', facts['problem'], rel)

    def test_a_listing_that_does_not_work_is_refused(self):
        facts = self.facts(list_works=False)
        self.assertIn('could not list', facts['problem'])

    def test_the_service_home_comes_from_the_disk(self):
        moved = {'etc/passwd': 'woow:x:1000:1000::/srv/woow:/bin/bash\n',
                 'srv/woow/.local/state/woow-image/steps/apps.json': '{}'}
        self.assertEqual(self.facts(moved)['traces'], ['~/.local/state/woow-image/steps'])
        # without a passwd entry: the home named in the seal record, then /home/<user>
        recorded = {'etc/passwd': '', 'etc/woow-image/seal.json': json.dumps(dict(SEALED, service_home='/opt/woow')),
                    'opt/woow/.local/state/woow-image/first-boot-running': ''}
        self.assertEqual(self.facts(recorded)['traces'], ['~/.local/state/woow-image/first-boot-running'])
        default = {'etc/passwd': '', 'home/woow/.local/state/woow-image/first-boot-running': ''}
        self.assertEqual(self.facts(default)['traces'], ['~/.local/state/woow-image/first-boot-running'])

    def test_unexpected_paths_are_never_handed_to_debugfs(self):
        odd = FakeDebugfs(dict(SEALED_FILES, **{'etc/passwd': 'woow:x:1000:1000::/home/wo ow:/bin/bash\n'}))
        with self.assertRaises(lib.Refusal):
            cap.capturable('/dev/sdz', FAKE_PLAN, runner=odd)
        self.assertFalse(any(' ow' in call[2] for call in odd.calls))


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS), 'e2fsprogs, dosfstools, fdisk or zstd not on PATH')
class CaptureExt4RoundTripTests(unittest.TestCase):
    """Real GPT disks with an EFI partition and ext4, built without root."""

    def tool(self, name):
        return shutil.which(name)

    def run_tool(self, *args, **kw):
        return subprocess.run([self.tool(args[0]), *args[1:]], check=True, capture_output=True, **kw)

    @staticmethod
    def fill(tree, files):
        for rel, content in files.items():
            path = tree / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, tuple):
                path.symlink_to(content[1])  # ('symlink', target)
            elif isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content)

    def make_disk(self, name, changes=None, home=None):
        """<dir>/<name>/disk.img: GPT, FAT and ext4 holding the sealed tree plus changes (text, bytes or
        ('symlink', target)); with home, a second ext4 partition holds those files (a separate /home)."""
        base = self.dir / name
        tree = base / 'tree'
        self.fill(tree, dict(SEALED_FILES, **(changes or {})))
        disk = base / 'disk.img'
        with open(disk, 'wb') as out:
            out.truncate(64 * MIB)
        table = 'label: gpt\nstart=2048, size=8192, type=uefi\n'
        parts = [(self.ext_offset, '59392k' if home is None else '29696k', tree)]
        if home is None:
            table += 'start=10240, size=118784, type=linux\n'
        else:
            table += 'start=10240, size=59392, type=linux\nstart=69632, size=59392, type=linux\n'
            self.fill(base / 'home-tree', home)
            parts.append((69632 * SECTOR, '29696k', base / 'home-tree'))
        self.run_tool('sfdisk', '--quiet', str(disk), input=table.encode())
        self.run_tool('mkfs.vfat', '--offset=2048', str(disk), '4096')
        for offset, size, source in parts:
            self.run_tool('mkfs.ext4', '-q', '-F', '-b', '4096', '-d', str(source), '-E', f'offset={offset}', str(disk), size)
        return disk

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.ext_offset = 10240 * SECTOR
        self.disk = self.make_disk('main', {'old-secret.env': b'APP_PWD=' + NEEDLE + b'\n' * 4000})
        self.target = f'{self.disk}?offset={self.ext_offset}'
        self.run_tool('debugfs', '-w', '-R', 'rm /old-secret.env', self.target)
        put(self.disk, 600 * SECTOR, NEEDLE * 4)  # unused space before the first partition
        self.assertIn(NEEDLE, self.disk.read_bytes()[self.ext_offset:])  # the deleted file is still on the raw disk

    def test_deleted_data_never_reaches_the_image(self):
        plan = plan_of(self.disk)
        self.assertEqual([s['kind'] for s in plan['segments'] if 'partition' in s], ['raw', 'ext'])
        cap.check_filesystems(str(self.disk), plan)
        seal_bytes, seal = cap.capturable(str(self.disk), plan)
        self.assertEqual(seal['release'], 'r1')
        needle = lib.canary_needle(seal['canary'])
        self.assertEqual(needle, NEEDLE)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(str(self.disk), plan, image, level=1, needle=needle,
                                    e2image=self.tool('e2image'))
        manifest = cap.write_sidecars(image, raw_sha, size, seal_bytes, seal, level=1, plan=plan, canary_checked=True,
                                      start_checked=True)
        self.assertEqual((manifest['seal_state'], manifest['started_since_seal_checked']), ('sealed', True))
        report = cap.verify_image(image)
        self.assertTrue(report['passed'], report)
        self.assertTrue(report['canary_absent'])
        self.assertEqual((report['disk_checked'], report['seal_state'], report['started_since_seal'], report['boot_traces']),
                         (True, 'sealed', False, []))
        self.assertFalse([p for p in self.dir.iterdir() if p.name.startswith('.woow-verify-')])
        restored = self.dir / 'restored.img'
        restored.write_bytes(subprocess.run(['zstd', '-dc', str(image)], capture_output=True, check=True).stdout)
        data = restored.read_bytes()
        self.assertEqual(len(data), 64 * MIB)
        self.assertNotIn(NEEDLE, data)
        self.assertIn(b'KEEP-MARKER-1234567890', data)
        self.run_tool('sfdisk', '-V', str(restored))
        self.run_tool('e2fsck', '-fn', f'{restored}?offset={self.ext_offset}')
        kept = self.run_tool('debugfs', '-R', 'cat /keep.txt', f'{restored}?offset={self.ext_offset}').stdout
        self.assertEqual(kept, b'KEEP-MARKER-1234567890\n')
        self.assertEqual(manifest['raw_bytes'], 64 * MIB)

    def test_dry_run_plans_the_copy_and_says_the_canary_search_needs_a_real_capture(self):
        # Block-device facts patched: the disk is a file and the test does not run as root.
        facts = {'device': str(self.disk), 'name': self.disk.name, 'exists': True, 'is_block': True, 'is_partition': False,
                 'family': {}, 'size_bytes': self.disk.stat().st_size, 'logical_block_size': None, 'mounts': [], 'swaps': []}
        output = self.dir / 'must-not-exist.img.zst'
        out = io.StringIO()
        with mock.patch.object(cap, 'gather', return_value=facts), \
                mock.patch.object(cap, 'refuse_disk', lambda found, euid: None), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cap.main(['capture', '--device', str(self.disk), '--output', str(output), '--level', '1',
                             '--min-output-free-gib', '0', '--dry-run'])
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report['canary_search'], 'runs only during a real capture (the copied stream is searched)')
        self.assertIs(report['canary_check'], True)  # a canary is recorded, so the real capture will search for it
        self.assertEqual((report['would_capture'], report['seal_state'], report['started_since_seal']),
                         (str(self.disk), 'sealed', False))
        whats = [s['what'] for s in report['layout']]
        self.assertIn('partition 1 EFI system partition (FAT)', whats)
        self.assertEqual([s['what'] for s in report['layout'] if s['kind'] == 'ext'], ['partition 2 ext4'])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['main'])  # nothing written
        # the raw disk still holds the canary (a deleted file, unused space): a dry run passes anyway,
        # only the real capture's stream search proves the copy clean
        self.assertIn(NEEDLE, self.disk.read_bytes())

    def test_canary_in_a_kept_file_stops_the_capture(self):
        local = self.dir / 'kept.txt'
        local.write_bytes(b'still here: ' + NEEDLE + b'\n')
        self.run_tool('debugfs', '-w', '-R', f'write {local} /kept.txt', self.target)
        image = self.dir / 'woow-test.img.zst'
        with self.assertRaises(lib.Refusal) as refused:
            cap.capture(str(self.disk), plan_of(self.disk), image, level=1, needle=NEEDLE, e2image=self.tool('e2image'))
        self.assertIn('ext4', str(refused.exception))
        self.assertFalse(lib.exists(image))
        self.assertFalse(lib.exists(image.with_name(image.name + '.partial')))

    def test_dirty_file_system_is_refused_by_e2fsck(self):
        plan = plan_of(self.disk)
        calls = []

        def failing(args, capture_output=True):
            calls.append(args)
            return subprocess.CompletedProcess(args, 4, b'', b'')

        with self.assertRaises(lib.Refusal):
            cap.check_filesystems(str(self.disk), plan, runner=failing)
        self.assertEqual(calls[0][:2], ['e2fsck', '-fn'])

    def test_a_disk_that_started_after_sealing_is_never_captured(self):
        # The sealed build disk started once (live USB forgotten), then someone captures it.
        disk = self.make_disk('started', STARTED)
        plan = plan_of(disk)
        cap.check_filesystems(str(disk), plan)
        self.assertEqual(cap.read_seal(str(disk), plan)[1]['state'], 'sealed')  # the record alone looks fine
        image = disk.parent / 'woow-test.img.zst'
        with self.assertRaises(lib.Refusal) as refused:
            cap.capture(str(disk), plan, image, level=1, needle=NEEDLE, e2image=self.tool('e2image'))
        message = str(refused.exception)
        self.assertIn('started since it was sealed', message)
        for word in STARTED_WORDS:
            self.assertIn(word, message + ',')
        self.assertNotIn('dummy-not-a-real-pass', message)
        self.assertEqual(sorted(p.name for p in disk.parent.iterdir()), ['disk.img', 'tree'])  # nothing written

    def test_a_disk_marked_booted_is_never_captured(self):
        # First boot marks the record before anything else; nothing more is needed to refuse.
        disk = self.make_disk('booted', {'etc/woow-image/seal.json': json.dumps(dict(SEALED, state='booted'))})
        image = disk.parent / 'woow-test.img.zst'
        with self.assertRaises(lib.Refusal) as refused:
            cap.capture(str(disk), plan_of(disk), image, level=1, needle=NEEDLE, e2image=self.tool('e2image'))
        self.assertIn("seal state 'booted'", str(refused.exception))
        self.assertEqual(sorted(p.name for p in disk.parent.iterdir()), ['disk.img', 'tree'])

    def test_lab_switch_on_the_disk_is_refused(self):
        disk = self.make_disk('lab', {'etc/woow-image/allow-new-images': ''})
        with self.assertRaises(lib.Refusal) as refused:
            cap.capturable(str(disk), plan_of(disk))
        self.assertIn('/etc/woow-image/allow-new-images', str(refused.exception))

    def test_verify_refuses_an_image_of_a_started_disk_and_deletes_its_copy(self):
        disk = self.make_disk('started', STARTED)
        plan = plan_of(disk)
        image = disk.parent / 'woow-test.img.zst'
        # an image made without the check (an older capture.py, or by hand)
        raw_sha, size = cap.capture(str(disk), plan, image, level=1, needle=NEEDLE, e2image=self.tool('e2image'),
                                    check_seal=False)
        cap.write_sidecars(image, raw_sha, size, None, SEALED, level=1, plan=plan, canary_checked=True)
        work = self.dir / 'verify-work'
        work.mkdir()
        report = cap.verify_image(image, work_dir=work)
        self.assertFalse(report['passed'])
        self.assertTrue(report['canary_absent'])
        self.assertEqual((report['disk_checked'], report['seal_state'], report['started_since_seal']), (True, 'sealed', True))
        self.assertIn('/var/lib/woow-image/first-boot.done', report['boot_traces'])
        self.assertTrue(any('must not be used' in p and 'started since it was sealed' in p for p in report['problems']))
        self.assertEqual(list(work.iterdir()), [])  # the temporary copy is always deleted
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cap.main(['verify', '--image', str(image), '--work-dir', str(work)]), 1)
        self.assertTrue(json.loads(out.getvalue())['started_since_seal'])
        self.assertEqual(list(work.iterdir()), [])
        self.assertEqual(sorted(p.name for p in disk.parent.iterdir()),
                         ['disk.img', 'tree', 'woow-test.img.zst', 'woow-test.img.zst.sha256', 'woow-test.manifest.json'])

    def test_verify_without_room_for_the_disk_check_does_not_pass(self):
        plan = plan_of(self.disk)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(str(self.disk), plan, image, level=1, needle=NEEDLE, e2image=self.tool('e2image'))
        cap.write_sidecars(image, raw_sha, size, None, SEALED, level=1, plan=plan, canary_checked=True)
        report = cap.verify_image(image, reserve=1 << 62)
        self.assertFalse(report['passed'])
        self.assertFalse(report['disk_checked'])
        self.assertTrue(report['canary_absent'])
        self.assertIn('not enough free space', ' '.join(report['problems']))
        self.assertFalse([p for p in self.dir.iterdir() if p.name.startswith('.woow-verify-')])

    def test_real_debugfs_sees_journal_namespace_folders_and_a_symlinked_machine_id(self):
        machine = '0123456789abcdef0123456789abcdef'
        cases = {
            'namespace': ({'var/log/journal/' + machine + '.fakens/system.journal': 'J'},
                          '1 journal folders named after a machine-id in /var/log/journal'),
            'linked-machine-id': ({'etc/machine-id': ('symlink', '../var/lib/dbus/machine-id'),
                                   'var/lib/dbus/machine-id': machine + '\n'}, '/etc/machine-id is a symlink'),
        }
        for name, (changes, trace) in cases.items():
            disk = self.make_disk(name, changes)
            plan = plan_of(disk)
            facts = cap.inspect_disk(str(disk), plan)
            self.assertEqual((facts['state'], facts['traces']), ('sealed', [trace]), name)
            image = disk.parent / 'woow-test.img.zst'
            with self.assertRaises(lib.Refusal, msg=name) as refused:
                cap.capture(str(disk), plan, image, level=1, needle=NEEDLE, e2image=self.tool('e2image'))
            self.assertIn('started since it was sealed', str(refused.exception))
            self.assertNotIn(machine, str(refused.exception))
            self.assertEqual(sorted(p.name for p in disk.parent.iterdir()), ['disk.img', 'tree'])

    def test_a_disk_with_a_separate_home_partition_is_never_captured_or_verified(self):
        # The user-phase marker on a separate ext4 /home: the checks read the root file system only.
        disk = self.make_disk('home', home={'woow/.local/state/woow-image/first-boot-user.done': '{}'})
        with self.assertRaises(lib.Refusal) as refused:
            plan_of(disk)
        self.assertIn('Partitions 2, 3 each hold an ext2/3/4 file system', str(refused.exception))
        # The command line refuses before it writes anything (block-device facts patched: a file, not root).
        facts = {'device': str(disk), 'name': disk.name, 'exists': True, 'is_block': True, 'is_partition': False,
                 'family': {}, 'size_bytes': disk.stat().st_size, 'logical_block_size': None, 'mounts': [], 'swaps': []}
        output = disk.parent / 'must-not-exist.img.zst'
        for extra in (['--dry-run'], []):
            err = io.StringIO()
            with mock.patch.object(cap, 'gather', return_value=facts), \
                    mock.patch.object(cap, 'refuse_disk', lambda found, euid: None), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cap.main(['capture', '--device', str(disk), '--output', str(output), '--level', '1',
                                 '--min-output-free-gib', '0', *extra])
            self.assertEqual(code, 2, extra)
            self.assertIn('REFUSED: Partitions 2, 3 each hold an ext2/3/4 file system', err.getvalue())
            self.assertEqual(sorted(p.name for p in disk.parent.iterdir()), ['disk.img', 'home-tree', 'tree'])
        # An image made without the check (a raw copy by hand) never passes verify either.
        image = disk.parent / 'by-hand.img.zst'
        subprocess.run([self.tool('zstd'), '-q', '-1', '-o', str(image), str(disk)], check=True)
        data = disk.read_bytes()
        cap.write_sidecars(image, lib.sha256_bytes(data), len(data), None, SEALED, level=1, canary_checked=True)
        work = self.dir / 'verify-work'
        work.mkdir()
        report = cap.verify_image(image, work_dir=work)
        self.assertFalse(report['passed'])
        self.assertFalse(report['disk_checked'])
        self.assertTrue(any('could not be checked' in p and 'each hold an ext2/3/4 file system' in p
                            for p in report['problems']), report['problems'])
        self.assertEqual(list(work.iterdir()), [])

    def test_canary_in_a_kept_program_tree_stops_the_capture(self):
        # verify.py static skips the kept program trees for key formats only: every byte of
        # them still goes through the capture stream search.
        manifest = json.loads((IMAGE / 'seal-manifest.json').read_text())
        # one tree of each marked keep entry (the stream search does not look at paths at all)
        trees = [e['paths'][-1] for e in manifest['keep'] if e.get('secret_scan') == 'skip-program-files']
        self.assertTrue(trees)
        for number, pattern in enumerate(trees):
            rel = 'home/woow/' + pattern.removeprefix('~/') + '/lib/node_modules/npm/docs/config.md'
            disk = self.make_disk(f'kept-{number}', {rel: 'example text, then the canary: ' + NEEDLE.decode() + '\n'})
            image = disk.parent / 'woow-test.img.zst'
            with self.assertRaises(lib.Refusal, msg=pattern) as refused:
                cap.capture(str(disk), plan_of(disk), image, level=1, needle=NEEDLE, e2image=self.tool('e2image'))
            self.assertIn('build canary is still on the disk', str(refused.exception))
            self.assertIn('ext4', str(refused.exception))
            self.assertEqual(sorted(p.name for p in disk.parent.iterdir()), ['disk.img', 'tree'])


if __name__ == '__main__':
    unittest.main()
