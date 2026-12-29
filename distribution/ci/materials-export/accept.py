#!/usr/bin/env python3
"""The installer's own import step (woow-release.py import_images) on exported materials.

Usage: accept.py <distribution-dir> <lock.json> <materials-dir> <result.json>
Runs against the calling user's Podman storage, which must not hold the images yet. The committed
checksum index (MATERIALS) is the target's materials.json, as it would be after it is committed.
A second call with one tampered index entry must be refused (the check can fail)."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def load(dist):
    spec = importlib.util.spec_from_file_location('woow_release', Path(dist) / 'installer' / 'woow-release.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    dist, lock_path, materials, result_path = sys.argv[1:5]
    lock = json.loads(Path(lock_path).read_text())
    materials = Path(materials)
    index = json.loads((materials / 'materials.json').read_text())
    release = load(dist)
    sources = Path(tempfile.mkdtemp())
    (sources / 'Woow_podman_code_server_package').mkdir()
    (sources / 'Woow_podman_code_server_package' / 'VERSION').write_text('0.0.0\n')
    release.RELEASE = lock['release']
    release.SOURCES = sources
    release.LOCK = {'release': lock['release'], 'images': lock['images'],
                    'containers': {'code-server': {'image_id': '0' * 64}}}
    result = {'release': lock['release'], 'images': len(lock['images'])}

    # Negative first: a tampered committed index must stop the import before anything is loaded.
    victim = next(i for i in lock['images'] if i in index['images'])
    tampered = copy.deepcopy(index['images'])
    tampered[victim]['sha256'] = '0' * 64
    release.MATERIALS = tampered
    try:
        release.import_images(materials)
        result['tampered_index_refused'] = False
    except SystemExit as exc:
        result['tampered_index_refused'] = 'checksum/path failure' in str(exc)
    result['loaded_after_refusal'] = [i for i in lock['images'] if release.image_exists(i)]

    release.MATERIALS = index['images']
    left_out = release.import_images(materials)
    result['left_out'] = left_out
    present = {}
    for ident, record in lock['images'].items():
        actual = subprocess.run(['podman', 'image', 'inspect', '--format', '{{.Id}}', record['deployment_reference']],
                                capture_output=True, text=True).stdout.strip().removeprefix('sha256:')
        present[ident[:12]] = actual == ident
    result['loaded_and_tagged'] = present
    result['accepted'] = (all(present.values()) and not left_out and result['tampered_index_refused']
                          and not result['loaded_after_refusal'])
    Path(result_path).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return 0 if result['accepted'] else 1


if __name__ == '__main__':
    sys.exit(main())
