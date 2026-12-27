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
        raw_sha, size = cap.capture(self.disk, plan, image, level=1, needle=NEEDLE)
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
        self.assertTrue(report['passed'], report)
        self.assertTrue(report['canary_absent'])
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
            cap.capture(self.disk, plan_of(self.disk), image, level=1, needle=NEEDLE)
        self.assertIn('EFI system partition', str(refused.exception))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['disk.img'])

    def test_verify_flags_an_image_without_a_canary_check(self):
        plan = plan_of(self.disk)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(self.disk, plan, image, level=1, needle=None)
        cap.write_sidecars(image, raw_sha, size, None, {}, level=1, plan=plan, canary_checked=False)
        report = cap.verify_image(image)
        self.assertFalse(report['passed'])
        self.assertIsNone(report['canary_absent'])


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS), 'e2fsprogs, dosfstools, fdisk or zstd not on PATH')
class CaptureExt4RoundTripTests(unittest.TestCase):
    """A real GPT disk with an EFI partition and ext4, built without root."""

    def tool(self, name):
        return shutil.which(name)

    def run_tool(self, *args, **kw):
        return subprocess.run([self.tool(args[0]), *args[1:]], check=True, capture_output=True, **kw)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.disk = self.dir / 'disk.img'
        with open(self.disk, 'wb') as out:
            out.truncate(64 * MIB)
        self.run_tool('sfdisk', '--quiet', str(self.disk),
                      input=b'label: gpt\nstart=2048, size=8192, type=uefi\nstart=10240, size=118784, type=linux\n')
        self.run_tool('mkfs.vfat', '--offset=2048', str(self.disk), '4096')
        tree = self.dir / 'tree'
        (tree / 'etc/woow-image').mkdir(parents=True)
        (tree / 'etc/woow-image/seal.json').write_text(json.dumps({'state': 'sealed', 'release': 'r1', 'canary': CANARY}))
        (tree / 'keep.txt').write_text('KEEP-MARKER-1234567890\n')
        (tree / 'old-secret.env').write_bytes(b'APP_PWD=' + NEEDLE + b'\n' * 4000)
        self.ext_offset = 10240 * SECTOR
        self.run_tool('mkfs.ext4', '-q', '-F', '-b', '4096', '-d', str(tree), '-E', f'offset={self.ext_offset}',
                      str(self.disk), '59392k')
        self.target = f'{self.disk}?offset={self.ext_offset}'
        self.run_tool('debugfs', '-w', '-R', 'rm /old-secret.env', self.target)
        put(self.disk, 600 * SECTOR, NEEDLE * 4)  # unused space before the first partition
        self.assertIn(NEEDLE, self.disk.read_bytes()[self.ext_offset:])  # the deleted file is still on the raw disk

    def test_deleted_data_never_reaches_the_image(self):
        plan = plan_of(self.disk)
        self.assertEqual([s['kind'] for s in plan['segments'] if 'partition' in s], ['raw', 'ext'])
        cap.check_filesystems(str(self.disk), plan)
        seal_bytes, seal = cap.read_seal(str(self.disk), plan)
        self.assertEqual(seal['release'], 'r1')
        needle = lib.canary_needle(seal['canary'])
        self.assertEqual(needle, NEEDLE)
        image = self.dir / 'woow-test.img.zst'
        raw_sha, size = cap.capture(str(self.disk), plan, image, level=1, needle=needle,
                                    e2image=self.tool('e2image'))
        manifest = cap.write_sidecars(image, raw_sha, size, seal_bytes, seal, level=1, plan=plan, canary_checked=True)
        self.assertTrue(cap.verify_image(image)['canary_absent'])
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


if __name__ == '__main__':
    unittest.main()
