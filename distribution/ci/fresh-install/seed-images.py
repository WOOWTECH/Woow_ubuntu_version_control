#!/usr/bin/env python3
"""Pull the public images a package needs by the digest the release lock records.

For every lock container named in packages.json "seed": pull the image by its locked registry
digest, check that the image ID equals the lock, and tag it with the tags the lock records, so
the package's own Quadlet pins resolve to exactly the locked content. Private images are never
pulled (they are listed as such). "retag" adds a local tag to a locked image (as the release
installer does for code-server); "standin" pulls a public stand-in for a private image and tags
it with the package's pinned tag (recorded as a stand-in, never as the locked image).
"extra_images" (wave-candidate runs) pulls a public image by digest and gives it the local tags a
candidate commit pins; its image ID is recorded and never compared with the lock.

Writes a JSON report; prints one line per image (references and IDs only).
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def run(args, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True)


def pull(reference, log):
    """Pull by digest; return the image ID podman reports ('' on failure)."""
    for attempt in range(1, 5):
        proc = run(['podman', 'pull', '--arch=amd64', reference], check=False)
        log.write(f'$ podman pull --arch=amd64 {reference} (attempt {attempt})\n{proc.stdout}{proc.stderr}\n')
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[-1].removeprefix('sha256:')
        time.sleep(15 * attempt)
    return ''


def image_id(reference):
    proc = run(['podman', 'image', 'inspect', '--format', '{{.Id}}', reference], check=False)
    return proc.stdout.strip().removeprefix('sha256:') if proc.returncode == 0 else ''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--lock', required=True, type=Path)
    parser.add_argument('--packages', required=True, type=Path)
    parser.add_argument('--package', required=True)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--log', required=True, type=Path)
    args = parser.parse_args()
    lock = json.loads(args.lock.read_text())
    spec = json.loads(args.packages.read_text())['packages'][args.package]
    report = {'seeded': [], 'retagged': [], 'standin': None, 'private_not_pulled': [], 'extra': []}
    ok = True
    with args.log.open('a') as log:
        for name in spec.get('seed', []):
            ident = lock['containers'][name]['image_id']
            rec = lock['images'][ident]
            entry = {'container': name, 'lock_image_id': ident}
            if rec['private_material']:
                entry['status'] = 'private: not pulled'
                report['private_not_pulled'].append(entry)
                print(f'{name}: private image {ident[:12]}, not pulled')
                continue
            entry['reference'] = rec['reference']
            got = pull(rec['reference'], log)
            if not got:
                entry['status'] = 'pull failed'
                ok = False
            else:
                entry['pulled_image_id'] = got
                entry['matches_lock'] = got == ident
                if got != ident:
                    entry['status'] = 'image ID differs from the lock'
                    ok = False
                else:
                    entry['status'] = 'ok'
                    entry['tags'] = []
                    for tag in rec['tags']:
                        if '@' not in tag:
                            run(['podman', 'tag', ident, tag])
                            entry['tags'].append(tag)
            report['seeded'].append(entry)
            print(f"{name}: {entry['status']} ({rec['reference']} -> {entry.get('pulled_image_id', '')[:12]}, lock {ident[:12]})")
        for item in spec.get('retag', []):
            ident = lock['containers'][item['container']]['image_id']
            if image_id(ident) == ident:
                run(['podman', 'tag', ident, item['tag']])
                report['retagged'].append({'container': item['container'], 'image_id': ident, 'tag': item['tag']})
                print(f"{item['container']}: tagged {ident[:12]} as {item['tag']}")
            else:
                ok = False
                print(f"{item['container']}: locked image {ident[:12]} missing, cannot tag {item['tag']}")
        standin = spec.get('standin')
        if standin:
            entry = {'container': standin['container'], 'reference': standin['reference'], 'tag': standin['tag'],
                     'lock_image_id': lock['containers'][standin['container']]['image_id'], 'why': standin['why']}
            got = pull(standin['reference'], log)
            if got:
                run(['podman', 'tag', got, standin['tag']])
                entry['image_id'] = got
                entry['status'] = 'ok'
            else:
                entry['status'] = 'pull failed'
                ok = False
            report['standin'] = entry
            print(f"{standin['container']}: stand-in {standin['reference']} tagged {standin['tag']} ({entry['status']})")
        for item in spec.get('extra_images', []):
            entry = {'reference': item['reference'], 'tags': item['tags'], 'why': item.get('why', '')}
            if '@sha256:' not in item['reference']:
                entry['status'] = 'not pinned by digest: refused'
                ok = False
            else:
                got = pull(item['reference'], log)
                if got:
                    for tag in item['tags']:
                        run(['podman', 'tag', got, tag])
                    entry['image_id'] = got
                    entry['status'] = 'ok'
                else:
                    entry['status'] = 'pull failed'
                    ok = False
            report['extra'].append(entry)
            print(f"extra image {item['reference']} -> {entry.get('image_id', '')[:12]} tagged {' '.join(item['tags'])} ({entry['status']})")
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
