#!/usr/bin/env python3
"""CI only: turn the results of the golden-image VM end-to-end run into checklist results.

Reads the JSON files the harness wrote to RESULTS and writes checklist.json and
checklist.md (also appended to the GitHub job summary). Every row names the
checklist ID of distribution/docs/golden-image-acceptance.md (or a VM-* ID for a
harness check), the result, the workflow step whose log proves it, and the detail.

Results: pass, fail, partial (what can run without a screen or a person passed;
the rest is named), warn (passed, with something an owner should look at; named),
not-covered (this run cannot check it; the reason is named), not-run (the data is
missing, usually because an earlier step failed).

Known lock gaps: a fail that the pinned release is known to cause stays a fail in
every report; it only does not turn the job red, so the rest of the run stays
readable. Exit code 1 when any other row failed or was not run.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

# verify.py http-entry-points names of the applications outside each stage
APPS_OUT_OF_SCOPE = {1: ('ha', 'emqx', 'n8n', 'nextcloud', 'odoo', 'litellm'),
                     2: ('ha', 'nextcloud', 'odoo', 'litellm')}
# What verify.py dynamic leaves out on a device flashed from the image of each stage (the checks that carry
# outside_ci_scope), no more and no less: the entry points of the applications outside the stage, and in
# stage 1, which installs no application, the service secrets.
OUTSIDE_CI_SCOPE = {1: {'http-entry-points': list(APPS_OUT_OF_SCOPE[1]), 'podman-secrets-created': ['every application'],
                        'build-components': ['mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress',
                                             'woowtechbot (internal-only image)']},
                    2: {'http-entry-points': list(APPS_OUT_OF_SCOPE[2]),
                        # woowtechbot: internal only, never built or pulled in public CI
                        'build-components': ['woowtechbot (internal-only image)'],
                        # stage 2 installs the MCP edge without an MCP product (private images) and the Apporo
                        # tunnel without its image (private material): verify.py names both instead of asking
                        'component-mcp-edge-tokens': ['MCP products (private images)'],
                        'component-account-gated': ['apporo-cockpit-tunnel image (private material)']}}
# Build components each stage installs (build.py CI_SCOPES components; woowtechbot never: internal only)
STAGE_COMPONENTS = {2: ('mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress')}
# Checklist rows of the build components, and what a CI run cannot check about each
COMPONENT_ROWS = {
    'mcp-edge': ('B11', 'MCP edge component', 'the token URLs pass to the MCP products, which run private images'),
    'hc-watchdog': ('B12', 'Health-check watchdog component', None),
    'headscale-ngrok': ('B13', 'Headscale ngrok channel component (account-gated)',
                        'starting it needs an ngrok account and Headscale (private images)'),
    'apporo-ingress': ('B14', 'Apporo ingress component (tunnel account-gated, PWA per device)',
                       'the tunnel image is private material; the PWA needs a public origin and a Pi entrance'),
    'woowtechbot': ('B15', 'woowtechbot component (internal only)', None),
}
# the account-gated unit of each gated component (verify.py GATED_COMPONENTS)
COMPONENT_GATED_UNITS = {'headscale-ngrok': 'headscale-ngrok.service', 'apporo-ingress': 'apporo-cockpit-tunnel.service'}
# stage 2 (build.py --ci-scope stage2): packages whose images are all public, with their checklist row
STAGE_PACKAGES = {
    2: {'emqx': ('H3', 'EMQX', ('woow-emqx', 'woow-emqx-entrance'),
                 'the Clients page with Home Assistant connected needs Home Assistant (private image)'),
        'n8n': ('H4', 'n8n', ('n8n', 'n8n-worker', 'n8n-webhook', 'n8n-runners', 'n8n-worker-runners', 'n8n-postgres',
                              'n8n-valkey'),
                'the owner setup and a manual test workflow need a browser'),
        'woow-code-server': ('H13', 'code-server', ('code-server',),
                             'the editor page needs a browser (the smoke test posts the device password to /login)')},
}
# H rows no stage covers, and why
H_NOT_COVERED = {
    'H2': 'Home Assistant runs a private image (homeassistant), never pulled in public CI',
    'H5': 'LiteLLM runs a private image (litellm), never pulled in public CI',
    'H6': 'Hermes runs a private image (hermes-agent), never pulled in public CI',
    'H7': 'Open Design runs a private image (open-design), never pulled in public CI',
    'H8': 'Omnigent runs a private image (omnigent-runner), never pulled in public CI',
    'H9': 'Nextcloud runs a private image (nextcloud-app), never pulled in public CI',
    'H10': 'Odoo runs private images (odoo18-web, odoo18-db), never pulled in public CI',
    'H11': 'Headscale runs private images (headscale, headplane), never pulled in public CI',
    'H12': 'the Cloudflare tunnel web GUI runs a private image (woow-cf-tunnel), never pulled in public CI',
    'H14': 'the MCP management containers run private images (*-mcp-admin), never pulled in public CI',
    'H15': 'the MCP edge (build component component-mcp-edge) is installed by stage 2 only',
    'H17': 'internal-only image; never built or pulled in public CI',
    'H19': 'the backup catalog (release-backup-catalog) lists every application; outside the CI scopes',
    'H20': 'the health-check watchdog (build component component-hc-watchdog) is installed by stage 2 only',
}
# containers named by H_NOT_COVERED as private (checked against the lock by the unit tests)
H_PRIVATE_CONTAINERS = {'H2': ('homeassistant',), 'H5': ('litellm',), 'H6': ('hermes-agent',), 'H7': ('open-design',),
                        'H8': ('omnigent-runner',), 'H9': ('nextcloud-app',), 'H10': ('odoo18-web', 'odoo18-db'),
                        'H11': ('headscale', 'headplane'), 'H12': ('woow-cf-tunnel',), 'H17': ('woowtechbot',)}
KNOWN_LOCK_GAPS = {
    '2026.11.15-rc1': {
        'piweb-preview-key-rotation': 'release 2026.11.15-rc1 pins Pi Web 0.10.0, which keeps the preview keys of its '
                                      'build (rotation needs Pi Web 0.25.0 or later, pinned by lock 2026.12.27-rc1)',
    },
}
STEP = {
    'cloud': 'Cloud image (dated release folder, signed SHA256SUMS)',
    'create': 'Build VM: create (cloud-init seed, throwaway access)',
    'prepare': 'Build VM: prepare (desktop disk layout)',
    'build': 'Build VM: build (preflight, build.py)',
    'seal': 'Build VM: seal',
    'capture': 'Capture and static verification',
    'device': 'Flash and boot the device VM',
}


class Results:
    def __init__(self, folder):
        self.folder = Path(folder)

    def load(self, name):
        path = self.folder / name
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None

    def wrapped(self, name):
        """(exit code, output, stderr tail) of a tool result saved by save_json, or (None, None, '')."""
        data = self.load(name)
        if not isinstance(data, dict):
            return None, None, ''
        return data.get('exit_code'), data.get('output'), data.get('stderr_tail') or ''


def checks_by_name(report):
    return {c['name']: c for c in (report or {}).get('checks', [])}


def status_of(report, name):
    check = checks_by_name(report).get(name)
    return check['status'] if check else None


class Checklist:
    def __init__(self, release, stage):
        self.rows = []
        self.release = release
        self.stage = stage
        self.gaps = KNOWN_LOCK_GAPS.get(release, {})

    def add(self, ident, title, result, step, detail, known_gap=None):
        row = {'id': ident, 'title': title, 'result': result, 'evidence_step': STEP.get(step, step), 'detail': detail}
        if known_gap:
            row['known_lock_gap'] = known_gap
        self.rows.append(row)

    def ok(self, ident, title, condition, step, detail):
        """condition None means the data is missing (not-run)."""
        result = 'not-run' if condition is None else ('pass' if condition else 'fail')
        self.add(ident, title, result, step, detail)

    def not_covered(self, ident, title, reason):
        self.add(ident, title, 'not-covered', '-', reason)

    def failing(self):
        return [r for r in self.rows if r['result'] in ('fail', 'not-run') and not r.get('known_lock_gap')]


def verify_summary(checklist, code, report, mode):
    """(result, detail, known lock gap) of a verify.py report. verify.py exits 1 when a check failed, so a
    non-zero exit fails the row unless every failed check is a known lock gap of the release (then the row
    fails as that gap). On a device of a CI-scoped image, verify.py dynamic names what the scope does not
    install (outside_ci_scope) instead of failing it: that must be exactly what the stage leaves out
    (OUTSIDE_CI_SCOPE), and the row is partial then."""
    if report is None:
        return 'not-run', f'no verify.py {mode} output (exit {code})', None
    checks = report.get('checks', [])
    fails = [c for c in checks if c['status'] == 'fail']
    warns = [c['name'] for c in checks if c['status'] == 'warn']
    gaps = [c['name'] for c in fails if c['name'] in checklist.gaps]
    unexplained = [c['name'] + (': ' + c['detail'] if c.get('detail') else '') for c in fails if c['name'] not in gaps]
    outside = {c['name']: list(c['outside_ci_scope']) for c in checks if c.get('outside_ci_scope')}
    expected = OUTSIDE_CI_SCOPE.get(checklist.stage, {}) if mode == 'dynamic' else {}
    if outside != expected:
        unexplained.append(f'left out for the CI scope: {outside or "nothing"}; stage {checklist.stage} leaves out '
                           f'{expected or "nothing"}')
    if code != 0 and not fails:
        unexplained.append(f'exit {code} without a failed check')
    elif code == 0 and fails:
        unexplained.append('exit 0 with a failed check')
    passed = sum(1 for c in checks if c['status'] == 'pass')
    detail = f'exit {code}; {passed} pass, {len(fails)} fail, {len(warns)} warn'
    if warns:
        detail += '; warn: ' + ', '.join(warns)
    if outside:
        detail += f'; not checked on this stage {checklist.stage} device (outside its CI scope): ' + \
            '; '.join(f'{name} ({", ".join(items)})' for name, items in outside.items())
    if unexplained:
        detail += '; FAIL: ' + '; '.join(unexplained)
    if gaps:
        detail += '; known lock gap: ' + ', '.join(gaps)
    if unexplained:
        return 'fail', detail, None
    if gaps:
        return 'fail', detail, '; '.join(checklist.gaps[g] for g in gaps)
    return ('partial' if outside else 'pass'), detail, None


def verify_report_rows(checklist, ident, title, step, code, report, mode):
    """One row for a verify.py report: what the stage leaves out and known lock gaps are named, never hidden."""
    result, detail, gap = verify_summary(checklist, code, report, mode)
    checklist.add(ident, title, result, step, detail, known_gap=gap)


GPT_PARTS = ('protective MBR and primary GPT header', 'primary GPT entries', 'backup GPT entries', 'backup GPT header')


def capture_plan_problems(dry):
    """D3 as the checklist reads it: the GPT parts, the EFI system partition and the BIOS boot partition copied
    as raw, the root as the only ext (e2image), the space between them zeros (the /boot partition of the
    cloud image was merged into the root, which leaves a gap); canary_check true; nothing overlaps."""
    dry = dry or {}
    layout = dry.get('layout') or []
    problems = []
    if not layout:
        return ['no layout']
    kinds = {}
    for entry in layout:
        kinds.setdefault(entry.get('kind'), []).append(entry.get('what', ''))
    if set(kinds) - {'raw', 'ext', 'zero'}:
        problems.append('unexpected kinds ' + ', '.join(sorted(map(str, set(kinds) - {'raw', 'ext', 'zero'}))))
    raw = kinds.get('raw', [])
    problems += ['GPT part not raw: ' + name for name in GPT_PARTS if name not in raw]
    if not any(w.endswith('EFI system partition (FAT)') for w in raw):
        problems.append('no raw EFI system partition')
    if not any(w.endswith('BIOS boot partition') for w in raw):
        problems.append('no raw BIOS boot partition')
    other_raw = [w for w in raw if w not in GPT_PARTS and not w.endswith(('EFI system partition (FAT)', 'BIOS boot partition'))]
    if other_raw:
        problems.append('other raw parts: ' + ', '.join(other_raw))
    if len(kinds.get('ext', [])) != 1 or not kinds['ext'][0].endswith(' ext4'):
        problems.append(f"ext parts: {kinds.get('ext', [])} (exactly one root ext4 expected)")
    if not kinds.get('zero') or set(kinds['zero']) != {'unused space'}:
        problems.append(f"zero parts: {kinds.get('zero', [])} (the unused space between the partitions expected)")
    end = 0
    for entry in sorted(layout, key=lambda e: e.get('start', -1)):
        if not isinstance(entry.get('start'), int) or not isinstance(entry.get('length'), int) or entry['start'] < end:
            problems.append('overlapping or malformed segment: ' + str(entry.get('what')))
            break
        end = entry['start'] + entry['length']
    if isinstance(dry.get('size_bytes'), int) and end > dry['size_bytes']:
        problems.append('segments end after the disk')
    if dry.get('canary_check') is not True:
        problems.append(f"canary_check {dry.get('canary_check')}")
    if dry.get('seal_state') != 'sealed' or dry.get('started_since_seal') is not False:
        problems.append(f"seal_state {dry.get('seal_state')}, started_since_seal {dry.get('started_since_seal')}")
    return problems


def layout_text(dry):
    return 'layout: ' + '; '.join(f"{e.get('kind')} {e.get('what')}" for e in (dry or {}).get('layout') or [])[:500] + \
        f"; canary_check {(dry or {}).get('canary_check')}"


def refused(code, stderr, *words):
    if code is None:
        return None
    return code == 2 and 'REFUSED' in stderr and all(w.lower() in stderr.lower() for w in words)


def evaluate(folder, commit=None, stage=1):
    res = Results(folder)
    manifest = res.load('image-manifest.json') or {}
    harness = res.load('harness.json') or {}
    release = manifest.get('release') or (res.load('build-record.json') or {}).get('release')
    c = Checklist(release, stage)

    # -- A. build machine ------------------------------------------------------------------------
    code, pre, _ = res.wrapped('preflight.json')
    pre_checks = checks_by_name(pre)

    def pre_ok(*names):
        if pre is None:
            return None
        return all(pre_checks.get(n, {}).get('ok') for n in names)

    c.not_covered('A1', 'Hardware', 'virtual machine on a GitHub runner, not an N100 (firmware and hardware not covered)')
    fresh = ('no-woow-services', 'no-containers', 'no-images', 'profile-ports-free')
    c.ok('A2', 'Fresh Ubuntu 24.04 Desktop', pre_ok('desktop', *fresh), 'build',
         'preflight desktop, no-woow-services, no-containers, no-images and profile-ports-free checks (first run, '
         'not resuming); the desktop is ubuntu-desktop-minimal installed on the noble cloud image')
    c.ok('A3', 'Service account', pre_ok('sudo', 'normal-user'), 'build', 'preflight sudo and normal-user checks')
    c.not_covered('A4', 'Stable address', 'QEMU user network (documentation range 198.51.100.0/24); no router')
    c.ok('A5', 'Preflight', None if code is None else (code == 0 and bool(pre and pre.get('passed'))), 'build',
         f'preflight.py exit {code}, default thresholds')
    c.not_covered('A6', 'Image materials', f'stage {stage} uses no private image material (public images only, '
                  'pulled by the digest the lock records)')
    _, dry, _ = res.wrapped('build-dry-run.json')
    plan = (dry or {}).get('plan') or {}
    if dry is None:
        c.ok('A7', 'Reviewed commit', None, 'build', 'no build.py --dry-run output')
    else:
        same = commit is None or plan.get('repo_commit') == commit
        c.ok('A7', 'Reviewed commit', same and plan.get('repo_dirty') is False, 'build',
             f"checkout {str(plan.get('repo_commit'))[:12]} of this workflow run, dirty {plan.get('repo_dirty')}")
    c.ok('A8', 'Disk layout', pre_ok('uefi', 'root-ext4-partition', 'one-ext-partition', 'fat-only-efi-partition',
                                     'no-other-partitions', 'no-swap-partition'), 'build',
         'preflight layout checks (the cloud image /boot partition was merged into the root first)')
    boot1 = res.load('device/boot1/device.json') or {}
    boot2 = res.load('device/boot2/device.json') or {}
    neg = boot1.get('negative') or {}
    a9 = neg.get('A9_build_refuses')
    c.ok('A9', 'Preflight cannot be skipped (on the device)',
         None if a9 is None else (a9['exit_code'] == 2 and a9['refused'] and a9['no_marker'] and a9['no_sudo_rule']),
         'device', json.dumps(a9) if a9 else 'not run')

    # -- B. build ----------------------------------------------------------------------------------
    scope = (res.load('build-checks.json') or {}).get('ci_scope_without_flag')
    c.ok('VM-CI-SCOPE', 'build.py refuses --ci-scope without --ci-throwaway-vm (in the build VM)',
         None if scope is None else (scope.get('exit_code') == 2 and scope.get('refused')), 'build', json.dumps(scope))
    c.ok('B1', 'Dry run', None if dry is None else bool((dry.get('preflight') or {}).get('passed')), 'build',
         f'build.py --dry-run (CI scope stage{stage}): plan printed, preflight passed')
    record = res.load('build-record.json')
    if record is None:
        c.ok('B2', 'Build finished', None, 'build', 'no build record')
        c.ok('B4', 'Build record', None, 'build', 'no build record')
    else:
        states = record.get('steps', {})
        bad = {k: v for k, v in states.items() if v not in ('done', 'outside-ci-scope')}
        outside = sorted(k for k, v in states.items() if v == 'outside-ci-scope')
        c.ok('B2', 'Build finished', not bad, 'build',
             (f'every in-scope step done; outside the CI scope: {", ".join(outside)}' if not bad else f'not done: {bad}'))
        eligible = record.get('release_eligible')
        c.add('B4', 'Build record', 'pass' if eligible is False and record.get('ci_scope') else
              ('pass' if eligible else 'fail'), 'build',
              f"release_eligible {eligible}; lab build: CI scope {record.get('ci_scope')} is never release eligible")
    c.not_covered('B3', 'Release verification', f'release-verify needs every application; outside the stage {stage} scope '
                  '(the Node.js 20 pin it also checks on an image build: B10)')
    vmc = res.load('build-checks-vm.json')
    if vmc is None:
        for ident, title in (('B5', 'All containers healthy'), ('B6', 'First-boot tools installed, not enabled'),
                             ('B7', 'Logs private'), ('B8', 'Canary planted'), ('B9', 'popularity-contest purged'),
                             ('C1', 'Desktop logged out'), ('F11', 'First boot refuses the build machine')):
            c.ok(ident, title, None, 'build', 'no checks from the build VM')
    else:
        rows = vmc.get('B5_containers') or []
        healthy = bool(rows) and all(r[1].startswith('Up') and not re.search(r'unhealthy|starting', r[1]) for r in rows)
        c.ok('B5', 'All containers healthy', healthy, 'build', '; '.join(' '.join(r) for r in rows) or 'no containers')
        c.ok('B6', 'First-boot tools installed, not enabled',
             vmc.get('B6_first_boot_enabled') == 'disabled' and vmc.get('B6_image_json'), 'build',
             f"woow-first-boot.service {vmc.get('B6_first_boot_enabled')}, image.json {vmc.get('B6_image_json')}")
        c.ok('B7', 'Logs private', vmc.get('B7_logs_private'), 'build', json.dumps(vmc.get('B7_logs')))
        canary = vmc.get('B8_canary') or {}
        locations = canary.get('locations') or []
        # the six places the checklist names; any other recorded place is listed
        kinds = {'Podman secret': 'podman-secret:', 'env file': '.env', 'journal': 'journal:',
                 'removed container': 'podman-database:', 'build log': 'build-log', 'root file': '/var/tmp/'}

        def kind_of(location):
            return next((k for k, mark in kinds.items()
                         if (location.endswith(mark) if mark == '.env' else
                             location == mark if mark == 'build-log' else location.startswith(mark))), None)

        missing = [k for k in kinds if k not in {kind_of(loc) for loc in locations}]
        extra = [loc for loc in locations if kind_of(loc) is None]
        c.ok('B8', 'Canary planted', bool(canary.get('recorded')) and not missing, 'build',
             f'recorded {canary.get("recorded")}, {len(locations)} locations; the six of the checklist: '
             + (('missing ' + ', '.join(missing)) if missing else 'all present')
             + (('; also ' + ', '.join(extra)) if extra else ''))
        popcon = vmc.get('B9_popularity_contest') or ''
        c.ok('B9', 'popularity-contest purged', vmc.get('B9_step_done') and 'install ok installed' not in popcon, 'build',
             f'step done {vmc.get("B9_step_done")}; dpkg: {popcon}')
        c.ok('C1', 'Desktop logged out', not vmc.get('C1_desktop_session_of_service_account'), 'build',
             f"sessions before sealing: {vmc.get('C1_sessions')}")
        f11 = vmc.get('F11_first_boot_on_build_machine') or {}
        c.ok('F11', 'First boot refuses the build machine', f11.get('exit_code') == 1 and f11.get('refused') and
             'build machine' in f11.get('message', '') and f11.get('unchanged'), 'build', f11.get('message', ''))

    nodejs_row(c, release, record, res.load('build-facts.json'), boot1)

    # -- C. seal -----------------------------------------------------------------------------------
    code, sdry, _ = res.wrapped('seal-dry-run.json')
    c.ok('C2', 'Seal dry run', None if code is None else code == 0 and bool(sdry), 'seal',
         f"seal.py --dry-run exit {code}; {len((sdry or {}).get('actions', {}))} action groups")
    code, seal, _ = res.wrapped('seal.json')
    if seal is None:
        c.ok('C3', 'Seal ran', None, 'seal', f'no seal report (exit {code})')
        c.ok('C5', 'Seal is the last step over SSH', None, 'seal', 'no seal report')
    else:
        warnings = seal.get('warnings') or []
        c.add('C3', 'Seal ran', 'pass' if seal.get('mode') == 'build-machine' and not warnings else
              ('partial' if seal.get('mode') == 'build-machine' else 'fail'), 'seal',
              f"mode {seal.get('mode')}, warnings {warnings}; the VM powered off")
        ssh_line = json.dumps(seal.get('ssh'))
        c.ok('C5', 'Seal is the last step over SSH', 'masked' in ssh_line, 'seal', ssh_line)
    c4 = neg.get('C4_seal_refuses')
    c.ok('C4', 'Seal refuses elsewhere (on the device)',
         None if c4 is None else (c4['exit_code'] == 2 and c4['refused'] and c4['unchanged']), 'device',
         c4.get('message', '') if c4 else 'not run')

    tree = res.load('sealed-tree.json')
    if tree is None:
        c.ok('VM-ACCESS-SEALED', 'Build access gone after seal (sealed tree)', None, 'capture', 'no sealed-tree output')
    else:
        user = (tree.get('shadow') or {}).get('woow') or {}
        hashed = [n for n, s in (tree.get('shadow') or {}).items() if s.get('has_hash')]
        problems = []
        if tree.get('throwaway_key_in_ssh_dirs'):
            problems.append('throwaway key still authorized')
        if any(k['key_blob_sha256'] for k in tree.get('ssh_dir_files', [])):
            problems.append('public keys left in .ssh: ' + ', '.join(k['path'] for k in tree['ssh_dir_files']))
        if hashed:
            problems.append('password hashes: ' + ', '.join(hashed))
        if 'woow-image-build' in tree.get('sudoers_d', []) or tree.get('sudoers_nopasswd_files'):
            problems.append('sudo rule left: ' + ', '.join(tree.get('sudoers_nopasswd_files') or ['woow-image-build']))
        others = [a['name'] for a in tree.get('accounts', []) if a['name'] != 'woow']
        if others:
            problems.append('other accounts: ' + ', '.join(others))
        cloud = tree.get('cloud_init') or {}
        if not cloud.get('disabled_file') or cloud.get('var_lib_cloud_entries'):
            problems.append(f'cloud-init not off: {cloud}')
        if tree.get('build_marker'):
            problems.append('build marker left')
        c.ok('VM-ACCESS-SEALED', 'Build access gone after seal (sealed tree)', not problems, 'capture',
             ('; '.join(problems) if problems else
              f"no authorized key, service account {'locked without a hash' if not user.get('has_hash') else 'HASHED'}, "
              f"no NOPASSWD rule, only the service account, cloud-init off; sudoers.d: {tree.get('sudoers_d')}"))
        elsewhere = tree.get('throwaway_key_elsewhere') or []
        c.add('VM-ACCESS-COPIES', 'No copy of the throwaway public key elsewhere in the sealed tree',
              'pass' if not elsewhere else 'fail', 'capture',
              'none found' if not elsewhere else 'found in: ' + ', '.join(elsewhere[:10]))

    # -- D. static verification and capture -------------------------------------------------------------
    code, static, _ = res.wrapped('verify-static.json')
    verify_report_rows(c, 'D1', 'Static verification', 'capture', code, static, 'static')
    code, _, err = res.wrapped('negative-d2.json')
    c.ok('D2', 'Capture refuses a mounted disk', refused(code, err, 'in use'), 'capture', err.strip()[-300:])
    code, cdry, err = res.wrapped('capture-dry-run.json')
    problems = None if code is None else ([f'exit {code}'] if code != 0 else []) + capture_plan_problems(cdry)
    c.ok('D3', 'Capture plan', None if problems is None else not problems, 'capture',
         ('; '.join(problems) + '; ' if problems else '') + f'exit {code}; ' + layout_text(cdry))
    code, _, err = res.wrapped('capture.json')
    c.ok('D3b', 'Capture', None if code is None else (code == 0 and manifest.get('canary_checked') is True and
                                                        manifest.get('canary_found') is False and
                                                        manifest.get('seal_state') == 'sealed' and
                                                        manifest.get('started_since_seal_checked') is True), 'capture',
         f"exit {code}; canary_checked {manifest.get('canary_checked')}, canary_found {manifest.get('canary_found')}, "
         f"seal_state {manifest.get('seal_state')}, compressed {manifest.get('compressed_bytes')} bytes, "
         f"raw {manifest.get('raw_bytes')} bytes")
    code, ver, _ = res.wrapped('capture-verify.json')
    c.ok('D4', 'Image verification', None if code is None else code == 0 and bool(ver and ver.get('passed')), 'capture',
         f"exit {code}; problems {(ver or {}).get('problems')}; seal_state {(ver or {}).get('seal_state')}")
    hits = harness.get('independent_canary_hits')
    counted = isinstance(hits, int) and not isinstance(hits, bool)
    c.ok('D4b', 'Independent canary search', None if hits is None else counted and hits == 0, 'capture',
         f'zstd -dc | count-needle.py (bounded memory), occurrences of the canary: {hits}')
    c.ok('D5', 'Internal-only marking', None if not manifest else manifest.get('internal_only') is True, 'capture',
         f"internal_only {manifest.get('internal_only')}; the workflow uploads no disk image")
    snapd = checks_by_name(static).get('snapd-device-identity')
    if snapd is None:
        c.ok('D6', 'snapd device identity (open blocker for an external release)', None, 'capture',
             'no snapd-device-identity check in the D1 output')
    else:
        c.add('D6', 'snapd device identity (open blocker for an external release)',
              {'pass': 'pass', 'warn': 'partial'}.get(snapd['status'], 'fail'), 'capture',
              f"{snapd['status']}: {snapd.get('detail', '')}" + ('; internal image: the warning is accepted, and it stays '
                                                                  'an open blocker for an external release'
                                                                  if snapd['status'] == 'warn' else ''))
    if static is None:
        c.ok('D7', 'SSH masked in the image', None, 'capture', 'no D1 output')
        c.ok('D8', 'popularity-contest not in the image', None, 'capture', 'no D1 output')
    else:
        names = ('ssh-masked', 'ssh-package-kept', 'ssh-host-keys-absent')
        units = (tree or {}).get('ssh_units')
        c.ok('D7', 'SSH masked in the image', all(status_of(static, n) == 'pass' for n in names), 'capture',
             ', '.join(f'{n} {status_of(static, n)}' for n in names) + f'; unit links {units}')
        c.ok('D8', 'popularity-contest not in the image', status_of(static, 'package-absent:popularity-contest') == 'pass',
             'capture', f"package-absent:popularity-contest {status_of(static, 'package-absent:popularity-contest')}")

    # -- E. flash ------------------------------------------------------------------------------------------
    e1 = res.load('negative-e1.json') or {}
    written = e1.get('nothing_written') or {}
    c.ok('E1', 'Flash needs the confirmation', None if not e1 else (refused(e1.get('exit_code'), e1.get('stderr_tail') or '',
                                                                             '--confirm-erase')
                                                                     and written.get('allocated_blocks') == 0
                                                                     and written.get('first_64_mib_zero')), 'device',
         f"{(e1.get('stderr_tail') or '').strip()[-200:]}; target {written}")
    scoped = res.load('negative-flash-ci-scope.json') or {}
    blocked = scoped.get('nothing_written') or {}
    marked = (manifest.get('ci_scope') == f'stage{stage}' and record is not None and record.get('ci_scope') == f'stage{stage}'
              and status_of(static, 'ci-scoped-image') == 'warn')
    c.ok('VM-CI-SCOPE-MARKED', 'The CI-scoped image is marked never shippable; flash refuses it without --ci-throwaway-vm',
         None if not scoped or not manifest else bool(marked and refused(scoped.get('exit_code'), scoped.get('stderr_tail') or '',
                                                                          '--ci-scope', 'never shippable')
                                                       and blocked.get('allocated_blocks') == 0
                                                       and blocked.get('first_64_mib_zero')), 'device',
         f"manifest ci_scope {manifest.get('ci_scope')!r}, build record ci_scope {(record or {}).get('ci_scope')!r}, "
         f"D1 ci-scoped-image {status_of(static, 'ci-scoped-image')}; flash without --ci-throwaway-vm: exit "
         f"{scoped.get('exit_code')}, {(scoped.get('stderr_tail') or '').strip()[-160:]}; target {blocked}")
    code, flash, _ = res.wrapped('flash.json')
    c.ok('E2', 'Flash', None if code is None else code == 0 and bool(flash and flash.get('raw_sha256_matches')
                                                                       and flash.get('readback_checked')), 'device',
         f"exit {code}; {json.dumps(flash)}; {harness.get('flash_seconds')} s")
    facts1 = boot1.get('facts') or {}
    fb1 = boot1.get('first_boot') or {}
    records = fb1.get('system_step_records') or {}
    grow = records.get('grow-root') or {}
    disk = boot1.get('disk') or {}
    sg = disk.get('sgdisk_verify') or {}
    dyn1 = (res.load('device/boot1/verify-dynamic.json') or {}).get('output')
    if not boot1:
        c.ok('E3', 'Larger target disk', None, 'device', 'no boot 1 report')
    else:
        c.ok('E3', 'Larger target disk', status_of(dyn1, 'root-fills-disk') == 'pass' and sg.get('problems_found') is False
             and grow.get('grown') is True and not grow.get('problems'), 'device',
             f"device disk {harness.get('device_disk_bytes')} bytes, image {harness.get('image_raw_bytes')} bytes; "
             f"root-fills-disk {status_of(dyn1, 'root-fills-disk')}; sgdisk -v problems {sg.get('problems_found')}; "
             f"grow-root grown {grow.get('grown')}, problems {grow.get('problems')}")

    # -- F. first boot ---------------------------------------------------------------------------------------
    status = fb1.get('status') or {}
    units1 = boot1.get('units') or {}
    if not boot1:
        for ident, title in (('F1', 'Boots'), ('F2', 'First boot finished'), ('F3', 'No temporary sudo left'),
                             ('F4', 'Initial password and forced change'), ('F6', 'Hand-over file private'),
                             ('F7', 'Dynamic verification'), ('F8', 'No image pulled'), ('F10', 'Disk growth record'),
                             ('F13', 'The seal record says the disk has started'), ('F15', 'No SSH on the delivered device'),
                             ('G1', 'machine-id'), ('G2', 'SSH host keys'), ('G3', 'Hostname'), ('G5', 'Service secrets'),
                             ('G7', 'Agent logins'), ('G8', 'Tunnels'), ('G9', 'Owner data and history'),
                             ('G10', 'Build address'), ('G11', 'Network profiles'), ('G12', 'Passwords'), ('G13', 'Swap'),
                             ('H1', 'Cockpit'), ('H16', 'Cockpit PWA'), ('H18', 'Native Pi Web and gateway'),
                             ('VM-PREVIEW', 'Pi Web preview keys differ from the build'),
                             ('VM-CANARY-DEVICE', 'Canary absent on the device'),
                             ('VM-ACCESS-DEVICE', 'The throwaway build key cannot reach the device')):
            c.ok(ident, title, None, 'device', 'no boot 1 report (see the offline journal in the device step)')
    else:
        c.ok('F1', 'Boots', status.get('first_boot_done') is True and units1.get('gdm.service') == 'active', 'device',
             f"first boot done after about {boot1.get('seconds_until_settled')} s of the check unit's wait; "
             f"gdm {units1.get('gdm.service')}; boot took {harness.get('boot1_seconds')} s in all")
        c.ok('F2', 'First boot finished', status.get('first_boot_done') is True and status.get('user_done') is True,
             'device', json.dumps(status))
        leftovers = [n for n in ('woow-first-boot', 'woow-image-build', '.woow-first-boot.partial', '.woow-image-build.partial')
                     if n in (facts1.get('sudoers_d') or [])]
        c.ok('F3', 'No temporary sudo left', not leftovers and not facts1.get('sudoers_nopasswd_files'), 'device',
             f"sudoers.d {facts1.get('sudoers_d')}")
        hand = boot1.get('handover') or {}
        screen = boot1.get('login_screen') or {}
        account_ok = (hand.get('must_change_at_first_login') is True and hand.get('shadow_last_change') == '0'
                      and hand.get('initial_password_matches_shadow') is True and screen.get('banner_enabled') is True)
        c.add('F4', 'Initial password and forced change', 'partial' if account_ok else 'fail', 'device',
              f"option A: initial password in the hand-over file matches the account {hand.get('initial_password_matches_shadow')}, "
              f"password change forced (last change {hand.get('shadow_last_change')}), login screen banner "
              f"{screen.get('banner_enabled')} (compiled into the GDM database {screen.get('compiled_database')}); "
              'the login screen itself and a real login were not looked at (no screen in CI)')
        c.ok('F6', 'Hand-over file private', hand.get('mode') == '0o600' and hand.get('owner') == 'root', 'device',
             f"mode {hand.get('mode')}, owner {hand.get('owner')}, folder {hand.get('dir_mode')}")
        verify_report_rows(c, 'F7', 'Dynamic verification', 'device',
                           (res.load('device/boot1/verify-dynamic.json') or {}).get('exit_code'), dyn1, 'dynamic')
        c.ok('F8', 'No image pulled', status_of(dyn1, 'no-image-pulled') == 'pass', 'device',
             f"no-image-pulled {status_of(dyn1, 'no-image-pulled')}")
        c.ok('F10', 'Disk growth record', grow.get('grown') is True and grow.get('problems') == [], 'device',
             f"grown {grow.get('grown')}, unused before {grow.get('unused_mib_before')} MiB, problems {grow.get('problems')}")
        c.ok('F13', 'The seal record says the disk has started', status.get('seal_state') == 'booted' and
             status_of(dyn1, 'seal-state-booted') == 'pass', 'device', f"seal_state {status.get('seal_state')}")
        probes = probe_summary(res.folder / 'ssh-probes-boot1.tsv')
        ssh_units = facts1.get('ssh_units') or {}
        f15 = (all(v == 'masked' for v in ssh_units.values()) and len(ssh_units) == 2
               and 22 not in (facts1.get('tcp_listen_ports') or []) and not facts1.get('ssh_host_key_files'))
        c.ok('F15', 'No SSH on the delivered device', f15 and status_of(dyn1, 'ssh-masked') == 'pass'
             and status_of(dyn1, 'no-ssh-listener') == 'pass', 'device',
             f"units {ssh_units}; listening ports {facts1.get('tcp_listen_ports')}; host key files "
             f"{facts1.get('ssh_host_key_files')}")
        c.ok('VM-ACCESS-DEVICE', 'The throwaway build key cannot reach the device',
             None if probes is None else probes['attempts'] > 0 and probes['succeeded'] == 0, 'device',
             json.dumps(probes))

        build = res.load('build-facts.json') or {}
        mid = facts1.get('machine_id_sha256')
        c.ok('G1', 'machine-id', bool(mid) and mid != build.get('machine_id_sha256') and
             status_of(dyn1, 'machine-id-new') == 'pass', 'device', 'hashes differ from the build VM (values never printed)')
        same_keys = set(facts1.get('ssh_host_keys_sha256') or []) & set(build.get('ssh_host_keys_sha256') or [])
        c.ok('G2', 'SSH host keys', not same_keys and not facts1.get('ssh_host_key_files'), 'device',
             f"device host key files {facts1.get('ssh_host_key_files')}; shared with the build VM {len(same_keys)}")
        host = facts1.get('hostname') or ''
        c.ok('G3', 'Hostname', bool(re.fullmatch(r'woow-[a-z0-9]{6}', host)) and host != build.get('hostname'), 'device',
             f'{host} (build VM: {build.get("hostname")})')
        g5_row(c, stage, facts1, build)
        # 'from the build': the sealed image holds none of these (D1 removed:agent-logins), so a folder on
        # the device was made there (the native Pi Agent writes ~/.codex/config.toml); no login file may exist
        present = facts1.get('agent_logins_present') or []
        logins = facts1.get('agent_login_files')
        sealed_clean = status_of(static, 'removed:agent-logins') == 'pass'
        c.ok('G7', 'Agent logins', None if logins is None and present else (sealed_clean and not logins), 'device',
             f"image: removed:agent-logins {status_of(static, 'removed:agent-logins')}; on the device: "
             f"{', '.join(present) or 'none'}" + (f" (files: {json.dumps(facts1.get('agent_dir_files'))})" if present else '')
             + f"; login files: {logins if logins else 'none'}")
        c.ok('G8', 'Tunnels', not facts1.get('tunnel_dirs_non_empty'), 'device', f"non-empty: {facts1.get('tunnel_dirs_non_empty')}")
        c.ok('G9', 'Owner data and history', not facts1.get('user_folders_non_empty') and not facts1.get('bash_history_bytes'),
             'device', f"non-empty folders {facts1.get('user_folders_non_empty')}, history {facts1.get('bash_history_bytes')} bytes")
        c.ok('G10', 'Build address', status_of(dyn1, 'no-build-address') == 'pass', 'device',
             f"no-build-address {status_of(dyn1, 'no-build-address')}")
        c.ok('G11', 'Network profiles', facts1.get('netplan') == ['01-network-manager-all.yaml'] and
             (tree or {}).get('nm_system_connections') == 0, 'device',
             f"netplan {facts1.get('netplan')}; image kept {(tree or {}).get('nm_system_connections')} NetworkManager "
             f"profiles; device connections {facts1.get('nm_connections')}")
        c.ok('G12', 'Passwords', status_of(static, 'no-password-hashes') == 'pass' and
             (facts1.get('passwd_status') or [None])[0] == 'P', 'device',
             f"image no-password-hashes {status_of(static, 'no-password-hashes')}; device passwd -S {facts1.get('passwd_status')}")
        c.ok('G13', 'Swap', bool(facts1.get('swap')) and status_of(static, 'swap-cleared') == 'pass', 'device',
             f"device swap {facts1.get('swap')}; image swap-cleared {status_of(static, 'swap-cleared')}")
        http1 = boot1.get('http') or {}
        c.add('H1', 'Cockpit (platform)', 'partial' if http1.get('cockpit') == 200 else 'fail', 'device',
              f"http://127.0.0.1:9090/ping -> {http1.get('cockpit')}; logging in and the application list need a browser")
        apporo = ('apporo-cockpit-tunnel is installed account-gated (B14); the Apporo PWA is installed per device '
                  '(parallel-ingress.py)' if 'apporo-ingress' in STAGE_COMPONENTS.get(stage, ()) else
                  'the Apporo ingress (component-apporo-ingress) is outside this stage')
        c.add('H16', 'Cockpit PWA', 'partial' if http1.get('cockpit-pwa') == 200 else 'fail', 'device',
              f"woow-cockpit-pwa -> {http1.get('cockpit-pwa')}; {apporo}")
        lock_pi = None
        try:
            lock_pi = json.loads((Path(__file__).resolve().parents[2] / 'releases' / str(release) / 'lock.json')
                                 .read_text()).get('native_pi_version')
        except (OSError, ValueError):
            pass
        gates_off = all((boot1.get('units') or {}).get(u) in ('inactive', None, '') for u in
                        ('woowtech-piweb-gateway-vpn.service', 'woowtech-piweb-gateway-public.service'))
        pi_ok = http1.get('pi-web') == 200 and facts1.get('pi_version') == lock_pi and gates_off
        c.add('H18', 'Native Pi Web and gateway', 'partial' if pi_ok else 'fail', 'device',
              f"Pi Web -> {http1.get('pi-web')}, pi {facts1.get('pi_version')} (lock {lock_pi}), VPN and public "
              f"gateways off {gates_off} (no Pi entrance is configured in the image); logging in needs a browser")
        build_preview = build.get('piweb_preview') or {}
        device_preview = facts1.get('piweb_preview') or {}
        shared = sorted(f for f, v in device_preview.items() if v.get('previewModeId_sha256') and
                        v.get('previewModeId_sha256') == (build_preview.get(f) or {}).get('previewModeId_sha256'))
        if not device_preview:
            c.ok('VM-PREVIEW', 'Pi Web preview keys differ from the build', None, 'device', 'no preview key files found')
        elif shared:
            gap = c.gaps.get('piweb-preview-key-rotation')
            c.add('VM-PREVIEW', 'Pi Web preview keys differ from the build', 'fail', 'device',
                  f'same previewModeId hash as the build VM in: {", ".join(shared)}', known_gap=gap)
        else:
            c.ok('VM-PREVIEW', 'Pi Web preview keys differ from the build', True, 'device',
                 f'{len(device_preview)} files, no previewModeId hash shared with the build VM')
        canary = boot1.get('canary') or {}
        c.ok('VM-CANARY-DEVICE', 'Canary absent on the device', canary.get('searched') and not canary.get('files_with_canary'),
             'device', f"{canary.get('files_searched')} files searched, found in {canary.get('files_with_canary')}")
    f12_row(c, stage, boot1, boot2, harness)
    f17_row(c, boot1, static, dyn1)
    pam_rows(c, boot2)
    code, _, err = res.wrapped('negative-f14-dry.json')
    code2, _, err2 = res.wrapped('negative-f14-real.json')
    f14 = res.load('negative-f14-real.json') or {}
    c.ok('F14', 'A started disk is never captured', None if code is None or code2 is None else
         bool(refused(code, err) and refused(code2, err2) and f14.get('output_written') is False), 'device',
         f'dry run: {err.strip()[-200:]}; real: {err2.strip()[-200:]}')
    c.not_covered('F9', 'Offline first boot (optional)', 'not run')
    c.not_covered('F16', 'SSH can be turned on for one device (optional)', 'not run')
    remote_access(c, boot1, res.load('build-facts.json') or {}, dyn1, release)
    component_rows(c, stage, record, static, dyn1, (res.load('device/boot2/verify-dynamic.json') or {}).get('output'),
                   boot1, boot2)
    for ident, title in (('H2', 'Home Assistant'), ('H3', 'EMQX'), ('H4', 'n8n'), ('H5', 'LiteLLM'), ('H6', 'Hermes'),
                         ('H7', 'Open Design'), ('H8', 'Omnigent'), ('H9', 'Nextcloud'), ('H10', 'Odoo'), ('H11', 'Headscale'),
                         ('H12', 'Cloudflare tunnel web GUI'), ('H13', 'code-server'), ('H14', 'MCP management'),
                         ('H15', 'MCP edge'), ('H17', 'woowtechbot (internal only)'), ('H19', 'Backup'),
                         ('H20', 'Health-check watchdog')):
        package = next(((app, spec) for app, spec in STAGE_PACKAGES.get(stage, {}).items() if spec[0] == ident), None)
        if ident in ('H15', 'H20') and stage in STAGE_COMPONENTS:
            continue  # component_rows
        if package:
            package_row(c, ident, title, package[0], package[1], boot1, boot2)
        elif ident in H_NOT_COVERED:
            c.not_covered(ident, title, H_NOT_COVERED[ident])
        else:
            c.not_covered(ident, title, f'not in stage {stage} (stage 2 runs EMQX, n8n and code-server)')

    # -- I. reboot --------------------------------------------------------------------------------------------
    if not boot2:
        for ident, title in (('I1', 'Services return'), ('I2', 'First boot does not run again'),
                             ('I3', 'Verification still passes')):
            c.ok(ident, title, None, 'device', 'no boot 2 report')
    else:
        http2 = boot2.get('http') or {}
        users2 = boot2.get('user_units') or {}
        containers2 = {x['name']: x for x in (boot2.get('facts') or {}).get('containers') or []}
        wanted = ['woow-cockpit-pwa'] + [n for spec in STAGE_PACKAGES.get(stage, {}).values() for n in spec[2]]
        down = [n for n in wanted if n not in containers2 or not container_healthy(containers2[n])]
        c.ok('I1', 'Services return', http2.get('cockpit') == 200 and http2.get('pi-web') == 200 and
             http2.get('cockpit-pwa') == 200 and not down, 'device',
             f"http {http2}; user units {users2}; {containers_summary(down, len(wanted))}; "
             f"settled {boot2.get('settled')}")
        fb2 = boot2.get('first_boot') or {}
        unit2 = fb2.get('woow-first-boot.service') or {}
        identity2 = fb2.get('woow-first-boot-identity.service') or {}
        hand1 = (boot1.get('handover') or {}).get('sha256')
        hand2 = (boot2.get('handover') or {}).get('sha256')
        not_again = (unit2.get('ActiveState') == 'inactive' and unit2.get('UnitFileState') == 'disabled'
                     and identity2.get('ActiveState') == 'inactive' and identity2.get('UnitFileState') == 'disabled'
                     and hand1 and hand1 == hand2)
        c.ok('I2', 'First boot does not run again', bool(not_again), 'device',
             f"woow-first-boot.service {unit2}; identity {identity2}; hand-over unchanged {hand1 == hand2}")
        dyn2 = (res.load('device/boot2/verify-dynamic.json') or {})
        verify_report_rows(c, 'I3', 'Verification still passes', 'device', dyn2.get('exit_code'), dyn2.get('output'), 'dynamic')

    timed_out = [n for n in (1, 2) if harness.get(f'boot{n}_timed_out')]
    seconds = {n: harness.get(f'boot{n}_seconds') for n in (1, 2)}
    c.ok('VM-BOOTS-FINISH', 'Both device boots finish and power off within their time limit',
         None if not harness else (not timed_out and all(isinstance(s, int) for s in seconds.values())), 'device',
         f"boot 1 {seconds[1]} s, boot 2 {seconds[2]} s; timed out: {timed_out or 'none'}")
    start_limit_row(c, res.folder)
    for ident, title, reason in (('J1', 'Previous image kept', 'one image per run; D4 verifies this one'),
                                 ('J2', 'Re-flash', 'not run'), ('J3', 'Customer data warning', 'document review, not a run')):
        c.not_covered(ident, title, reason)
    unchanged = harness.get('image_unchanged')
    c.ok('VM-IMAGE-UNCHANGED', 'The captured image is unchanged at the end', unchanged, 'device',
         f"sha256 after capture {harness.get('image_sha256_after_capture')}, at the end {harness.get('image_sha256_at_end')}")
    return c


ACCOUNT_DROPIN = '10-woow-account-gate.conf'
FIRST_BOOT_DROPIN = '05-woow-first-boot-gate.conf'
F12_TITLE = 'An account service starts once its account is set up'


F17_TITLE = 'Unattended upgrades wait for first boot'
F17_STATIC = ('upgrade-hold', 'needrestart-first-boot', 'upgrade-timers-enabled')
F17_DYNAMIC = ('upgrade-timers-active', 'upgrade-hold-loaded')


def usec(values, name):
    try:
        return int((values or {}).get(name) or 0)
    except (TypeError, ValueError):
        return 0


def f17_row(c, boot1, static, dyn1):
    """F17: in boot 1 the CI started an unattended-upgrades run while first boot ran (woow-ci-force-upgrade.service).
    Pass: systemd held that run (a waiting job) until first boot had finished, first boot ran once and was never
    stopped or restarted (same invocation, one start, no stop), the upgrade ran after first boot, the timers are
    active and enabled again (verify.py dynamic), and the image carries the hold and the needrestart override
    (verify.py static)."""
    hold = boot1.get('upgrade_hold') if isinstance(boot1.get('upgrade_hold'), dict) else None
    if not boot1 or hold is None:
        c.ok('F17', F17_TITLE, None, 'device', 'no boot 1 upgrade-hold facts')
        return
    forced = hold.get('forced') if isinstance(hold.get('forced'), dict) else {}
    problems = []
    if not forced:
        problems.append('the CI-only unit did not start an upgrade run (no record)')
    at_start = forced.get('first_boot_at_start') or {}
    if forced and at_start.get('ActiveState') != 'activating':
        problems.append(f"first boot was {at_start.get('ActiveState')} when the upgrade run was started, not running")
    if forced and forced.get('start_exit') != 0:
        problems.append(f"systemctl start --no-block apt-daily-upgrade.service exit {forced.get('start_exit')}")
    waiting = [j for j in forced.get('jobs_after_start') or [] if 'apt-daily-upgrade.service start waiting' in j]
    if forced and not waiting:
        problems.append(f"the upgrade run was not held as a waiting job: {forced.get('jobs_after_start')}")
    if forced and (forced.get('upgrade_after_start') or {}).get('apt-daily-upgrade.service') not in ('inactive', 'dead'):
        problems.append(f"apt-daily-upgrade.service was {(forced.get('upgrade_after_start') or {}).get('apt-daily-upgrade.service')} "
                        'right after the start, while first boot ran')
    first = hold.get('first_boot') or {}
    jobs = hold.get('first_boot_jobs') or {}
    same = bool(at_start.get('InvocationID')) and at_start.get('InvocationID') == first.get('InvocationID')
    if not same:
        problems.append('first boot has another invocation than when the upgrade run was started (restarted)')
    if jobs.get('starting') != 1 or jobs.get('stopping') != 0:
        problems.append(f"first boot job messages on boot 1: {jobs.get('starting')} starts, {jobs.get('stopping')} stops "
                        '(must be 1 and 0)')
    if first.get('Result') != 'success' or first.get('ActiveState') != 'active':
        problems.append(f"first boot {first.get('ActiveState')}/{first.get('Result')}")
    finished = usec(first, 'ActiveEnterTimestampMonotonic')
    upgrade = (hold.get('upgrade') or {}).get('apt-daily-upgrade.service') or {}
    began, ended = usec(upgrade, 'InactiveExitTimestampMonotonic'), usec(upgrade, 'ExecMainExitTimestampMonotonic')
    if not finished or not began or began < finished:
        problems.append(f'the upgrade run began at {began} us, first boot finished at {finished} us (monotonic)')
    if not ended or hold.get('jobs_left'):
        problems.append(f"the upgrade run did not finish before the checks: jobs {hold.get('jobs_left')}")
    for name in F17_STATIC:
        if status_of(static, name) != 'pass':
            problems.append(f'verify.py static {name} {status_of(static, name)}')
    for name in F17_DYNAMIC:
        if status_of(dyn1, name) != 'pass':
            problems.append(f'verify.py dynamic {name} {status_of(dyn1, name)}')
    log = (hold.get('unattended_upgrades_log') or {}).get('upgrade_lines') or []
    detail = (f"upgrade run started {forced.get('monotonic_usec')} us while first boot was {at_start.get('ActiveState')}, "
              f"held as {waiting[0] if waiting else 'no waiting job'}; first boot finished {finished} us "
              f"(one start, no stop, same invocation {same}); upgrade began {began} us, ended {ended} us, result "
              f"{upgrade.get('Result')}; timers {hold.get('timers')}; unattended-upgrades log: {log[-2:] or 'nothing'}")
    c.ok('F17', F17_TITLE, not problems, 'device', ('FAIL: ' + '; '.join(problems) + '; ' if problems else '') + detail)


def stand_in_problems(gate, boot2_gate):
    """F12 for one CI-only stand-in (device.sh): only the image's account gate applies to it; the boot skipped
    it; a start without the marker is refused, with the marker it starts, and without it again it is refused."""
    unit, problems = gate['unit'], []
    if gate.get('load_state') != 'loaded' or not gate.get('stand_in') or \
            not str(gate.get('fragment_path')).startswith('/usr/local/lib/systemd/'):
        return [f"{unit}: the CI stand-in is not loaded ({gate.get('load_state')}, {gate.get('fragment_path')})"]
    own = [path for path in gate.get('drop_in_paths') or [] if f'/{unit}.d/' in path]
    where = '/.config/systemd/user/' if gate['scope'] == 'user' else '/etc/systemd/system/'
    if len(own) != 1 or not own[0].endswith(f'/{unit}.d/{ACCOUNT_DROPIN}') or where not in own[0]:
        problems.append(f'{unit}: its drop-ins are {own}, not only the account gate of the image')
    if any(FIRST_BOOT_DROPIN in path for path in gate.get('drop_in_paths') or []):
        problems.append(f'{unit}: the first-boot gate is still there')
    if not gate.get('gate_condition_names_marker'):
        problems.append(f"{unit}: the account gate does not name {gate['id']}.ready")
    boot = gate.get('at_boot') or {}
    if not (boot.get('unit_file_state') == 'enabled' and boot.get('condition_checked') and boot.get('condition') == 'no'
            and boot.get('active') == 'inactive'):
        problems.append(f'{unit}: not skipped at boot 1 ({boot})')
    # the exit code of a start that its condition skipped is recorded, not judged (systemctl reports a skipped
    # job as done); the start with the marker must succeed
    for step, condition, active in (('without_marker', 'no', 'inactive'), ('with_marker', 'yes', 'active'),
                                    ('marker_removed_again', 'no', 'inactive')):
        got = gate.get(step) or {}
        if not ((condition == 'no' or got.get('start_exit') == 0) and got.get('condition_checked_anew')
                and got.get('condition') == condition and got.get('active') == active):
            problems.append(f'{unit} {step}: {got or "not run"}')
    unmet = ' '.join((gate.get('without_marker') or {}).get('unmet') or [])
    if gate['id'] + '.ready' not in unmet:
        problems.append(f"{unit}: systemctl status does not name {gate['id']}.ready as the unmet condition ({unmet[:160]})")
    if not gate.get('marker_made'):
        problems.append(f'{unit}: the marker was not made')
    again = (boot2_gate or {}).get('at_boot') or {}
    if not (again.get('condition') == 'no' and again.get('active') == 'inactive' and again.get('condition_checked')):
        problems.append(f'{unit}: not skipped again at boot 2 ({again or "no data"})')
    return problems


def f12_row(c, stage, boot1, boot2, harness):
    """F12: device.sh adds two CI-only stand-ins under the names of gated units whose packages no scope installs
    (one user, one system unit: woow-pi-vpn-proxy needs a Pi entrance, cockpit-apporo-pi-public a public Apporo
    route); the account gate drop-ins that seal.py wrote into the image decide whether they start. The gated units a
    stage installs for real (stage 2: headscale-ngrok, apporo-cockpit-tunnel) cannot start in CI (no account, private
    images): they must carry the account gate here, and verify.py checks them off (component-account-gated, B13,
    B14). Without the stand-ins F12 is untested: a failure."""
    gates = (boot1.get('gates') or {}).get('gates') or []
    later = {g['unit']: g for g in (boot2.get('gates') or {}).get('gates') or []}
    stand_ins = (harness.get('ci_hook') or {}).get('gate_stand_ins') or {}
    if not gates:
        c.ok('F12', F12_TITLE, None, 'device', 'no gate data')
        return
    problems, tested = [], []
    for gate in gates:
        if gate['unit'] in stand_ins:
            tested.append(f"{gate['unit']} ({gate['scope']})")
            problems += stand_in_problems(gate, later.get(gate['unit']))
        elif not (ACCOUNT_DROPIN in gate.get('dropins', []) and gate.get('gate_condition_names_marker')):
            problems.append(f"{gate['unit']}: no account gate naming {gate['id']}.ready in the image")
    missing = sorted(set(stand_ins) - {g['unit'] for g in gates})
    problems += [f'{unit}: stand-in not in the plan' for unit in missing]
    scopes = {stand_ins.get(g['unit']) for g in gates if g['unit'] in stand_ins}
    if not stand_ins:
        problems.append('the harness record names no CI stand-in (harness.json ci_hook.gate_stand_ins), so no account '
                        'gate was tested')
        c.add('F12', F12_TITLE, 'fail', 'device',
              'FAIL: ' + '; '.join(problems) + f"; none of the {len(gates)} account-gated units is installed in stage "
              f"{stage}")
        return
    if scopes != {'user', 'system'}:
        problems.append(f'stand-ins tested for {sorted(map(str, scopes))}, not for a user and a system unit')
    real = sorted(g['unit'] for g in gates if g.get('load_state') == 'loaded' and g['unit'] not in stand_ins)
    detail = (f"CI-only stand-ins {', '.join(tested)} with the image's account gate: skipped at boot without the "
              "marker (enabled), refused by a start without it (systemctl status names the marker), active with it, "
              "refused again once it is gone, skipped again at boot 2; the other account-gated units: drop-in present "
              f"and naming the marker; account-gated units installed in stage {stage}: " +
              (', '.join(real) + ' (left off: verify.py component-account-gated)' if real else 'none'))
    c.ok('F12', F12_TITLE, not problems, 'device', ('FAIL: ' + '; '.join(problems) + '; ' if problems else '') + detail)


VERIFY_AFTER_TITLE = 'verify.py dynamic passes after the password change and the first-login check'


def pam_rows(c, boot2):
    """Login option A without a screen (boot 2, the last boot): who build.py's systemd-user PAM file lets
    through, then the password change and the first-login check (F5 and the PAM file's removal)."""
    scope = boot2.get('pam_scope') if boot2 else None
    title = "The systemd-user PAM exception covers the service account's expired password only"
    if not scope:
        c.ok('VM-PAM-SCOPE', title, None, 'device', 'no PAM account results from boot 2')
    else:
        expected = {'service_account': 'PAM_SUCCESS', 'vendor_only_service_account': 'PAM_NEW_AUTHTOK_REQD',
                    'other_account_systemd_user': 'PAM_NEW_AUTHTOK_REQD', 'exception_password_expired': 'PAM_SUCCESS',
                    'exception_account_expired': 'PAM_ACCT_EXPIRED'}
        wrong = [f'{k} {scope.get(k)} (expected {v})' for k, v in expected.items() if scope.get(k) != v]
        if not (scope.get('local_file_before') and scope.get('service_account_last_change') == '0'
                and scope.get('other_account_last_change') == '0' and scope.get('cleaned_up')):
            wrong.append(f"setup: local file {scope.get('local_file_before')}, last change "
                         f"{scope.get('service_account_last_change')}/{scope.get('other_account_last_change')}, "
                         f"cleaned up {scope.get('cleaned_up')}, error {scope.get('error')}")
        c.ok('VM-PAM-SCOPE', title, not wrong, 'device',
             ('FAIL: ' + '; '.join(wrong) + '; ' if wrong else '') +
             'pam_acct_mgmt as systemd runs it for a user manager (PAM_SILENT, no authentication): service account with '
             f"its initial password to change {scope.get('service_account')}; the vendor file alone "
             f"{scope.get('vendor_only_service_account')} (why the file exists); another account with an expired initial "
             f"password {scope.get('other_account_systemd_user')}; the same two rules for that account "
             f"{scope.get('exception_password_expired')}, and once the account itself expired "
             f"{scope.get('exception_account_expired')}")
    change = boot2.get('password_change') if boot2 else None
    if not change:
        c.ok('F5', 'Banner removed after change', None, 'device', 'no password change results from boot 2')
        c.ok('VM-PAM-RESTORED', 'After the password change the vendor systemd-user PAM file applies again', None,
             'device', 'no password change results from boot 2')
        c.ok('VM-VERIFY-AFTER-CHANGE', VERIFY_AFTER_TITLE, None, 'device', 'no password change results from boot 2')
        return
    before, after = change.get('before') or {}, change.get('after') or {}
    changed = (change.get('chpasswd') or {}).get('exit_code') == 0 and (change.get('chpasswd') or {}).get('last_change') \
        not in (None, '', '0')
    banner_gone = (before.get('banner_source') and before.get('banner_marker') and before.get('handover_initial_password_present')
                   and not after.get('banner_source')
                   and not after.get('banner_marker') and after.get('compiled_database_shows_old_password') is False
                   and after.get('handover_initial_password_present') is False and after.get('handover_must_change') is False)
    c.add('F5', 'Banner removed after change', 'partial' if changed and banner_gone else 'fail', 'device',
          f"password changed with chpasswd as root (not at the login screen) {changed}; then the first-login check: "
          f"banner source {before.get('banner_source')} -> {after.get('banner_source')}, marker "
          f"{before.get('banner_marker')} -> {after.get('banner_marker')}, compiled login-screen database still shows the "
          f"initial password {after.get('compiled_database_shows_old_password')}, hand-over initial password "
          f"{after.get('handover_initial_password_present')}, must change {after.get('handover_must_change')}")
    check = (change.get('login_check') or {})
    after_verify = change.get('verify_after') or {}
    pam = checks_by_name(after_verify.get('output')).get('service-account-manager-pam') or {}
    restored = (changed and before.get('local_file') is True and after.get('local_file') is False and after.get('vendor_file')
                and after.get('service_account') == 'PAM_SUCCESS' and check.get('Result') == 'success'
                and check.get('timer_unit_file_state') == 'disabled' and pam.get('status') == 'pass')
    c.ok('VM-PAM-RESTORED', 'After the password change the vendor systemd-user PAM file applies again', restored, 'device',
         f"local /etc/pam.d/systemd-user {before.get('local_file')} -> {after.get('local_file')}, vendor file "
         f"{after.get('vendor_file')}; service account through the vendor file {after.get('service_account')}; "
         f"woow-first-login-check.service {check.get('Result')} (start exit {check.get('start_exit')}), timer "
         f"{check.get('timer_unit_file_state')}; verify.py dynamic afterwards: {pam.get('status')} {pam.get('detail', '')[:160]}")
    # the whole verify.py dynamic run after the change: its exit code counts (VM-VERIFY-AFTER-CHANGE)
    verify_report_rows(c, 'VM-VERIFY-AFTER-CHANGE', VERIFY_AFTER_TITLE, 'device', after_verify.get('exit_code'),
                       after_verify.get('output'), 'dynamic')


START_LIMIT = re.compile(r'Start request repeated too quickly|Failed with result|Failed to start')


def start_limit_row(c, folder):
    """Units that failed or hit their start limit during a boot (first-boot journal), as a warning: the checks
    above look at the settled state only."""
    found, read = [], []
    for boot in (1, 2):
        try:
            text = (Path(folder) / f'device/boot{boot}/journal-first-boot.txt').read_text(errors='replace')
        except OSError:
            continue
        read.append(boot)
        for line in text.splitlines():
            if START_LIMIT.search(line):
                match = re.search(r'\]: ([^:]+): ', line) or re.search(r'Failed to start (\S+)', line)
                name = match[1] if match else line[-80:]
                name = re.sub(r'^Failed to start ', '', name)
                if re.fullmatch(r'[0-9a-f]{64}\.service', name):
                    name = f'Podman healthcheck of container {name[:12]}'
                why = START_LIMIT.search(line)[0] + (' (not installed)' if line.endswith('not found.') else '')
                found.append(f'boot {boot}: {name}: {why}')
    unique = sorted(set(found), key=found.index)
    title = 'No unit failed or hit its start limit during the device boots'
    if len(read) < 2:
        c.ok('VM-START-LIMIT', title, None, 'device', f'first-boot journal read for boots {read} only')
        return
    c.add('VM-START-LIMIT', title, 'warn' if unique else 'pass', 'device',
          ('; '.join(unique[:12]) + (f' (+{len(unique) - 12})' if len(unique) > 12 else '')) if unique else
          'no failed start and no start limit in the first-boot journal of either boot')


def env_comparison(device_env, build_env):
    """(secret-like values equal on the device and the build VM, other equal values) as 'file: KEY' lists."""
    copied, settings = [], []
    for name, info in sorted((device_env or {}).items()):
        built = ((build_env or {}).get(name) or {}).get('values') or {}
        for key, entry in sorted((info.get('values') or {}).items()):
            if (built.get(key) or {}).get('sha256') != entry['sha256']:
                continue
            secret = entry.get('url_credential') or ((entry.get('secret_name') or entry.get('random_looking'))
                                                     and not entry.get('path_like'))
            (copied if secret else settings).append(f'{name}: {key}')
    return copied, settings


def g5_row(c, stage, facts1, build):
    """G5: Podman secrets and the release installer's password files must not be the build VM's; in
    the env files, every value that is not the package example's and looks like a secret must not be
    the build VM's (hashes only). Whole env files are compared too and reported: an env file without
    a secret value is the same on every device by design. Device A versus device B needs a second device."""
    names = facts1.get('podman_secret_names') or []
    hashes = facts1.get('podman_secret_sha256') or {}
    same_values = sorted(n for n, h in hashes.items() if (build.get('podman_secret_sha256') or {}).get(n) == h)
    files = facts1.get('secret_files_sha256') or {}
    built_files = build.get('secret_files_sha256') or {}
    same_files = sorted(k for k, v in files.items() if built_files.get(k) == v)
    same_password_files = [k for k in same_files if not k.endswith('.env')]
    env = facts1.get('env_values')
    copied, settings = env_comparison(env, build.get('env_values')) if env is not None else (None, None)
    problems = []
    if stage >= 2 and (not names or len(hashes) != len(names)):
        problems.append('Podman secrets missing or unreadable')
    if same_values:
        problems.append('Podman secret values of the build VM: ' + ', '.join(same_values))
    if same_password_files:
        problems.append('password files of the build VM: ' + ', '.join(same_password_files))
    if env is None:
        problems.append('no env value facts')
    elif copied:
        problems.append('secret-like env values of the build VM: ' + ', '.join(copied))
    if not files:
        problems.append('no secret files')
    detail = (f'{len(names)} Podman secrets, same value as the build VM: {same_values or "none"} (value hashes); '
              f'{len(files)} env and password files, whole file the same as the build VM: {len(same_files)} '
              f'({", ".join(same_files) or "none"}); secret-like env values the same: '
              f'{copied if copied is not None else "not collected"}; other env values the same as the build VM '
              f'(settings the installer writes the same way on every device): {settings or "none"}; '
              'device A versus device B needs a second device')
    if problems:
        detail = 'FAIL: ' + '; '.join(problems) + '; ' + detail
    c.add('G5', 'Service secrets', 'fail' if problems else 'partial', 'device', detail)


def release_provenance(release):
    """provenance.json of the release in this checkout ({} when the release has none)."""
    try:
        return json.loads((Path(__file__).resolve().parents[2] / 'releases' / str(release) / 'provenance.json')
                          .read_text())
    except (OSError, ValueError):
        return {}


NODEJS_TITLE = 'Node.js 20 from the release pin (build VM and device)'


def nodejs_row(c, release, record, build, boot1):
    """B10: the build step vendor-nodejs installs the release's Node.js (provenance.json vendor_packages)
    before release-platform, which then leaves Ubuntu's nodejs and npm out; the image carries it to the device.
    The build installs the package file only, so no NodeSource apt source or key may be configured."""
    pin = ((release_provenance(release).get('vendor_packages') or {}).get('packages') or {}).get('nodejs')
    if not pin:
        c.not_covered('B10', NODEJS_TITLE, f'release {release} pins no Node.js (provenance.json vendor_packages)')
        return
    step = ((record or {}).get('steps') or {}).get('vendor-nodejs')
    machines = (('build VM', (build or {}).get('nodejs')), ('device', ((boot1 or {}).get('facts') or {}).get('nodejs')))
    if record is None or any(facts is None for _, facts in machines):
        c.ok('B10', NODEJS_TITLE, None, 'device', f'build step vendor-nodejs {step}; Node.js facts missing for: '
             + ', '.join(where for where, facts in machines if facts is None))
        return
    problems = [] if step == 'done' else [f'build step vendor-nodejs {step}']
    seen = []
    for where, facts in machines:
        packages = facts.get('packages') or {}
        nodejs = packages.get('nodejs') or {}
        if nodejs.get('status') != 'installed' or nodejs.get('version') != pin['version']:
            problems.append(f"{where}: nodejs {nodejs.get('version')} ({nodejs.get('status') or 'unknown to dpkg'})")
        if facts.get('node_version') != pin.get('node_version'):
            problems.append(f"{where}: node --version {facts.get('node_version')}")
        for name in ('npm', 'libnode109'):  # Ubuntu's npm, and the library of Ubuntu's nodejs 18
            entry = packages.get(name) or {}
            if entry.get('status') not in (None, 'not-installed'):
                problems.append(f"{where}: Ubuntu's {name} {entry.get('version')} ({entry.get('status')})")
        if facts.get('nodesource_apt'):
            problems.append(f"{where}: NodeSource apt files {facts['nodesource_apt']}")
        seen.append(f"{where}: nodejs {nodejs.get('version')} ({nodejs.get('status')}), node {facts.get('node_version')}, "
                    + ', '.join(f"{name} {(packages.get(name) or {}).get('status') or 'unknown to dpkg'}"
                                for name in ('npm', 'libnode109'))
                    + f", NodeSource apt files: {', '.join(facts.get('nodesource_apt') or []) or 'none'}")
    c.ok('B10', NODEJS_TITLE, not problems, 'device', ('FAIL: ' + '; '.join(problems) + '; ' if problems else '')
         + f"pin {pin['version']}, node {pin.get('node_version')} (provenance.json vendor_packages); build step "
         f"vendor-nodejs {step}; " + '; '.join(seen))


def component_rows(c, stage, record, static, dyn1, dyn2, boot1, boot2):
    """B11-B15 (and H15, H20 in a stage that installs those components): each build component the stage installs
    is done in the build record and passes verify.py static and dynamic (both boots); the rest is named."""
    steps = (record or {}).get('steps') or {}
    installed = STAGE_COMPONENTS.get(stage, ())
    for component, (ident, title, beyond) in COMPONENT_ROWS.items():
        if component == 'woowtechbot':
            c.not_covered(ident, title, 'internal-only image; never built or pulled in public CI (outside_ci_scope)')
            continue
        if component not in installed:
            c.not_covered(ident, title, f'not in stage {stage} (stage 2 installs ' + ', '.join(STAGE_COMPONENTS[2]) + ')')
            continue
        step = steps.get('component-' + component)
        checks = {'mcp-edge': (('component-mcp-edge',), ('component-mcp-edge-tokens',)),
                  'hc-watchdog': (('component-hc-watchdog',), ('component-hc-watchdog',)),
                  'headscale-ngrok': (('component-account-gated',), ('component-account-gated',)),
                  'apporo-ingress': (('component-account-gated',), ('component-account-gated',))}[component]
        seen = {f'static {n}': status_of(static, n) for n in checks[0]}
        seen.update({f'boot {b} {n}': status_of(d, n) for b, d in ((1, dyn1), (2, dyn2)) for n in checks[1]})
        bad = {k: v for k, v in seen.items() if v != 'pass'}
        down = []
        if component == 'mcp-edge':
            for boot, report in (('boot 1', boot1), ('boot 2', boot2)):
                containers = {x['name']: x for x in ((report or {}).get('facts') or {}).get('containers') or []}
                if 'woow-mcp-edge' not in containers or not container_healthy(containers['woow-mcp-edge']):
                    down.append(boot)
        good = step == 'done' and not bad and not down
        result = 'fail' if not good else ('partial' if beyond else 'pass')
        gated = COMPONENT_GATED_UNITS.get(component)
        detail = (f"build step {step}; " + ', '.join(f'{k} {v}' for k, v in seen.items()) +
                  (f"; woow-mcp-edge not up and healthy on {', '.join(down)}" if down else '') +
                  (f'; {gate_evidence(gated, boot1, boot2)}' if gated else '') +
                  (f'; not checked here: {beyond}' if beyond else ''))
        c.add(ident, title, result, 'device', detail)
        if component == 'mcp-edge':
            health = (f"woow-mcp-edge not up and healthy on {', '.join(down)}" if down else
                      'woow-mcp-edge up and healthy on both boots')
            c.add('H15', 'MCP edge', result, 'device', f'{health}; path tokens checked by verify.py '
                  f"(component-mcp-edge-tokens: boot 1 {status_of(dyn1, 'component-mcp-edge-tokens')}, "
                  f"boot 2 {status_of(dyn2, 'component-mcp-edge-tokens')}); {beyond}")
        if component == 'hc-watchdog':
            c.add('H20', 'Health-check watchdog', result, 'device',
                  f"podman-hc-watchdog.timer and .path active: boot 1 {status_of(dyn1, 'component-hc-watchdog')}, "
                  f"boot 2 {status_of(dyn2, 'component-hc-watchdog')}")


def boot_gates(report):
    """{unit: gate row} of one boot's account-gate facts (woow-ci-facts gate_tests)."""
    return {g.get('unit'): g for g in ((report or {}).get('gates') or {}).get('gates') or [] if isinstance(g, dict)}


def gate_at_boot(row):
    """What one boot did with a gated unit: systemd skipped it by its condition, or never tried to start it."""
    at = (row or {}).get('at_boot') or {}
    if not at:
        return 'not loaded'
    if not at.get('condition_checked'):
        return 'not attempted (systemd never evaluated its condition)'
    return 'skipped by its account gate' if at.get('condition') == 'no' else f"condition {at.get('condition')}"


def gate_evidence(unit, boot1, boot2):
    """What the boots show of a gated component unit's account gate, and where this run proves that gate when the
    unit itself was never attempted (headscale-ngrok in stage 2: its Network=headscale.network has no network unit
    without Headscale, so nothing starts it): on the real gated units systemd skipped by their condition at boot, and
    on the F12 stand-ins (refused without the marker, started with it)."""
    boots = [(n, boot_gates(b)) for n, b in ((1, boot1), (2, boot2))]
    seen = [f'boot {n}: {gate_at_boot(rows.get(unit))}' for n, rows in boots]
    text = f"{unit} {', '.join(seen)}"
    if any('not attempted' in s for s in seen):
        skipped = sorted({u for _, rows in boots for u, g in rows.items() if u != unit and not g.get('stand_in')
                          and gate_at_boot(g) == 'skipped by its account gate'})
        stand_ins = sorted({u for _, rows in boots for u, g in rows.items() if g.get('stand_in')})
        proof = [f"{', '.join(skipped)} (skipped by its condition at boot)"] if skipped else []
        proof += [f"the F12 stand-ins {', '.join(stand_ins)}"] if stand_ins else []
        text += ('; this run does not exercise its gate (verify.py checks that the loaded unit carries it); the same '
                 'account gate is proven on ' + (' and '.join(proof) if proof else 'no unit of this run'))
    return text


def container_healthy(container):
    status = container.get('status') or ''
    return container.get('state') == 'running' and '(unhealthy)' not in status and '(starting)' not in status


def containers_summary(down, total, where=''):
    """Container part of a row detail, worded so it cannot be read the wrong way round: either all of them are up
    and healthy, or the ones that are not are named. down is a list of names (one boot) or a mapping from a boot
    label to its list of names; the count is of distinct containers, never of per-boot entries, so it never exceeds
    total."""
    noun = 'container' if total == 1 else 'containers'
    per_boot = isinstance(down, dict)
    groups = [(label, list(names)) for label, names in down.items() if names] if per_boot else (
        [('', list(down))] if down else [])
    if not groups:
        return f"{'the 1 container' if total == 1 else f'all {total} containers'} up and healthy{where}"
    distinct = len(dict.fromkeys(n for _, names in groups for n in names))
    listed = '; '.join(f"{label}: {', '.join(names)}" if label else ', '.join(names) for label, names in groups)
    return (f"containers not up and healthy: {listed} ({distinct} of {total} {noun} down"
            f"{' on at least one boot' if per_boot else ''})")


def package_row(c, ident, title, app, spec, boot1, boot2):
    """H3, H4, H13 in stage 2: the package's own smoke test on the device, and its containers on both boots."""
    _, _, names, browser = spec
    smoke = (boot1 or {}).get('smoke')
    if not smoke:
        c.ok(ident, title, None, 'device', 'no smoke result from boot 1')
        return
    code = ((smoke.get('results') or {}).get(app) or {}).get('exit_code')
    lines = ((smoke.get('checks') or {}).get(app) or '').splitlines()
    fails = [line for line in lines if re.match(r'(FAIL|not ok)\b', line)]
    warnings = [line for line in lines if line.startswith('WARN')]
    down = {}
    for boot, report in (('boot 1', boot1), ('boot 2', boot2)):
        containers = {x['name']: x for x in ((report or {}).get('facts') or {}).get('containers') or []}
        down[boot] = [n for n in names if n not in containers or not container_healthy(containers[n])]
    good = code == 0 and not any(down.values())
    c.add(ident, title, 'partial' if good else 'fail', 'device',
          f"smoke.py --apps {app}: exit {code}, {len(lines) - len(fails) - len(warnings)} PASS, {len(fails)} FAIL, "
          f"{len(warnings)} WARN" + (f" ({'; '.join((fails + warnings)[:5])})" if fails or warnings else '')
          + f"; {containers_summary(down, len(names), ' on both boots')}; still needs a person (why the row is partial, "
          f"not pass): {browser}")


def remote_access(c, boot1, build, dyn1, release):
    """G4, G6, H21, H22: RustDesk and Tailscale, when the release installs them (remote build steps)."""
    facts1 = boot1.get('facts') or {}
    rustdesk, tailscale = facts1.get('rustdesk') or {}, facts1.get('tailscale') or {}
    if not boot1:
        for ident, title in (('G4', 'RustDesk'), ('G6', 'Tailscale'), ('H22', 'Tailscale')):
            c.ok(ident, title, None, 'device', 'no boot 1 report')
        c.not_covered('H21', 'RustDesk', 'connecting needs another computer and the RustDesk relay')
        return
    if rustdesk.get('installed'):
        hand = boot1.get('handover') or {}
        build_id = (build.get('rustdesk') or {}).get('id_sha256')
        new_id = bool(rustdesk.get('id_sha256')) and rustdesk.get('id_sha256') != build_id
        good = new_id and hand.get('rustdesk_id_present') and hand.get('rustdesk_password_present') and \
            status_of(dyn1, 'rustdesk-id-new') == 'pass'
        c.add('G4', 'RustDesk', 'partial' if good else 'fail', 'device',
              f"device ID differs from the build VM {new_id} (hashes only); hand-over has an ID "
              f"{hand.get('rustdesk_id_present')} and a password {hand.get('rustdesk_password_present')}; "
              f"rustdesk-id-new {status_of(dyn1, 'rustdesk-id-new')}; logging in with the password needs another computer")
    else:
        c.not_covered('G4', 'RustDesk', 'RustDesk is not installed by release ' + str(release))
    c.not_covered('H21', 'RustDesk', 'connecting needs another computer and the RustDesk relay')
    if tailscale.get('installed'):
        # logged out: NeedsLogin. 'Stopped' (tailscale down) can still hold a node key, an unknown state
        # proves nothing; the checklist asks for 'Logged out / needs login'.
        state = tailscale.get('backend_state')
        out = state == 'NeedsLogin'
        c.ok('G6', 'Tailscale', out and status_of(dyn1, 'tailscale-not-joined') == 'pass', 'device',
             f"backend state {state}; tailscale-not-joined {status_of(dyn1, 'tailscale-not-joined')}")
        c.ok('H22', 'Tailscale', out, 'device', f'installed, backend state {state}')
    else:
        c.not_covered('G6', 'Tailscale', 'Tailscale is not installed by release ' + str(release))
        c.not_covered('H22', 'Tailscale', 'Tailscale is not installed by release ' + str(release))


def probe_summary(path):
    try:
        lines = [line.split('\t') for line in Path(path).read_text().splitlines() if line]
    except OSError:
        return None
    kinds = {}
    for line in lines:
        message = line[2] if len(line) > 2 else ''
        kind = re.sub(r'\d+', 'N', message)[:80]
        kinds[kind] = kinds.get(kind, 0) + 1
    return {'attempts': len(lines), 'succeeded': sum(1 for line in lines if len(line) > 1 and line[1] == '0'),
            'outcomes': kinds}


def markdown(checklist, run_url=None):
    lines = [f'## Golden image VM end-to-end: release {checklist.release}, stage {checklist.stage}', '']
    if run_url:
        lines += [f'Run: {run_url}', '']
    counts = {}
    for row in checklist.rows:
        counts[row['result']] = counts.get(row['result'], 0) + 1
    lines += ['Results: ' + ', '.join(f'{k} {v}' for k, v in sorted(counts.items())), '',
              '| ID | Check | Result | Log step | Detail |', '| --- | --- | --- | --- | --- |']
    for row in checklist.rows:
        result = row['result'].upper() + (' (known lock gap)' if row.get('known_lock_gap') else '')
        detail = str(row['detail']).replace('|', '/').replace('\n', ' ')
        lines.append(f"| {row['id']} | {row['title']} | {result} | {row['evidence_step']} | {detail[:600]} |")
    gaps = [r for r in checklist.rows if r.get('known_lock_gap')]
    if gaps:
        lines += ['', 'Known lock gaps (failures, reported as failures):']
        lines += [f"- {r['id']}: {r['known_lock_gap']}" for r in gaps]
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('results', type=Path)
    parser.add_argument('--commit', default=os.environ.get('GITHUB_SHA'))
    parser.add_argument('--stage', type=int, default=1)
    parser.add_argument('--run-url')
    args = parser.parse_args(argv)
    checklist = evaluate(args.results, args.commit, args.stage)
    data = {'release': checklist.release, 'stage': checklist.stage, 'run_url': args.run_url, 'rows': checklist.rows,
            'failing': [r['id'] for r in checklist.failing()],
            'known_lock_gaps': {r['id']: r['known_lock_gap'] for r in checklist.rows if r.get('known_lock_gap')}}
    (args.results / 'checklist.json').write_text(json.dumps(data, indent=2) + '\n')
    text = markdown(checklist, args.run_url)
    (args.results / 'checklist.md').write_text(text)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a') as stream:
            stream.write(text)
    print(text)
    if data['failing']:
        print('failing or not run: ' + ', '.join(data['failing']), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
