#!/usr/bin/env python3
"""Check records, downtime analysis and the summary of the update-path CI run (Python stdlib only).

  add       append one check result to <res>/checks.jsonl and print PASS/FAIL/INFO
  gate      exit 1 when a must-pass check of the given phase failed
  marker    append a step start/end marker to <res>/markers.jsonl
  downtime  outages of every probe inside one step window -> <res>/downtime.jsonl (prints a table)
  summary   <res>/summary.json and summary.md from all records; exit 1 when any must-pass check failed

An outage is a run of consecutive failed probe attempts. Its length is measured from the first failed attempt to the
first successful attempt after it (the resolution is the probe interval plus its timeout). An outage still open at the
end of the window counts until the window end and is flagged. A window whose probe has a gap longer than
MAX_GAP seconds between attempts, or no attempt at all, is reported as not measured instead of as zero downtime.
"""
import argparse
import json
import os
import sys
import time

MAX_GAP = 5.0
PROBES = ('mqtt-connect', 'emqx-dashboard', 'nextcloud-status', 'collabora-discovery', 'apporo-entrance', 'cockpit-main')


def load_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding='utf-8') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # a probe killed mid-write leaves one partial line
    return rows


def outages(samples, start, end):
    """Outages of probe samples ({t, ok}) inside [start, end], plus coverage facts."""
    inside = sorted((s for s in samples if start <= s['t'] <= end), key=lambda s: s['t'])
    report = {'attempts': len(inside), 'failed_attempts': sum(1 for s in inside if not s['ok']),
              'outages': [], 'max_outage_s': 0.0, 'total_outage_s': 0.0, 'max_gap_s': None, 'measured': False}
    if not inside:
        return report
    times = [start] + [s['t'] for s in inside] + [end]
    report['max_gap_s'] = round(max(b - a for a, b in zip(times, times[1:])), 3)
    report['measured'] = report['max_gap_s'] <= MAX_GAP
    run = None
    for sample in inside:
        if not sample['ok']:
            if run is None:
                run = {'first_fail': sample['t'], 'last_fail': sample['t'], 'errors': {}}
            run['last_fail'] = sample['t']
            err = (sample.get('err') or '')[:60]
            run['errors'][err] = run['errors'].get(err, 0) + 1
        elif run is not None:
            run['recovered'] = sample['t']
            report['outages'].append(run)
            run = None
    if run is not None:
        run['recovered'] = None
        run['open_at_window_end'] = True
        report['outages'].append(run)
    for run in report['outages']:
        stop = run['recovered'] if run['recovered'] is not None else end
        run['duration_s'] = round(stop - run['first_fail'], 3)
    if report['outages']:
        report['max_outage_s'] = max(r['duration_s'] for r in report['outages'])
        report['total_outage_s'] = round(sum(r['duration_s'] for r in report['outages']), 3)
    return report


def steady_gaps(events, start, end):
    """Disconnected periods of the steady MQTT client inside [start, end]."""
    gaps, down = [], None
    for ev in sorted(events, key=lambda e: e['t']):
        if ev['event'] == 'disconnected' and down is None and ev['t'] <= end:
            down = ev['t']
        elif ev['event'] == 'connected' and down is not None:
            if ev['t'] >= start:
                gaps.append({'down': down, 'up': ev['t'], 'duration_s': round(ev['t'] - down, 3)})
            down = None
    if down is not None and down <= end:
        gaps.append({'down': down, 'up': None, 'duration_s': round(end - down, 3), 'open_at_window_end': True})
    gaps = [g for g in gaps if g['down'] >= start or (g['up'] or end) >= start]
    return {'reconnects': len(gaps), 'max_disconnected_s': max((g['duration_s'] for g in gaps), default=0.0),
            'gaps': gaps}


def window(res, step):
    marks = [m for m in load_jsonl(os.path.join(res, 'markers.jsonl')) if m.get('step') == step]
    start = next((m['t'] for m in marks if m['event'] == 'start'), None)
    end = next((m['t'] for m in reversed(marks) if m['event'] == 'end'), None)
    return start, end


def cmd_add(args):
    detail = args.detail
    if len(detail) > 4000:
        detail = detail[:4000] + ' ...'
    if args.level == 'info':
        ok = None
    else:
        ok = args.rc == 0
    row = {'phase': args.phase, 'name': args.name, 'level': args.level, 'ok': ok, 'rc': args.rc,
           'detail': detail, 't': round(time.time(), 3)}
    with open(os.path.join(args.res, 'checks.jsonl'), 'a', encoding='utf-8') as out:
        out.write(json.dumps(row, ensure_ascii=False) + '\n')
    tag = 'INFO' if ok is None else ('PASS' if ok else 'FAIL')
    first = detail.strip().splitlines()[0][:300] if detail.strip() else ''
    print(f'{tag} [{args.phase}] {args.name}' + (f': {first}' if first else ''))
    return 0


def cmd_gate(args):
    rows = [r for r in load_jsonl(os.path.join(args.res, 'checks.jsonl')) if r['phase'] == args.phase]
    failed = [r['name'] for r in rows if r['level'] == 'must' and r['ok'] is False]
    passed = sum(1 for r in rows if r['ok'] is True)
    print(f'phase {args.phase}: {passed} passed, {len(failed)} failed')
    for name in failed:
        print(f'  FAILED: {name}')
    if not rows:
        print(f'phase {args.phase}: no checks were recorded')
        return 1
    return 1 if failed else 0


def cmd_marker(args):
    row = {'step': args.step, 'event': args.event, 't': round(time.time(), 3)}
    with open(os.path.join(args.res, 'markers.jsonl'), 'a', encoding='utf-8') as out:
        out.write(json.dumps(row) + '\n')
    print(json.dumps(row))
    return 0


def cmd_downtime(args):
    start, end = window(args.res, args.step)
    if start is None or end is None:
        print(f'step {args.step}: no start/end markers')
        return 1
    end_padded = end + args.settle
    probes = {}
    for name in PROBES:
        probes[name] = outages(load_jsonl(os.path.join(args.res, f'probe-{name}.jsonl')), start, end_padded)
    steady = steady_gaps(load_jsonl(os.path.join(args.res, 'probe-mqtt-steady.jsonl')), start, end_padded)
    row = {'step': args.step, 'start': start, 'end': end, 'settle_s': args.settle,
           'step_duration_s': round(end - start, 3), 'probes': probes, 'mqtt_steady_client': steady}
    with open(os.path.join(args.res, 'downtime.jsonl'), 'a', encoding='utf-8') as out:
        out.write(json.dumps(row) + '\n')
    print(f'step {args.step}: window {round(end_padded - start, 1)} s (step {row["step_duration_s"]} s + settle)')
    for name, rep in probes.items():
        state = 'measured' if rep['measured'] else 'NOT MEASURED (gap or no samples)'
        print(f'  {name:22s} attempts {rep["attempts"]:5d} failed {rep["failed_attempts"]:4d} '
              f'outages {len(rep["outages"])} max {rep["max_outage_s"]:.2f} s total {rep["total_outage_s"]:.2f} s '
              f'max-gap {rep["max_gap_s"]} s {state}')
    print(f'  {"mqtt-steady-client":22s} reconnects {steady["reconnects"]} '
          f'max disconnected {steady["max_disconnected_s"]:.2f} s')
    return 0


def judge_outage(row, probe, none, at_most):
    """(ok, detail) of one probe in one downtime row against the prediction."""
    if probe == 'mqtt-steady':
        rep = row['mqtt_steady_client']
        worst = rep['max_disconnected_s']
        still_open = any(g.get('open_at_window_end') for g in rep['gaps'])
        measured = True
        detail = f'steady client: {rep["reconnects"]} reconnect(s), longest disconnection {worst:.2f} s'
    else:
        rep = row['probes'][probe]
        worst = rep['max_outage_s']
        still_open = any(o.get('open_at_window_end') for o in rep['outages'])
        measured = rep['measured']
        detail = (f'{probe}: {rep["attempts"]} attempts, {rep["failed_attempts"]} failed, '
                  f'{len(rep["outages"])} outage(s), longest {worst:.2f} s, largest gap between attempts '
                  f'{rep["max_gap_s"]} s')
    if not measured:
        return False, detail + ' (not measured: no attempts or a gap above the limit)'
    if still_open:
        return False, detail + ' (an outage was still open at the end of the window)'
    if none:
        return worst == 0, detail + ' (predicted: no outage)'
    return worst <= at_most, detail + f' (predicted: an outage of at most {at_most:g} s)'


def cmd_expect(args):
    rows = [d for d in load_jsonl(os.path.join(args.res, 'downtime.jsonl')) if d['step'] == args.step]
    if not rows:
        ok, detail = False, f'no downtime analysis for step {args.step}'
    else:
        ok, detail = judge_outage(rows[-1], args.probe, args.none, args.at_most)
    name = f'downtime {args.probe}: ' + ('none' if args.none else f'at most {args.at_most:g} s')
    return cmd_add(argparse.Namespace(res=args.res, phase=args.phase, name=name, rc=0 if ok else 1,
                                      level='must', detail=detail))


def cmd_summary(args):
    checks = load_jsonl(os.path.join(args.res, 'checks.jsonl'))
    downtime = load_jsonl(os.path.join(args.res, 'downtime.jsonl'))
    facts = {}
    facts_path = os.path.join(args.res, 'facts.json')
    if os.path.exists(facts_path):
        with open(facts_path, encoding='utf-8') as handle:
            facts = json.load(handle)
    failed = [c for c in checks if c['level'] == 'must' and c['ok'] is False]
    summary = {'run_url': args.run_url, 'checks_total': len(checks),
               'checks_passed': sum(1 for c in checks if c['ok'] is True),
               'checks_failed': len(failed), 'checks_info': sum(1 for c in checks if c['ok'] is None),
               'failed': [{'phase': c['phase'], 'name': c['name'], 'detail': c['detail'][:500]} for c in failed],
               'downtime': [{'step': d['step'], 'step_duration_s': d['step_duration_s'],
                             'max_outage_s': {k: (v['max_outage_s'] if v['measured'] else None)
                                              for k, v in d['probes'].items()},
                             'mqtt_steady_max_disconnected_s': d['mqtt_steady_client']['max_disconnected_s']}
                            for d in downtime],
               'facts': facts}
    with open(os.path.join(args.res, 'summary.json'), 'w', encoding='utf-8') as out:
        json.dump(summary, out, indent=2, ensure_ascii=False)
    lines = ['# Update path run: summary', '', f'Run: {args.run_url}', '',
             f'Checks: {summary["checks_passed"]} passed, {summary["checks_failed"]} failed, '
             f'{summary["checks_info"]} informational', '', '## Downtime per step (seconds; - = no outage measured)', '',
             '| step | step run time | MQTT connect | MQTT steady client | EMQX dashboard | Nextcloud status.php | '
             'Collabora discovery | Apporo entrance | main Cockpit |', '|---|---|---|---|---|---|---|---|---|']

    def fmt(value):
        if value is None:
            return 'not measured'
        return '-' if value == 0 else f'{value:.1f}'

    for d in summary['downtime']:
        m = d['max_outage_s']
        lines.append(f'| {d["step"]} | {d["step_duration_s"]:.0f} | {fmt(m.get("mqtt-connect"))} | '
                     f'{fmt(d["mqtt_steady_max_disconnected_s"])} | {fmt(m.get("emqx-dashboard"))} | '
                     f'{fmt(m.get("nextcloud-status"))} | {fmt(m.get("collabora-discovery"))} | '
                     f'{fmt(m.get("apporo-entrance"))} | {fmt(m.get("cockpit-main"))} |')
    lines += ['', '## Checks', '', '| phase | check | result |', '|---|---|---|']
    for c in checks:
        result = 'info' if c['ok'] is None else ('pass' if c['ok'] else 'FAIL')
        first = c['detail'].strip().splitlines()[0][:160].replace('|', '/') if c['detail'].strip() else ''
        lines.append(f'| {c["phase"]} | {c["name"]} | {result}{": " + first if first else ""} |')
    text = '\n'.join(lines) + '\n'
    with open(os.path.join(args.res, 'summary.md'), 'w', encoding='utf-8') as out:
        out.write(text)
    if args.step_summary:
        with open(args.step_summary, 'a', encoding='utf-8') as out:
            out.write(text)
    print(text)
    return 1 if failed or not checks else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--res', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('add')
    p.add_argument('--phase', required=True)
    p.add_argument('--name', required=True)
    p.add_argument('--rc', type=int, default=0)
    p.add_argument('--level', choices=('must', 'info'), default='must')
    p.add_argument('--detail', default='')
    p = sub.add_parser('gate')
    p.add_argument('--phase', required=True)
    p = sub.add_parser('marker')
    p.add_argument('--step', required=True)
    p.add_argument('--event', choices=('start', 'end'), required=True)
    p = sub.add_parser('downtime')
    p.add_argument('--step', required=True)
    p.add_argument('--settle', type=float, default=20.0)
    p = sub.add_parser('expect')
    p.add_argument('--phase', required=True)
    p.add_argument('--step', required=True)
    p.add_argument('--probe', required=True,
                   choices=PROBES + ('mqtt-steady',))
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--none', action='store_true')
    group.add_argument('--at-most', type=float)
    p = sub.add_parser('summary')
    p.add_argument('--run-url', default='')
    p.add_argument('--step-summary', default='')
    args = parser.parse_args(argv)
    return {'add': cmd_add, 'gate': cmd_gate, 'marker': cmd_marker, 'downtime': cmd_downtime,
            'expect': cmd_expect, 'summary': cmd_summary}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
