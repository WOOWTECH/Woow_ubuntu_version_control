#!/usr/bin/env python3
"""CI only (a throwaway GitHub runner): apply's vendor step on a device made from the image, for real.

A device made from the image keeps /etc/woow-image/image.json, so it stays an image build and verify requires
the release's Node.js pin there; a later release reaches it through apply's vendor step (woow-release.py
vendor_install), which installs the pin the way the golden-image build step vendor-nodejs does. Run in order:

  earlier --release-text R --packages P
      An earlier build of the same vendor first: the newest nodejs amd64 entry of the same major version older
      than the release's pin, from the signed index. The Packages index must be the one the signed Release text
      lists (gpgv verified R in the step before); fetch-verified.py checks the .deb against that entry's size
      and SHA256 before apt-get installs it (vendor_commands, the commands apply uses).
  image-device
      /etc/woow-image/image.json as build.py's install-first-boot step writes it (seal keeps it): build.py's own
      code runs with a recording runner and only its commands for that file are run here. The release state's
      device.json as first boot's device-record step writes it, with a documentation address (no LAN needed).
  refuse
      apply's vendor step with the pin's SHA-256 changed, then with a file the vendor's pool does not have:
      each must stop with 'Nothing was changed', leave nodejs as it was and keep no downloaded file.
  check
      nodejs is the release's version, Ubuntu's npm is absent, /usr/bin/node is that Node.js, verify's vendor
      check requires the pin and passes (vendor_status, as verify computes it), and woow-release.py vendor run
      again changes nothing.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

REPO = Path(__file__).resolve().parents[3]
INSTALLER = REPO / 'distribution/installer/woow-release.py'
IMAGE_RECORD = '/etc/woow-image/image.json'
DOCUMENTATION_ADDRESS = '192.0.2.10'  # RFC 5737; the vendor step reads the device record, never the network


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = load('woow_release_apply_ci', INSTALLER)
build = load('woow_build_apply_ci', REPO / 'distribution/image/build.py')
index = load('check_vendor_index_apply_ci', REPO / 'distribution/ci/build-lock/check-vendor-index.py')


def upstream(version):
    """(major, minor, patch) of a NodeSource version such as '20.19.5-1nodesource1', or None."""
    match = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)-\d+nodesource\d+', version or '')
    return tuple(int(part) for part in match.groups()) if match else None


def earlier_entry(packages_text, pin):
    """The index entry of the newest nodejs build for pin's architecture that is older than the pin and has the
    same major version (an earlier Node.js 20 pin)."""
    target = upstream(pin['version'])
    if target is None:
        raise ValueError(f'the release pin {pin["version"]} is not a NodeSource version')
    entries = [entry for entry in index.stanzas(packages_text)
               if entry.get('Package') == 'nodejs' and entry.get('Architecture') == pin['architecture']
               and upstream(entry.get('Version')) and upstream(entry['Version'])[0] == target[0]
               and upstream(entry['Version']) < target]
    if not entries:
        raise ValueError(f'the signed index has no earlier nodejs {target[0]}.x build for {pin["architecture"]}')
    return max(entries, key=lambda entry: upstream(entry['Version']))


def listed_problem(release_text, packages_path, pin):
    """None when the Packages index is the one the signed Release text lists (path, size and SHA256)."""
    path = pin['apt_index']['packages_index']['path']
    listed = index.release_sha256(release_text).get(path)
    actual = (index.sha256_file(packages_path), Path(packages_path).stat().st_size)
    return None if listed == actual else f'the downloaded index is not the {path} the signed Release text lists'


def earlier_pin(entry, pin):
    """A pin of the earlier build in the shape apply's vendor step reads (version, url, size, sha256)."""
    filename = entry.get('Filename', '')
    if not re.fullmatch(r'pool/[A-Za-z0-9._/+-]+\.deb', filename) or '..' in filename.split('/'):
        raise ValueError(f'unexpected Filename in the index entry: {filename}')
    return {'version': entry['Version'], 'architecture': entry['Architecture'],
            'url': pin['apt_index']['repository'] + '/' + filename, 'size': int(entry['Size']), 'sha256': entry['SHA256']}


def cmd_earlier(args):
    pin = release.VENDOR_NODEJS
    problem = listed_problem(args.release_text.read_text(), args.packages, pin)
    if problem:
        print('FAIL: ' + problem, file=sys.stderr)
        return 1
    earlier = earlier_pin(earlier_entry(index.index_text(args.packages), pin), pin)
    print(f'earlier build in the signed index: nodejs {earlier["version"]} {earlier["architecture"]}, size '
          f'{earlier["size"]}, sha256 {earlier["sha256"]} (release pin {pin["version"]})', flush=True)
    for command in release.vendor_commands(earlier, Path.home() / release.VENDOR_DOWNLOADS):
        print('RUN  ' + ' '.join(str(a) for a in command), flush=True)
        subprocess.run([str(a) for a in command], check=True)
    installed = release.installed_version('nodejs')
    print(f'installed: nodejs {installed}')
    if installed != earlier['version']:
        print('FAIL: the earlier build is not the installed nodejs', file=sys.stderr)
        return 1
    return 0


class Recorder(build.lib.Runner):
    """A dry-run runner (nothing runs) that also keeps the input of each command."""

    def __init__(self):
        super().__init__(dry_run=True)
        self.inputs = []

    def run(self, args, check=True, input=None, env=None, capture=False, timeout=None, cwd=None):
        self.inputs.append(([str(a) for a in args], input))
        return super().run(args, check=check, input=input, env=env, capture=capture, timeout=timeout, cwd=cwd)


def image_record_commands(home=None):
    """The commands (with their input) of build.py's install-first-boot step that write the image record:
    sudo mkdir of its folder, sudo tee of the record, sudo chmod (Build.sudo_write)."""
    options = argparse.Namespace(materials=Path('/nonexistent'), address=None, brand=None, dry_run=True,
                                 plan_only=False, only=None, force=None, allow_pending=True, allow_dirty=True,
                                 temporary_sudo=False, min_free_gib=0, step_timeout=60)
    recorder = Recorder()
    build.Build(options, runner=recorder, home=home, marked=lambda: True).install_first_boot()
    folder = str(Path(IMAGE_RECORD).parent)
    return [(args, data) for args, data in recorder.inputs
            if args[:2] in (['sudo', 'mkdir'], ['sudo', 'tee'], ['sudo', 'chmod']) and args[-1] in (folder, IMAGE_RECORD)]


def cmd_image_device(_args):
    commands = image_record_commands()
    kinds = [args[1] for args, _data in commands]
    if kinds[-3:] != ['mkdir', 'tee', 'chmod'] or commands[-1][0][2] != '0644':
        print(f'FAIL: build.py wrote the image record with {kinds}', file=sys.stderr)
        return 1
    for args, data in commands:
        print('RUN  ' + ' '.join(args), flush=True)
        subprocess.run(args, input=data, text=True, check=True, stdout=subprocess.DEVNULL)
    record = json.loads(Path(IMAGE_RECORD).read_text())
    print(f'{IMAGE_RECORD} (mode {oct(Path(IMAGE_RECORD).stat().st_mode & 0o777)}): ' + json.dumps(record, sort_keys=True))
    device = {'device_id': str(uuid.uuid4()), 'release': release.RELEASE, 'address': DOCUMENTATION_ADDRESS}
    release.save_json(release.STATE / 'device.json', device)
    print(f'device record of first boot: {sorted(device)} (address {DOCUMENTATION_ADDRESS})')
    found = release.image_build_file()
    print(f'woow-release.py image_build_file(): {found}')
    return 0 if str(found) == IMAGE_RECORD else 1


def flip(sha256):
    return sha256[:-1] + ('0' if sha256[-1] != '0' else '1')


def cmd_refuse(_args):
    pin = release.VENDOR_NODEJS
    before = release.installed_version('nodejs')
    stage = Path.home() / release.VENDOR_DOWNLOADS
    missing = pin['url'].rsplit('/', 1)[0] + '/nodejs_0.0.0-0nodesource0_amd64.deb'
    problems = []
    for label, changed in (('changed SHA-256', dict(pin, sha256=flip(pin['sha256']))),
                           ('file not in the pool', dict(pin, url=missing))):
        try:
            release.vendor_install({'nodejs': changed})
            message = None
        except SystemExit as error:
            message = str(error)
        after = release.installed_version('nodejs')
        left = sorted(p.name for p in stage.iterdir()) if stage.is_dir() else []
        print(f'{label}: {message}; nodejs before {before}, after {after}; files left in the download folder: {left}',
              flush=True)
        if not message or not message.endswith('Nothing was changed.') or after != before or left:
            problems.append(label)
    for label in problems:
        print(f'FAIL: {label}: the vendor step did not refuse with nothing changed', file=sys.stderr)
    return 1 if problems else 0


def cmd_check(_args):
    pin = release.VENDOR_NODEJS
    installed = release.installed_version('nodejs')
    npm = release.installed_version('npm')
    node = subprocess.run(['/usr/bin/node', '--version'], capture_output=True, text=True).stdout.strip()
    image_build = release.image_build_file()
    status = release.vendor_status(image_build)
    print(json.dumps({'nodejs': installed, 'npm package': npm, '/usr/bin/node': node,
                      'image_build': str(image_build) if image_build else None, 'vendor_packages': status}, indent=2))
    problems = []
    if installed != pin['version']:
        problems.append(f'nodejs is {installed}, not the release pin {pin["version"]}')
    if npm:
        problems.append(f'Ubuntu npm {npm} is installed')
    if node != pin['node_version']:
        problems.append(f'/usr/bin/node is {node or "missing"}, not {pin["node_version"]}')
    if not status or not all(entry['required'] and entry['matches'] for entry in status.values()):
        problems.append("verify's vendor check does not require and find the release pin")
    again = subprocess.run([sys.executable, '-I', str(INSTALLER), 'vendor'], capture_output=True, text=True)
    print('woow-release.py vendor, again:\n' + again.stdout + again.stderr)
    if again.returncode or 'is the installed one' not in again.stdout or 'installing' in again.stdout:
        problems.append('the vendor step run again did something')
    for problem in problems:
        print('FAIL: ' + problem)
    if not problems:
        print(f'nodejs {pin["version"]} installed by apply\'s vendor step over the earlier build; no Ubuntu npm; '
              f"/usr/bin/node {node}; verify's vendor check passes (required on this image device); a second run "
              'changes nothing')
    return 1 if problems else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('earlier', 'image-device', 'refuse', 'check'))
    parser.add_argument('--i-am-a-throwaway-ci-runner', action='store_true', required=True)
    parser.add_argument('--release-text', type=Path, help='earlier: the content gpgv verified (gpgv --output)')
    parser.add_argument('--packages', type=Path, help='earlier: the Packages index')
    args = parser.parse_args(argv)
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        print('REFUSED: this runs only inside a GitHub Actions job.', file=sys.stderr)
        return 2
    if args.action == 'earlier' and not (args.release_text and args.packages):
        parser.error('earlier needs --release-text and --packages')
    return {'earlier': cmd_earlier, 'image-device': cmd_image_device, 'refuse': cmd_refuse,
            'check': cmd_check}[args.action](args)


if __name__ == '__main__':
    sys.exit(main())
