#!/usr/bin/env python3
"""Capture, verify and flash the sealed golden image. Run capture/flash as root from a live USB.

capture  copy the sealed disk into <name>.img.zst + .sha256 + .manifest.json.
         The copy is filesystem-aware, because deleting a file (what seal.py does)
         leaves its old blocks on the disk:
         - every ext4 partition is read with e2image -ra, which copies the blocks in
           use and writes zeros for every free block, so deleted secrets, keys and
           logs cannot travel in unallocated space;
         - space outside the partitions becomes zeros, except the protective MBR
           and the two GPT copies;
         - the EFI system partition (small FAT) and a BIOS boot partition are
           copied as they are (seal never deletes anything there);
         - any other partition (swap, LVM, LUKS, btrfs, unknown) is refused.
         Every ext4 file system must be cleanly unmounted and pass e2fsck -fn.
         The output stream is searched for the canary that build.py planted and
         seal.py deleted; if the canary is found the output is deleted.
         Refuses a partition, a mounted, swapped or busy disk, an output on the
         same disk, an existing output, or a disk without a seal record.
verify   recompute both checksums of an image file against its manifest and search
         the decompressed image for the canary again.
flash    write a verified image onto an UNMOUNTED disk of a second device; the disk
         path must be repeated with --confirm-erase. The disk is opened
         exclusively, written, flushed and read back.
"""
import argparse
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

CHUNK = 16 * 1024 * 1024
MIN_OUTPUT_FREE_GIB = 64
INTERNAL_ONLY = ('Contains woowtechbot with Google Antigravity: internal use only until Google agrees '
                 'to wider distribution. Never publish or hand this image to customers.')
CAPTURE_METHOD = 'filesystem-aware: e2image -ra for ext4 (free blocks as zeros), zeros outside partitions, GPT copied'

GPT_SIGNATURE = b'EFI PART'
ESP_TYPE = 'C12A7328-F81F-11D2-BA4B-00A0C93EC93B'
BIOS_BOOT_TYPE = '21686148-6449-6E6F-744E-656564454649'
MAX_ESP_BYTES = 4 * 1024 ** 3
MAX_BIOS_BOOT_BYTES = 16 * 1024 ** 2
EXT_MAGIC = 0xEF53
EXT_VALID_FS, EXT_ERROR_FS, EXT_ORPHAN_FS = 0x1, 0x2, 0x4
EXT_INCOMPAT_RECOVER, EXT_INCOMPAT_64BIT = 0x4, 0x80
EXT_RO_COMPAT_ORPHAN_PRESENT = 0x10000


# -- disk facts and refusals ---------------------------------------------------------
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
             'family': block_family(name, sysfs), 'size_bytes': None, 'logical_block_size': None,
             'mounts': parse_mountinfo(Path('/proc/self/mountinfo').read_text()),
             'swaps': parse_swaps(Path('/proc/swaps').read_text()) if Path('/proc/swaps').exists() else []}
    size = Path(sysfs) / 'class/block' / name / 'size'
    if size.is_file():
        facts['size_bytes'] = int(size.read_text().strip()) * 512
    sector = Path(sysfs) / 'class/block' / name / 'queue/logical_block_size'
    if sector.is_file():
        facts['logical_block_size'] = int(sector.read_text().strip())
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


def open_exclusive(device, flags):
    """Open a disk so the kernel refuses it while anything mounts or claims it.

    O_EXCL without O_CREAT claims a block device exclusively (EBUSY when it is
    mounted or held); for a regular file (tests) the flag has no effect.
    """
    try:
        return os.open(device, flags | os.O_EXCL)
    except OSError as error:
        if error.errno == errno.EBUSY:
            raise lib.Refusal(f'{device} is busy (mounted, used as swap or held by another program). Nothing was read or written.')
        raise


def device_size(stream):
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)
    return size


# -- partition table and file systems ------------------------------------------------
def read_at(stream, offset, length):
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length:
        raise lib.Refusal(f'Short read at byte {offset}; the disk is smaller than its partition table says.')
    return data


def guid_text(raw):
    return str(uuid.UUID(bytes_le=bytes(raw))).upper()


def parse_gpt_header(block):
    if block[:8] != GPT_SIGNATURE:
        return None
    header_size, crc = struct.unpack_from('<II', block, 12)
    if header_size < 92 or header_size > len(block):
        return None
    check = bytearray(block[:header_size])
    check[16:20] = b'\0\0\0\0'
    if zlib.crc32(check) & 0xffffffff != crc:
        return None
    current, backup, first_usable, last_usable = struct.unpack_from('<QQQQ', block, 24)
    entries_lba, count, entry_size, entries_crc = struct.unpack_from('<QIII', block, 72)
    return {'current': current, 'backup': backup, 'first_usable': first_usable, 'last_usable': last_usable,
            'entries_lba': entries_lba, 'count': count, 'entry_size': entry_size, 'entries_crc': entries_crc}


def read_entries(stream, header, sector):
    if header['entry_size'] < 128 or header['entry_size'] % 8 or not 0 < header['count'] <= 4096:
        raise lib.Refusal('Unsupported GPT partition entry layout.')
    data = read_at(stream, header['entries_lba'] * sector, header['count'] * header['entry_size'])
    if zlib.crc32(data) & 0xffffffff != header['entries_crc']:
        raise lib.Refusal('GPT partition entries are damaged (checksum mismatch). Repair the table first.')
    return data


def read_gpt(stream, size, sector=None):
    """Both GPT headers and the partition list; refuses anything that is not a healthy GPT disk."""
    header = None
    for candidate in ([sector] if sector else (512, 4096)):
        if size >= candidate * 4:
            found = parse_gpt_header(read_at(stream, candidate, candidate))
            if found and found['current'] == 1:
                header, sector = found, candidate
                break
    if header is None:
        raise lib.Refusal('No valid GPT partition table on this disk. The golden image needs the Ubuntu default '
                          'UEFI layout (GPT, EFI system partition, ext4 root). Nothing was written.')
    entries = read_entries(stream, header, sector)
    last_lba = size // sector - 1
    if not 1 < header['backup'] <= last_lba:
        raise lib.Refusal('The backup GPT header lies outside the disk. Repair the table first (sgdisk -e).')
    backup = parse_gpt_header(read_at(stream, header['backup'] * sector, sector))
    if (backup is None or backup['current'] != header['backup'] or backup['count'] != header['count'] or
            backup['entry_size'] != header['entry_size']):
        raise lib.Refusal('The backup GPT header is missing or damaged. Repair the table first (sgdisk -v / -e).')
    read_entries(stream, backup, sector)
    partitions = []
    for index in range(header['count']):
        raw = entries[index * header['entry_size']:(index + 1) * header['entry_size']]
        if raw[:16] == bytes(16):
            continue
        first, last = struct.unpack_from('<QQ', raw, 32)
        if not header['first_usable'] <= first <= last <= header['last_usable']:
            raise lib.Refusal(f'Partition {index + 1} lies outside the usable area of the GPT.')
        partitions.append({'number': index + 1, 'type': guid_text(raw[:16]), 'start': first * sector,
                           'length': (last - first + 1) * sector})
    partitions.sort(key=lambda p: p['start'])
    for before, after in zip(partitions, partitions[1:]):
        if before['start'] + before['length'] > after['start']:
            raise lib.Refusal(f'Partitions {before["number"]} and {after["number"]} overlap.')
    return {'sector': sector, 'size': size, 'primary': header, 'backup': backup, 'partitions': partitions}


def ext_superblock(stream, start, length):
    if length < 2048:
        return None
    block = read_at(stream, start + 1024, 1024)
    if struct.unpack_from('<H', block, 56)[0] != EXT_MAGIC:
        return None
    blocks_lo, = struct.unpack_from('<I', block, 4)
    log_block, = struct.unpack_from('<I', block, 24)
    state, = struct.unpack_from('<H', block, 58)
    incompat, ro_compat = struct.unpack_from('<II', block, 96)
    last_orphan, = struct.unpack_from('<I', block, 232)
    blocks_hi = struct.unpack_from('<I', block, 0x150)[0] if incompat & EXT_INCOMPAT_64BIT else 0
    block_size = 1024 << log_block
    blocks = blocks_hi << 32 | blocks_lo
    return {'block_size': block_size, 'blocks': blocks, 'fs_bytes': blocks * block_size, 'state': state,
            'incompat': incompat, 'ro_compat': ro_compat, 'last_orphan': last_orphan}


def ext_not_clean(info):
    """Why an ext file system cannot be copied safely yet, or None."""
    reasons = []
    if not info['state'] & EXT_VALID_FS or info['state'] & (EXT_ERROR_FS | EXT_ORPHAN_FS):
        reasons.append('not marked clean')
    if info['incompat'] & EXT_INCOMPAT_RECOVER:
        reasons.append('journal needs recovery')
    if info['last_orphan'] or info['ro_compat'] & EXT_RO_COMPAT_ORPHAN_PRESENT:
        reasons.append('deleted-but-open files are still allocated (orphans)')
    return ', '.join(reasons) or None


def other_signature(head):
    """A readable name for a partition we refuse to copy."""
    if len(head) >= 4096 and head[4086:4096] in (b'SWAPSPACE2', b'SWAP-SPACE'):
        return 'swap'
    if head[:6] == b'LUKS\xba\xbe':
        return 'LUKS encryption'
    if head[512 + 24:512 + 32] == b'LVM2 001':
        return 'LVM'
    if head[:4] == b'XFSB':
        return 'XFS'
    return 'unknown content'


def is_vfat(head):
    return head[510:512] == b'\x55\xaa' and (head[54:59] in (b'FAT12', b'FAT16') or head[82:87] == b'FAT32')


def capture_plan(stream, size, sector=None):
    """Ordered, gap-free segments that cover the whole disk: raw, zero or ext (e2image)."""
    gpt = read_gpt(stream, size, sector)
    ss = gpt['sector']
    segments = []
    cursor = 0

    def add(kind, start, end, **extra):
        nonlocal cursor
        if start < cursor:
            raise lib.Refusal('The partition table overlaps the GPT structures.')
        if start > cursor:
            segments.append({'kind': 'zero', 'start': cursor, 'length': start - cursor, 'what': 'unused space'})
        if end > start:
            segments.append({'kind': kind, 'start': start, 'length': end - start, **extra})
        cursor = end

    primary, backup = gpt['primary'], gpt['backup']
    table_bytes = -(-primary['count'] * primary['entry_size'] // ss) * ss
    add('raw', 0, 2 * ss, what='protective MBR and primary GPT header')
    add('raw', primary['entries_lba'] * ss, primary['entries_lba'] * ss + table_bytes, what='primary GPT entries')
    for part in gpt['partitions']:
        start, end = part['start'], part['start'] + part['length']
        head = read_at(stream, start, min(part['length'], 4096))
        info = ext_superblock(stream, start, part['length'])
        label = f'partition {part["number"]}'
        if info is not None:
            if info['fs_bytes'] > part['length'] or info['fs_bytes'] == 0:
                raise lib.Refusal(f'{label}: the ext file system is larger than its partition.')
            problem = ext_not_clean(info)
            if problem:
                raise lib.Refusal(f'{label}: the ext file system is {problem}. Run "sudo e2fsck -f -p" on that partition '
                                  'from the live USB, then capture again.')
            add('ext', start, end, what=label + ' ext4', partition=part['number'], fs_bytes=info['fs_bytes'])
        elif is_vfat(head) and part['length'] <= MAX_ESP_BYTES:
            add('raw', start, end, what=label + ' EFI system partition (FAT)', partition=part['number'])
        elif part['type'] == BIOS_BOOT_TYPE and part['length'] <= MAX_BIOS_BOOT_BYTES:
            add('raw', start, end, what=label + ' BIOS boot partition', partition=part['number'])
        else:
            raise lib.Refusal(f'{label} ({other_signature(head)}, type {part["type"]}) cannot be copied without '
                              'carrying deleted data. Use the Ubuntu default layout: EFI system partition and an ext4 root.')
    add('raw', backup['entries_lba'] * ss, backup['entries_lba'] * ss + table_bytes, what='backup GPT entries')
    add('raw', backup['current'] * ss, (backup['current'] + 1) * ss, what='backup GPT header')
    if cursor < size:
        segments.append({'kind': 'zero', 'start': cursor, 'length': size - cursor, 'what': 'unused space'})
    return {'sector': ss, 'size': size, 'segments': segments}


def plan_summary(plan):
    return [{k: s[k] for k in ('kind', 'start', 'length', 'what') if k in s} for s in plan['segments']
            if s['kind'] != 'zero' or s['length'] >= 1024 * 1024]


def ext_targets(device, plan):
    return [(s['partition'], f'{device}?offset={s["start"]}') for s in plan['segments'] if s['kind'] == 'ext']


def check_filesystems(device, plan, runner=subprocess.run):
    """e2fsck -fn (read-only) on every ext partition; refuses unless each one is clean."""
    for number, target in ext_targets(device, plan):
        result = runner(['e2fsck', '-fn', target], capture_output=True)
        if result.returncode != 0:
            raise lib.Refusal(f'partition {number}: e2fsck -fn reported problems (exit {result.returncode}). Run '
                              '"sudo e2fsck -f -p" on that partition from the live USB, then capture again.')


def read_seal(device, plan, runner=subprocess.run):
    """Read /etc/woow-image/seal.json from an ext partition with debugfs (read-only, never mounts)."""
    for _number, target in ext_targets(device, plan):
        result = runner(['debugfs', '-R', 'cat /' + lib.SEAL_RECORD, target], capture_output=True)
        if result.returncode == 0 and result.stdout.strip().startswith(b'{'):
            try:
                data = json.loads(result.stdout)
            except ValueError:
                continue
            if data.get('state') == 'sealed':
                return result.stdout, data
    return None, None


# -- the capture stream ------------------------------------------------------------------
class CanaryFound(Exception):
    def __init__(self, offset):
        super().__init__(offset)
        self.offset = offset


class Sink:
    """Hashes, counts and searches the stream for the canary, then passes it on."""

    def __init__(self, out, needle=None):
        self.out = out
        self.patterns = lib.canary_patterns(needle)
        self.keep = max((len(p) for p in self.patterns), default=1) - 1
        self.sha = hashlib.sha256()
        self.count = 0
        self.tail = b''
        self.zeros = bytes(CHUNK)

    def search(self, chunk):
        if not self.patterns:
            return
        boundary = self.tail + bytes(chunk[:self.keep])
        for pattern in self.patterns:
            position = boundary.find(pattern)
            if position >= 0:
                raise CanaryFound(self.count - len(self.tail) + position)
            position = chunk.find(pattern)
            if position >= 0:
                raise CanaryFound(self.count + position)
        self.tail = bytes(chunk[-self.keep:]) if len(chunk) >= self.keep else (self.tail + bytes(chunk))[-self.keep:]

    def write(self, chunk):
        self.search(chunk)
        self.sha.update(chunk)
        self.out.write(chunk)
        self.count += len(chunk)

    def write_zeros(self, length):
        while length:
            count = min(length, CHUNK)
            view = memoryview(self.zeros)[:count]
            self.sha.update(view)
            self.out.write(view)
            self.count += count
            length -= count
        if self.patterns:
            self.tail = bytes(self.keep)


def produce(device, plan, sink, e2image='e2image'):
    """Feed every segment of the plan, in order, into the sink."""
    with open(device, 'rb', buffering=0) as source:
        for segment in plan['segments']:
            if segment['kind'] == 'zero':
                sink.write_zeros(segment['length'])
            elif segment['kind'] == 'raw':
                source.seek(segment['start'])
                left = segment['length']
                while left:
                    chunk = source.read(min(CHUNK, left))
                    if not chunk:
                        raise lib.Refusal(f'Short read at byte {segment["start"] + segment["length"] - left}.')
                    sink.write(chunk)
                    left -= len(chunk)
            else:
                stream_ext(device, segment, sink, e2image)


def stream_ext(device, segment, sink, e2image='e2image'):
    """e2image -ra: used blocks as they are, free blocks as zeros; then pad to the partition size."""
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen([e2image, '-ra', '-o', str(segment['start']), str(device), '-'],
                                stdout=subprocess.PIPE, stderr=errors)
        left = segment['fs_bytes']
        try:
            while left:
                chunk = proc.stdout.read(min(CHUNK, left))
                if not chunk:
                    break
                sink.write(chunk)
                left -= len(chunk)
            extra = proc.stdout.read(1)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        finally:
            proc.stdout.close()
        code = proc.wait()
        if code or left or extra:
            errors.seek(0)
            hint = errors.read(2000).decode(errors='replace').strip().splitlines()[-1:] or ['']
            raise lib.Refusal(f'e2image failed on partition {segment.get("partition")} (exit {code}, '
                              f'{left} bytes missing): {hint[0]}')
    sink.write_zeros(segment['length'] - segment['fs_bytes'])


def stop(proc):
    proc.kill()
    try:
        proc.stdin.close()
    except OSError:
        pass
    proc.wait()


def capture(device, plan, output, level=3, needle=None, e2image='e2image'):
    """Write the compressed capture stream to output. Returns (raw_sha256, raw_bytes).

    On any failure (including a canary found in the stream) the partial file is deleted.
    """
    output = Path(output)
    partial = output.with_name(output.name + '.partial')
    if lib.exists(partial):
        raise lib.Refusal(f'{partial} is left over from an interrupted capture; delete it first.')
    with open(partial, 'xb') as out:
        zstd = subprocess.Popen(['zstd', '-T0', f'-{level}', '-q', '-c'], stdin=subprocess.PIPE, stdout=out)
        sink = Sink(zstd.stdin, needle)
        try:
            produce(device, plan, sink, e2image)
            zstd.stdin.close()
            code = zstd.wait()
        except CanaryFound as found:
            stop(zstd)
            partial.unlink()
            where = next((s.get('what') for s in plan['segments'] if s['start'] <= found.offset < s['start'] + s['length']), '?')
            raise lib.Refusal(f'The build canary is still on the disk (byte {found.offset}, {where}): deleted build data '
                              'would be inside the image. No image was written; find what kept it and seal again.')
        except BaseException:
            stop(zstd)
            partial.unlink()
            raise
    if code:
        partial.unlink()
        raise lib.Refusal('zstd failed; no image written.')
    if sink.count != plan['size']:
        partial.unlink()
        raise lib.Refusal('The capture stream does not match the disk size; no image written.')
    partial.replace(output)
    return sink.sha.hexdigest(), sink.count


def write_sidecars(output, raw_sha256, raw_bytes, seal_bytes=None, seal=None, level=3, plan=None, canary_checked=False):
    output = Path(output)
    compressed = lib.sha256_file(output)
    output.with_name(output.name + '.sha256').write_text(f'{compressed}  {output.name}\n')
    canary = (seal or {}).get('canary') if canary_checked else None
    manifest = {'schema_version': lib.SCHEMA, 'tool': 'golden-image-capture', 'image_file': output.name,
                'compressed_sha256': compressed, 'compressed_bytes': output.stat().st_size,
                'raw_sha256': raw_sha256, 'raw_bytes': raw_bytes, 'compression': f'zstd -{level}',
                'capture_method': CAPTURE_METHOD, 'layout': plan_summary(plan) if plan else None,
                'canary_checked': bool(canary_checked), 'canary_found': False if canary_checked else None,
                'canary': {'needle_reversed': canary['needle_reversed']} if canary else None,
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


class Collector:
    """A sink target that only counts (verify re-reads the image without writing it)."""

    def write(self, chunk):
        return len(chunk)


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
    needle = lib.canary_needle(manifest.get('canary'))
    sink = Sink(Collector(), needle)
    canary_absent = None
    zstd = subprocess.Popen(['zstd', '-dc', '-q', str(image)], stdout=subprocess.PIPE)
    try:
        with zstd.stdout:
            for chunk in iter(lambda: zstd.stdout.read(CHUNK), b''):
                sink.write(chunk)
        canary_absent = True if needle else None
    except CanaryFound as found:
        zstd.kill()
        canary_absent = False
        problems.append(f'the build canary is inside the image (byte {found.offset})')
    if zstd.wait() and canary_absent is not False:
        problems.append('zstd could not decompress the image')
    if canary_absent is not False and (sink.sha.hexdigest() != manifest['raw_sha256'] or sink.count != manifest['raw_bytes']):
        problems.append('decompressed content differs from the manifest')
    if not manifest.get('canary_checked'):
        problems.append('the image was captured without a canary check')
    return {'image': image.name, 'passed': not problems, 'problems': problems, 'canary_absent': canary_absent,
            'capture_method': manifest.get('capture_method'),
            'internal_only': manifest.get('internal_only', True), 'release': manifest.get('release')}


def flash(image, device, manifest, readback=True):
    raw = hashlib.sha256()
    count = 0
    fd = open_exclusive(device, os.O_RDWR)
    with os.fdopen(fd, 'r+b', buffering=0) as out:
        zstd = subprocess.Popen(['zstd', '-dc', '-q', str(image)], stdout=subprocess.PIPE)
        with zstd.stdout:
            for chunk in iter(lambda: zstd.stdout.read(CHUNK), b''):
                raw.update(chunk)
                out.write(chunk)
                count += len(chunk)
        out.flush()
        os.fsync(out.fileno())
        if zstd.wait() or raw.hexdigest() != manifest['raw_sha256'] or count != manifest['raw_bytes']:
            raise lib.Refusal('The written stream does not match the manifest; do not boot this disk. Flash again.')
        if readback:
            # Drop cached pages so the read-back comes from the disk, through the same exclusive handle.
            os.posix_fadvise(out.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            out.seek(0)
            check = hashlib.sha256()
            left = count
            while left:
                chunk = out.read(min(CHUNK, left))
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
    cap.add_argument('--allow-no-canary', action='store_true',
                     help='Lab only: capture a seal record without a build canary (the manifest says so)')
    cap.add_argument('--dry-run', action='store_true',
                     help='Run every refusal check, plan the copy, check the file systems and read the seal record; write nothing')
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
            claim = open_exclusive(args.device, os.O_RDONLY)
            try:
                with open(args.device, 'rb', buffering=0) as stream:
                    plan = capture_plan(stream, device_size(stream), facts.get('logical_block_size'))
                check_filesystems(args.device, plan)
                seal_bytes, seal = read_seal(args.device, plan)
                if seal is None:
                    raise lib.Refusal('No sealed golden-image record on this disk; run seal.py before capturing. Nothing was written.')
                needle = lib.canary_needle(seal.get('canary'))
                if needle is None and not args.allow_no_canary:
                    raise lib.Refusal('The seal record has no build canary, so the copy cannot be proven free of deleted '
                                      'build data. Rebuild with the plant-canary step (lab only: --allow-no-canary).')
                if args.dry_run:
                    print(json.dumps({'would_capture': facts['device'], 'size_bytes': plan['size'],
                                      'release': seal.get('release'), 'output': str(args.output),
                                      'canary_check': needle is not None, 'layout': plan_summary(plan)}, indent=2))
                    return 0
                raw_sha, raw_bytes = capture(args.device, plan, args.output, args.level, needle)
            finally:
                os.close(claim)
            print(json.dumps(write_sidecars(args.output, raw_sha, raw_bytes, seal_bytes, seal, args.level, plan,
                                            canary_checked=needle is not None), indent=2))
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
    except PermissionError:
        print('REFUSED: permission denied; run capture and flash as root from the live USB.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
