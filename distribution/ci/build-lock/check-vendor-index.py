#!/usr/bin/env python3
"""CI only: check a vendor package pin of provenance.json against the vendor's signed apt index.

The workflow build-lock-vendor-pins.yml downloads the vendor's signing key, InRelease and
Packages index, checks the key fingerprint and verifies InRelease with gpgv, which writes
the signed content (the Release text) to a file. This script then requires:

- the Release text lists the Packages index with the size and SHA256 of the downloaded file;
- the Packages index has exactly one entry for the pinned package, version and architecture,
  whose Filename, Size and SHA256 are the ones provenance.json records.

The recorded InRelease and Packages digests (provenance.json apt_index) are reported, not
required: the vendor may re-sign or extend its index while the pinned entry stays the same.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def release_sha256(release_text):
    """{path: (sha256, size)} from the SHA256 section of a Release text."""
    found, inside = {}, False
    for line in release_text.splitlines():
        if not line.startswith(' '):
            inside = line.rstrip() == 'SHA256:'
            continue
        if inside:
            fields = line.split()
            if len(fields) == 3 and fields[1].isdigit():
                found[fields[2]] = (fields[0], int(fields[1]))
    return found


def stanzas(packages_text):
    """The entries of an apt Packages index as dicts (continuation lines are kept with their field)."""
    for block in packages_text.split('\n\n'):
        entry, key = {}, None
        for line in block.splitlines():
            if line[:1] in (' ', '\t') and key:
                entry[key] += '\n' + line
            elif ':' in line:
                key, _, value = line.partition(':')
                entry[key] = value.strip()
        if entry:
            yield entry


def find_entry(packages_text, package, version, architecture):
    matches = [e for e in stanzas(packages_text)
               if (e.get('Package'), e.get('Version'), e.get('Architecture')) == (package, version, architecture)]
    if len(matches) != 1:
        raise ValueError(f'the Packages index has {len(matches)} entries for {package} {version} {architecture}')
    return matches[0]


def check(pin, release_text, packages_path, in_release_path=None):
    """Problems (empty when the pin is the vendor's signed entry) and notes."""
    problems, notes = [], []
    index = pin['apt_index']
    listed = release_sha256(release_text).get(index['packages_index']['path'])
    actual = (sha256_file(packages_path), Path(packages_path).stat().st_size)
    if listed is None:
        problems.append(f'the signed Release text does not list {index["packages_index"]["path"]}')
    elif listed != actual:
        problems.append(f'the downloaded Packages index is not the one the signed Release text lists ({listed} != {actual})')
    try:
        entry = find_entry(Path(packages_path).read_text(), pin.get('package', 'nodejs'), pin['version'],
                           pin['architecture'])
    except ValueError as error:
        problems.append(str(error))
        entry = {}
    if entry:
        expected_url = index['repository'] + '/' + entry.get('Filename', '')
        if expected_url != pin['url']:
            problems.append(f'Filename {entry.get("Filename")} does not give the recorded url')
        if entry.get('Size') != str(pin['size']):
            problems.append(f'Size {entry.get("Size")} is not the recorded {pin["size"]}')
        if entry.get('SHA256') != pin['sha256']:
            problems.append(f'SHA256 {entry.get("SHA256")} is not the recorded {pin["sha256"]}')
    same = actual == (index['packages_index']['sha256'], index['packages_index']['size'])
    notes.append('Packages index: ' + ('the recorded one' if same else 'changed since it was recorded (entry checked)'))
    if in_release_path:
        same = sha256_file(in_release_path) == index['in_release']['sha256']
        notes.append('InRelease: ' + ('the recorded one' if same else 're-signed since it was recorded (signature checked)'))
    return problems, notes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provenance', type=Path, required=True)
    parser.add_argument('--package', required=True)
    parser.add_argument('--release-text', type=Path, required=True, help='the content gpgv verified (gpgv --output)')
    parser.add_argument('--packages', type=Path, required=True)
    parser.add_argument('--in-release', type=Path)
    args = parser.parse_args(argv)
    pin = dict(json.loads(args.provenance.read_text())['vendor_packages']['packages'][args.package], package=args.package)
    problems, notes = check(pin, args.release_text.read_text(), args.packages, args.in_release)
    for note in notes:
        print('note: ' + note)
    for problem in problems:
        print('FAIL: ' + problem)
    if not problems:
        print(f'{args.package} {pin["version"]} {pin["architecture"]}: the signed index lists size {pin["size"]} and '
              f'sha256 {pin["sha256"]}, as provenance.json records')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
