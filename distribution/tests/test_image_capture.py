import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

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


def facts(name='sda', family=None, mounts=(), swaps=(), block=True, partition=False):
    return {'device': '/dev/' + name, 'name': name, 'exists': True, 'is_block': block, 'is_partition': partition,
            'family': family if family is not None else {name: '8:0', name + '1': '8:1', name + '2': '8:2'},
            'size_bytes': 1 << 30, 'mounts': list(mounts), 'swaps': list(swaps)}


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

    def test_reads_the_seal_record_without_mounting(self):
        record = json.dumps({'state': 'sealed', 'release': 'r1'}).encode()

        def debugfs(args, capture_output=True):
            ok = args[-1] == '/dev/sda2'
            return subprocess.CompletedProcess(args, 0 if ok else 1, record if ok else b'', b'')

        data, seal = cap.read_seal(facts(), runner=debugfs)
        self.assertEqual(seal['release'], 'r1')
        self.assertEqual(data, record)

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


@unittest.skipUnless(shutil.which('zstd'), 'zstd not installed')
class CaptureRoundTripTests(unittest.TestCase):
    def test_compress_manifest_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'disk.raw'
            raw.write_bytes(os.urandom(4096) + b'\0' * (1 << 20))
            image = Path(tmp) / 'woow-test.img.zst'
            raw_sha, size = cap.compress_stream(raw, image, level=1, progress=None)
            self.assertEqual(size, raw.stat().st_size)
            manifest = cap.write_sidecars(image, raw_sha, size, b'{"state": "sealed"}', {'release': 'r1'}, level=1)
            self.assertTrue(manifest['internal_only'])
            self.assertEqual(cap.manifest_path(image).name, 'woow-test.manifest.json')
            self.assertTrue((Path(tmp) / 'woow-test.img.zst.sha256').is_file())
            self.assertTrue(cap.verify_image(image)['passed'])
            with image.open('r+b') as stream:
                stream.seek(-1, 2)
                stream.write(b'\x00')
            self.assertFalse(cap.verify_image(image)['passed'])


if __name__ == '__main__':
    unittest.main()
