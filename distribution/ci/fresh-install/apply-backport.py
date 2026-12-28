#!/usr/bin/env python3
"""Apply, or check, the recorded backport of a packages.json entry ("backport").

    apply-backport.py apply <packages.json> <package id> <checkout>
    apply-backport.py verify <packages.json> <package id>

apply: the template file at the pinned commit must be exactly the recorded blob (git hash-object);
the recorded line is added right after the single line given as "after", the way the image build
applies it before the package's installer renders the unit. Nothing else in the file changes.
verify (after the install): the installed Quadlet file and the unit the Podman generator made from
it each hold the line exactly once, the Quadlet file right after "after".
"""
import json
from pathlib import Path
import subprocess
import sys


def spec_of(packages, package):
    backport = json.loads(Path(packages).read_text())['packages'][package].get('backport')
    if not backport:
        raise SystemExit(f'{package} has no backport')
    return backport


def apply(backport, checkout):
    path = Path(checkout) / backport['file']
    blob = subprocess.run(['git', '-C', checkout, 'hash-object', backport['file']],
                          capture_output=True, text=True, check=True).stdout.strip()
    if blob != backport['blob']:
        raise SystemExit(f'{backport["file"]} is blob {blob[:12]}, the backport was recorded for {backport["blob"][:12]}')
    lines = path.read_text().splitlines(True)
    at = [i for i, line in enumerate(lines) if line.rstrip('\n') == backport['after']]
    if len(at) != 1:
        raise SystemExit(f'{backport["file"]}: {len(at)} lines "{backport["after"]}", expected one')
    if any(line.rstrip('\n') == backport['line'] for line in lines):
        raise SystemExit(f'{backport["file"]} already has the line; nothing to backport')
    lines.insert(at[0] + 1, backport['line'] + '\n')
    path.write_text(''.join(lines))
    print(f'{backport["file"]}: added after line {at[0] + 1} ("{backport["after"]}"): {backport["line"]}')
    print(f'source: {backport["source_commit"]} (recorded backport; blob before {blob[:12]})')


def verify(backport):
    name = Path(backport['file']).name
    installed = Path.home() / '.config/containers/systemd' / name
    lines = [line.rstrip('\n') for line in installed.read_text().splitlines()]
    count = lines.count(backport['line'])
    at = [i for i, line in enumerate(lines) if line == backport['after']]
    placed = len(at) == 1 and at[0] + 1 < len(lines) and lines[at[0] + 1] == backport['line']
    unit = Path(name).stem + '.service'
    generated = subprocess.run(['systemctl', '--user', 'cat', unit], capture_output=True, text=True)
    in_unit = generated.stdout.splitlines().count(backport['line']) if generated.returncode == 0 else -1
    print(f'installed {name}: line present {count} time(s), right after "{backport["after"]}": {"yes" if placed else "no"}')
    print(f'generated {unit}: line present {in_unit} time(s)')
    return 0 if count == 1 and placed and in_unit == 1 else 1


def main(argv):
    if len(argv) == 5 and argv[1] == 'apply':
        apply(spec_of(argv[2], argv[3]), argv[4])
        return 0
    if len(argv) == 4 and argv[1] == 'verify':
        return verify(spec_of(argv[2], argv[3]))
    sys.stderr.write(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
