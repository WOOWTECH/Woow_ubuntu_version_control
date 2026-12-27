#!/usr/bin/env python3
"""CI only (a throwaway GitHub runner): the apt commands of woow-release.py's platform step, for real.

platform_install runs with a recording runner. Its apt-get update, apt-get install and apt-mark
hold commands are then run here exactly as recorded (with sudo, on this runner); the other
commands (the needrestart and user-manager drop-ins, linger, podman.socket, swap) are listed
and skipped. Afterwards woow-release.py's own platform_status (what verify reports) must find
every platform package of the lock at its locked version and held, and apt-get download of
each package of provenance.json platform_packages must give the recorded size and sha256.

--vendor-nodejs: the image-build variant. The release's Node.js (provenance.json vendor_packages,
build.py step vendor-nodejs) must be installed before; the apt-get install must name neither
Ubuntu's nodejs nor npm, and afterwards the release's nodejs must still be the installed one and
Ubuntu's npm absent. Without it (a runner with no nodejs package): the direct-apply variant, in
which Ubuntu's nodejs and npm come with the platform packages.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('woow_release_ci', REPO / 'distribution/installer/woow-release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
APT = (['sudo', 'apt-get', 'update'], ['sudo', 'apt-get', 'install'], ['sudo', 'apt-mark', 'hold'])


def recorded_commands():
    """The commands platform_install runs, in order (nothing is run)."""
    commands = []
    with tempfile.TemporaryDirectory() as state, mock.patch.object(release, 'STATE', Path(state)), \
            mock.patch.object(release, 'run', side_effect=lambda args, **kw: commands.append([str(a) for a in args])), \
            mock.patch.object(release, 'output', return_value='runner'):
        release.platform_install()
    return commands


def ubuntu_node_in(install):
    """The arguments of an apt-get install command that name Ubuntu's nodejs or npm (with or without a version)."""
    return [a for a in install[3:] if a.split('=', 1)[0] in release.UBUNTU_NODE_PACKAGES]


def vendor_node_kept():
    """Problems after the platform install on top of the release's Node.js: it must still be the installed nodejs,
    and Ubuntu's npm must not have come with the platform packages."""
    problems = []
    if not release.vendor_nodejs_installed():
        problems.append(f'nodejs is {release.installed_version("nodejs") or "not installed"}, not the release '
                        f'Node.js {release.VENDOR_NODEJS["version"]}')
    npm = release.installed_version('npm')
    if npm:
        problems.append(f'Ubuntu npm {npm} is installed')
    return problems


def downloaded(pins, folder):
    """{package: (size, sha256)} of apt-get download for each pinned package."""
    subprocess.run(['apt-get', 'download', *[f'{name}={pin["version"]}' for name, pin in pins.items()]],
                   cwd=folder, check=True)
    found = {}
    for name, pin in pins.items():
        path = Path(folder) / f'{name}_{pin["version"]}_{pin["architecture"]}.deb'
        found[name] = (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--i-am-a-throwaway-ci-runner', action='store_true', required=True)
    parser.add_argument('--vendor-nodejs', action='store_true',
                        help="image-build variant: the release's Node.js is installed and must stay")
    args = parser.parse_args(argv)
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        print('REFUSED: this runs only inside a GitHub Actions job.', file=sys.stderr)
        return 2
    if args.vendor_nodejs and not release.vendor_nodejs_installed():
        print('FAIL: the release Node.js is not installed (build.py step vendor-nodejs runs first)', file=sys.stderr)
        return 1
    commands = recorded_commands()
    installs = [c for c in commands if c[:3] == APT[1]]
    if len(installs) != 1:
        print(f'FAIL: the platform step has {len(installs)} apt-get install runs, expected one', file=sys.stderr)
        return 1
    if args.vendor_nodejs and ubuntu_node_in(installs[0]):
        print('FAIL: on top of the release Node.js the platform install names ' + ' '.join(ubuntu_node_in(installs[0])),
              file=sys.stderr)
        return 1
    for command in commands:
        if any(command[:len(prefix)] == prefix for prefix in APT):
            print('RUN  ' + ' '.join(command), flush=True)
            # apt-get update gets three tries: the runner image's own extra repositories fail now and then
            for attempt in range(1, 4 if command == APT[0] else 2):
                if subprocess.run(command).returncode == 0:
                    break
                print(f'attempt {attempt} failed', flush=True)
                time.sleep(10)
            else:
                print('FAIL: ' + ' '.join(command), file=sys.stderr)
                return 1
        else:
            print('SKIP ' + ' '.join(command), flush=True)
    packages, held = release.platform_status()
    print(json.dumps({'platform_packages': packages, 'all_held': held}, indent=2))
    problems = [f'{name} is {status["version"] or "not installed"}, locked {release.LOCK["platform_packages"][name]}'
                for name, status in packages.items() if not status['matches']]
    if not held:
        problems.append('not every locked platform package is held')
    pins = release.PROVENANCE['platform_packages']['packages']
    for name, pin in pins.items():
        if release.LOCK['platform_packages'].get(name) != pin['version']:
            problems.append(f'{name}: provenance.json platform_packages and lock.json disagree')
    with tempfile.TemporaryDirectory() as folder:
        for name, (size, sha256) in downloaded(pins, folder).items():
            pin = pins[name]
            print(f'{name} {pin["version"]} {pin["architecture"]}: apt-get download gave {size} bytes, sha256 {sha256}')
            if (size, sha256) != (pin['size'], pin['sha256']):
                problems.append(f'{name}: the archive package is not the recorded one')
    if args.vendor_nodejs:
        problems += vendor_node_kept()
    for problem in problems:
        print('FAIL: ' + problem)
    if not problems:
        print(f'all {len(packages)} locked platform packages are installed at their versions and held; '
              f'{", ".join(sorted(pins))} have the recorded size and sha256')
        if args.vendor_nodejs:
            print(f'image-build variant: the install named no Ubuntu nodejs or npm; nodejs '
                  f'{release.VENDOR_NODEJS["version"]} is still the installed one and Ubuntu npm is absent')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
