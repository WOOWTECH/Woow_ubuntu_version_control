#!/usr/bin/env python3
"""CI only: real disk use of the rootless image store, per image, from the store's own files.

podman system df does not count the per-user (UserNS=keep-id) copy of an image: the store keeps
it under "mapped-layers" in overlay-images/images.json as one more full layer. For every image
this prints its names, its own layer chain and its mapped copies, with the real size of each
(du inside podman unshare, MiB). Writes JSON to stdout; names and sizes only.
"""
import json
import os
import subprocess

root = os.path.expanduser('~/.local/share/containers/storage')
images = json.load(open(root + '/overlay-images/images.json'))
layers = {l['id']: l for l in json.load(open(root + '/overlay-layers/layers.json'))}


def chain(top):
    out = []
    while top:
        out.append(top)
        top = layers.get(top, {}).get('parent')
    return out


def du(ids):
    if not ids:
        return 0
    paths = [f'{root}/overlay/{i}' for i in ids if os.path.isdir(f'{root}/overlay/{i}')]
    if not paths:
        return 0
    r = subprocess.run(['podman', 'unshare', 'du', '-scB1M', *paths], capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or ['0'])[-1]
    return int(last.split()[0])


res = []
for i in images:
    own = chain(i.get('layer'))
    mapped = i.get('mapped-layers') or []
    res.append({'id': i['id'][:12], 'names': i.get('names') or [], 'own_layers': len(own),
                'own_mib': du(own), 'mapped_layers': len(mapped), 'mapped_mib': du(mapped)})
total = subprocess.run(['podman', 'unshare', 'du', '-sB1M', root], capture_output=True, text=True)
print(json.dumps({'images': res, 'store_mib': int((total.stdout.split() or ['0'])[0])}, indent=1))
