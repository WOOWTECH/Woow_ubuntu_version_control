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


def gather(root='/', home=None, runner=default_runner, port_probe=listening):
    """Collect facts. Every probe is read-only."""
    home = Path(home or Path.home())
    home_rel = str(home).lstrip('/')
    facts = {'os': lib.os_release(root), 'machine': platform.machine(), 'uid': os.getuid(),
             'free_bytes': shutil.disk_usage(lib.under(root, '/')).free,
             'desktop_packages': [p for p in DESKTOP_PACKAGES if dpkg_installed(p, runner)],
             'markers': [], 'containers': None, 'images': None, 'occupied_ports': [],
             'build_marker_matches': False, 'in_sudo_group': False}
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
