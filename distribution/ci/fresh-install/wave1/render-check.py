#!/usr/bin/env python3
"""Wave 1 rehearsal: prove the offline host render reproduces what the package installed.

    render-check.py <app> <tree> <checkout-path> <out.json> [--lock-tree DIR --expect-changed a,b,...]

<app> is n8n, litellm, headscale, open-design or woow-code-server. The render script wave1/render-<app>.sh renders <tree> with
this machine's settings (the package's own library and render code, no podman, no systemctl, no
secret reads) and prints sha256 lines; the package's install manifest
(~/.local/state/woow-quadlet/<app>/manifest) holds the sha256 of every file the install wrote.
Pass: every manifest entry except the allowed unrendered ones (headscale: config/entrance/htpasswd,
derived from a podman secret) has a rendered file with the same sha256, and nothing extra was
rendered. With --lock-tree the earlier commit is rendered too and the set of files whose render
differs must be exactly --expect-changed (the same set the reference machine's render predicts).
The JSON holds file names relative to the package and sha256 values only.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
UNRENDERED = {'headscale': {'config/entrance/htpasswd'}}


def render(app, tree, checkout):
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'r')
        cmd = ['bash', os.path.join(HERE, f'render-{app}.sh'), tree, out]
        if app == 'litellm':
            cmd.append(checkout)
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise SystemExit(f'render-{app}.sh failed rc={res.returncode}: {res.stderr[-2000:]}')
        files = {}
        for line in res.stdout.splitlines():
            h, name = line.split(None, 1)
            files[name[2:] if name.startswith('./') else name] = h
        return files, res.stderr.strip().splitlines()


def manifest(app):
    home = os.path.expanduser('~')
    root = os.environ.get('QL_STATE_ROOT', os.path.join(home, '.local/state/woow-quadlet'))
    cfg = os.path.join(home, '.config', app) + '/'
    files = {}
    with open(os.path.join(root, app, 'manifest'), encoding='utf-8') as f:
        for line in f:
            h, path = line.split(None, 1)
            path = path.strip()
            rel = 'config/' + path[len(cfg):] if path.startswith(cfg) else os.path.basename(path)
            files[rel] = h
    return files


def main():
    args = sys.argv[1:]
    app, tree, checkout, out = args[:4]
    lock_tree, expect = None, None
    if '--lock-tree' in args:
        lock_tree = args[args.index('--lock-tree') + 1]
        expect = set(filter(None, args[args.index('--expect-changed') + 1].split(',')))
    rendered, notes = render(app, tree, checkout)
    installed = manifest(app)
    skip = UNRENDERED.get(app, set())
    problems = []
    for rel, h in sorted(installed.items()):
        if rel in skip:
            continue
        if rel not in rendered:
            problems.append(f'installed but not rendered: {rel}')
        elif rendered[rel] != h:
            problems.append(f'sha256 differs: {rel}')
    for rel in sorted(set(rendered) - set(installed)):
        problems.append(f'rendered but not installed: {rel}')
    result = {'app': app, 'rendered': rendered, 'installed': {k: v for k, v in installed.items() if k not in skip},
              'unrendered_skipped': sorted(skip & set(installed)), 'render_notes': notes}
    if lock_tree:
        lock, _ = render(app, lock_tree, checkout)
        changed = sorted(k for k in set(lock) | set(rendered) if lock.get(k) != rendered.get(k))
        result['changed_vs_lock'] = changed
        if set(changed) != expect:
            problems.append(f'changed vs lock {changed} != expected {sorted(expect)}')
    result['problems'] = problems
    result['pass'] = not problems
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, sort_keys=True)
    print(f'render-check {app}: {"PASS" if not problems else "FAIL"} ({len(installed)} installed, '
          f'{len(rendered)} rendered)' + ''.join(f'\n  {p}' for p in problems))
    sys.exit(0 if not problems else 1)


if __name__ == '__main__':
    main()
