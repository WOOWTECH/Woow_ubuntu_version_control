#!/usr/bin/env python3
"""The MAC address of the Nextcloud stack's bridge around step 3 (Python stdlib only; CI only).

  watch --dev BR --out F --stop F [--interval S] [--heartbeat S]
      run inside the rootless network namespace (sudo nsenter -t <aardvark-dns pid> -n ...): the bridge's MAC address
      and its ports with theirs, polled every --interval; one JSON line per change ({t, mac, ports: [[ifindex,
      ifname, mac], ...]}), and the same line again as a heartbeat ("hb": 1) when nothing changed for --heartbeat
      seconds, so that the file shows how long the watcher really watched. When it sees the stop file it writes a
      last line {t, "stopped": "stop-file"}; a watcher that died writes none.
  analyze --file F --start T0 --end T1 [--watched-until T] [--max-gap S] [--json OUT]
      the bridge's MAC address when the step started and when it ended, every change in between, and whether a bridge
      without a fixed address would have moved: the kernel gives such a bridge the lowest address among its ports, so
      it would have moved when that lowest port address at the end is not the bridge's address. Exit 0 when the
      address was the same at the start and at the end and never changed in between, AND the watcher watched the
      whole time: its last line is at or after --watched-until (default T1, the end of the window) and no two
      lines from the start to then are more than --max-gap seconds apart (5). Exit 1 otherwise (or no data): a
      watcher that stopped early cannot say that the address was kept.
  pin-order --log F
      install.sh's log of step 3: its line "... keeps the MAC address ..." (the bridge pin) must come before its first
      restart line ("install.sh: restarting (changed): ..." or "install.sh: starting: ..."). Exit 1 when either line
      is missing or the pin comes later.

Why: netavark before 1.9 (Ubuntu 24.04 has 1.4.0) leaves a rootless bridge's address to the kernel, which moves it
with the containers that join and leave; the containers that keep running then fail their name lookups for 20 to 50 s
(the Nextcloud app stall of the earlier runs). The Nextcloud package's fix sets the address the bridge already has
before install.sh restarts anything (and at every gateway start), so it must not change in step 3.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

MAX_GAP = 5.0  # seconds between two lines of the watcher (changes or heartbeats) that still count as watching
PIN_LINE = 'keeps the MAC address'
RESTART_RE = re.compile(r'^install\.sh: (restarting \(changed\)|starting): ')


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
    last, last_written = None, 0.0
    with open(args.out, 'a', encoding='utf-8', buffering=1) as out:
        while not os.path.exists(args.stop):
            bridge = ip_json(['link', 'show', 'dev', args.dev])
            ports = ip_json(['link', 'show', 'master', args.dev])
            state = {'mac': bridge[0].get('address') if bridge else None,
                     'ports': sorted([p.get('ifindex'), p.get('ifname'), p.get('address')] for p in (ports or []))}
            key = json.dumps(state, sort_keys=True)
            now = time.time()
            if key != last or now - last_written >= args.heartbeat:
                row = {'t': round(now, 3), **state}
                if key == last:
                    row['hb'] = 1
                out.write(json.dumps(row, sort_keys=True) + '\n')
                last, last_written = key, now
            time.sleep(args.interval)
        out.write(json.dumps({'t': round(time.time(), 3), 'stopped': 'stop-file'}, sort_keys=True) + '\n')
    return 0


def mac_key(mac):
    return bytes(int(part, 16) for part in mac.split(':'))


def coverage(every, start, until):
    """(last line time, longest time without a line from the start until `until`) of the watcher's lines."""
    times = sorted(r['t'] for r in every)
    if not times:
        return None, None
    before = [t for t in times if t <= start]
    points = [before[-1] if before else start] + [t for t in times if start < t < until]
    after = [t for t in times if t >= until]
    points.append(after[0] if after else until)  # a watcher that stopped early: the gap runs until `until`
    return times[-1], round(max(b - a for a, b in zip(points, points[1:])), 3) if len(points) > 1 else 0.0


def analyze(rows, start, end, watched_until=None, max_gap=MAX_GAP):
    watched_until = end if watched_until is None else watched_until
    every = [r for r in rows if isinstance(r.get('t'), (int, float))]
    rows = sorted((r for r in every if r.get('mac')), key=lambda r: r['t'])
    last_t, gap = coverage(every, start, watched_until)
    report = {'rows': len(rows), 'watcher_lines': len(every), 'heartbeats': sum(1 for r in every if r.get('hb')),
              'mac_at_start': None, 'mac_at_end': None, 'changes': [], 'lowest_port_at_end': None,
              'ports_at_end': 0, 'unpinned_would_have_moved': None,
              'watcher_last_line_t': last_t, 'watched_until_required': watched_until,
              'watched_until_ok': last_t is not None and last_t >= watched_until,
              'stopped_by_stop_file': any(r.get('stopped') == 'stop-file' for r in every),
              'max_gap_s': gap, 'max_gap_allowed_s': max_gap}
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
    why = []
    if report['changes']:
        why.append(f'the address changed {len(report["changes"])} time(s)')
    if report['mac_at_start'] != report['mac_at_end']:
        why.append('the address at the end is not the one at the start')
    if not report['watched_until_ok']:
        why.append(f'the watcher stopped before the window ended (last line {last_t}, needed {watched_until})')
    if gap is None or gap > max_gap:
        why.append(f'the watcher wrote nothing for {gap} s inside the window (at most {max_gap:g} s)')
    report['ok'] = not why
    report['why'] = '; '.join(why) or None
    return report


def load_rows(path):
    rows = []
    if os.path.exists(path):
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    return rows


def cmd_analyze(args):
    report = analyze(load_rows(args.file), args.start, args.end, args.watched_until, args.max_gap)
    text = json.dumps(report, indent=1, sort_keys=True)
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as out:
            out.write(text + '\n')
    print(text)
    return 0 if report['ok'] else 1


def pin_order(lines):
    pin = next((i for i, line in enumerate(lines) if PIN_LINE in line), None)
    restart = next((i for i, line in enumerate(lines) if RESTART_RE.match(line)), None)
    report = {'pin_line_no': None if pin is None else pin + 1,
              'first_restart_line_no': None if restart is None else restart + 1,
              'pin_line': None if pin is None else lines[pin][:200],
              'first_restart_line': None if restart is None else lines[restart][:200]}
    report['ok'] = pin is not None and restart is not None and pin < restart
    return report


def cmd_pin_order(args):
    try:
        with open(args.log, encoding='utf-8', errors='replace') as handle:
            lines = handle.read().splitlines()
    except OSError as error:
        print(json.dumps({'ok': False, 'why': f'{type(error).__name__}: {error}'}))
        return 1
    report = pin_order(lines)
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0 if report['ok'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('watch')
    p.add_argument('--dev', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--stop', required=True)
    p.add_argument('--interval', type=float, default=0.1)
    p.add_argument('--heartbeat', type=float, default=1.0)
    p = sub.add_parser('analyze')
    p.add_argument('--file', required=True)
    p.add_argument('--start', type=float, required=True)
    p.add_argument('--end', type=float, required=True)
    p.add_argument('--watched-until', type=float)
    p.add_argument('--max-gap', type=float, default=MAX_GAP)
    p.add_argument('--json')
    p = sub.add_parser('pin-order')
    p.add_argument('--log', required=True)
    args = parser.parse_args(argv)
    return {'watch': cmd_watch, 'analyze': cmd_analyze, 'pin-order': cmd_pin_order}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
