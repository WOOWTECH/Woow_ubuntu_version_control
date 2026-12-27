#!/usr/bin/env python3
"""Unit and container snapshots for the update-path CI run, and what restarted between two of them.

  take <file>             systemd (user and system) unit facts and the containers, as JSON
  diff <before> <after>   which units started again and which containers were replaced; JSON on stdout

A unit counts as restarted when its InvocationID or ActiveEnterTimestampMonotonic changed; a container when its ID
or StartedAt changed. Transient units (podman health checks) and the oneshot cron service are not tracked.
"""
import json
import subprocess
import sys

USER_UNITS = ('emqx.service', 'emqx-entrance.service', 'emqx-network.service', 'emqx-data-volume.service',
              'emqx-log-volume.service', 'nextcloud.target', 'nextcloud-network.service', 'nextcloud-db.service',
              'nextcloud-redis.service', 'nextcloud-app.service', 'nextcloud-office.service',
              'nextcloud-gateway.service', 'nextcloud-cron.timer', 'apporo-cockpit-pwa.service')
# cockpit.service is socket activated; the main Cockpit probe keeps it running, so a new invocation is a restart.
SYSTEM_UNITS = ('cockpit.socket', 'cockpit.service', 'woowtech-cockpit-backup-schedule.timer',
                'cockpit-apporo-pi-public.service', 'cockpit-apporo-pi-local.service')
PROPS = ('Id', 'LoadState', 'ActiveState', 'SubState', 'InvocationID', 'ActiveEnterTimestampMonotonic', 'NRestarts',
         'MainPID')


def show(unit, user):
    command = ['systemctl'] + (['--user'] if user else []) + ['show', '--property=' + ','.join(PROPS), '--', unit]
    out = subprocess.run(command, capture_output=True, text=True, check=False).stdout
    facts = {}
    for line in out.splitlines():
        key, _, value = line.partition('=')
        facts[key] = value
    return facts


def containers():
    out = subprocess.run(['podman', 'ps', '-a', '--format', 'json'], capture_output=True, text=True, check=False)
    try:
        rows = json.loads(out.stdout or '[]')
    except ValueError:
        rows = []
    found = {}
    for row in rows:
        names = row.get('Names') or []
        name = names[0] if names else row.get('Id', '')[:12]
        found[name] = {'id': row.get('Id', ''), 'started_at': row.get('StartedAt'), 'state': row.get('State', ''),
                       'image_id': row.get('ImageID', '')}
    return found


def take(path):
    data = {'user_units': {u: show(u, True) for u in USER_UNITS},
            'system_units': {u: show(u, False) for u in SYSTEM_UNITS},
            'containers': containers()}
    with open(path, 'w', encoding='utf-8') as out:
        json.dump(data, out, indent=1, sort_keys=True)
    return 0


def restarted_units(before, after):
    changed = []
    for scope in ('user_units', 'system_units'):
        for unit, old in before.get(scope, {}).items():
            new = after.get(scope, {}).get(unit, {})
            if old.get('LoadState') != 'loaded' and new.get('LoadState') != 'loaded':
                continue
            if (old.get('InvocationID') != new.get('InvocationID')
                    or old.get('ActiveEnterTimestampMonotonic') != new.get('ActiveEnterTimestampMonotonic')):
                changed.append(unit)
    return sorted(changed)


def replaced_containers(before, after):
    old, new = before.get('containers', {}), after.get('containers', {})
    replaced = sorted(n for n in old if n in new and (old[n]['id'] != new[n]['id']
                                                      or old[n]['started_at'] != new[n]['started_at']))
    return replaced, sorted(n for n in new if n not in old), sorted(n for n in old if n not in new)


def diff(before_path, after_path):
    with open(before_path, encoding='utf-8') as handle:
        before = json.load(handle)
    with open(after_path, encoding='utf-8') as handle:
        after = json.load(handle)
    replaced, added, removed = replaced_containers(before, after)
    inactive = sorted(u for u, f in after.get('user_units', {}).items()
                      if f.get('LoadState') == 'loaded' and f.get('ActiveState') != 'active')
    print(json.dumps({'restarted_units': restarted_units(before, after), 'replaced_containers': replaced,
                      'new_containers': added, 'removed_containers': removed,
                      'inactive_user_units_after': inactive}, sort_keys=True))
    return 0


def main(argv):
    if len(argv) == 2 and argv[0] == 'take':
        return take(argv[1])
    if len(argv) == 3 and argv[0] == 'diff':
        return diff(argv[1], argv[2])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
