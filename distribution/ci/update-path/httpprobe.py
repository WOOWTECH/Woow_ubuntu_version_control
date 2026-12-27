#!/usr/bin/env python3
"""HTTP availability probe for the update-path CI run (Python stdlib only).

One JSON line per attempt: {"t": <epoch>, "ok": <bool>, "code": <HTTP status or null>, "ms": ..., "err": ...}.
An attempt is ok when the status matches --expect-status and, when given, the body contains --expect-substring and
the JSON body has every --expect-json KEY=VALUE (VALUE compared as JSON: true, false, numbers, strings).
Runs until --stop-file exists. CI only (a throwaway GitHub-hosted runner).
"""
import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)
# --insecure: the runner's own self-signed Cockpit certificate (the probe only measures availability).
INSECURE_OPENER = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(
    context=ssl._create_unverified_context()))


def parse_expect_json(items):
    wanted = {}
    for item in items or []:
        key, _, raw = item.partition('=')
        try:
            wanted[key] = json.loads(raw)
        except ValueError:
            wanted[key] = raw
    return wanted


def attempt(url, timeout, max_bytes, opener=OPENER):
    """(status or None, body bytes, error text)."""
    request = urllib.request.Request(url, headers={'User-Agent': 'update-path-probe'})
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(max_bytes), ''
    except urllib.error.HTTPError as error:
        return error.code, b'', 'http-error'
    except (OSError, ValueError) as error:
        return None, b'', f'{type(error).__name__}: {str(error)[:120]}'


def judge(status, body, expect_status, substring, wanted):
    if status != expect_status:
        return False
    if substring and substring.encode('utf-8') not in body:
        return False
    if wanted:
        try:
            data = json.loads(body.decode('utf-8'))
        except ValueError:
            return False
        if not isinstance(data, dict) or any(data.get(k) != v for k, v in wanted.items()):
            return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--url', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--stop-file', required=True)
    parser.add_argument('--interval', type=float, default=0.25)
    parser.add_argument('--timeout', type=float, default=2.0)
    parser.add_argument('--expect-status', type=int, default=200)
    parser.add_argument('--expect-substring', default='')
    parser.add_argument('--expect-json', action='append')
    parser.add_argument('--max-bytes', type=int, default=262144)
    parser.add_argument('--insecure', action='store_true')
    args = parser.parse_args(argv)
    wanted = parse_expect_json(args.expect_json)
    opener = INSECURE_OPENER if args.insecure else OPENER
    with open(args.out, 'a', encoding='utf-8', buffering=1) as out:
        while not os.path.exists(args.stop_file):
            started = time.time()
            status, body, err = attempt(args.url, args.timeout, args.max_bytes, opener)
            ok = judge(status, body, args.expect_status, args.expect_substring, wanted)
            if not ok and not err:
                err = 'unexpected answer'
            out.write(json.dumps({'t': round(started, 3), 'ok': ok, 'code': status,
                                  'ms': round((time.time() - started) * 1000), 'err': '' if ok else err}) + '\n')
            time.sleep(max(0.0, args.interval - (time.time() - started)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
