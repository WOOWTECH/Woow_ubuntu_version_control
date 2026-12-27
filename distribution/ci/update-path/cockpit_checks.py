#!/usr/bin/env python3
"""Cockpit checks for the update-path CI run: the services helper's app settings calls and the pages over HTTPS.

  settings-get   <helper> <owner> <unit>              app-settings-get as the Cockpit page sends it (through sudo)
  settings-apply <helper> <owner> <unit> <json>       app-settings-apply with <json> on stdin
  wait-apply     <helper> <owner> <unit> <id> <secs>  poll app-settings-get until run <id> finished
  ui             <user> <password file>               log in to cockpit-ws and load the add-on pages
  entrance-page  <base> <user> <password file> <path> <sha256>
                                                      log in through an entrance (the Apporo frontend on loopback)
                                                      and compare the sha256 of one add-on file it serves

The helper is run as root (sudo), exactly as Cockpit's superuser channel runs it. Every subcommand prints one JSON
object. Password values never reach stdout: the helper masks them and the UI login password is read from a file.
CI only (a throwaway GitHub-hosted runner).
"""
import base64
import hashlib
import json
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

PAGES = ('woowtechservices', 'woowtechbackup', 'woowtechapps')


def helper(path, args, stdin=''):
    command = ['sudo', '-n', '/usr/bin/python3', '-I', path, *args]
    proc = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=300, check=False)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    try:
        data = json.loads(lines[-1]) if lines else {}
    except ValueError:
        data = {'unreadable': lines[-1][:300]}
    return proc.returncode, data


def summarize_get(data):
    """The parts of a get answer the checks use (no values of password fields)."""
    keep = {k: data.get(k) for k in ('ok', 'schema', 'engine', 'app', 'code', 'message', 'error') if k in data}
    if isinstance(data.get('values'), dict):
        keep['log_level'] = data['values'].get('log_level')
        keep['bind'] = data['values'].get('bind')
    if isinstance(data.get('apply'), dict):
        keep['apply'] = {k: data['apply'].get(k) for k in ('id', 'state', 'kind', 'code', 'changes', 'restart')
                         if k in data['apply']}
    if isinstance(data.get('package_version'), (str, dict)):
        keep['package_version'] = data['package_version']
    return keep


def cmd_settings_get(path, owner, unit):
    code, data = helper(path, ['app-settings-get', f'user:{owner}', unit])
    print(json.dumps({'exit': code, **summarize_get(data)}, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_settings_apply(path, owner, unit, request):
    code, data = helper(path, ['app-settings-apply', f'user:{owner}', unit], stdin=request)
    keep = {k: data.get(k) for k in ('ok', 'id', 'state', 'code', 'field', 'message', 'error') if k in data}
    print(json.dumps({'exit': code, **keep}, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_wait_apply(path, owner, unit, run_id, seconds):
    deadline = time.monotonic() + float(seconds)
    last = {}
    while time.monotonic() < deadline:
        _, data = helper(path, ['app-settings-get', f'user:{owner}', unit])
        last = summarize_get(data)
        run = last.get('apply') or {}
        if run.get('id') == run_id and run.get('state') in ('succeeded', 'failed', 'interrupted'):
            print(json.dumps({'finished': True, **last}, ensure_ascii=False, sort_keys=True))
            return 0 if run.get('state') == 'succeeded' else 1
        time.sleep(3)
    print(json.dumps({'finished': False, **last}, ensure_ascii=False, sort_keys=True))
    return 1


def cmd_ui(user, password_file):
    with open(password_file, encoding='utf-8') as handle:
        password = handle.read().strip('\r\n')
    context = ssl._create_unverified_context()  # cockpit-ws's own self-signed certificate on the runner
    base = 'https://127.0.0.1:9090'
    token = base64.b64encode(f'{user}:{password}'.encode()).decode()
    result = {'login': None, 'pages': {}, 'manifests_has': {}}
    request = urllib.request.Request(base + '/cockpit/login', headers={'Authorization': 'Basic ' + token})
    try:
        with urllib.request.urlopen(request, context=context, timeout=30) as response:
            result['login'] = response.status
            cookies = [v.split(';', 1)[0] for k, v in response.headers.items() if k.lower() == 'set-cookie']
    except urllib.error.HTTPError as error:
        result['login'] = error.code
        try:
            body = error.read(600).decode('utf-8', 'replace')
        except OSError:
            body = ''
        result['login_error'] = ' '.join(body.split())[:300]  # Cockpit's own error text (never the password)
        print(json.dumps(result, sort_keys=True))
        return 1
    cookie = '; '.join(cookies)

    def get(path):
        req = urllib.request.Request(base + path, headers={'Cookie': cookie})
        try:
            with urllib.request.urlopen(req, context=context, timeout=30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b''

    status, body = get('/cockpit/@localhost/manifests.json')
    result['manifests'] = status
    try:
        manifests = json.loads(body.decode('utf-8')) if status == 200 else {}
    except ValueError:
        manifests = {}
    ok = result['login'] == 200 and status == 200
    for page in PAGES:
        code, html = get(f'/cockpit/@localhost/{page}/index.html')
        result['pages'][page] = code
        result['manifests_has'][page] = page in manifests
        ok = ok and code == 200 and b'<html' in html.lower() and page in manifests
    result['ok'] = ok
    print(json.dumps(result, sort_keys=True))
    return 0 if ok else 1


def login_cookie(base, user, password_file, context):
    """(login status, Cookie header) of a Basic login at <base>/cockpit/login."""
    with open(password_file, encoding='utf-8') as handle:
        password = handle.read().strip('\r\n')
    token = base64.b64encode(f'{user}:{password}'.encode()).decode()
    request = urllib.request.Request(base + '/cockpit/login', headers={'Authorization': 'Basic ' + token})
    try:
        with urllib.request.urlopen(request, context=context, timeout=30) as response:
            cookies = [v.split(';', 1)[0] for k, v in response.headers.items() if k.lower() == 'set-cookie']
            return response.status, '; '.join(cookies)
    except urllib.error.HTTPError as error:
        return error.code, ''


def cmd_entrance_page(base, user, password_file, path, expected):
    context = ssl._create_unverified_context()
    login, cookie = login_cookie(base.rstrip('/'), user, password_file, context)
    result = {'login': login, 'path': path, 'expected': expected[:16]}
    if login != 200:
        print(json.dumps({**result, 'ok': False}, sort_keys=True))
        return 1
    request = urllib.request.Request(base.rstrip('/') + path, headers={'Cookie': cookie})
    try:
        with urllib.request.urlopen(request, context=context, timeout=30) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, b''
    got = hashlib.sha256(body).hexdigest()
    ok = status == 200 and got == expected
    print(json.dumps({**result, 'status': status, 'bytes': len(body), 'sha256': got[:16], 'ok': ok}, sort_keys=True))
    return 0 if ok else 1


def main(argv):
    try:
        if argv[:1] == ['settings-get'] and len(argv) == 4:
            return cmd_settings_get(*argv[1:])
        if argv[:1] == ['settings-apply'] and len(argv) == 5:
            return cmd_settings_apply(*argv[1:])
        if argv[:1] == ['wait-apply'] and len(argv) == 6:
            return cmd_wait_apply(*argv[1:])
        if argv[:1] == ['ui'] and len(argv) == 3:
            return cmd_ui(*argv[1:])
        if argv[:1] == ['entrance-page'] and len(argv) == 6:
            return cmd_entrance_page(*argv[1:])
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(json.dumps({'ok': False, 'error': f'{type(error).__name__}: {str(error)[:200]}'}))
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
