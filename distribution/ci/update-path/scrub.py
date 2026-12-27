#!/usr/bin/env python3
"""Keep the run's generated credentials out of public CI logs and artifacts.

  scrub.py mask  [--secret-file F ...]          print ::add-mask:: for every podman secret value of this user and
                                                 every given file (GitHub then hides them in the job log); a value
                                                 with line breaks is masked line by line
  scrub.py files <dir> [--secret-file F ...]    replace those values with *** in every file below <dir>

All credentials here are throwaway values generated inside this CI job (by the package installers or by the
harness). They are never printed; the ::add-mask:: workflow command itself is not shown in the log. The runner
reads a workflow command up to the end of its line, so every command printed here is one line: a multi-line value
(such as the EMQX bootstrap CSV, a header line and a user line with the password) is never printed as one command,
because only its first line would be registered and the next lines would appear in the log in plain text.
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
    """Every value and each of its lines (longest first): the whole value for scrubbing files, the lines for masks."""
    found = set()
    for value in values:
        for piece in [value] + value.splitlines():
            piece = piece.strip()
            if len(piece) >= MIN_LEN:
                found.add(piece)
    return sorted(found, key=len, reverse=True)


def single_line(piece):
    """True when no line break of any kind is inside (the runner would read the piece as one line)."""
    return piece.splitlines() == [piece]


def escape_data(value):
    """Escape workflow command data like the Actions toolkit (core.setSecret); the runner turns %25, %0D and %0A
    back into %, CR and LF. Values with a line break never get here (mask_commands), so in practice only % changes."""
    return value.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')


def mask_commands(secrets):
    """One ::add-mask:: line per single-line fragment. Multi-line values are skipped: fragments() lists each of
    their lines on its own, and those lines are what the log could show."""
    return [f'::add-mask::{escape_data(secret)}' for secret in secrets if single_line(secret)]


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
        commands = mask_commands(secrets)
        for command in commands:
            print(command)
        print(f'masked {len(commands)} credential value(s) in the job log; {len(secrets) - len(commands)} multi-line '
              'value(s) masked line by line instead', file=sys.stderr)
        return 0
    changed = scrub_tree(args.root, secrets)
    print(f'scrubbed {changed} file(s) below {os.path.basename(args.root.rstrip("/"))}/ ({len(secrets)} values)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
