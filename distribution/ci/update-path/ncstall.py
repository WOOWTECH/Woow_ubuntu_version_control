#!/usr/bin/env python3
"""What the Nextcloud app did around install.sh's restart of nextcloud-office and nextcloud-gateway (update-path CI).

  ncstall.py log-since --since EPOCH
        stdin: Nextcloud's log (one JSON entry per line); stdout: the entries logged at or after EPOCH (whole
        seconds). Lines without a readable time are dropped and counted on stderr.
  ncstall.py window --res DIR --step STEP [--settle S] [--log FILE] [--json OUT]
        one summary of a step window, from its start marker to S seconds after its end marker: the status.php outage
        through the gateway (probe-nextcloud-status.jsonl), the probes inside the app container (ncprobe-<mode>.jsonl,
        written by ncprobe.php) and Nextcloud's own log entries of that window. The first line is the headline.
  ncstall.py record --res DIR --run N --direction D --commit C --rc RC [--again RC] --log F [--again-log F]
                    --start T [--aardvark-before P] [--aardvark-after P]
        appends one install.sh run of the measurement job to DIR/measure-runs.jsonl
  ncstall.py runs --res DIR --count N [--settle S] [--json OUT]
        the measurement job: one line per install.sh run (window markers ncrun<N>), then the totals

A probe attempt is bad when it failed or took longer than SLOW_MS. Messages from Nextcloud's log are shortened and
anything that looks like a token is replaced before they are printed or stored. Analysis only: nothing on the
machine changes. CI only.
"""
import argparse
import datetime
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_SPEC = importlib.util.spec_from_file_location('update_path_results', os.path.join(HERE, 'results.py'))
results = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(results)

SLOW_MS = 1000
STALL_S = 10.0
MODES = (('name', 'connect by name (lookup, TCP, first answer)'), ('ip', 'connect by address (no lookup)'),
         ('lookup', 'A-record lookup only'))
SERVICES = ('db', 'redis')
LEVELS = {0: 'debug', 1: 'info', 2: 'warning', 3: 'error', 4: 'fatal'}
RESTARTED = ('nextcloud-office.service', 'nextcloud-gateway.service')
ACCESS_TOKEN = re.compile(r'(access_token(?:_ttl)?=)[^&"\s]+')
LONG_VALUE = re.compile(r'[A-Za-z0-9+/=_-]{20,}')


def clean(text, limit=300):
    """Shortened, with access tokens and long values that hold digits (tokens, hashes, ids) replaced."""
    text = ACCESS_TOKEN.sub(r'\1<redacted>', str(text))
    text = LONG_VALUE.sub(lambda m: '<long value>' if sum(c.isdigit() for c in m.group(0)) >= 3 else m.group(0), text)
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


def entry_time(entry):
    """Epoch seconds of a Nextcloud log entry, or None."""
    raw = entry.get('time') if isinstance(entry, dict) else None
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.datetime.fromisoformat(raw.strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.timestamp()


def read_entries(path):
    entries = []
    for row in results.load_jsonl(path):
        if isinstance(row, dict) and entry_time(row) is not None:
            entries.append(row)
    return entries


def describe(entry):
    """One line for a log entry: level, app, message and the exception chain."""
    level = LEVELS.get(entry.get('level'), str(entry.get('level')))
    text = f'{level} [{entry.get("app") or "-"}] {entry.get("message") or ""}'
    exception, chain = entry.get('exception'), []
    while isinstance(exception, dict) and len(chain) < 3:
        name = exception.get('Exception') or ''
        message = exception.get('Message') or ''
        chain.append(f'{name}: {message}' if message else name)
        exception = exception.get('Previous')
    if chain:
        text += ' <- ' + ' <- '.join(c for c in chain if c)
    return clean(text)


def probe_report(rows, start, end):
    inside = sorted((r for r in rows if start <= r.get('t', 0) <= end), key=lambda r: r['t'])
    bad = [r for r in inside if not r.get('ok') or r.get('ms', 0) > SLOW_MS]
    report = {'attempts': len(inside), 'bad': len(bad), 'failed': sum(1 for r in inside if not r.get('ok')),
              'longest_ms': max((r.get('ms', 0) for r in inside), default=0)}
    if bad:
        report['first_bad_s'] = round(bad[0]['t'] - start, 2)
        report['last_bad_end_s'] = round(max(r['t'] + r.get('ms', 0) / 1000 for r in bad) - start, 2)
        errors = {}
        for row in bad:
            key = row.get('err') or 'slow'
            errors[key] = errors.get(key, 0) + 1
        report['errors'] = errors
    return report


def log_report(entries, start, end):
    inside = [e for e in entries if start - 1 <= entry_time(e) <= end + 1]
    levels, messages = {}, {}
    for entry in inside:
        name = LEVELS.get(entry.get('level'), str(entry.get('level')))
        levels[name] = levels.get(name, 0) + 1
        if isinstance(entry.get('level'), int) and entry['level'] >= 2:
            text = describe(entry)
            messages[text] = messages.get(text, 0) + 1
    top = sorted(messages.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
    return {'entries': len(inside), 'levels': levels, 'warnings_or_worse': sum(messages.values()),
            'messages': [{'count': count, 'text': text} for text, count in top]}


def analyse(res, start, end, log_path):
    status = results.outages(results.load_jsonl(os.path.join(res, 'probe-nextcloud-status.jsonl')), start, end)
    probes = {}
    for mode, _ in MODES:
        rows = results.load_jsonl(os.path.join(res, f'ncprobe-{mode}.jsonl'))
        for service in SERVICES:
            probes[f'{mode}-{service}'] = probe_report([r for r in rows if r.get('probe') == f'{mode}-{service}'],
                                                       start, end)
    log = log_report(read_entries(log_path), start, end) if log_path else None
    longest = status['max_outage_s'] if status['measured'] else None
    first_fail = round(status['outages'][0]['first_fail'] - start, 2) if status['outages'] else None
    return {'start': start, 'end': end, 'status': {'measured': status['measured'], 'longest_outage_s': longest,
                                                   'failed_attempts': status['failed_attempts'],
                                                   'attempts': status['attempts'], 'first_failure_s': first_fail},
            'probes': probes, 'log': log}


def headline(report):
    status = report['status']
    stall = 'not measured' if status['longest_outage_s'] is None else f'{status["longest_outage_s"]:.1f} s'
    parts = [f'status.php through the gateway: longest outage {stall}']
    for mode, label in MODES:
        bad = sum(report['probes'][f'{mode}-{s}']['bad'] for s in SERVICES)
        attempts = sum(report['probes'][f'{mode}-{s}']['attempts'] for s in SERVICES)
        parts.append(f'{label}: {"no samples" if not attempts else f"{bad} bad of {attempts}"}')
    if report['log'] is not None:
        parts.append(f'Nextcloud log: {report["log"]["warnings_or_worse"]} warning(s) or worse')
    return '; '.join(parts)


def details(report):
    lines = []
    status = report['status']
    if status['first_failure_s'] is not None:
        lines.append(f'status.php through the gateway: {status["failed_attempts"]} of {status["attempts"]} attempts '
                     f'failed, the first at +{status["first_failure_s"]} s')
    for mode, label in MODES:
        parts = []
        for service in SERVICES:
            rep = report['probes'][f'{mode}-{service}']
            if not rep['attempts']:
                parts.append(f'{service}: no samples')
                continue
            text = f'{service}: {rep["attempts"]} attempts, {rep["bad"]} bad, longest {rep["longest_ms"] / 1000:.2f} s'
            if rep['bad']:
                text += (f' (bad from +{rep["first_bad_s"]} s to +{rep["last_bad_end_s"]} s; '
                         + ', '.join(f'{k} x{v}' for k, v in sorted(rep['errors'].items())) + ')')
            parts.append(text)
        lines.append(f'{label}: ' + '; '.join(parts))
    if report['log'] is not None:
        log = report['log']
        lines.append(f'Nextcloud log: {log["entries"]} entries in the window ('
                     + (', '.join(f'{k} {v}' for k, v in sorted(log['levels'].items())) or 'none') + ')')
        lines.extend(f'  {m["count"]}x {m["text"]}' for m in log['messages'])
    return lines


def cmd_log_since(args):
    kept = dropped = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            dropped += 1
            continue
        when = entry_time(entry)
        if when is None:
            dropped += 1
        elif when >= args.since - 1:
            sys.stdout.write(line + '\n')
            kept += 1
    print(f'{kept} log entries since then, {dropped} line(s) without a readable time', file=sys.stderr)
    return 0


def cmd_window(args):
    start, end = results.window(args.res, args.step)
    if start is None or end is None:
        print(f'step {args.step}: no start/end markers')
        return 1
    report = analyse(args.res, start, end + args.settle, args.log)
    report['step'] = args.step
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as out:
            json.dump(report, out, indent=1, ensure_ascii=False)
    print(headline(report))
    for line in details(report):
        print(line)
    return 0


def cmd_record(args):
    def tail(path):
        if not path:
            return [], ''
        try:
            with open(path, encoding='utf-8', errors='replace') as handle:
                lines = [l.rstrip() for l in handle if l.strip()]
        except OSError:
            return [], ''
        return lines, (clean(lines[-1], 200) if lines else '')

    lines, last = tail(args.log)
    restarted = []
    for line in lines:
        if line.startswith('install.sh: restarting (changed): '):
            restarted = line.split(': ', 2)[2].split()
    final_lines, final_last = tail(args.again_log) if args.again is not None else (lines, last)
    row = {'run': args.run, 'direction': args.direction, 'commit': args.commit, 'rc': args.rc, 'again': args.again,
           'restarted': restarted, 'last_line': last if args.rc != 0 else '',
           'again_last_line': final_last if args.again is not None else '',
           'healthy': any('is installed and healthy' in l for l in final_lines[-5:]),
           'aardvark_before': args.aardvark_before, 'aardvark_after': args.aardvark_after, 'start': args.start}
    with open(os.path.join(args.res, 'measure-runs.jsonl'), 'a', encoding='utf-8') as out:
        out.write(json.dumps(row) + '\n')
    print(json.dumps(row))
    return 0


def cmd_runs(args):
    records = {r['run']: r for r in results.load_jsonl(os.path.join(args.res, 'measure-runs.jsonl'))}
    per_run, lines = [], []
    for n in range(1, args.count + 1):
        record = records.get(n)
        start, end = results.window(args.res, f'ncrun{n}')
        if record is None or start is None or end is None:
            lines.append(f'run {n}: no record')
            continue
        report = analyse(args.res, start, end + args.settle,
                         os.path.join(args.res, f'measure-run{n}-nextcloud-log.jsonl'))
        sample = all(u in record['restarted'] for u in RESTARTED)
        item = {'run': n, 'direction': record['direction'], 'commit': record['commit'], 'rc': record['rc'],
                'again': record['again'], 'healthy': record['healthy'], 'sample': sample,
                'longest_outage_s': report['status']['longest_outage_s'],
                'bad': {mode: sum(report['probes'][f'{mode}-{s}']['bad'] for s in SERVICES) for mode, _ in MODES},
                'longest_ms': {mode: max(report['probes'][f'{mode}-{s}']['longest_ms'] for s in SERVICES)
                               for mode, _ in MODES},
                'log_warnings_or_worse': report['log']['warnings_or_worse'],
                'log_messages': report['log']['messages'][:3],
                'aardvark_changed': record.get('aardvark_before') != record.get('aardvark_after'),
                'last_line': record['last_line'], 'again_last_line': record['again_last_line']}
        per_run.append(item)
        outage = 'not measured' if item['longest_outage_s'] is None else f'{item["longest_outage_s"]:.1f} s'
        text = (f'run {n} {record["direction"]:7s} ({record["commit"][:12]}): exit {record["rc"]}'
                + (f', run again: exit {record["again"]}' if record['again'] is not None else '')
                + ('' if sample else ' (restarted ' + (' '.join(record['restarted']) or 'nothing') + ': not a sample)')
                + f'; status.php outage {outage}; bad by name {item["bad"]["name"]} (longest '
                f'{item["longest_ms"]["name"] / 1000:.1f} s), by address {item["bad"]["ip"]}, A lookup '
                f'{item["bad"]["lookup"]}; log warnings {item["log_warnings_or_worse"]}'
                + ('; aardvark-dns pid changed' if item['aardvark_changed'] else ''))
        if record['rc'] != 0:
            text += f'; last line: {record["last_line"] or "<none>"}'
        lines.append(text)
        lines.extend(f'    {m["count"]}x {m["text"]}' for m in item['log_messages'])
    stopped = [i for i in per_run if i['rc'] != 0]
    totals = {
        'runs': len(per_run), 'samples': sum(1 for i in per_run if i['sample']), 'stopped': len(stopped),
        'stopped_forward': sum(1 for i in stopped if i['direction'] == 'forward'),
        'stopped_back': sum(1 for i in stopped if i['direction'] == 'back'),
        'forward': sum(1 for i in per_run if i['direction'] == 'forward'),
        'back': sum(1 for i in per_run if i['direction'] == 'back'),
        'recovered': sum(1 for i in stopped if i['again'] == 0 and i['healthy']),
        'outages_s': [i['longest_outage_s'] for i in per_run],
        'stalls_over_10s': sum(1 for i in per_run if (i['longest_outage_s'] or 0) > STALL_S),
        'runs_bad_by_name': sum(1 for i in per_run if i['bad']['name']),
        'runs_bad_by_address': sum(1 for i in per_run if i['bad']['ip']),
        'runs_bad_lookup': sum(1 for i in per_run if i['bad']['lookup']),
        'per_run': per_run,
    }
    head = (f'install.sh stopped in {totals["stopped"]} of {totals["runs"]} runs (forward {totals["stopped_forward"]} '
            f'of {totals["forward"]}, back {totals["stopped_back"]} of {totals["back"]}); run again healthy in '
            f'{totals["recovered"]} of {totals["stopped"]}; status.php outage over {STALL_S:g} s in '
            f'{totals["stalls_over_10s"]} of {totals["runs"]}; bad connects by name in {totals["runs_bad_by_name"]} '
            f'runs, by address in {totals["runs_bad_by_address"]}, A lookups in {totals["runs_bad_lookup"]}')
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as out:
            json.dump(totals, out, indent=1, ensure_ascii=False)
    print(head)
    print('longest status.php outage per run (s): ' + ', '.join(
        'n/a' if o is None else f'{o:.1f}' for o in totals['outages_s']))
    for line in lines:
        print(line)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('log-since')
    p.add_argument('--since', type=float, required=True)
    p = sub.add_parser('window')
    p.add_argument('--res', required=True)
    p.add_argument('--step', required=True)
    p.add_argument('--settle', type=float, default=20.0)
    p.add_argument('--log')
    p.add_argument('--json')
    p = sub.add_parser('record')
    p.add_argument('--res', required=True)
    p.add_argument('--run', type=int, required=True)
    p.add_argument('--direction', required=True)
    p.add_argument('--commit', required=True)
    p.add_argument('--rc', type=int, required=True)
    p.add_argument('--again', type=int)
    p.add_argument('--log', required=True)
    p.add_argument('--again-log')
    p.add_argument('--start', type=float, required=True)
    p.add_argument('--aardvark-before', default='')
    p.add_argument('--aardvark-after', default='')
    p = sub.add_parser('runs')
    p.add_argument('--res', required=True)
    p.add_argument('--count', type=int, required=True)
    p.add_argument('--settle', type=float, default=20.0)
    p.add_argument('--json')
    args = parser.parse_args(argv)
    return {'log-since': cmd_log_since, 'window': cmd_window, 'record': cmd_record, 'runs': cmd_runs}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
