#!/usr/bin/env python3
"""One table over every sample of an update-path run (Python stdlib only).

  aggregate.py <artifacts dir> [--out DIR] [--step-summary FILE] [--min-samples N]

<artifacts dir> holds the run's artifacts, one directory each (actions/download-artifact without a name):
update-path-results-<n> (one whole update path each), repro-emqx-password-log and candidates. Writes aggregate.json
and aggregate.md to --out, appends the table to --step-summary, prints it. Exit 0 when at least --min-samples (5)
samples passed every check, the reproduction job's results are there and passed (its positive control included: the
password count of the samples counted the control broker's leak above 0), and, over every sample and the
reproduction job: no install.sh of step 3 stopped without a message, the bridge's MAC address never changed in step 3
and was fixed afterwards, no bad login was accepted, no password was found in a journal or container log, and every
start gate opened without an error. A missing reproduction artifact fails the run.
"""
import argparse
import glob
import json
import os
import sys


def load(path, default=None):
    try:
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def load_jsonl(path):
    rows = []
    try:
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def downtime_of(rows, step):
    row = next((d for d in reversed(rows) if d.get('step') == step), None)
    if row is None:
        return None
    probes = row['probes']

    def worst(name):
        rep = probes.get(name, {})
        return rep.get('max_outage_s') if rep.get('measured') else None

    return {'run_s': row['step_duration_s'], 'mqtt_connect': worst('mqtt-connect'),
            'mqtt_steady': row['mqtt_steady_client']['max_disconnected_s'], 'dashboard': worst('emqx-dashboard'),
            'status_php': worst('nextcloud-status'), 'collabora': worst('collabora-discovery'),
            'apporo': worst('apporo-entrance'), 'cockpit': worst('cockpit-main')}


def kernel_of(path):
    try:
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                if line.startswith('kernel: '):
                    return line.split(': ', 1)[1].strip()
    except OSError:
        pass
    return None


def pw_total(report):
    if not report:
        return None
    return sum(n for per in report.get('counts', {}).values() for n in per.values())


def sample_row(name, path):
    summary = load(os.path.join(path, 'summary.json'), {}) or {}
    downtime = load_jsonl(os.path.join(path, 'downtime.jsonl'))
    nc = load(os.path.join(path, 'nc-step3.json'))
    row = {'sample': name, 'kernel': kernel_of(os.path.join(path, 'runner-facts.txt')),
           'checks_passed': summary.get('checks_passed'), 'checks_failed': summary.get('checks_failed'),
           'checks_info': summary.get('checks_info'),
           'failed': [f['phase'] + ': ' + f['name'] for f in summary.get('failed', [])][:8],
           'passed': bool(summary) and summary.get('checks_failed') == 0 and summary.get('checks_total', 0) > 0,
           'candidates_used': load(os.path.join(path, 'candidates-used.json')),
           'step1': downtime_of(downtime, 'step1'), 'step2': downtime_of(downtime, 'step2'),
           'settings_save': downtime_of(downtime, 'settings-save'), 'step3': downtime_of(downtime, 'step3'),
           'nc_step3': nc}
    gates = [load(os.path.join(path, f'emqx-gate-{s}.json')) for s in ('step2', 'settings-save')]
    row['reached_step2'] = gates[0] is not None
    row['gate'] = {'opened': sum((g or {}).get('opened', 0) for g in gates),
                   'starts': sum((g or {}).get('gate_starts', 0) for g in gates),
                   'errors': sum((g or {}).get('errors', 0) for g in gates),
                   'ok': all(g is None or g.get('ok') for g in gates) and gates[0] is not None,
                   'open_after_s': [t for g in gates for t in (g or {}).get('open_after_s', [])]}
    hooks = load(os.path.join(path, 'emqx-hooks-step2.json'))
    row['hooks_ok'] = None if hooks is None else bool(hooks.get('ok'))
    pws = [load(os.path.join(path, f'emqx-pw-{s}.json')) for s in ('step2', 'settings-save', 'final')]
    row['passwords_found'] = sum(pw_total(p) for p in pws if p is not None)
    row['password_reports'] = sum(1 for p in pws if p is not None)
    bad = load(os.path.join(path, 'emqx-badlogins-all.json'))
    row['bad_logins'] = None if bad is None else {'attempts': bad.get('attempts'), 'accepted': bad.get('accepted'),
                                                  'refused': bad.get('refused')}
    return row


def repro_row(path):
    summary = load(os.path.join(path, 'summary.json'), {}) or {}
    gate = load(os.path.join(path, 'emqx-gate-repro.json'))
    pw = load(os.path.join(path, 'emqx-pw-repro.json'))
    control = load(os.path.join(path, 'emqx-pw-control.json'))
    bad = load(os.path.join(path, 'emqx-badlogins-repro.json'))
    gaps = load(os.path.join(path, 'emqx-gaps-repro.json'), {}) or {}
    return {'checks_passed': summary.get('checks_passed'), 'checks_failed': summary.get('checks_failed'),
            'passed': bool(summary) and summary.get('checks_failed') == 0 and summary.get('checks_total', 0) > 0,
            'failed': [f['phase'] + ': ' + f['name'] for f in summary.get('failed', [])][:8],
            'gate': gate, 'passwords_found': pw_total(pw), 'pw_report_present': pw is not None,
            # positive control: the same count over the control broker's restarts (937ab4b1 logs the password)
            'pw_control_found': None if control is None else control.get('found'),
            'pw_control_ok': None if control is None else bool(control.get('ok')),
            'bad_logins': None if bad is None else {'attempts': bad.get('attempts'), 'accepted': bad.get('accepted'),
                                                    'refused': bad.get('refused')},
            'restarts': gaps.get('restarts', []), 'facts': summary.get('facts', {})}


def fmt(value, unit=''):
    if value is None:
        return 'n/a'
    if isinstance(value, float):
        return '-' if value == 0 else f'{value:.2f}{unit}'
    return str(value)


def build(root, min_samples):
    samples = []
    for path in sorted(glob.glob(os.path.join(root, 'update-path-results-*')),
                       key=lambda p: int(p.rsplit('-', 1)[-1]) if p.rsplit('-', 1)[-1].isdigit() else 0):
        samples.append(sample_row(os.path.basename(path).rsplit('-', 1)[-1], path))
    repro_dir = os.path.join(root, 'repro-emqx-password-log')
    repro = repro_row(repro_dir) if os.path.isdir(repro_dir) else None
    candidates = load(os.path.join(root, 'candidates', 'candidates.json'))
    step3 = [s for s in samples if s['nc_step3']]
    totals = {
        'samples': len(samples), 'samples_passed': sum(1 for s in samples if s['passed']),
        'step3_samples': len(step3),
        'install_stops': sum(1 for s in step3 if s['nc_step3'].get('install_rc') != 0),
        'silent_stops': sum(1 for s in step3 if s['nc_step3'].get('silent_stop')),
        'bridge_mac_changes': sum(len((s['nc_step3'].get('bridge') or {}).get('changes', [])) for s in step3),
        'bridge_not_kept': sum(1 for s in step3 if not (s['nc_step3'].get('bridge') or {}).get('ok')),
        'not_pinned_after': sum(1 for s in step3 if s['nc_step3'].get('assign_type_after') != '3'),
        'unpinned_would_have_moved': sum(1 for s in step3
                                         if (s['nc_step3'].get('bridge') or {}).get('unpinned_would_have_moved')),
        'status_php_outage_s': [(s['step3'] or {}).get('status_php') for s in step3],
        'collabora_outage_s': [(s['step3'] or {}).get('collabora') for s in step3],
        'gate_errors': sum(s['gate']['errors'] for s in samples) + ((repro or {}).get('gate') or {}).get('errors', 0),
        # a sample that stopped before step 2 has no gate, hook or password report; a passed one must have all
        'gate_not_ok': sum(1 for s in samples if (s['reached_step2'] or s['passed']) and not s['gate']['ok']) +
        (0 if repro is None or (repro.get('gate') or {}).get('ok') else 1),
        'hooks_not_ok': sum(1 for s in samples if s['hooks_ok'] is False or (s['passed'] and s['hooks_ok'] is None)),
        'passwords_found': sum(s['passwords_found'] for s in samples) + ((repro or {}).get('passwords_found') or 0),
        'password_reports_missing': sum(1 for s in samples if s['passed'] and s['password_reports'] < 3) +
        (0 if repro is None or repro.get('pw_report_present') else 1),
        'bad_logins_accepted': sum((s['bad_logins'] or {}).get('accepted') or 0 for s in samples) +
        (((repro or {}).get('bad_logins') or {}).get('accepted') or 0),
        'bad_login_attempts': sum((s['bad_logins'] or {}).get('attempts') or 0 for s in samples) +
        (((repro or {}).get('bad_logins') or {}).get('attempts') or 0),
        'repro_present': repro is not None,
        'repro_passed': None if repro is None else repro['passed'],
        'repro_pw_control_found': None if repro is None else repro['pw_control_found'],
    }
    # The reproduction job is part of the acceptance: missing results (None) fail like a failed job, and its
    # positive control must have counted the control broker's leak (else a count of 0 in the samples proves nothing).
    ok = (totals['samples_passed'] >= min_samples and totals['silent_stops'] == 0 and totals['bridge_not_kept'] == 0
          and totals['not_pinned_after'] == 0 and totals['gate_errors'] == 0 and totals['gate_not_ok'] == 0
          and totals['passwords_found'] == 0 and totals['password_reports_missing'] == 0
          and totals['bad_logins_accepted'] == 0 and totals['bad_login_attempts'] > 0
          and totals['hooks_not_ok'] == 0 and totals['repro_passed'] is True
          and (totals['repro_pw_control_found'] or 0) > 0 and bool((repro or {}).get('pw_control_ok')))
    return {'ok': ok, 'min_samples': min_samples, 'totals': totals, 'samples': samples, 'repro': repro,
            'candidates': candidates}


def markdown(data):
    t = data['totals']
    lines = ['# Update path with the package candidates: all samples', '']
    cand = data.get('candidates') or {}
    for name in ('emqx', 'nextcloud'):
        entry = cand.get(name)
        if entry:
            lines.append(f'- {name}: {entry["ref"]} = {entry["sha"]} (tree {entry["tree"]}; parents '
                         f'{" + ".join(p[:12] for p in entry["parents"])})')
    lines += ['', f'Result: **{"PASS" if data["ok"] else "FAIL"}**; samples passed {t["samples_passed"]} of '
              f'{t["samples"]} (at least {data["min_samples"]} needed); step 3 measured in {t["step3_samples"]}; '
              f'install.sh stops {t["install_stops"]} (silent {t["silent_stops"]}); bridge MAC changes '
              f'{t["bridge_mac_changes"]}, not kept {t["bridge_not_kept"]}, not fixed afterwards '
              f'{t["not_pinned_after"]}, an unfixed bridge would have moved in {t["unpinned_would_have_moved"]}; gate '
              f'errors {t["gate_errors"]}; passwords found {t["passwords_found"]}; bad logins accepted '
              f'{t["bad_logins_accepted"]} of {t["bad_login_attempts"]}.', '',
              '| sample | checks | kernel | step 2 MQTT / steady / dashboard (s) | settings save MQTT / steady (s) | '
              'gate opens (s after start) | passwords | bad logins accepted / tried | step 3 install.sh | '
              'status.php (s) | Collabora (s) | bridge MAC kept | fixed after | unfixed would move |',
              '|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for s in data['samples']:
        d2, ds, d3, nc = s['step2'] or {}, s['settings_save'] or {}, s['step3'] or {}, s['nc_step3'] or {}
        bridge = nc.get('bridge') or {}
        install = 'n/a' if not nc else (f'exit {nc.get("install_rc")}' +
                                        (f', again {nc.get("again_rc")}' if nc.get('again_rc') is not None else '') +
                                        (' SILENT' if nc.get('silent_stop') else ''))
        bad = s['bad_logins'] or {}
        lines.append(
            f'| {s["sample"]} | {s["checks_passed"]} passed, {s["checks_failed"]} failed | {s["kernel"] or "n/a"} | '
            f'{fmt(d2.get("mqtt_connect"))} / {fmt(d2.get("mqtt_steady"))} / {fmt(d2.get("dashboard"))} | '
            f'{fmt(ds.get("mqtt_connect"))} / {fmt(ds.get("mqtt_steady"))} | '
            f'{s["gate"]["opened"]} of {s["gate"]["starts"]} ({", ".join(f"{x:.1f}" for x in s["gate"]["open_after_s"])})'
            f'{"" if s["gate"]["ok"] else " NOT OK"} | {fmt(s["passwords_found"])} | '
            f'{fmt(bad.get("accepted"))} / {fmt(bad.get("attempts"))} | {install} | {fmt(d3.get("status_php"))} | '
            f'{fmt(d3.get("collabora"))} | {fmt(bridge.get("ok"))} | {nc.get("assign_type_after", "n/a")} | '
            f'{fmt(bridge.get("unpinned_would_have_moved"))} |')
    for s in data['samples']:
        if s['failed']:
            lines.append(f'- sample {s["sample"]} failed: ' + '; '.join(s['failed']))
    r = data.get('repro')
    if not r:
        lines += ['', 'Reproduction job: **no results** (artifact repro-emqx-password-log missing): the run fails.']
    if r:
        lines += ['', f'Reproduction job: {r["checks_passed"]} passed, {r["checks_failed"]} failed; positive control: '
                  f'the password count over the control broker\'s restarts {fmt(r["pw_control_found"])} (must be above '
                  f'0); passwords found after the candidate upgrade {fmt(r["passwords_found"])}; bad logins accepted '
                  f'{fmt((r["bad_logins"] or {}).get("accepted"))} of {fmt((r["bad_logins"] or {}).get("attempts"))}; '
                  f'gate {fmt((r["gate"] or {}).get("opened"))} opens of {fmt((r["gate"] or {}).get("gate_starts"))} '
                  f'starts, errors {fmt((r["gate"] or {}).get("errors"))}.', '',
                  '| restart | MQTT connect gap (s) | steady client disconnected (s) | reconnects |', '|---|---|---|---|']
        for g in r['restarts']:
            lines.append(f'| {g["step"]} | {fmt(g.get("connect_outage_s"))} | {fmt(g.get("steady_disconnected_s"))} | '
                         f'{fmt(g.get("steady_reconnects"))} |')
        for item in r['failed']:
            lines.append(f'- reproduction failed: {item}')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('root')
    parser.add_argument('--out', default='')
    parser.add_argument('--step-summary', default='')
    parser.add_argument('--min-samples', type=int, default=5)
    args = parser.parse_args(argv)
    data = build(args.root, args.min_samples)
    text = markdown(data)
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, 'aggregate.json'), 'w', encoding='utf-8') as out:
            json.dump(data, out, indent=1, sort_keys=True)
        with open(os.path.join(args.out, 'aggregate.md'), 'w', encoding='utf-8') as out:
            out.write(text)
    if args.step_summary:
        with open(args.step_summary, 'a', encoding='utf-8') as out:
            out.write(text)
    print(text)
    return 0 if data['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
