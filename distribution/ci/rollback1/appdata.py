#!/usr/bin/env python3
"""CI only: application data the wave 1 way-back rehearsal writes and finds again.

    appdata.py seed   <app> <out.json>
    appdata.py verify <app> <out.json>

n8n        an owner account (POST /rest/owner/setup, throwaway password) and a workflow imported
           with the n8n CLI; verify: both rows in PostgreSQL, and a login with the password
LiteLLM    a virtual key (POST /key/generate with the job's own master key); verify: the key
           itself authenticates GET /key/info and carries its alias
Headscale  a user and a registered node (debug create-node + auth register); verify: both listed

Generated credentials (the n8n password, the LiteLLM key, the Headscale registration ID) are
registered with ::add-mask:: on file descriptor 3 (the job console) before they exist anywhere
else, and kept as podman secrets rb1-probe-* so collect.sh masks them in every log too. Nothing
prints a value; the JSON holds names, counts and booleans.
"""
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

N8N = 'http://127.0.0.1:15678'
LITELLM = 'http://127.0.0.1:4000'
N8N_EMAIL = 'rb1-probe@example.com'
WF_NAME = 'rb1-probe-workflow'
KEY_ALIAS = 'rb1-probe-key'
HS_USER = 'rb1-probe'
HS_NODE = 'rb1-node'


def mask(value):
    try:
        os.write(3, f'::add-mask::{value}\n'.encode())
    except OSError:
        pass


def sh(args, data=None, timeout=180):
    return subprocess.run(args, input=data, capture_output=True, text=True, timeout=timeout)


def secret_put(name, value):
    sh(['podman', 'secret', 'rm', name])
    proc = sh(['podman', 'secret', 'create', name, '-'], data=value)
    if proc.returncode != 0:
        raise SystemExit(f'cannot store {name}')


def secret_get(name):
    proc = sh(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}', name])
    if proc.returncode != 0:
        raise SystemExit(f'cannot read {name}')
    return proc.stdout.strip()


def http(method, url, body=None, headers=None, retries=30):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {'Content-Type': 'application/json', **(headers or {})}
    last = None
    for _ in range(retries):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return e.code, e.read().decode('utf-8', 'replace')
            last = e.code
        except Exception as e:  # noqa: BLE001 - connection refused while starting
            last = type(e).__name__
        time.sleep(5)
    return 0, f'no answer ({last})'


def psql(container, sql):
    return sh(['podman', 'exec', container, 'sh', '-c',
               'psql -X -q -t -A -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "${POSTGRES_DB:-$POSTGRES_USER}" -c "$1"',
               'sh', sql])


# ---- n8n ------------------------------------------------------------------------------------------
def n8n_seed(res):
    password = 'Rb1' + secrets.token_hex(10) + '9'
    mask(password)
    secret_put('rb1-probe-n8n-password', password)
    status, _ = http('POST', f'{N8N}/rest/owner/setup',
                     {'email': N8N_EMAIL, 'firstName': 'Rollback', 'lastName': 'Probe', 'password': password})
    res['owner_setup_status'] = status
    wf = {'id': 'rb1ProbeWf000001', 'name': WF_NAME, 'active': False, 'settings': {}, 'connections': {},
          'nodes': [{'parameters': {}, 'id': str(uuid.uuid4()), 'name': 'Manual Trigger',
                     'type': 'n8n-nodes-base.manualTrigger', 'typeVersion': 1, 'position': [0, 0]}]}
    tmp = os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'rb1-workflow.json')
    with open(tmp, 'w') as f:
        json.dump(wf, f)
    cp = sh(['podman', 'cp', tmp, 'n8n:/tmp/rb1-workflow.json'])
    imp = sh(['podman', 'exec', 'n8n', 'n8n', 'import:workflow', '--input=/tmp/rb1-workflow.json'], timeout=300)
    res['workflow_import_rc'] = cp.returncode or imp.returncode
    if res['workflow_import_rc']:
        print('workflow import output (tail):\n' + (cp.stderr + imp.stdout + imp.stderr)[-1500:])
    n8n_verify(res, login=True)
    return status == 200 and res['workflow_import_rc'] == 0


def n8n_verify(res, login=True):
    u = psql('n8n-postgres', f"SELECT count(*) FROM \"user\" WHERE email = '{N8N_EMAIL}';")
    w = psql('n8n-postgres', f"SELECT count(*) FROM workflow_entity WHERE name = '{WF_NAME}';")
    res['owner_rows'] = u.stdout.strip() if u.returncode == 0 else f'query failed: {u.stderr.strip()[:200]}'
    res['workflow_rows'] = w.stdout.strip() if w.returncode == 0 else f'query failed: {w.stderr.strip()[:200]}'
    ok = res['owner_rows'] == '1' and res['workflow_rows'] == '1'
    if login:
        password = secret_get('rb1-probe-n8n-password')
        status, _ = http('POST', f'{N8N}/rest/login', {'emailOrLdapLoginId': N8N_EMAIL, 'password': password})
        res['login_status'] = status
        ok = ok and status == 200
    return ok


# ---- LiteLLM --------------------------------------------------------------------------------------
def litellm_seed(res):
    master = secret_get('litellm-master-key')
    mask(master)
    status, body = http('POST', f'{LITELLM}/key/generate', {'key_alias': KEY_ALIAS},
                        {'Authorization': f'Bearer {master}'})
    res['key_generate_status'] = status
    if status != 200:
        return False
    key = json.loads(body).get('key', '')
    mask(key)
    if not key:
        return False
    secret_put('rb1-probe-litellm-key', key)
    return litellm_verify(res)


def litellm_verify(res):
    key = secret_get('rb1-probe-litellm-key')
    status, body = http('GET', f'{LITELLM}/key/info', None, {'Authorization': f'Bearer {key}'})
    res['key_info_status'] = status
    alias = ''
    if status == 200:
        try:
            alias = (json.loads(body).get('info') or {}).get('key_alias', '')
        except ValueError:
            pass
    res['key_alias_found'] = alias == KEY_ALIAS
    return status == 200 and alias == KEY_ALIAS


# ---- Headscale ------------------------------------------------------------------------------------
def hs(*args):
    return sh(['podman', 'exec', 'headscale', 'headscale', *args])


def hs_list(kind):
    proc = hs(kind, 'list', '-o', 'json')
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout or '[]') or []
    except ValueError:
        return None


def headscale_seed(res):
    c = hs('users', 'create', HS_USER)
    res['user_create_rc'] = c.returncode
    auth_id = 'hskey-authreq-' + secrets.token_urlsafe(18)[:24]
    mask(auth_id)
    secret_put('rb1-probe-hs-authid', auth_id)
    n = hs('debug', 'create-node', '--name', HS_NODE, '--user', HS_USER, '--key', auth_id)
    res['create_node_rc'] = n.returncode
    r = hs('auth', 'register', '--auth-id', auth_id, '--user', HS_USER)
    res['auth_register_rc'] = r.returncode
    if n.returncode or r.returncode:
        print('headscale node output (tail, names only):')
        for proc in (n, r):
            print((proc.stdout + proc.stderr).replace(auth_id, '***')[-800:])
    return headscale_verify(res) and c.returncode == 0


def headscale_verify(res):
    users = hs_list('users')
    nodes = hs_list('nodes')
    res['user_found'] = users is not None and any(u.get('name') == HS_USER for u in users)
    res['node_found'] = nodes is not None and any(HS_NODE in (x.get('name'), x.get('given_name'), x.get('givenName'))
                                                  for x in nodes)
    res['nodes_total'] = len(nodes) if nodes is not None else None
    return res['user_found'] and res['node_found']


def main():
    mode, app, out = sys.argv[1:4]
    res = {'app': app, 'mode': mode}
    if mode == 'seed':
        ok = {'n8n': n8n_seed, 'litellm': litellm_seed, 'headscale': headscale_seed}[app](res)
    else:
        ok = {'n8n': n8n_verify, 'litellm': litellm_verify, 'headscale': headscale_verify}[app](res)
    res['pass'] = bool(ok)
    with open(out, 'w') as f:
        json.dump(res, f, indent=2, sort_keys=True)
    print(json.dumps(res, sort_keys=True))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
