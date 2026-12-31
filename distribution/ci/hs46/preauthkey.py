#!/usr/bin/env python3
"""CI only (hs46): a pre-auth key for the rehearsal user, then find it again (informational).

    preauthkey.py seed   <out.json>
    preauthkey.py verify <out.json>

The key value never reaches a log: it is registered with ::add-mask:: on file descriptor 3 (the
job console) and stored as the podman secret hs46-probe-preauthkey so collect.sh masks it too.
The JSON holds ids, counts and booleans only.
"""
import json
import os
import subprocess
import sys

USER = 'rb1-probe'


def sh(args, data=None):
    return subprocess.run(args, input=data, capture_output=True, text=True, timeout=120)


def hs(*args):
    return sh(['podman', 'exec', 'headscale', 'headscale', *args])


def user_id():
    p = hs('users', 'list', '-o', 'json')
    users = json.loads(p.stdout or '[]') or []
    if isinstance(users, dict):
        users = users.get('users', [])
    for u in users:
        if u.get('name') == USER:
            return str(u.get('id'))
    return None


def keys(uid):
    for args in (('preauthkeys', 'list', '--user', uid, '-o', 'json'), ('preauthkeys', 'list', '-o', 'json')):
        p = hs(*args)
        if p.returncode == 0:
            try:
                v = json.loads(p.stdout or '[]') or []
            except ValueError:
                continue
            return v if isinstance(v, list) else v.get('pre_auth_keys', v.get('preAuthKeys', []))
    return None


def main():
    mode, out = sys.argv[1:3]
    res = {'mode': mode}
    uid = user_id()
    res['user_found'] = uid is not None
    ok = False
    if uid:
        if mode == 'seed':
            p = hs('preauthkeys', 'create', '--user', uid, '--expiration', '24h', '--reusable', '-o', 'json')
            res['create_rc'] = p.returncode
            if p.returncode == 0:
                try:
                    v = json.loads(p.stdout)
                    key = v.get('key') if isinstance(v, dict) else None
                except ValueError:
                    key = None
                if key:
                    os.write(3, f'::add-mask::{key}\n'.encode())
                    sh(['podman', 'secret', 'rm', 'hs46-probe-preauthkey'])
                    sh(['podman', 'secret', 'create', 'hs46-probe-preauthkey', '-'], data=key)
                    res['key_id'] = v.get('id')
        ks = keys(uid)
        res['keys_listed'] = len(ks) if ks is not None else None
        if mode == 'seed':
            ok = res.get('create_rc') == 0 and bool(ks)
            res_file = os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'hs46-private', 'preauthkey-id')
            if res.get('key_id') is not None:
                open(res_file, 'w').write(str(res['key_id']))
        else:
            res_file = os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'hs46-private', 'preauthkey-id')
            want = open(res_file).read().strip() if os.path.exists(res_file) else None
            res['seeded_key_found'] = bool(ks) and want is not None and any(str(k.get('id')) == want for k in ks)
            ok = res['seeded_key_found']
    res['pass'] = ok
    json.dump(res, open(out, 'w'), indent=2, sort_keys=True)
    print(json.dumps(res, sort_keys=True))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
