#!/usr/bin/env python3
"""The MAC address of the Nextcloud stack's bridge around step 3 (Python stdlib only; CI only).

  watch --dev BR --out F --stop F [--interval S]
      run inside the rootless network namespace (sudo nsenter -t <aardvark-dns pid> -n ...): the bridge's MAC address
      and its ports with theirs, polled; one JSON line per change ({t, mac, ports: [[ifindex, ifname, mac], ...]}).
  analyze --file F --start T0 --end T1 [--json OUT]
      the bridge's MAC address when the step started and when it ended, every change in between, and whether a bridge
      without a fixed address would have moved: the kernel gives such a bridge the lowest address among its ports, so
      it would have moved when that lowest port address at the end is not the bridge's address. Exit 0 when the
      address was the same at the start and at the end and never changed in between; 1 otherwise (or no data).

Why: netavark before 1.9 (Ubuntu 24.04 has 1.4.0) leaves a rootless bridge's address to the kernel, which moves it
with the containers that join and leave; the containers that keep running then fail their name lookups for 20 to 50 s
(the Nextcloud app stall of the earlier runs). The Nextcloud package's fix sets the address the bridge already has
before install.sh restarts anything (and at every gateway start), so it must not change in step 3.
"""
import argparse
import json
import os
import subprocess
import sys
import time


def ip_json(words):
    try:
        proc = subprocess.run(['ip', '-j'] + words, capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout or '[]')
    except ValueError:
        return None


def cmd_watch(args):
    last = None
    with open(args.out, 'a', encoding='utf-8', buffering=1) as out:
        while not os.path.exists(args.stop):
            bridge = ip_json(['link', 'show', 'dev', args.dev])
            ports = ip_json(['link', 'show', 'master', args.dev])
            state = {'mac': bridge[0].get('address') if bridge else None,
                     'ports': sorted([p.get('ifindex'), p.get('ifname'), p.get('address')] for p in (ports or []))}
            key = json.dumps(state, sort_keys=True)
            if key != last:
                out.write(json.dumps({'t': round(time.time(), 3), **state}, sort_keys=True) + '\n')
                last = key
            time.sleep(args.interval)
    return 0


def mac_key(mac):
    return bytes(int(part, 16) for part in mac.split(':'))


def analyze(rows, start, end):
    rows = sorted((r for r in rows if r.get('mac')), key=lambda r: r['t'])
    report = {'rows': len(rows), 'mac_at_start': None, 'mac_at_end': None, 'changes': [], 'lowest_port_at_end': None,
              'ports_at_end': 0, 'unpinned_would_have_moved': None}
    if not rows:
        report['ok'] = False
        report['why'] = 'no bridge samples'
        return report
    before = [r for r in rows if r['t'] <= start]
    first = before[-1] if before else rows[0]
    upto_end = [r for r in rows if r['t'] <= end]
    last = upto_end[-1] if upto_end else first
    report['mac_at_start'] = first['mac']
    report['mac_at_end'] = last['mac']
    previous = first['mac']
    for row in rows:
        if start < row['t'] <= end and row['mac'] != previous:
            report['changes'].append({'t': row['t'], 'from': previous, 'to': row['mac']})
            previous = row['mac']
    ports = [p[2] for p in last.get('ports', []) if len(p) == 3 and p[2]]
    report['ports_at_end'] = len(ports)
    if ports:
        lowest = min(ports, key=mac_key)
        report['lowest_port_at_end'] = lowest
        report['unpinned_would_have_moved'] = lowest != last['mac']
    report['ok'] = not report['changes'] and report['mac_at_start'] == report['mac_at_end']
    return report


def cmd_analyze(args):
    rows = []
    if os.path.exists(args.file):
        with open(args.file, encoding='utf-8') as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    report = analyze(rows, args.start, args.end)
    text = json.dumps(report, indent=1, sort_keys=True)
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as out:
            out.write(text + '\n')
    print(text)
    return 0 if report['ok'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('watch')
    p.add_argument('--dev', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--stop', required=True)
    p.add_argument('--interval', type=float, default=0.1)
    p = sub.add_parser('analyze')
    p.add_argument('--file', required=True)
    p.add_argument('--start', type=float, required=True)
    p.add_argument('--end', type=float, required=True)
    p.add_argument('--json')
    args = parser.parse_args(argv)
    return {'watch': cmd_watch, 'analyze': cmd_analyze}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
