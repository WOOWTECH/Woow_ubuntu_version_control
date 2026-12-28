#!/usr/bin/env python3
"""Compare an install.sh --dry-run log with what the written procedure expects (apply-plan steps 2 and 3).

  dryrun_gate.py <profile> <log file>

Profiles:
  emqx-before-upgrade       the EMQX candidate (main + the start gate of PR #24) on the 937ab4b1 install: exactly
                            the predicted lines ("anything else: stop"): the unit and the new gate script change
  emqx-after-upgrade        the same checkout again after upgrade.sh: nothing left to change
  nextcloud-before-install  the Nextcloud candidate (maint/image-v1 + the restart wait and bridge MAC pin of PR #17)
                            on the 19a7609 install: exactly the predicted lines: the office and the gateway unit change
  nextcloud-after-install   the same checkout again after install.sh: nothing left to change

Every non-empty line must match an allowed pattern, every required pattern must match a line, no forbidden
pattern may match. For the two before-profiles the required lines are all the allowed ones: the dry run must print
exactly the predicted lines (the rehearsal's lines of rehearse/emqx/dryrun-*.log and rehearse/nextcloud/
dryrun-284266a.log, plus what the candidates add: EMQX installs config/listener-gate.sh, Nextcloud's gateway unit gains
the bridge MAC pin). Prints one JSON object; exit 0 when the log passes.
"""
import json
import re
import sys

COMMON_ALLOWED = (
    r'install\.sh: systemd private socket is live \(healthcheck timers can be created\)',
    r'install\.sh: linger already enabled for \S+',
    r'install\.sh: dry-run complete; nothing was changed',
)
EMQX_COMMON = COMMON_ALLOWED + (
    r'install\.sh: podman \S+ \(>= 4\.9\)',
    r'install\.sh: WARNING: \S+/\.config/emqx/emqx\.env lacks keys that emqx\.env\.example defines: '
    r'WOOW_EMQX_HA_DISCOVERY_USER \(copy them from \S+/config/emqx\.env\.example\)',
    r'install\.sh: container woow-emqx is already managed by emqx\.service',
    r'install\.sh: container woow-emqx-entrance is already managed by emqx-entrance\.service',
    r'install\.sh: dry-run ok: 5 Quadlet file\(s\), 5 unit\(s\) verified',
    r'install\.sh: secret woow-emqx-dashboard-password exists \(kept\)',
    r'install\.sh: secret woow-emqx-node-cookie exists \(kept\)',
    r'install\.sh: secret woow-emqx-mqtt-password exists \(kept\)',
    r'install\.sh: secret woow-emqx-mqtt-bootstrap exists and matches its source',
)
NEXTCLOUD_COMMON = COMMON_ALLOWED + (
    r'install\.sh: podman \S+ \(>= 4\.9\.3\)',
    r'install\.sh: container nextcloud-db is already managed by nextcloud-db\.service',
    r'install\.sh: container nextcloud-redis is already managed by nextcloud-redis\.service',
    r'install\.sh: container nextcloud-app is already managed by nextcloud-app\.service',
    r'install\.sh: container nextcloud-office is already managed by nextcloud-office\.service',
    r'install\.sh: container nextcloud-gateway is already managed by nextcloud-gateway\.service',
    r'install\.sh: dry-run ok: 6 Quadlet file\(s\), 9 unit\(s\) verified',
    r'install\.sh: secret nextcloud-db-password exists \(kept\)',
    r'install\.sh: secret nextcloud-admin-password exists \(kept\)',
    r'install\.sh: secret nextcloud-office-password exists \(kept\)',
)
EMQX_CHANGE = (
    r'install\.sh: \[dry-run\] would create the placeholder secret woow-emqx-ngrok-authtoken',
    r'install\.sh: \[dry-run\] would write \S+/\.config/containers/systemd/emqx\.container',
    r'install\.sh: \[dry-run\] would write \S+/\.config/emqx/listener-gate\.sh',
    r'install\.sh: changed: (emqx\.container config/listener-gate\.sh|config/listener-gate\.sh emqx\.container) ?',
)
NEXTCLOUD_CHANGE = (
    r'install\.sh: \[dry-run\] would write \S+/\.config/containers/systemd/nextcloud-gateway\.container',
    r'install\.sh: \[dry-run\] would write \S+/\.config/containers/systemd/nextcloud-office\.container',
    r'install\.sh: changed: (nextcloud-gateway\.container nextcloud-office\.container|'
    r'nextcloud-office\.container nextcloud-gateway\.container) ?',
    r'install\.sh: \[dry-run\] would install \S+/\.config/nextcloud/gateway\.conf',
)
NOTHING_TO_DO = (r'changed:', r'would write', r'would create', r'would install', r'would restart', r'would pull')

PROFILES = {
    'emqx-before-upgrade': {
        'allowed': EMQX_COMMON + EMQX_CHANGE,
        'required': EMQX_COMMON + EMQX_CHANGE,
        'forbidden': (r'would restart',),
    },
    'emqx-after-upgrade': {
        'allowed': EMQX_COMMON + (r'install\.sh: secret woow-emqx-ngrok-authtoken exists \(kept\)',),
        'required': (r'install\.sh: dry-run ok: 5 Quadlet file\(s\), 5 unit\(s\) verified',
                     r'install\.sh: dry-run complete; nothing was changed'),
        'forbidden': NOTHING_TO_DO,
    },
    'nextcloud-before-install': {
        'allowed': NEXTCLOUD_COMMON + NEXTCLOUD_CHANGE,
        'required': NEXTCLOUD_COMMON + NEXTCLOUD_CHANGE,
        'forbidden': (r'would restart',),
    },
    'nextcloud-after-install': {
        'allowed': NEXTCLOUD_COMMON,
        'required': (r'install\.sh: dry-run ok: 6 Quadlet file\(s\), 9 unit\(s\) verified',
                     r'install\.sh: dry-run complete; nothing was changed'),
        'forbidden': NOTHING_TO_DO,
    },
}


def gate(profile, text):
    spec = PROFILES[profile]
    allowed = [re.compile(p + r'\s*$') for p in spec['allowed']]
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    unexpected = [line for line in lines if not any(p.match(line) for p in allowed)]
    missing = [p for p in spec['required'] if not any(re.match(p + r'\s*$', line) for line in lines)]
    forbidden = [line for line in lines if any(re.search(p, line) for p in spec['forbidden'])]
    return {'profile': profile, 'ok': not unexpected and not missing and not forbidden, 'lines': len(lines),
            'unexpected': unexpected, 'missing': missing, 'forbidden': forbidden}


def main(argv):
    if len(argv) != 2 or argv[0] not in PROFILES:
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[1], encoding='utf-8', errors='replace') as handle:
        result = gate(argv[0], handle.read())
    print(json.dumps(result, indent=1))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
