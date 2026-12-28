#!/usr/bin/env python3
"""Nextcloud test data over WebDAV for the update-path CI run (Python stdlib only).

  nctest.py put <base> <user> <password file> <local file> <remote path>
  nctest.py check <base> <user> <password file> <remote path> <sha256>

check downloads the file as that user and compares its sha256. One JSON object on stdout. CI only.
"""
import base64
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


def auth(user, password_file):
    with open(password_file, encoding='utf-8') as handle:
        password = handle.read().strip('\r\n')
    return 'Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()


def dav(base, user, remote):
    path = '/'.join(urllib.parse.quote(part) for part in remote.strip('/').split('/'))
    return f'{base.rstrip("/")}/remote.php/dav/files/{urllib.parse.quote(user)}/{path}'


def request(method, url, token, data=None, headers=None):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={'Authorization': token, 'OCS-APIRequest': 'true', **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, b''


def cmd_put(base, user, password_file, local, remote):
    token = auth(user, password_file)
    folder = remote.strip('/').rsplit('/', 1)[0] if '/' in remote.strip('/') else ''
    mkcol = None
    if folder:
        mkcol, _ = request('MKCOL', dav(base, user, folder), token)
    with open(local, 'rb') as handle:
        data = handle.read()
    status, _ = request('PUT', dav(base, user, remote), token, data, {'Content-Type': 'application/octet-stream'})
    ok = status in (201, 204)
    print(json.dumps({'ok': ok, 'mkcol': mkcol, 'put': status, 'bytes': len(data),
                      'sha256': hashlib.sha256(data).hexdigest()}))
    return 0 if ok else 1


def cmd_check(base, user, password_file, remote, sha256):
    status, body = request('GET', dav(base, user, remote), auth(user, password_file))
    got = hashlib.sha256(body).hexdigest() if status == 200 else None
    ok = got == sha256
    print(json.dumps({'ok': ok, 'get': status, 'bytes': len(body), 'sha256': got, 'expected': sha256}))
    return 0 if ok else 1


def main(argv):
    try:
        if argv[:1] == ['put'] and len(argv) == 6:
            return cmd_put(*argv[1:])
        if argv[:1] == ['check'] and len(argv) == 6:
            return cmd_check(*argv[1:])
    except (OSError, ValueError) as error:
        print(json.dumps({'ok': False, 'error': f'{type(error).__name__}: {str(error)[:200]}'}))
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
