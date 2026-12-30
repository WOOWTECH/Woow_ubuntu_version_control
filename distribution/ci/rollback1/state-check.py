#!/usr/bin/env python3
"""CI only: record the installed state of one package and compare it later (wave 1 way back).

    state-check.py record  <app> <lock checkout> <private.json> <public.json>
    state-check.py compare <app> <lock checkout> <private.json> <public.json>

State = the install manifest (~/.local/state/woow-quadlet/<app>/manifest: sha256 + path of every
installed file), the sha256 of each of those files now, the Quadlet files of the user, the image ID
of every Quadlet container, and ~/.config/<app>/package-dir. compare passes when all of them equal
the recorded lock state and package-dir names the lock checkout. The public JSON holds file names
(home replaced by ~), sha256 values, image IDs and booleans only.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOME = str(Path.home())
QDIR = Path(HOME, '.config/containers/systemd')


def rel(p):
    return '~' + p[len(HOME):] if p.startswith(HOME) else p


def sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return 'MISSING'


def containers():
    out = {}
    for path in sorted(QDIR.glob('*.container')):
        m = re.search(r'^ContainerName=(.+)$', path.read_text(), re.M)
        name = m[1].strip() if m else 'systemd-' + path.stem
        proc = subprocess.run(['podman', 'container', 'inspect', '--format', '{{.Image}}', name],
                              capture_output=True, text=True)
        out[name] = proc.stdout.strip().removeprefix('sha256:') if proc.returncode == 0 else 'MISSING'
    return out


def state(app):
    root = os.environ.get('QL_STATE_ROOT', os.path.join(HOME, '.local/state/woow-quadlet'))
    manifest_text = Path(root, app, 'manifest').read_text()
    entries = {}
    for line in manifest_text.splitlines():
        if line.strip():
            h, p = line.split(None, 1)
            entries[p.strip()] = h
    pointer = Path(HOME, '.config', app, 'package-dir')
    return {
        'manifest_sha256': hashlib.sha256(manifest_text.encode()).hexdigest(),
        'manifest': {rel(p): h for p, h in entries.items()},
        'files_now': {rel(p): sha(p) for p in entries},
        'quadlet_files': {f.name: sha(f) for f in sorted(QDIR.iterdir()) if f.is_file()},
        'images': containers(),
        'package_dir': rel(pointer.read_text().strip()) if pointer.is_file() else None,
    }


def main():
    mode, app, lock_checkout, private, public = sys.argv[1:6]
    now = state(app)
    want_dir = rel(str(Path(lock_checkout).resolve()))
    if mode == 'record':
        problems = [f'installed file differs from its manifest entry: {p}'
                    for p, h in now['manifest'].items() if now['files_now'][p] != h]
        if now['package_dir'] != want_dir:
            problems.append(f'package-dir {now["package_dir"]} != lock checkout {want_dir}')
        Path(private).write_text(json.dumps(now, indent=2))
        result = {'mode': 'record', 'state': now, 'problems': problems}
    else:
        lock = json.loads(Path(private).read_text())
        problems = []
        if now['manifest'] != lock['manifest']:
            diff = sorted(k for k in set(now['manifest']) | set(lock['manifest'])
                          if now['manifest'].get(k) != lock['manifest'].get(k))
            problems.append(f'install manifest differs from the lock manifest: {diff}')
        for p, h in lock['manifest'].items():
            if now['files_now'].get(p, sha(p.replace('~', HOME, 1))) != h:
                problems.append(f'sha256 differs from the lock install: {p}')
        if now['quadlet_files'] != lock['quadlet_files']:
            diff = sorted(k for k in set(now['quadlet_files']) | set(lock['quadlet_files'])
                          if now['quadlet_files'].get(k) != lock['quadlet_files'].get(k))
            problems.append(f'Quadlet files differ: {diff}')
        if now['images'] != lock['images']:
            diff = {k: [lock['images'].get(k, '-')[:12], now['images'].get(k, '-')[:12]]
                    for k in set(now['images']) | set(lock['images'])
                    if now['images'].get(k) != lock['images'].get(k)}
            problems.append(f'container image IDs differ from the lock install: {diff}')
        if now['package_dir'] != want_dir:
            problems.append(f'package-dir {now["package_dir"]} != lock checkout {want_dir}')
        result = {'mode': 'compare', 'manifest_equal': now['manifest'] == lock['manifest'],
                  'images_equal': now['images'] == lock['images'],
                  'package_dir_is_lock': now['package_dir'] == want_dir,
                  'state': now, 'problems': problems}
    result['pass'] = not result['problems']
    Path(public).write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(f'state {mode} {app}: {"PASS" if result["pass"] else "FAIL"} '
          f'({len(now["manifest"])} manifest files, {len(now["images"])} containers, package-dir {now["package_dir"]})')
    for p in result['problems']:
        print('  ' + p)
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
