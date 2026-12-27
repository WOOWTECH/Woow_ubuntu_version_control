#!/usr/bin/env python3
"""Analyse dns-join-experiment.sh: lookups per phase, failures, slow lookups, stall windows.

    dns-join-analyze.py <events.jsonl> <lookups.jsonl> <out.json>

Used by dns-join-experiment.sh and bridge-mac-experiment.sh. A phase runs from one "<name>-start"
event to the next one (or "end"); an event may say what its phase is ("what"); a join phase also
has a "<name>-started" event (the joining container is running). A lookup counts as stalled when it
failed or took longer than 2 s (a healthy answer from aardvark-dns takes milliseconds); stalled
lookups less than 1.5 s apart form one stall window. Prints a table and writes the analysis.
Exit 1 only when the data cannot answer the question (a phase without lookups).
"""
import json
import sys
from datetime import datetime

SLOW_MS = 2000


def seconds(stamp):
    t = datetime.strptime(stamp, '%H:%M:%S.%f')
    return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6


def main():
    events = [json.loads(line) for line in open(sys.argv[1]) if line.strip()]
    lookups = []
    for line in open(sys.argv[2]):
        try:
            lookups.append(json.loads(line))
        except ValueError:
            pass
    at = {e['event']: seconds(e['t']) for e in events}
    starts = [(e['event'][:-len('-start')], seconds(e['t'])) for e in events if e['event'].endswith('-start')]
    phases = []
    for k, (name, start) in enumerate(starts):
        end = starts[k + 1][1] if k + 1 < len(starts) else at['end']
        mine = sorted((l for l in lookups if start <= seconds(l['t']) < end), key=lambda l: seconds(l['t']))
        windows = []
        for l in mine:
            if l['ok'] and l['ms'] <= SLOW_MS:
                continue
            t = seconds(l['t'])
            if windows and t - windows[-1]['last'] <= 1.5:
                windows[-1]['last'] = t
                windows[-1]['lookups'] += 1
                windows[-1]['failed'] += 0 if l['ok'] else 1
            else:
                windows.append({'first': t, 'last': t, 'lookups': 1, 'failed': 0 if l['ok'] else 1})
        joined = at.get(name + '-started')
        what = next((e.get('what') for e in events if e['event'] == name + '-start'), '')
        if what:
            kind = what
        elif name == 'control':
            kind = 'nothing joins'
        elif name.startswith('keepid-join'):
            kind = 'a container joins with --userns keep-id'
        else:
            kind = 'a container joins without keep-id'
        phases.append({
            'phase': name,
            'what': kind,
            'seconds': round(end - start, 1),
            'joined_s_after_phase_start': None if joined is None else round(joined - start, 1),
            'lookups': len(mine),
            'failed': sum(1 for l in mine if not l['ok']),
            'slow': sum(1 for l in mine if l['ok'] and l['ms'] > SLOW_MS),
            'max_ms': max((l['ms'] for l in mine), default=None),
            'errors': sorted({l['error'] for l in mine if l['error']}),
            'stall_windows': [{'from_s': round(w['first'] - start, 1), 'to_s': round(w['last'] - start, 1),
                               'lookups': w['lookups'], 'failed': w['failed']} for w in windows],
        })
    changes = [p for p in phases if p['phase'] != 'control']
    result = {
        'slow_ms': SLOW_MS,
        'lookups': len(lookups),
        'phases_after_a_change': len(changes),
        'phases_after_a_change_with_a_stall': sum(1 for p in changes if p['stall_windows']),
        'control_stalls': sum(len(p['stall_windows']) for p in phases if p['phase'] == 'control'),
        'phases': phases,
        'events': events,
    }
    with open(sys.argv[3], 'w') as f:
        json.dump(result, f, indent=2)
    print(f"lookups: {result['lookups']}; phases after a change with a stall: "
          f"{result['phases_after_a_change_with_a_stall']} of {result['phases_after_a_change']}; "
          f"stall windows in the control phase: {result['control_stalls']}")
    print('| Phase | What | Joined (s) | Lookups | Failed | Slow (> 2 s) | Longest (ms) | Stall windows (s after the phase start) |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- |')
    for p in phases:
        wins = ', '.join(f"{w['from_s']}-{w['to_s']} ({w['lookups']} lookups, {w['failed']} failed)"
                         for w in p['stall_windows']) or 'none'
        joined = '' if p['joined_s_after_phase_start'] is None else p['joined_s_after_phase_start']
        print(f"| {p['phase']} | {p['what']} | {joined} | {p['lookups']} | {p['failed']} | {p['slow']} | "
              f"{p['max_ms']} | {wins} |")
    for p in phases:
        for error in p['errors']:
            print(f"{p['phase']}: {error}")
    empty = [p['phase'] for p in phases if p['lookups'] == 0]
    if not phases or empty:
        print('phases without lookups: ' + (', '.join(empty) or 'no phase at all') +
              ' (the experiment did not run as designed)', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
