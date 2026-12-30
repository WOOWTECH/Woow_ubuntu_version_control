"""export-materials.py: the default staged mode and the streaming modes (mounted directory, ssh).

podman and ssh are stand-in scripts on PATH: podman serves tar archives whose configuration
hash is the image ID; ssh runs the remote command locally with sh. zstd must be installed."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import unittest.mock

INSTALLER = Path(__file__).resolve().parents[1] / 'installer'
spec = importlib.util.spec_from_file_location('export_materials', INSTALLER / 'export-materials.py')
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)
REAL_SAME_FILESYSTEM = export.same_filesystem

FAKE_PODMAN = r'''#!/usr/bin/env python3
import json, os, sys
store = os.environ['FAKE_PODMAN_STORE']
args = sys.argv[1:]
if args[:2] == ['image', 'inspect']:
    ident = args[2]
    if not os.path.exists(os.path.join(store, ident + '.tar')):
        sys.exit(125)
    print(json.dumps([{'Id': 'sha256:' + ident, 'ManifestType': 'application/vnd.docker.distribution.manifest.v2+json'}]))
elif args[0] == 'save':
    ident = args[-1]
    with open(os.path.join(store, ident + '.tar'), 'rb') as f:
        sys.stdout.buffer.write(f.read())
else:
    sys.exit(2)
'''

FAKE_SSH = '''#!/bin/sh
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
shift 2
exec sh -c "$1"
'''


def make_image(store, name, payload_size=200_000, wrong_config=False):
    config = json.dumps({'architecture': 'amd64', 'os': 'linux', 'rootfs': {'type': 'layers'},
                         'config': {'Labels': {'name': name}}}).encode()
    ident = hashlib.sha256(config).hexdigest()
    if wrong_config:
        config = config.replace(b'amd64', b'arm64')
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tar:
        layer = os.urandom(payload_size // 2) + b'\0' * (payload_size // 2)
        for member, data in ((name + '/layer.tar', layer), (ident + '.json', config),
                             ('manifest.json', json.dumps([{'Config': ident + '.json'}]).encode())):
            info = tarfile.TarInfo(member)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    (Path(store) / (ident + '.tar')).write_bytes(buf.getvalue())
    return ident


@unittest.skipUnless(shutil.which('zstd'), 'zstd is not installed')
class ExportMaterialsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / 'bin'
        self.store = self.tmp / 'store'
        self.graphroot = self.tmp / 'graphroot'
        self.target = self.tmp / 'target'
        for path in (self.bin, self.store, self.graphroot, self.target):
            path.mkdir()
        for name, text in (('podman', FAKE_PODMAN), ('ssh', FAKE_SSH)):
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        self.env = {'PATH': f'{self.bin}:{os.environ["PATH"]}', 'FAKE_PODMAN_STORE': str(self.store)}
        self.patch_env = unittest.mock.patch.dict(os.environ, self.env)
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)
        self.ids = [make_image(self.store, f'img{n}') for n in range(3)]
        self.lock = self.tmp / 'lock.json'
        self.write_lock(self.ids)
        # The temporary directories share one filesystem; the directory mode is told they differ
        # except in the tests of that refusal.
        self.fs_patch = unittest.mock.patch.object(export, 'same_filesystem', lambda a, b: False)
        self.fs_patch.start()
        self.addCleanup(self.fs_patch.stop)

    def write_lock(self, ids, release='2099.01.01-rc1', fmt='docker-archive'):
        images = {ident: {'private_material': True, 'size': 300_000, 'archive_format': fmt} for ident in ids}
        self.lock.write_text(json.dumps({'release': release, 'images': images}))

    def run_export(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            export.main(['--lock', str(self.lock), *extra])
        return out.getvalue()

    def dir_args(self, *extra):
        return ('--target-dir', str(self.target), '--graphroot', str(self.graphroot), *extra)

    def check_target(self, directory):
        index = json.loads((directory / 'materials.json').read_text())
        self.assertEqual(index['release'], '2099.01.01-rc1')
        self.assertEqual(sorted(index['images']), sorted(self.ids))
        for ident, entry in index['images'].items():
            archive = directory / entry['file']
            self.assertEqual(entry['file'], f'{ident}.docker.tar.zst')
            self.assertEqual(export.sha256_file(archive), entry['sha256'])
            self.assertEqual(archive.stat().st_size, entry['bytes'])
            self.assertEqual(export.archive_config(archive), ident)
            self.assertEqual(set(entry), {'file', 'sha256', 'bytes', 'format', 'config_id'})
        self.assertEqual(sorted(p.name for p in directory.iterdir() if p.name.endswith('.partial')), [])
        return index

    def test_dir_mode_matches_staged_mode(self):
        self.run_export(*self.dir_args())
        streamed = self.check_target(self.target)
        self.assertFalse((self.target / '.export-tmp').exists())
        staged_dir = self.tmp / 'staged'
        self.run_export('--output', str(staged_dir))
        staged = json.loads((staged_dir / 'materials.json').read_text())
        self.assertEqual(streamed, staged)

    def test_dir_mode_rerun_skips_verified_and_redoes_damaged(self):
        self.run_export(*self.dir_args())
        damaged = self.target / f'{self.ids[1]}.docker.tar.zst'
        data = bytearray(damaged.read_bytes())
        data[-5] ^= 0xFF
        damaged.write_bytes(bytes(data))
        out = self.run_export(*self.dir_args())
        self.assertEqual(out.count('already on the target, checksum verified'), 2)
        self.assertIn(self.ids[1][:12] + ' ', out.split('streamed')[0].splitlines()[-1])
        self.check_target(self.target)

    def test_same_filesystem_refused_and_nothing_written(self):
        self.fs_patch.stop()
        try:
            with self.assertRaisesRegex(SystemExit, 'same filesystem'):
                self.run_export(*self.dir_args())
        finally:
            self.fs_patch.start()
        self.assertEqual(list(self.target.iterdir()), [])

    def test_real_same_filesystem_check(self):
        self.assertTrue(REAL_SAME_FILESYSTEM(self.target, self.graphroot))
        self.assertFalse(REAL_SAME_FILESYSTEM(self.target, '/proc'))

    def test_no_room_refused_and_nothing_written(self):
        with self.assertRaisesRegex(SystemExit, 'Refused: the target has'):
            self.run_export(*self.dir_args('--margin', str(10 ** 18)))
        self.assertEqual(list(self.target.iterdir()), [])

    def test_missing_target_refused(self):
        missing = self.tmp / 'not-mounted'
        with self.assertRaisesRegex(SystemExit, 'not an existing directory'):
            self.run_export('--target-dir', str(missing), '--graphroot', str(self.graphroot))
        self.assertFalse(missing.exists())

    def test_other_release_refused(self):
        self.run_export(*self.dir_args())
        before = {p.name: p.stat().st_mtime_ns for p in self.target.iterdir()}
        self.write_lock(self.ids, release='2099.02.02-rc1')
        with self.assertRaisesRegex(SystemExit, 'another release'):
            self.run_export(*self.dir_args())
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in self.target.iterdir()}, before)

    def test_preflight_only_writes_nothing(self):
        out = self.run_export(*self.dir_args('--preflight-only'))
        self.assertIn('Preflight passed', out)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_identity_change_not_published(self):
        bad = make_image(self.store, 'bad', wrong_config=True)
        self.write_lock([bad])
        with self.assertRaisesRegex(SystemExit, 'changes image identity'):
            self.run_export(*self.dir_args())
        self.assertFalse((self.target / 'materials.json').exists())
        self.assertFalse((self.target / f'{bad}.docker.tar.zst').exists())
        self.assertEqual([p.name for p in self.target.iterdir()], [])
        ssh = ('--ssh-target', f'builder@example.invalid:{self.target}', '--graphroot', str(self.graphroot))
        with self.assertRaisesRegex(SystemExit, 'changes image identity'):
            self.run_export(*ssh)
        self.assertEqual([p.name for p in self.target.iterdir()], [])

    def test_failed_stream_leaves_no_partial(self):
        (self.store / (self.ids[2] + '.tar')).write_bytes(b'not a tar archive' * 100)
        for args in (self.dir_args(), ('--ssh-target', f'builder@example.invalid:{self.target}', '--graphroot', str(self.graphroot))):
            with self.assertRaisesRegex(SystemExit, 'Archive check failed'):
                self.run_export(*args)
            self.assertEqual(sorted(p.name for p in self.target.iterdir() if p.name.endswith('.partial')), [])

    def test_ssh_mode(self):
        out = self.run_export('--ssh-target', f'builder@example.invalid:{self.target}', '--graphroot', str(self.graphroot), '--ssh-option=-p2222')
        self.assertEqual(out.count('streamed; identity and checksum verified on the target'), 3)
        self.check_target(self.target)
        out = self.run_export('--ssh-target', f'builder@example.invalid:{self.target}', '--graphroot', str(self.graphroot))
        self.assertEqual(out.count('already on the target, checksum verified'), 3)

    def test_ssh_missing_dir_refused(self):
        missing = self.tmp / 'absent'
        with self.assertRaisesRegex(SystemExit, 'not an existing writable directory'):
            self.run_export('--ssh-target', f'builder@example.invalid:{missing}', '--graphroot', str(self.graphroot))
        self.assertFalse(missing.exists())

    def test_ssh_no_room_refused(self):
        with self.assertRaisesRegex(SystemExit, 'Refused: the target has'):
            self.run_export('--ssh-target', f'builder@example.invalid:{self.target}', '--graphroot', str(self.graphroot), '--margin', str(10 ** 18))
        self.assertEqual(list(self.target.iterdir()), [])

    def test_ssh_oci_needs_spool_on_other_filesystem(self):
        self.write_lock(self.ids, fmt='oci-archive')
        ssh = ('--ssh-target', f'builder@example.invalid:{self.target}', '--graphroot', str(self.graphroot))
        with self.assertRaisesRegex(SystemExit, 'give --tmpdir'):
            self.run_export(*ssh)
        spool = self.tmp / 'spool'
        spool.mkdir()
        tiny = unittest.mock.Mock(return_value=unittest.mock.Mock(free=10))
        with unittest.mock.patch.object(export.shutil, 'disk_usage', tiny), \
                self.assertRaisesRegex(SystemExit, 'podman needs up to'):
            self.run_export(*ssh, '--tmpdir', str(spool))
        self.fs_patch.stop()
        try:
            with self.assertRaisesRegex(SystemExit, 'same filesystem'):
                self.run_export(*ssh, '--tmpdir', str(spool))
        finally:
            self.fs_patch.start()
        self.assertEqual(list(self.target.iterdir()), [])
        out = self.run_export(*ssh, '--tmpdir', str(spool))
        self.assertEqual(out.count('streamed; identity and checksum verified on the target'), 3)
        self.assertEqual(list(spool.iterdir()), [])

    def test_dir_oci_counts_spool(self):
        self.write_lock(self.ids, fmt='oci-archive')
        free = shutil.disk_usage(self.target).free
        # Room for the archives (3 x 300000) and the margin, but not for the spool of one image on top.
        margin = free - 3 * 300_000 - 150_000
        with self.assertRaisesRegex(SystemExit, 'podman spool 300000'):
            self.run_export(*self.dir_args('--margin', str(margin)))
        self.assertEqual(list(self.target.iterdir()), [])

    def test_ssh_target_syntax(self):
        with self.assertRaises(SystemExit):
            self.run_export('--ssh-target', 'builder@example.invalid:relative/dir', '--graphroot', str(self.graphroot))


if __name__ == '__main__':
    unittest.main()
