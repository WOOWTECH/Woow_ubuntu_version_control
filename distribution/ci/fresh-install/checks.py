#!/usr/bin/env python3
"""Minimal real checks after a package install, and the job's result file.

On a fresh runner every Quadlet and user unit belongs to the package under test, so the checks
read what was installed: each .container unit must be active with its container running and
healthy (when it declares a healthcheck), every published port must accept TCP, the package's
health URLs must answer, timers/paths/targets must be active, and no user unit may be failed.
Containers whose image was seeded from the lock must run exactly the locked image ID.

Writes $RUNNER_TEMP/fresh-out/result.json (no environment, no secret values).
"""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time
import urllib.parse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
QDIR = Path.home() / '.config/containers/systemd'
UDIR = Path.home() / '.config/systemd/user'


def sh(args):
    return subprocess.run(args, capture_output=True, text=True)


def unit_state(unit):
    out = sh(['systemctl', '--user', 'show', unit, '-p', 'ActiveState,SubState,Result,LoadState,NRestarts']).stdout
    return dict(line.split('=', 1) for line in out.splitlines() if '=' in line)


def inspect(name):
    proc = sh(['podman', 'container', 'inspect', name])
    if proc.returncode:
        return None
    data = json.loads(proc.stdout)[0]
    state = data.get('State', {})
    health = (state.get('Health') or state.get('Healthcheck') or {}).get('Status', '')
    has_check = bool(((data.get('Config') or {}).get('Healthcheck') or {}).get('Test'))
    return {'running': state.get('Running', False), 'status': state.get('Status', ''), 'health': health,
            'has_healthcheck': has_check, 'image_id': data.get('Image', '').removeprefix('sha256:'),
            'image_name': data.get('ImageName', '')}


def tcp_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=5):
            return True
    except OSError:
        return False


def http_status(url):
    parts = urllib.parse.urlsplit(url)
    for _ in range(6):
        try:
            conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=20)
            conn.request('GET', parts.path or '/')
            response = conn.getresponse()
            response.read(65536)
            conn.close()
            return response.status
        except OSError as error:
            last = type(error).__name__
            time.sleep(5)
    return last


def published_ports(text):
    ports = []
    for value in re.findall(r'^PublishPort=(.+)$', text, re.M):
        if value.strip().endswith('/udp'):
            continue
        fields = value.strip().split(':')
        if len(fields) == 3:
            host, hport = fields[0] or '127.0.0.1', fields[1]
        elif len(fields) == 2:
            host, hport = '127.0.0.1', fields[0]
        else:
            continue
        host = host.strip('[]')
        if host in ('0.0.0.0', '::', ''):
            host = '127.0.0.1'
        hport = hport.split('/')[0]
        if hport.isdigit():
            ports.append((host, int(hport)))
    return ports


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--package', required=True)
    args = parser.parse_args()
    out = Path(os.environ['RUNNER_TEMP']) / 'fresh-out'
    out.mkdir(parents=True, exist_ok=True)
    lock = json.loads((ROOT / 'distribution/releases/2026.12.29-rc1/lock.json').read_text())
    spec = json.loads(Path(os.environ.get('FRESH_PACKAGES_FILE') or HERE / 'packages.json').read_text())['packages'][args.package]
    result = {'package': args.package, 'job': os.environ.get('JOB_NAME', args.package),
              'repo': spec['repo'], 'images_note': spec.get('images', ''),
              'not_covered': spec.get('not_covered', []), 'checks': {}, 'problems': []}
    for name, key in (('package.json', 'source'), ('images.json', 'images')):
        path = out / name
        if path.is_file():
            result[key] = json.loads(path.read_text())
    steps = []
    if (out / 'steps.jsonl').is_file():
        steps = [json.loads(line) for line in (out / 'steps.jsonl').read_text().splitlines() if line.strip()]
    result['steps'] = steps
    facts = {}
    if (out / 'runner-facts.txt').is_file():
        facts = dict(line.split('=', 1) for line in (out / 'runner-facts.txt').read_text().splitlines() if '=' in line)
    result['runner'] = facts
    seeded = {e['container'] for e in (result.get('images') or {}).get('seeded', []) if e.get('status') == 'ok'}
    standin = ((result.get('images') or {}).get('standin') or {}).get('container')

    # ---- containers from the installed Quadlet units (wait for health to settle) ----------------
    containers = {}
    units = {}
    for path in sorted(QDIR.glob('*.container')) if QDIR.is_dir() else []:
        text = path.read_text()
        match = re.search(r'^ContainerName=(.+)$', text, re.M)
        name = match[1].strip() if match else 'systemd-' + path.stem
        containers[name] = {'unit': path.stem + '.service', 'ports': published_ports(text)}
    deadline = time.monotonic() + 240
    while True:
        for name, rec in containers.items():
            rec['state'] = inspect(name)
        settling = [n for n, r in containers.items() if r['state'] and r['state']['health'] == 'starting']
        if not settling or time.monotonic() > deadline:
            break
        time.sleep(10)
    for name, rec in containers.items():
        st = rec['state']
        unit = unit_state(rec['unit'])
        lock_id = lock['containers'].get(name, {}).get('image_id')
        entry = {'unit': rec['unit'], 'unit_active': unit.get('ActiveState') == 'active',
                 'unit_state': f"{unit.get('ActiveState')}/{unit.get('SubState')}", 'in_lock': lock_id is not None,
                 'unit_restarts': unit.get('NRestarts')}  # recorded, not judged (some wait for a peer)
        if st is None:
            entry['container'] = 'missing'
            result['problems'].append(f'{name}: container missing')
        else:
            entry.update({'running': st['running'], 'health': st['health'] or ('none' if not st['has_healthcheck'] else ''),
                          'image_id': st['image_id'][:12], 'image_name': st['image_name']})
            if not st['running']:
                result['problems'].append(f'{name}: not running ({st["status"]})')
            if st['has_healthcheck'] and st['health'] != 'healthy':
                result['problems'].append(f'{name}: health {st["health"] or "unknown"}')
            if lock_id:
                entry['lock_image_id'] = lock_id[:12]
                entry['image_matches_lock'] = st['image_id'] == lock_id
                if name in seeded:
                    entry['image_source'] = 'lock digest'
                    if st['image_id'] != lock_id:
                        result['problems'].append(f'{name}: runs {st["image_id"][:12]}, the lock records {lock_id[:12]}')
                elif st['image_id'] == lock_id:
                    # Not seeded under its own name, but it runs a locked image pulled by digest for
                    # another container of the package (n8n's worker and webhook containers).
                    entry['image_source'] = 'lock digest'
                elif name == standin:
                    entry['image_source'] = 'public stand-in for a private image'
                else:
                    entry['image_source'] = 'built in this job or the package default'
        if not entry['unit_active']:
            result['problems'].append(f'{rec["unit"]}: {entry["unit_state"]}')
        ports = {}
        for host, port in rec['ports']:
            ok = tcp_open(host, port)
            ports[f'{host}:{port}'] = ok
            if not ok:
                result['problems'].append(f'{name}: published port {host}:{port} does not accept connections')
        if ports:
            entry['published_ports'] = ports
        units[name] = entry
    result['checks']['containers'] = units

    # ---- plain user units the package installed ------------------------------------------------
    plain = {}
    for path in sorted(UDIR.glob('*')) if UDIR.is_dir() else []:
        if not path.is_file() or path.suffix not in ('.service', '.timer', '.path', '.target'):
            continue
        state = unit_state(path.name)
        plain[path.name] = f"{state.get('ActiveState')}/{state.get('SubState')}"
        if path.suffix in ('.timer', '.path', '.target') and state.get('ActiveState') != 'active':
            enabled = sh(['systemctl', '--user', 'is-enabled', path.name]).stdout.strip()
            if enabled == 'enabled':
                result['problems'].append(f'{path.name}: {plain[path.name]} (enabled)')
    result['checks']['user_units'] = plain
    failed_units = [line.split()[0] for line in sh(['systemctl', '--user', 'list-units', '--state=failed', '--no-legend', '--plain']).stdout.splitlines() if line.strip()]
    # podman's transient healthcheck units (<64-hex id>.service/.timer) are judged by container health
    failed_units = [u for u in failed_units if not re.fullmatch(r'[0-9a-f]{64}\.(service|timer)', u)]
    result['checks']['failed_user_units'] = failed_units
    for unit in failed_units:
        result['problems'].append(f'{unit}: failed')

    # ---- health URLs ---------------------------------------------------------------------------
    answers = {}
    for item in spec.get('http', []):
        code = http_status(item['url'])
        answers[item['url']] = code
        expect = item['expect']  # a list of accepted status codes
        ok = isinstance(code, int) and code in expect
        if not ok:
            result['problems'].append(f'{item["url"]}: {code} (expected {expect})')
    result['checks']['http'] = answers

    required_failed = [s['step'] for s in steps if s['required'] and s['rc'] != 0]
    result['required_steps_failed'] = required_failed
    if not steps:
        result['problems'].append('no step ran')
    elif not any(s['required'] and (s['step'] == 'install' or s['step'].startswith('install-')) for s in steps):
        result['problems'].append('no required install step ran')
    result['result'] = 'pass' if not required_failed and not result['problems'] and steps else 'fail'
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ('package', 'job', 'result', 'required_steps_failed', 'problems')}, indent=2))
    for name, entry in units.items():
        print(f"{name}: unit {entry['unit_state']}, running={entry.get('running')}, health={entry.get('health')}, "
              f"image {entry.get('image_id')} lock {entry.get('lock_image_id', '-')} ({entry.get('image_source', 'not in lock')})")
    return 0 if result['result'] == 'pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())
