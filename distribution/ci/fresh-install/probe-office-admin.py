#!/usr/bin/env python3
"""Ask the installed Nextcloud gateway (127.0.0.1:18081) for Collabora's admin console.

--expect refused: every admin path must answer 404 (Woow_podman_nextcloud PR #13), while the
editing paths keep reaching Collabora. --expect record: only report the answers (the commit
before PR #13). Redirects are not followed. No credentials are sent.
"""
import argparse
import http.client
import json
import sys
import time

ADMIN = ['/collabora-admin', '/collabora-admin/', '/browser/dist/admin/admin.html',
         '/cool/adminws', '/cool/getMetrics', '//cool/adminws', '/cool/0x61646d696e7773']
EDITING = ['/hosting/discovery', '/hosting/capabilities']


def status(path):
    for attempt in range(10):
        try:
            conn = http.client.HTTPConnection('127.0.0.1', 18081, timeout=20)
            conn.request('GET', path, headers={'Host': '127.0.0.1:18081'})
            response = conn.getresponse()
            response.read(65536)
            conn.close()
            return response.status
        except OSError as error:
            last = type(error).__name__
            time.sleep(3)
    return last


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--expect', choices=['refused', 'record'], required=True)
    args = parser.parse_args()
    answers = {'admin': {p: status(p) for p in ADMIN}, 'editing': {p: status(p) for p in EDITING}}
    print(json.dumps(answers, indent=2))
    if args.expect == 'record':
        return 0
    refused = all(code == 404 for code in answers['admin'].values())
    editing = all(code == 200 for code in answers['editing'].values())
    print(f'admin console refused: {refused}; editing paths answer 200: {editing}')
    return 0 if refused and editing else 1


if __name__ == '__main__':
    sys.exit(main())
