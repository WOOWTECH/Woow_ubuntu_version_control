#!/usr/bin/env python3
"""Data checks around an upgrade run (wave-candidate runs; CI only, never on a real machine).

    upgrade-data.py healthy [--timeout S]       every container of the installed Quadlet units runs
                                                and is healthy (or has no health check)
    upgrade-data.py seed --state FILE           write data before the upgrade
    upgrade-data.py verify --state FILE [--checkout DIR]
                                                find it again after the upgrade

seed writes: a marker file with a random (non-secret) value at the top of every podman volume, a
row in a probe table of every running *postgres container (its own POSTGRES_USER and POSTGRES_DB,
over the local socket), and a Headscale user when a headscale container runs. verify fails when a
volume is gone, a marker or row is missing or different, or the Headscale user is gone. Volumes
whose name ends in -run, -tmp or -cache hold runtime files only: their marker is recorded but does
not decide. The image ID of every container before and after is recorded (data, not a check).
Prints counts and names only.
"""
import argparse
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

QDIR = Path.home() / '.config/containers/systemd'
MARKER = '.wave-upgrade-probe'
RUNTIME_VOLUME = re.compile(r'.*-(run|tmp|cache)$')


def sh(args, timeout=120):
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, '', 'timeout')


def quadlet_containers():
    names = []
    for path in sorted(QDIR.glob('*.container')) if QDIR.is_dir() else []:
        match = re.search(r'^ContainerName=(.+)$', path.read_text(), re.M)
        names.append(match[1].strip() if match else 'systemd-' + path.stem)
    return names


def inspect(name):
    proc = sh(['podman', 'container', 'inspect', name])
    if proc.returncode != 0:
        return None
    data = json.loads(proc.stdout)[0]
    state = data.get('State', {})
    health = (state.get('Health') or state.get('Healthcheck') or {}).get('Status', '')
    has_check = bool((data.get('Config') or {}).get('Healthcheck'))
    return {'running': bool(state.get('Running')), 'health': health if has_check else 'none',
            'image_id': data.get('Image', '').removeprefix('sha256:')}


def images():
    return {name: (inspect(name) or {}).get('image_id', '') for name in quadlet_containers()}


def healthy(timeout):
    names = quadlet_containers()
    if not names:
        print('no Quadlet container installed')
        return 1
    deadline = time.monotonic() + timeout
    while True:
        states = {n: inspect(n) for n in names}
        bad = {n: s for n, s in states.items() if not s or not s['running'] or s['health'] not in ('healthy', 'none')}
        if not bad:
            print(f'{len(names)} containers running and healthy: {" ".join(names)}')
            return 0
        if time.monotonic() > deadline:
            for n, s in bad.items():
                print(f'{n}: ' + ('missing' if not s else f"running={s['running']} health={s['health']}"))
            return 1
        time.sleep(10)


def volumes():
    proc = sh(['podman', 'volume', 'ls', '--format', '{{.Name}}'])
    return sorted(line for line in proc.stdout.splitlines() if line.strip()) if proc.returncode == 0 else None


def mountpoint(volume):
    proc = sh(['podman', 'volume', 'inspect', '--format', '{{.Mountpoint}}', volume])
    return proc.stdout.strip() if proc.returncode == 0 else ''


def postgres_containers():
    proc = sh(['podman', 'ps', '--format', '{{.Names}}'])
    return sorted(n for n in proc.stdout.split() if n.endswith('postgres'))


def psql(container, sql):
    return sh(['podman', 'exec', container, 'sh', '-c',
               'psql -X -q -t -A -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "${POSTGRES_DB:-$POSTGRES_USER}" -c "$1"',
               'sh', sql])


def headscale_running():
    return (inspect('headscale') or {}).get('running', False)


def headscale_users():
    proc = sh(['podman', 'exec', 'headscale', 'headscale', 'users', 'list', '-o', 'json'])
    if proc.returncode != 0:
        return None
    try:
        return sorted(u.get('name', '') for u in json.loads(proc.stdout or '[]'))
    except ValueError:
        return None


def seed(state_file):
    token = secrets.token_hex(8)  # identifies this run's data; not a credential
    state = {'token': token, 'volumes': {}, 'postgres': {}, 'headscale_user': None, 'images_before': images()}
    ok = True
    vols = volumes()
    if not vols:
        print('no podman volume found')
        ok = False
    for vol in vols or []:
        mp = mountpoint(vol)
        proc = sh(['podman', 'unshare', 'sh', '-c', 'printf %s "$1" >"$2/$3"', 'sh', token, mp, MARKER]) if mp else None
        written = bool(proc and proc.returncode == 0)
        state['volumes'][vol] = {'written': written, 'decides': not RUNTIME_VOLUME.fullmatch(vol)}
        print(f'volume {vol}: marker ' + ('written' if written else 'NOT written'))
        ok &= written or not state['volumes'][vol]['decides']
    for container in postgres_containers():
        proc = psql(container, f"CREATE TABLE IF NOT EXISTS wave_upgrade_probe (v text NOT NULL); "
                               f"INSERT INTO wave_upgrade_probe VALUES ('{token}');")
        state['postgres'][container] = proc.returncode == 0
        print(f'postgres {container}: probe row ' + ('written' if proc.returncode == 0 else f'NOT written ({proc.stderr.strip()[:200]})'))
        ok &= proc.returncode == 0
    if headscale_running():
        user = f'wave-probe-{token[:8]}'
        proc = sh(['podman', 'exec', 'headscale', 'headscale', 'users', 'create', user])
        state['headscale_user'] = user if proc.returncode == 0 else None
        print('headscale: probe user ' + ('created' if proc.returncode == 0 else f'NOT created ({proc.stderr.strip()[:200]})'))
        ok &= proc.returncode == 0
    Path(state_file).write_text(json.dumps(state, indent=2) + '\n')
    return 0 if ok else 1


def verify(state_file, checkout):
    state = json.loads(Path(state_file).read_text())
    token = state['token']
    result = {'volumes': {}, 'postgres': {}, 'headscale_user': None, 'problems': []}
    now = volumes() or []
    for vol, rec in state['volumes'].items():
        if not rec['written']:
            continue
        if vol not in now:
            found = 'volume gone'
        else:
            mp = mountpoint(vol)
            proc = sh(['podman', 'unshare', 'cat', f'{mp}/{MARKER}'])
            found = 'same' if proc.returncode == 0 and proc.stdout == token else 'marker missing or different'
        result['volumes'][vol] = found
        print(f'volume {vol}: {found}' + ('' if rec['decides'] else ' (runtime volume, recorded only)'))
        if found != 'same' and rec['decides']:
            result['problems'].append(f'{vol}: {found}')
    for container, written in state['postgres'].items():
        if not written:
            continue
        proc = psql(container, f"SELECT count(*) FROM wave_upgrade_probe WHERE v = '{token}';")
        found = proc.returncode == 0 and proc.stdout.strip() == '1'
        result['postgres'][container] = found
        print(f'postgres {container}: probe row ' + ('found' if found else 'MISSING'))
        if not found:
            result['problems'].append(f'{container}: probe row missing')
    if state.get('headscale_user'):
        users = headscale_users()
        found = users is not None and state['headscale_user'] in users
        result['headscale_user'] = found
        print('headscale: probe user ' + ('found' if found else 'MISSING'))
        if not found:
            result['problems'].append('headscale probe user missing')
    after = images()
    result['images'] = {n: {'before': state['images_before'].get(n, '')[:12], 'after': i[:12],
                            'changed': state['images_before'].get(n, '') != i} for n, i in after.items()}
    for n, rec in result['images'].items():
        print(f"image {n}: {rec['before'] or '-'} -> {rec['after'] or '-'}{' (changed)' if rec['changed'] else ''}")
    if checkout:
        head = sh(['git', '-C', checkout, 'rev-parse', 'HEAD']).stdout.strip()
        version = Path(checkout, 'VERSION').read_text().strip() if Path(checkout, 'VERSION').is_file() else ''
        result['checkout'] = {'head': head, 'version': version}
        print(f'checkout {head} VERSION {version or "-"}')
    Path(state_file).with_name('upgrade-verify.json').write_text(json.dumps(result, indent=2) + '\n')
    for problem in result['problems']:
        print('problem: ' + problem)
    return 0 if not result['problems'] else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['healthy', 'seed', 'verify'])
    parser.add_argument('--state')
    parser.add_argument('--timeout', type=int, default=420)
    parser.add_argument('--checkout')
    args = parser.parse_args()
    if args.mode == 'healthy':
        return healthy(args.timeout)
    if not args.state:
        parser.error('--state is required')
    return seed(args.state) if args.mode == 'seed' else verify(args.state, args.checkout)


if __name__ == '__main__':
    sys.exit(main())
