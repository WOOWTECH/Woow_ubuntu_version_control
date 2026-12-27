#!/usr/bin/env python3
"""Refuse to build a golden image anywhere except a fresh Ubuntu 24.04 Desktop build machine.

Read-only: it never installs, starts, stops or writes anything. Exit 0 means the
machine may be used as the build machine; exit 2 means refused, with the reasons.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

MIN_FREE_GIB = 150
DESKTOP_PACKAGES = ('ubuntu-desktop-minimal', 'ubuntu-desktop')
# Ports of the appliance profile; something already listening means the
# machine is not fresh (same list as the release installer's preflight).
PROFILE_PORTS = (9090, 8123, 1883, 18083, 15678, 15679, 18080, 18081, 4000, 8000, 7456, 18443, 18000, 30141)
WOOW_MARKERS = (
    ('~/.config/containers/systemd', 'existing Quadlet directory with units'),
    ('~/.local/share/pi-agent', 'existing native Pi installation'),
    ('~/.local/state/woow-release', 'existing WOOW release state'),
    ('/etc/cockpit/branding/brand.json', 'existing WOOW Cockpit branding'),
    ('/etc/woowtech-cockpit', 'existing WOOW Cockpit configuration'),
    ('/etc/woow-image/seal.json', 'this disk is a sealed golden image or a flashed device, not a build machine'),
)


def dpkg_installed(package, runner):
    result = runner(['dpkg-query', '-W', '-f=${Status}', package])
    return result is not None and result.returncode == 0 and result.stdout.strip() == 'install ok installed'


def default_runner(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def root_mount(mountinfo):
    """(fstype, source) of the / mount from /proc/self/mountinfo text (the last one wins)."""
    found = (None, None)
    for line in mountinfo.splitlines():
        left, sep, right = line.partition(' - ')
        fields, tail = left.split(), right.split()
        if sep and len(fields) >= 5 and fields[4] == '/' and len(tail) >= 2:
            found = (tail[0], tail[1])
    return found


def swap_partitions(swaps):
    """Swap areas from /proc/swaps text that are partitions, not files."""
    return [fields[0] for fields in (line.split() for line in swaps.splitlines()[1:]) if len(fields) > 1 and fields[1] == 'partition']


EXT_TYPES = ('ext2', 'ext3', 'ext4')
FAT_TYPES = ('vfat',)
LSBLK = ['lsblk', '--json', '--list', '--paths', '--output', 'NAME,TYPE,FSTYPE,PKNAME,PARTTYPE']


def root_disk_partitions(lsblk_json, source):
    """Every partition on the disk that holds the root partition, from LSBLK output; None if unknown."""
    try:
        devices = json.loads(lsblk_json or '{}').get('blockdevices') or []
    except (ValueError, AttributeError):
        return None
    root = next((d for d in devices if isinstance(d, dict) and d.get('name') == source), None)
    if not root or root.get('type') != 'part' or not root.get('pkname'):
        return None
    return [d for d in devices if isinstance(d, dict) and d.get('type') == 'part' and d.get('pkname') == root['pkname']]


def root_disk_ext_partitions(lsblk_json, source):
    """The ext2/3/4 partitions on the disk that holds the root partition, from LSBLK output; None if unknown.

    capture.py copies only a disk with one ext file system (the root): the seal
    record and the checks for a start since sealing are read from it alone.
    """
    parts = root_disk_partitions(lsblk_json, source)
    return None if parts is None else sorted(d['name'] for d in parts if d.get('fstype') in EXT_TYPES)


def root_disk_fat_partitions(lsblk_json, source):
    """The FAT partitions on the root disk as {'name', 'parttype'} (GPT type, lower case); None if unknown.

    capture.py copies a FAT partition whole, deleted files included, so it accepts
    exactly one: the EFI system partition.
    """
    parts = root_disk_partitions(lsblk_json, source)
    return None if parts is None else [{'name': d['name'], 'parttype': (d.get('parttype') or '').lower()}
                                       for d in sorted(parts, key=lambda d: d['name']) if d.get('fstype') in FAT_TYPES]


def root_disk_other_partitions(lsblk_json, source):
    """Partitions on the root disk capture.py cannot copy as {'name', 'fstype', 'parttype'}; None if unknown.

    capture.py copies only ext partitions (one-ext-partition), FAT partitions
    (fat-only-efi-partition) and a BIOS boot partition; it refuses everything else
    (swap, LVM, LUKS, NTFS, exFAT, unknown content), but only after the whole build.
    """
    parts = root_disk_partitions(lsblk_json, source)
    if parts is None:
        return None
    return [{'name': d['name'], 'fstype': d.get('fstype'), 'parttype': (d.get('parttype') or '').lower()}
            for d in sorted(parts, key=lambda d: d['name'])
            if d.get('fstype') not in EXT_TYPES + FAT_TYPES
            and (d.get('parttype') or '').lower() != lib.BIOS_BOOT_TYPE.lower()]


def read_text(path):
    try:
        return Path(path).read_text()
    except OSError:
        return ''


def gather(root='/', home=None, runner=default_runner, port_probe=listening, mountinfo=None, swaps=None):
    """Collect facts. Every probe is read-only."""
    home = Path(home or Path.home())
    home_rel = str(home).lstrip('/')
    fstype, source = root_mount(read_text('/proc/self/mountinfo') if mountinfo is None else mountinfo)
    plain = bool(source) and source.startswith('/dev/') and lib.under(root, f'sys/class/block/{Path(source).name}/partition').is_file()
    facts = {'os': lib.os_release(root), 'machine': platform.machine(), 'uid': os.getuid(),
             'free_bytes': shutil.disk_usage(lib.under(root, '/')).free,
             'desktop_packages': [p for p in DESKTOP_PACKAGES if dpkg_installed(p, runner)],
             'markers': [], 'containers': None, 'images': None, 'occupied_ports': [],
             'build_marker_matches': False, 'in_sudo_group': False,
             'uefi': lib.under(root, 'sys/firmware/efi').is_dir(),
             'root_fs': {'fstype': fstype, 'plain_partition': plain},
             'swap_partitions': swap_partitions(read_text('/proc/swaps') if swaps is None else swaps),
             'root_disk_ext_partitions': None, 'root_disk_fat_partitions': None, 'root_disk_other_partitions': None}
    listed = runner(LSBLK) if source else None
    if listed is not None and listed.returncode == 0:
        facts['root_disk_ext_partitions'] = root_disk_ext_partitions(listed.stdout, source)
        facts['root_disk_fat_partitions'] = root_disk_fat_partitions(listed.stdout, source)
        facts['root_disk_other_partitions'] = root_disk_other_partitions(listed.stdout, source)
    for pattern, reason in WOOW_MARKERS:
        path = lib.under(root, home_rel + pattern[1:]) if pattern.startswith('~') else lib.under(root, pattern)
        if path.is_dir() and pattern.endswith('systemd'):
            if any(path.glob('*.container')):
                facts['markers'].append(reason)
        elif lib.exists(path):
            facts['markers'].append(reason)
    if shutil.which('podman'):
        for key, args in (('containers', ['podman', 'ps', '-aq']), ('images', ['podman', 'images', '-q'])):
            result = runner(args)
            facts[key] = len(result.stdout.split()) if result is not None and result.returncode == 0 else 'unknown'
    facts['occupied_ports'] = [port for port in PROFILE_PORTS if port_probe(port)]
    marker = lib.under(root, lib.BUILD_MARKER)
    if marker.is_file():
        try:
            facts['build_marker_matches'] = lib.load_json(marker).get('machine_id_sha256') == lib.machine_id_sha256(root)
        except (ValueError, OSError):
            facts['build_marker_matches'] = False
    groups = runner(['id', '-nG'])
    facts['in_sudo_group'] = groups is not None and groups.returncode == 0 and 'sudo' in groups.stdout.split()
    return facts


def evaluate(facts, min_free_gib=MIN_FREE_GIB):
    checks = []

    def check(name, ok, detail):
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})

    osinfo = facts['os']
    check('ubuntu-24.04', osinfo.get('ID') == 'ubuntu' and osinfo.get('VERSION_ID') == '24.04',
          'requires Ubuntu 24.04, found ' + (osinfo.get('ID', '?') + ' ' + osinfo.get('VERSION_ID', '?')))
    check('desktop', bool(facts['desktop_packages']),
          'requires Ubuntu Desktop (ubuntu-desktop-minimal); found ' + (', '.join(facts['desktop_packages']) or 'no desktop metapackage'))
    check('x86_64', facts['machine'] == 'x86_64', 'requires x86_64, found ' + str(facts['machine']))
    check('normal-user', facts['uid'] != 0, 'run as the image service account (with sudo), not as root')
    check('sudo', facts['in_sudo_group'], 'the service account must be in the sudo group')
    free_gib = facts['free_bytes'] / 1024 ** 3
    check('free-disk', free_gib >= min_free_gib, f'requires at least {min_free_gib} GiB free on /, found {free_gib:.1f} GiB')
    # capture.py can prove a copy free of deleted data only for the Ubuntu default
    # UEFI layout: GPT, EFI system partition, ext4 root on a plain partition, swap file.
    check('uefi', facts.get('uefi'), 'requires UEFI boot (GPT disk with an EFI system partition)')
    root_fs = facts.get('root_fs') or {}
    check('root-ext4-partition', root_fs.get('fstype') == 'ext4' and root_fs.get('plain_partition'),
          'requires the root file system on ext4 directly on a partition (no LVM, no encryption); found '
          + str(root_fs.get('fstype')) + (' on a plain partition' if root_fs.get('plain_partition') else ' not on a plain partition'))
    check('no-swap-partition', not facts.get('swap_partitions'),
          'swap must be a file, not a partition; found ' + (', '.join(facts.get('swap_partitions') or []) or 'none'))
    ext_parts = facts.get('root_disk_ext_partitions')
    check('one-ext-partition', ext_parts is not None and len(ext_parts) == 1,
          'the root disk must hold exactly one ext2/3/4 partition, the root (EFI system partition plus one ext4 root; '
          'no separate /home, /var or /boot); found ' +
          ('an unknown layout (lsblk could not list the root disk)' if ext_parts is None else
           f'{len(ext_parts)}' + (f' ({", ".join(ext_parts)})' if ext_parts else '')))
    fat_parts = facts.get('root_disk_fat_partitions')
    not_esp = [p['name'] for p in fat_parts or [] if (p.get('parttype') or '').lower() != lib.ESP_TYPE.lower()]
    check('fat-only-efi-partition', fat_parts is not None and len(fat_parts) <= 1 and not not_esp,
          'FAT is allowed on the root disk only as one EFI system partition (GPT type ' + lib.ESP_TYPE + '): capture '
          'copies FAT whole, deleted files included; found ' +
          ('an unknown layout (lsblk could not list the root disk)' if fat_parts is None else
           f'{len(fat_parts)} FAT ' + ('partition' if len(fat_parts) == 1 else 'partitions') +
           (f' ({", ".join(p["name"] for p in fat_parts)})' if fat_parts else '') +
           (f'; not an EFI system partition: {", ".join(not_esp)}' if not_esp else '')))
    other = facts.get('root_disk_other_partitions')
    check('no-other-partitions', other is not None and not other,
          'the root disk may hold only the EFI system partition, the ext4 root and a BIOS boot partition: capture '
          'refuses any other partition (swap, LVM, LUKS, NTFS, exFAT, unknown content), but only after the whole '
          'build; found ' +
          ('an unknown layout (lsblk could not list the root disk)' if other is None else
           (', '.join(f'{p["name"]} ({p.get("fstype") or "no file system"}, type {p.get("parttype") or "unknown"})'
                      for p in other) or 'none')))
    resuming = facts['build_marker_matches']
    if resuming:
        check('fresh', True, 'resuming a build on this marked build machine')
    else:
        check('no-woow-services', not facts['markers'], 'found: ' + ('; '.join(facts['markers']) or 'none'))
        check('no-containers', facts['containers'] in (None, 0),
              f'Podman containers present: {facts["containers"]}' if facts['containers'] else 'no Podman containers')
        check('no-images', facts['images'] in (None, 0),
              f'Podman images present: {facts["images"]}' if facts['images'] else 'no Podman images')
        check('profile-ports-free', not facts['occupied_ports'],
              'appliance ports already in use: ' + (', '.join(map(str, facts['occupied_ports'])) or 'none'))
    reasons = [c['detail'] for c in checks if not c['ok']]
    return {'schema_version': lib.SCHEMA, 'tool': 'golden-image-preflight', 'passed': not reasons,
            'resuming_marked_build': resuming, 'checks': checks, 'reasons': reasons, 'changes_made': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--min-free-gib', type=int, default=MIN_FREE_GIB)
    parser.add_argument('--json', action='store_true', help='Print the machine-readable report')
    parser.add_argument('--check', action='store_true', help='Accepted for clarity; preflight is always read-only')
    args = parser.parse_args(argv)
    report = evaluate(gather(), args.min_free_gib)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report['checks']:
            print(('[ok]   ' if item['ok'] else '[FAIL] ') + item['name'] + ': ' + item['detail'])
        print('Preflight passed: this machine can be the golden-image build machine.' if report['passed']
              else 'Preflight REFUSED: this machine must not be used to build the golden image. No changes made.')
    return 0 if report['passed'] else 2


if __name__ == '__main__':
    sys.exit(main())
