#!/usr/bin/env python3
"""CI only, inside the build VM, as the service account: load public images of the release lock.

Does for the named containers what woow-release.py images does for public images
(stage 1 of the VM run cannot use the release images step, which also needs the
private image materials): pull by the digest the lock records, check that the
content ID equals the locked image ID, then add the deployment reference and the
locked tags. Private image material is never pulled.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys


def load_release(repo):
    spec = importlib.util.spec_from_file_location('woow_release', Path(repo) / 'distribution/installer/woow-release.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plan(lock, containers):
    """[(container, image_id, record)] for the named containers; refuses private or undigested images."""
    rows = []
    for name in containers:
        if name not in lock['containers']:
            raise SystemExit(f'{name}: not a container of the release lock')
        ident = lock['containers'][name]['image_id']
        record = lock['images'][ident]
        if record.get('private_material'):
            raise SystemExit(f'{name}: private image material is never pulled in CI')
        if '@sha256:' not in record.get('reference', ''):
            raise SystemExit(f'{name}: the lock records no digest reference')
        rows.append((name, ident, record))
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('containers', nargs='+')
    args = parser.parse_args(argv)
    release = load_release(args.repo)
    report = {'release': release.RELEASE, 'images': []}
    for name, ident, record in plan(release.LOCK, args.containers):
        subprocess.run(['podman', 'pull', '--quiet', '--arch=amd64', record['reference']], check=True,
                       stdout=subprocess.DEVNULL)
        actual = subprocess.check_output(['podman', 'image', 'inspect', '--format', '{{.Id}}', record['reference']],
                                         text=True).strip().removeprefix('sha256:')
        if actual != ident:
            raise SystemExit(f'{name}: content ID {actual} differs from the locked image ID {ident}')
        subprocess.run(['podman', 'tag', ident, record['deployment_reference']], check=True)
        for tag in record.get('tags', []):
            if '@' not in tag:
                subprocess.run(['podman', 'tag', ident, tag], check=True)
        report['images'].append({'container': name, 'image_id': ident, 'reference': record['reference'],
                                 'deployment_reference': record['deployment_reference'], 'content_id_matches': True})
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
