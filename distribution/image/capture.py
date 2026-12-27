#!/usr/bin/env python3
"""Capture, verify and flash the sealed golden image. Run capture/flash as root from a live USB.

capture  read the whole sealed disk into <name>.img.zst + .sha256 + .manifest.json.
         Refuses a partition, a mounted or swapped disk (or any of its partitions),
         an output on the same disk, an existing output, or a disk without a seal record.
verify   recompute both checksums of an image file against its manifest.
flash    write a verified image onto an UNMOUNTED disk of a second device; the disk
         path must be repeated with --confirm-erase.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

CHUNK = 16 * 1024 * 1024
MIN_OUTPUT_FREE_GIB = 64
INTERNAL_ONLY = ('Contains woowtechbot with Google Antigravity: internal use only until Google agrees '
                 'to wider distribution. Never publish or hand this image to customers.')


def parse_mountinfo(text):
    """[(source, mountpoint, 'major:minor')] from /proc/self/mountinfo."""
    mounts = []
    for line in text.splitlines():
        left, sep, right = line.partition(' - ')
        fields, tail = left.split(), right.split()
        if sep and len(fields) >= 5 and len(tail) >= 2:
            mounts.append((tail[1], fields[4], fields[2]))
    return mounts


def parse_swaps(text):
    return [line.split()[0] for line in text.splitlines()[1:] if line.strip()]


def block_family(name, sysfs='/sys'):
    """The disk, its partitions and their device-mapper holders: {name: 'major:minor'}."""
    base = Path(sysfs) / 'class/block'
    family = {}

    def add(path):
        if path.name in family:
            return
        dev = path / 'dev'
        family[path.name] = dev.read_text().strip() if dev.is_file() else None
        holders = path / 'holders'
        for holder in sorted(holders.iterdir()) if holders.is_dir() else []:
            add(base / holder.name)

    disk = base / name
    add(disk)
    # Partitions are subdirectories of the disk's sysfs directory.
    for child in sorted(disk.iterdir()) if disk.is_dir() else []:
        if (child / 'partition').is_file():
            add(child)
    return family


def gather(device, sysfs='/sys'):
    """Read-only facts about a disk path (used by capture and flash)."""
    path = Path(device)
    name = path.resolve().name
    facts = {'device': str(device), 'name': name, 'exists': path.exists(),
             'is_block': path.exists() and stat.S_ISBLK(os.stat(path).st_mode),
             'is_partition': (Path(sysfs) / 'class/block' / name / 'partition').is_file(),
             'family': block_family(name, sysfs), 'size_bytes': None,
             'mounts': parse_mountinfo(Path('/proc/self/mountinfo').read_text()),
             'swaps': parse_swaps(Path('/proc/swaps').read_text()) if Path('/proc/swaps').exists() else []}
    size = Path(sysfs) / 'class/block' / name / 'size'
    if size.is_file():
        facts['size_bytes'] = int(size.read_text().strip()) * 512
    return facts


def in_use(facts):
    """Mount points or swap areas that use the disk or anything on it."""
    names = set(facts['family'])
    numbers = {v for v in facts['family'].values() if v}
    used = []
    for source, mountpoint, number in facts['mounts']:
        base = Path(source).name if source.startswith('/dev/') else None
        if (base and base in names) or number in numbers:
            used.append(mountpoint)
    for swap in facts['swaps']:
        if Path(swap).name in names:
            used.append('swap:' + swap)
    return used


def refuse_disk(facts, euid):
    if euid != 0:
        raise lib.Refusal('Run as root from the live USB.')
    if not facts['exists'] or not facts['is_block']:
        raise lib.Refusal(facts['device'] + ' is not a block device.')
    if facts['is_partition']:
        raise lib.Refusal(facts['device'] + ' is a partition; give the whole disk (for example /dev/nvme0n1).')
    used = in_use(facts)
    if used:
        raise lib.Refusal(facts['device'] + ' or its partitions are in use (' + ', '.join(used) +
                          '). Boot the live USB and leave the disk unmounted. Nothing was read or written.')


def refuse_output(facts, output, min_free_gib):
    output = Path(output)
    if lib.exists(output):
        raise lib.Refusal(f'{output} already exists; choose a new name.')
    directory = output.parent
    if not directory.is_dir():
        raise lib.Refusal(f'Output directory {directory} does not exist.')
    number = f'{os.major(os.stat(directory).st_dev)}:{os.minor(os.stat(directory).st_dev)}'
    if number in {v for v in facts['family'].values() if v}:
        raise lib.Refusal('The output is on the disk being captured.')
    free = shutil.disk_usage(directory).free / 1024 ** 3
    if free < min_free_gib:
        raise lib.Refusal(f'Output disk has {free:.1f} GiB free; at least {min_free_gib} GiB is required.')


def read_seal(facts, runner=subprocess.run):
    """Read /etc/woow-image/seal.json from an unmounted ext4 partition with debugfs (read-only)."""
    for name in sorted(facts['family']):
        if name == facts['name'] or name.startswith('dm-'):
            continue
        result = runner(['debugfs', '-R', 'cat /' + lib.SEAL_RECORD, '/dev/' + name], capture_output=True)
        if result.returncode == 0 and result.stdout.strip().startswith(b'{'):
            try:
                data = json.loads(result.stdout)
            except ValueError:
                continue
            if data.get('state') == 'sealed':
                return result.stdout, data
    return None, None


def compress_stream(source, output, level=3, total=None, progress=sys.stderr):
    """Stream source into zstd; returns (raw_sha256, raw_bytes). Writes to a .partial first."""
    output = Path(output)
    partial = output.with_name(output.name + '.partial')
    raw = hashlib.sha256()
    count = 0
    with open(source, 'rb', buffering=0) as src, open(partial, 'wb') as out:
        zstd = subprocess.Popen(['zstd', '-T0', f'-{level}', '-q', '-c'], stdin=subprocess.PIPE, stdout=out)
        try:
            while True:
                chunk = src.read(CHUNK)
                if not chunk:
                    break
                raw.update(chunk)
                zstd.stdin.write(chunk)
                count += len(chunk)
                if progress and total and count % (CHUNK * 64) == 0:
                    progress.write(f'{count * 100 // total}% ({count // 1024 ** 3} GiB)\n')
        finally:
            zstd.stdin.close()
            code = zstd.wait()
    if code:
        partial.unlink()
        raise lib.Refusal('zstd failed; no image written.')
    partial.replace(output)
    return raw.hexdigest(), count


def write_sidecars(output, raw_sha256, raw_bytes, seal_bytes=None, seal=None, level=3):
    output = Path(output)
    compressed = lib.sha256_file(output)
    output.with_name(output.name + '.sha256').write_text(f'{compressed}  {output.name}\n')
    manifest = {'schema_version': lib.SCHEMA, 'tool': 'golden-image-capture', 'image_file': output.name,
                'compressed_sha256': compressed, 'compressed_bytes': output.stat().st_size,
                'raw_sha256': raw_sha256, 'raw_bytes': raw_bytes, 'compression': f'zstd -{level}',
                'created_utc': lib.utc_now(), 'internal_only': True, 'internal_only_reason': INTERNAL_ONLY,
                'seal_record_sha256': lib.sha256_bytes(seal_bytes) if seal_bytes else None,
                'release': (seal or {}).get('release'), 'repo_commit': (seal or {}).get('repo_commit'),
                'lock_sha256': (seal or {}).get('lock_sha256')}
    lib.write_json(manifest_path(output), manifest, mode=0o644)
    return manifest


def manifest_path(image):
    image = Path(image)
    stem = image.name[:-len('.img.zst')] if image.name.endswith('.img.zst') else image.stem
    return image.with_name(stem + '.manifest.json')


def verify_image(image, manifest=None):
    image = Path(image)
    manifest = lib.load_json(manifest or manifest_path(image))
    problems = []
    compressed = lib.sha256_file(image)
    if compressed != manifest['compressed_sha256']:
        problems.append('compressed sha256 differs from the manifest')
    sidecar = image.with_name(image.name + '.sha256')
    if sidecar.is_file() and sidecar.read_text().split()[0] != compressed:
        problems.append('compressed sha256 differs from the .sha256 file')
    raw = hashlib.sha256()
    count = 0
    zstd = subprocess.Popen(['zstd', '-dc', '-q', str(image)], stdout=subprocess.PIPE)
    with zstd.stdout:
        for chunk in iter(lambda: zstd.stdout.read(CHUNK), b''):
            raw.update(chunk)
            count += len(chunk)
    if zstd.wait():
        problems.append('zstd could not decompress the image')
    if raw.hexdigest() != manifest['raw_sha256'] or count != manifest['raw_bytes']:
        problems.append('decompressed content differs from the manifest')
    return {'image': image.name, 'passed': not problems, 'problems': problems,
            'internal_only': manifest.get('internal_only', True), 'release': manifest.get('release')}


def flash(image, device, manifest, readback=True):
    raw = hashlib.sha256()
    count = 0
    zstd = subprocess.Popen(['zstd', '-dc', '-q', str(image)], stdout=subprocess.PIPE)
    with open(device, 'r+b', buffering=0) as out, zstd.stdout:
        for chunk in iter(lambda: zstd.stdout.read(CHUNK), b''):
            raw.update(chunk)
            out.write(chunk)
            count += len(chunk)
        out.flush()
        os.fsync(out.fileno())
    if zstd.wait() or raw.hexdigest() != manifest['raw_sha256'] or count != manifest['raw_bytes']:
        raise lib.Refusal('The written stream does not match the manifest; do not boot this disk. Flash again.')
    if readback:
        check = hashlib.sha256()
        left = count
        with open(device, 'rb', buffering=0) as src:
            while left:
                chunk = src.read(min(CHUNK, left))
                if not chunk:
                    break
                check.update(chunk)
                left -= len(chunk)
        if check.hexdigest() != manifest['raw_sha256']:
            raise lib.Refusal('Read-back of the disk does not match the image; do not boot this disk.')
    return {'written_bytes': count, 'raw_sha256_matches': True, 'readback_checked': readback}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    cap = sub.add_parser('capture')
    cap.add_argument('--device', required=True, help='Whole sealed disk, for example /dev/nvme0n1')
    cap.add_argument('--output', required=True, type=Path, help='New file name ending in .img.zst on another disk')
    cap.add_argument('--level', type=int, default=3)
    cap.add_argument('--min-output-free-gib', type=int, default=MIN_OUTPUT_FREE_GIB)
    cap.add_argument('--dry-run', action='store_true', help='Run every refusal check and read the seal record; write nothing')
    ver = sub.add_parser('verify')
    ver.add_argument('--image', required=True, type=Path)
    ver.add_argument('--manifest', type=Path)
    fl = sub.add_parser('flash')
    fl.add_argument('--image', required=True, type=Path)
    fl.add_argument('--device', required=True)
    fl.add_argument('--confirm-erase', required=True, help='Repeat the target disk path to confirm erasing it')
    fl.add_argument('--no-readback', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.command == 'verify':
            report = verify_image(args.image, args.manifest)
            print(json.dumps(report, indent=2))
            return 0 if report['passed'] else 1
        facts = gather(args.device)
        refuse_disk(facts, os.geteuid() if not getattr(args, 'dry_run', False) else 0)
        if args.command == 'capture':
            refuse_output(facts, args.output, args.min_output_free_gib)
            if not args.output.name.endswith('.img.zst'):
                raise lib.Refusal('The output name must end in .img.zst')
            seal_bytes, seal = read_seal(facts)
            if seal is None:
                raise lib.Refusal('No sealed golden-image record on this disk; run seal.py before capturing. Nothing was read.')
            if args.dry_run:
                print(json.dumps({'would_capture': facts['device'], 'size_bytes': facts['size_bytes'],
                                  'release': seal.get('release'), 'output': str(args.output)}, indent=2))
                return 0
            raw_sha, raw_bytes = compress_stream(args.device, args.output, args.level, facts['size_bytes'])
            print(json.dumps(write_sidecars(args.output, raw_sha, raw_bytes, seal_bytes, seal, args.level), indent=2))
            return 0
        if args.confirm_erase != args.device:
            raise lib.Refusal('--confirm-erase must repeat the exact --device path.')
        manifest = lib.load_json(manifest_path(args.image))
        if facts['size_bytes'] is not None and facts['size_bytes'] < manifest['raw_bytes']:
            raise lib.Refusal('The target disk is smaller than the image.')
        if lib.sha256_file(args.image) != manifest['compressed_sha256']:
            raise lib.Refusal('Image checksum differs from its manifest; not flashing.')
        print(json.dumps(flash(args.image, args.device, manifest, not args.no_readback), indent=2))
        return 0
    except lib.Refusal as error:
        print('REFUSED: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
