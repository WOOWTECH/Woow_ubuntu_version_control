#!/usr/bin/env python3
"""Credential values of a fresh-install job, their masks for the public log, and the guard that
lets nothing else reach the console before the masks are registered. CI only.

    credentials.py values <values dir> <config dir>   one JSON string per line, longest first
    credentials.py masks <values list>                one '::add-mask::' line per value line,
                                                      then the summary line
    credentials.py guard                              filter from stdin to stdout (see guard())

Sources (collect.sh copies them into <values dir>, which is never printed or uploaded):
  secret-*                podman secret contents (every secret the package created)
  config-*.json           the MCP admins' /data/config.json: values under credential-like keys
  <config dir>/*/*.env    values of credential-like keys in the packages' env files

GitHub Actions takes the text after '::add-mask::' up to the end of that line as the mask. A
value that spans lines must therefore be masked line by line: printed as one command, only its
first line becomes a mask and the other lines appear in the log in clear (run 52105140803 did
that with multi-line podman secrets). So every non-empty line of every value gets its own
'::add-mask::' line, and so do the value part of each 'key = value' or 'key: value' line whose
key looks like a credential and, in CSV text whose header line names a credential-like column
(the EMQX bootstrap CSV: user_id,password,is_superuser), that column's fields. The joined
multi-line value stays in the values list for the file scrub only (collect.sh replaces whole values
first, then single lines).
"""
import json
import re
import sys
from pathlib import Path

MIN_LENGTH = 8  # shorter strings are not masked: they would hide ordinary words in every log
CREDENTIAL_KEY = re.compile(r'pass|token|secret|key|jwt|cookie|salt', re.I)
ENV_CREDENTIAL_KEY = re.compile(r'PASS|SECRET|TOKEN|_KEY|SALT|COOKIE')
ENV_LINE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=(.*)$')
KEY_VALUE = re.compile(r'''^\s*["']?([A-Za-z_][A-Za-z0-9_.-]*)["']?\s*[:=]\s*(.+?)\s*[,;]?\s*$''')
# Control characters a log viewer may treat as a line break or escape; a tab is allowed.
# str.splitlines() already splits on \n, \r, \v, \f, \x1c-\x1e, \x85,   and  .
CONTROL = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f  ]')
MASK_PREFIX = '::add-mask::'
SUMMARY = re.compile(r'masked ([0-9]+) generated credential values \(([0-9]+) single-line masks\)')


def key_value(line):
    """The value of a 'key = value' / 'key: value' line whose key looks like a credential."""
    match = KEY_VALUE.match(line)
    if not match or not CREDENTIAL_KEY.search(match[1]):
        return None
    value = match[2].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
        value = value[1:-1]
    return value


def csv_fields(lines):
    """The fields of credential-like columns when the first line is a CSV header naming one."""
    if len(lines) < 2 or ',' not in lines[0]:
        return []
    header = [name.strip().strip('"') for name in lines[0].split(',')]
    columns = [i for i, name in enumerate(header) if CREDENTIAL_KEY.search(name)]
    fields = []
    for line in lines[1:]:
        row = line.split(',')
        if columns and len(row) == len(header):
            fields += [row[i].strip().strip('"') for i in columns]
    return fields


def add(values, text):
    """Add a value, each of its lines and each credential-like part (key = value, CSV column)."""
    whole = str(text).strip()
    if len(whole) >= MIN_LENGTH:
        values.add(whole)
    lines = whole.splitlines()
    parts = [key_value(line) for line in lines] + csv_fields(lines)
    for line in lines:
        line = line.strip()
        if len(line) >= MIN_LENGTH:
            values.add(line)
    for part in parts:
        if part and len(part) >= MIN_LENGTH:
            values.add(part)


def walk(values, obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, (dict, list)):
                walk(values, value)
            elif value and CREDENTIAL_KEY.search(str(key)):
                add(values, value)
    elif isinstance(obj, list):
        for value in obj:
            walk(values, value)


def collect_values(values_dir, config_dir):
    """Every credential value the sources hold, longest first (the order the file scrub needs)."""
    values = set()
    for path in sorted(Path(values_dir).glob('secret-*')):
        add(values, path.read_text(errors='replace'))
    for path in sorted(Path(values_dir).glob('config-*.json')):
        try:
            walk(values, json.loads(path.read_text()))
        except ValueError:
            pass  # not JSON: nothing to read (the admin had no config yet)
    for env in sorted(Path(config_dir).glob('*/*.env')):
        for line in env.read_text(errors='replace').splitlines():
            match = ENV_LINE.match(line)
            if match and ENV_CREDENTIAL_KEY.search(match[1]) and match[2].strip():
                add(values, match[2])
    return sorted(values, key=lambda v: (-len(v), v))


def single_lines(values):
    """The strings to mask: every line of every value, split again at control characters."""
    seen, parts = set(), []
    for value in values:
        for line in value.splitlines():
            for part in CONTROL.split(line):
                part = part.strip()
                if len(part) >= MIN_LENGTH and part not in seen:
                    seen.add(part)
                    parts.append(part)
    return parts


def mask_command(part):
    """The workflow command for one single-line value (the runner unescapes %25, %0D and %0A)."""
    if CONTROL.search(part) or len(part) < MIN_LENGTH:
        raise ValueError('not a single-line credential value')
    return MASK_PREFIX + part.replace('%', '%25')


def mask_lines(values):
    parts = single_lines(values)
    lines = [mask_command(p) for p in parts]
    lines.append(f'masked {len(values)} generated credential values ({len(parts)} single-line masks)')
    return lines


def guard(stream, out):
    """Pass mask commands and the closing summary; anything else stops the logs.

    Every line before the summary must be a single-line '::add-mask::' command, the summary must
    come last and its mask count must match. Any other line (an error message, a traceback, the
    second line of a multi-line value) is never shown: the guard prints only how many such lines
    there were and returns 1, and collect.sh then prints and keeps no log.
    """
    unexpected, masks, summary = 0, 0, None
    for raw in stream:
        line = raw.decode('utf-8', 'replace')
        if line.endswith('\n'):
            line = line[:-1]
        if summary is None and line.startswith(MASK_PREFIX) and len(line) > len(MASK_PREFIX) \
                and not CONTROL.search(line):
            out.write(line + '\n')
            masks += 1
        elif summary is None and SUMMARY.fullmatch(line):
            summary = line
        else:
            unexpected += 1
    ok = summary is not None and not unexpected and int(SUMMARY.fullmatch(summary)[2]) == masks
    if ok:
        out.write(summary + '\n')
    else:
        out.write(f'collect.sh: {unexpected} unexpected console line(s) while the credential values were '
                  f'read (not shown){"" if summary else "; no mask summary"}; no log is printed or kept\n')
    out.flush()
    return 0 if ok else 1


def main(argv):
    if len(argv) == 4 and argv[1] == 'values':
        for value in collect_values(argv[2], argv[3]):
            print(json.dumps(value))
        return 0
    if len(argv) == 3 and argv[1] == 'masks':
        values = [json.loads(line) for line in Path(argv[2]).read_text().splitlines() if line.strip()]
        print('\n'.join(mask_lines(values)))
        return 0
    if len(argv) == 2 and argv[1] == 'guard':
        return guard(sys.stdin.buffer, sys.stdout)
    sys.stderr.write(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
