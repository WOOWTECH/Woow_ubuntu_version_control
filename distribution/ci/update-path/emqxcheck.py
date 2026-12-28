#!/usr/bin/env python3
"""EMQX checks of the update-path CI run (Python stdlib only; CI only).

  badlogins --res R (--step S [--settle N] | --all) [--json OUT]
      the bad-login probe (mqttlite.py badprobe: the right user with a wrong password, no credentials, an unknown
      user) inside one step window or over the whole file: counts per kind and result. Exit 1 when a bad login was
      accepted, or when the window has no refused attempt at all (then the broker's authentication never answered
      and nothing was measured).
  gate --journal F [--expect N | --at-least N] [--json OUT]
      the start gate's lines (config/listener-gate.sh of the EMQX package) in a journal extract (journalctl -o
      short-unix): every gate start must end with "authentication and authorization are ready: opened ...", none may
      say ERROR, and with --expect exactly N (with --at-least N or more) gate starts. Exit 1 otherwise.
  hooks --answer F [--json OUT]
      the answer of the broker to HOOKS_EVAL (run.sh): the authenticate hook of emqx_authn_chains and the authorize
      hook of emqx_authz are in place, their deny hooks are gone, an authenticator exists, the gate marked the
      listeners opened, boot_modules is back to EMQX's default, and tcp:default runs. Exit 1 otherwise.
  pwcount --secret NAME=FILE... [--since EPOCH] [--until EPOCH] [--container NAME] [--expect-found NAME]
          [--json OUT]
      how often each secret value appears in the journal from --since to --until (every journal, read with sudo: CI
      only) and in the container's log. Only counts are printed; the values never leave this process. Exit 1 when any
      count is above 0. With --expect-found NAME (a positive control, e.g. the window in which the reproduction job's
      control broker logs the password): exit 0 only when the count of NAME over all sources is above 0.
  gaps --res R --steps S1,S2 [--json OUT]
      the client gap of each step window (one broker restart each): the MQTT connect probe's longest outage and the
      steady client's longest disconnection, from downtime.jsonl (information only, exit 0).
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('update_path_results', os.path.join(HERE, 'results.py'))
results = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(results)

GATE_WAIT = 'listener-gate: waiting until authentication and authorization of '
GATE_OPEN = 'listener-gate: authentication and authorization are ready: opened the MQTT listeners of '
GATE_ERROR = 'listener-gate: ERROR'
GATE_NO_AUTHN = 'listener-gate: no MQTT authenticator is configured'
OPEN_RE = re.compile(r'opened the MQTT listeners of \S+ ([0-9.]+) s after the start: (.*)$')
HOOKS_RE = re.compile(r'\{woow_hooks,(true|false),(true|false),(true|false),(true|false),(true|false),'
                      r'(undefined|\{ok,[^{}]*\}),(opened|false),\[([^\]]*)\]\}')


def emit(report, path):
    text = json.dumps(report, indent=1, sort_keys=True)
    if path:
        with open(path, 'w', encoding='utf-8') as out:
            out.write(text + '\n')
    print(text)


# ---- bad logins ----------------------------------------------------------------------------------------------
def badlogin_report(rows, start=None, end=None):
    inside = [r for r in rows if (start is None or r['t'] >= start) and (end is None or r['t'] <= end)]
    kinds = {}
    for row in inside:
        entry = kinds.setdefault(row.get('kind', '?'), {'attempts': 0, 'accepted': 0, 'refused': 0, 'error': 0,
                                                       'codes': {}})
        entry['attempts'] += 1
        result = row.get('result', 'error')
        entry[result if result in ('accepted', 'refused') else 'error'] += 1
        if row.get('code') is not None:
            code = str(row['code'])
            entry['codes'][code] = entry['codes'].get(code, 0) + 1
    accepted = [r for r in inside if r.get('result') == 'accepted']
    report = {'attempts': len(inside), 'accepted': len(accepted), 'refused': sum(k['refused'] for k in kinds.values()),
              'errors': sum(k['error'] for k in kinds.values()), 'kinds': kinds,
              'first_accepted': [{'t': r['t'], 'kind': r.get('kind')} for r in accepted[:5]]}
    report['ok'] = report['accepted'] == 0 and report['refused'] > 0
    return report


def cmd_badlogins(args):
    rows = results.load_jsonl(os.path.join(args.res, 'probe-mqtt-badlogin.jsonl'))
    start = end = None
    if not args.all:
        start, end = results.window(args.res, args.step)
        if start is None or end is None:
            emit({'ok': False, 'why': f'no start/end markers for step {args.step}'}, args.json)
            return 1
        end += args.settle
    report = badlogin_report(rows, start, end)
    report['window'] = 'whole run' if args.all else f'step {args.step} (+{args.settle:g} s)'
    emit(report, args.json)
    return 0 if report['ok'] else 1


# ---- the start gate --------------------------------------------------------------------------------------------
def gate_report(lines, expect=None, at_least=None):
    waits = opens = errors = no_authn = 0
    open_times, last_listeners, error_lines = [], [], []
    for line in lines:
        if GATE_WAIT in line:
            waits += 1
        elif GATE_OPEN in line:
            opens += 1
            match = OPEN_RE.search(line)
            if match:
                open_times.append(float(match.group(1)))
                last_listeners = match.group(2).split()
        elif GATE_ERROR in line:
            errors += 1
            error_lines.append(line.split('listener-gate: ', 1)[-1][:300])
        elif GATE_NO_AUTHN in line:
            no_authn += 1
    report = {'gate_starts': waits, 'opened': opens, 'errors': errors, 'no_authenticator_lines': no_authn,
              'open_after_s': open_times, 'listeners_opened_last': last_listeners, 'error_lines': error_lines[:5]}
    ok = opens >= 1 and opens == waits and errors == 0 and 'tcp:default' in last_listeners
    if expect is not None:
        ok = ok and opens == expect
        report['expected_gate_starts'] = expect
    if at_least is not None:
        ok = ok and opens >= at_least
        report['expected_gate_starts_at_least'] = at_least
    report['ok'] = ok
    return report


def cmd_gate(args):
    with open(args.journal, encoding='utf-8', errors='replace') as handle:
        lines = handle.read().splitlines()
    report = gate_report(lines, args.expect, args.at_least)
    emit(report, args.json)
    return 0 if report['ok'] else 1


# ---- the hooks after the open ----------------------------------------------------------------------------------
def hooks_report(text):
    flat = re.sub(r'\s+', '', text)
    match = HOOKS_RE.search(flat)
    if not match:
        return {'ok': False, 'why': 'no woow_hooks answer', 'answer': flat[-300:]}
    authn, authn_deny, authz, authz_deny, authenticators, boot, mark, running = match.groups()
    listeners = [item.strip("'") for item in running.split(',') if item]
    report = {'authenticate_hook': authn == 'true', 'authenticate_deny_hook': authn_deny == 'true',
              'authorize_hook': authz == 'true', 'authorize_deny_hook': authz_deny == 'true',
              'authenticator_configured': authenticators == 'true', 'boot_modules': boot,
              'gate_mark': mark, 'running_listeners': listeners}
    report['ok'] = (report['authenticate_hook'] and not report['authenticate_deny_hook'] and report['authorize_hook']
                    and not report['authorize_deny_hook'] and report['authenticator_configured']
                    and boot == 'undefined' and mark == 'opened' and 'tcp:default' in listeners)
    return report


def cmd_hooks(args):
    with open(args.answer, encoding='utf-8', errors='replace') as handle:
        report = hooks_report(handle.read())
    emit(report, args.json)
    return 0 if report['ok'] else 1


# ---- secrets in the logs (counts only) -------------------------------------------------------------------------
def count_in(text, value):
    return sum(1 for line in text.splitlines() if value in line)


def cmd_pwcount(args):
    secrets = []
    for item in args.secret:
        name, _, path = item.partition('=')
        with open(path, encoding='utf-8') as handle:
            value = handle.read().strip('\r\n')
        if len(value) >= 8:  # a short value would match by chance; the generated ones are 24 characters or more
            secrets.append((name, value))
    journal_cmd = ['sudo', '-n', 'journalctl', '--no-pager', '-o', 'cat']
    if args.since:
        journal_cmd += ['--since', '@' + args.since]
    if args.until:
        journal_cmd += ['--until', '@' + args.until]
    sources = {'journal': subprocess.run(journal_cmd, capture_output=True, text=True, errors='replace').stdout}
    if args.container:
        proc = subprocess.run(['podman', 'logs', args.container], capture_output=True, text=True, errors='replace')
        sources['container_log'] = proc.stdout + proc.stderr
    report = pw_report(secrets, len(args.secret), sources, args.expect_found or None)
    report.update({'since': args.since or 'whole journal', 'until': args.until or None,
                   'container': args.container or None})
    emit(report, args.json)
    return 0 if report['ok'] else 1


def pw_report(secrets, wanted, sources, expect_found=None):
    """Counts per source and secret (lines that hold the value). Without expect_found: ok when every count is 0;
    with it: ok when that secret was found at least once (a positive control that the count can see a leak)."""
    counts = {src: {name: count_in(text, value) for name, value in secrets} for src, text in sources.items()}
    report = {'secrets': len(secrets), 'journal_lines_read': len(sources.get('journal', '').splitlines()),
              'counts': counts, 'expect_found': expect_found}
    usable = len(secrets) == wanted and report['journal_lines_read'] > 0
    if expect_found:
        report['found'] = sum(per.get(expect_found, 0) for per in counts.values())
        report['ok'] = usable and expect_found in dict(secrets) and report['found'] > 0
    else:
        report['ok'] = usable and all(n == 0 for per in counts.values() for n in per.values())
    return report


# ---- client gap per restart --------------------------------------------------------------------------------------
def gaps_report(rows, steps):
    out = []
    for step in steps:
        row = next((d for d in reversed(rows) if d.get('step') == step), None)
        if row is None:
            out.append({'step': step, 'measured': False})
            continue
        connect = row['probes'].get('mqtt-connect', {})
        out.append({'step': step, 'measured': bool(connect.get('measured')),
                    'connect_outage_s': connect.get('max_outage_s'),
                    'steady_disconnected_s': row['mqtt_steady_client']['max_disconnected_s'],
                    'steady_reconnects': row['mqtt_steady_client']['reconnects'],
                    'dashboard_outage_s': row['probes'].get('emqx-dashboard', {}).get('max_outage_s')})
    return {'restarts': out}


def cmd_gaps(args):
    rows = results.load_jsonl(os.path.join(args.res, 'downtime.jsonl'))
    emit(gaps_report(rows, [s for s in args.steps.split(',') if s]), args.json)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('badlogins')
    p.add_argument('--res', required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--step')
    group.add_argument('--all', action='store_true')
    p.add_argument('--settle', type=float, default=20.0)
    p.add_argument('--json')
    p = sub.add_parser('gate')
    p.add_argument('--journal', required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument('--expect', type=int)
    group.add_argument('--at-least', type=int)
    p.add_argument('--json')
    p = sub.add_parser('hooks')
    p.add_argument('--answer', required=True)
    p.add_argument('--json')
    p = sub.add_parser('pwcount')
    p.add_argument('--secret', action='append', required=True, help='NAME=FILE')
    p.add_argument('--since', default='')
    p.add_argument('--until', default='')
    p.add_argument('--container', default='')
    p.add_argument('--expect-found', default='', metavar='NAME')
    p.add_argument('--json')
    p = sub.add_parser('gaps')
    p.add_argument('--res', required=True)
    p.add_argument('--steps', required=True)
    p.add_argument('--json')
    args = parser.parse_args(argv)
    return {'badlogins': cmd_badlogins, 'gate': cmd_gate, 'hooks': cmd_hooks, 'pwcount': cmd_pwcount,
            'gaps': cmd_gaps}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
