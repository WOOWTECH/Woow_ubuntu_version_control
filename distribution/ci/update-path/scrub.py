#!/usr/bin/env python3
"""Keep the run's generated credentials out of public CI logs and artifacts.

  scrub.py mask  [--secret-file F ...]          print ::add-mask:: for every podman secret value of this user and
                                                 every given file (GitHub then hides them in the job log)
  scrub.py files <dir> [--secret-file F ...]    replace those values with *** in every file below <dir>

All credentials here are throwaway values generated inside this CI job (by the package installers or by the
harness). They are never printed; the ::add-mask:: workflow command itself is not shown in the log.
"""
import argparse
import os
import re
import subprocess
import sys

MIN_LEN = 6  # shorter fragments (CSV headers, "false") would mangle the logs without protecting anything
# Short-lived tokens the services make during the run (Nextcloud's WOPI access tokens in the access log lines):
# useless once the runner is gone, redacted all the same.
TOKEN_PATTERNS = (
    (re.compile(rb'(access_token(?:_ttl)?=)[^&"\s]+'), rb'\1<redacted>'),
    (re.compile(rb'("access_token"\s*:\s*")[^"]+'), rb'\1<redacted>'),
)


def podman_secret_values():
    names = subprocess.run(['podman', 'secret', 'ls', '--format', '{{.Name}}'], capture_output=True, text=True,
                           check=False).stdout.split()
    values = []
    for name in names:
        proc = subprocess.run(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}', name],
                              capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            values.append(proc.stdout.rstrip('\n'))
    return values


def fragments(values):
    found = set()
    for value in values:
        for piece in [value] + value.splitlines():
            piece = piece.strip()
            if len(piece) >= MIN_LEN:
                found.add(piece)
    return sorted(found, key=len, reverse=True)


def collect(secret_files):
    values = podman_secret_values()
    for path in secret_files or []:
        if os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                values.append(handle.read().strip('\r\n'))
    return fragments(values)


def scrub_tree(root, secrets):
    changed = 0
    for folder, _, files in os.walk(root):
        for name in files:
            path = os.path.join(folder, name)
            try:
                with open(path, 'rb') as handle:
                    data = handle.read()
            except OSError:
                continue
            new = data
            for secret in secrets:
                new = new.replace(secret.encode('utf-8'), b'***')
            for pattern, replacement in TOKEN_PATTERNS:
                new = pattern.sub(replacement, new)
            if new != data:
                with open(path, 'wb') as handle:
                    handle.write(new)
                changed += 1
    return changed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('mask')
    p.add_argument('--secret-file', action='append')
    p = sub.add_parser('files')
    p.add_argument('root')
    p.add_argument('--secret-file', action='append')
    args = parser.parse_args(argv)
    secrets = collect(args.secret_file)
    if args.command == 'mask':
        for secret in secrets:
            print(f'::add-mask::{secret}')
        print(f'masked {len(secrets)} credential value(s) in the job log', file=sys.stderr)
        return 0
    changed = scrub_tree(args.root, secrets)
    print(f'scrubbed {changed} file(s) below {os.path.basename(args.root.rstrip("/"))}/ ({len(secrets)} values)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
