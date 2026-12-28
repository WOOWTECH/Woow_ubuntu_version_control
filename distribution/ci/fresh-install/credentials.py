#!/usr/bin/env python3
"""Credential values of a fresh-install job, their masks for the public log, and the guard that
lets nothing else reach the console before the masks are registered. CI only.

    credentials.py values <values dir> <config dir>   one JSON string per line, longest first
    credentials.py masks <values list>                one '::add-mask::' line per value line,
                                                      then the summary line
    credentials.py guard                              filter from stdin to stdout (see guard())
    credentials.py scrub <values list> <logs dir> [<host name> ...]
                                                      scrub every log file (see scrub()); exit 1,
                                                      naming only the error type, when any file
                                                      could not be read or written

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
multi-line value stays in the values list for the file scrub only (the scrub replaces whole values
first, then single lines).

A password inside a URL gets its own mask under any key or none: a connection string such as
db_uri = postgres://u:PW@db/x names no credential key, so its password is taken from the URL itself
(url_secrets): from the secrets, from every string of the admins' config.json and from every value
of the env files. A URL inside one-line JSON or YAML gives the bare value: the quote, the
punctuation after the URL and a trailing backslash are not part of it, and a URL written inside a
JSON string with escapes (\\", \\/, \\u0026) is also read with the escapes undone.
"""
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote

MIN_LENGTH = 8  # shorter strings are not masked: they would hide ordinary words in every log
CREDENTIAL_KEY = re.compile(r'pass|token|secret|key|jwt|cookie|salt', re.I)
ENV_CREDENTIAL_KEY = re.compile(r'PASS|SECRET|TOKEN|_KEY|SALT|COOKIE')
ENV_LINE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=(.*)$')
KEY_VALUE = re.compile(r'''^\s*["']?([A-Za-z_][A-Za-z0-9_.-]*)["']?\s*[:=]\s*(.+?)\s*[,;]?\s*$''')
# Control characters a log viewer may treat as a line break or escape; a tab is allowed.
# str.splitlines() already splits on \n, \r, \v, \f, \x1c-\x1e, \x85,   and  .
CONTROL = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f  ]')
MASK_PREFIX = '::add-mask::'
# The password of a URL's user information (scheme://user:password@host; up to the last @ before
# the path), and the query of a URL (credential-like parameters: ?password=..., &token=...). Each
# pattern pair reads a URL twice: up to a quote or an angle bracket, where a URL written in JSON,
# YAML or prose ends ('{"url":"https://h/x?token=T"}' gives T, not 'T"}'), and as far as the URL
# syntax allows, for a password that holds such a character itself.
URL_START = r'[A-Za-z][A-Za-z0-9+.-]*://'
URL_USERINFO = (re.compile(URL_START + r'''[^\s/?#@:"'<>]*:([^\s/?#"'<>]+)@'''),
                re.compile(URL_START + r'[^\s/?#@:]*:([^\s/?#]+)@'))
URL_QUERY = (re.compile(URL_START + r'''[^\s?#"'<>]*\?([^\s#"'<>]+)'''),
             re.compile(URL_START + r'[^\s?#]*\?([^\s#]+)'))
# Trimmed from the end of every value found in a URL (both readings, as written and decoded): what
# follows a URL in JSON, YAML flow or prose, and the backslash of an escaped quote.
AROUND = '"\',;)]}'
# Where a JSON or YAML string ends: a quote (with the backslashes that escape it inside another
# JSON string) before a comma, a closing bracket, a colon or the end of a line. The URL ends there:
# '{"url":"https://h/x?token=T","mode":"ro"}' gives T, not 'T","mode":"ro'. A quote inside a
# password ("it's") is followed by none of these and stays.
STRING_END = re.compile(r'''\\*["']\s*(?=[,}\]:]|$)''', re.M)
# The JSON string escapes a URL can carry when it is written inside a JSON string: \" \\ \/ and
# \u0020 to \u007e (Go's encoder writes & < > as \u0026 \u003c \u003e).
JSON_ESCAPE = re.compile(r'\\(["\\/]|u00[2-7][0-9A-Fa-f])')
# The file scrub: IPv4 addresses other than 127.0.0.1, and long mixed-case tokens (journal and
# container logs only).
IPV4 = re.compile(r'(?<![0-9.])(?!127\.0\.0\.1(?![0-9]))(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9.])')
TOKEN = re.compile(r'(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[0-9])'
                   r'[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])')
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


def query_values(query):
    """The values of the credential-like parameters of a URL query."""
    values = []
    for pair in re.split('[&;]', query):
        name, _, value = pair.partition('=')
        if value and CREDENTIAL_KEY.search(name):
            values.append(value)
    return values


def json_unescaped(text):
    """text with its JSON string escapes undone (JSON_ESCAPE; a control character stays escaped)."""
    def undo(match):
        code = match[1]
        if code[0] != 'u':
            return code
        char = chr(int(code[1:], 16))
        return char if char.isprintable() else match[0]
    return JSON_ESCAPE.sub(undo, text)


def readings(text):
    """text, then text with its JSON string escapes undone, again for JSON inside a JSON string (at
    most three times): '{\\"url\\":\\"https://h/x?token=T\\"}' also reads as '{"url":"https://h/x?token=T"}'."""
    found = [text]
    for _ in range(3):
        undone = json_unescaped(found[-1])
        if undone == found[-1]:
            break
        found.append(undone)
    return found


def bare(value):
    """A value found in a URL without the quotes before it and the punctuation and backslashes after it."""
    return value.lstrip('"\'').rstrip(AROUND + '\\')


def url_secrets(text):
    """The passwords inside the URLs of text, whatever key holds it: the password of each URL's
    user information and the value of each credential-like query parameter, as written and
    percent-decoded (both forms can reach a log). text is read as it is and with its JSON string
    escapes undone (readings), each reading ending every JSON or YAML string where it ends
    (STRING_END). Each URL is read up to a quote or an angle bracket and, for a password that holds
    such a character, as far as the URL syntax allows; both readings are kept, each value without
    the quotes, punctuation and backslashes around it (bare)."""
    found = []
    for reading in readings(text):
        reading = STRING_END.sub(' ', reading)
        for userinfo, query in zip(URL_USERINFO, URL_QUERY):
            found += [match[1] for match in userinfo.finditer(reading)]
            for match in query.finditer(reading):
                found += query_values(match[1])
    parts = []
    for raw in found:
        for value in (bare(raw), bare(unquote(raw))):
            if len(value) >= MIN_LENGTH and value not in parts:
                parts.append(value)
    return parts


def add(values, text):
    """Add a value, each of its lines and each credential-like part (key = value, CSV column,
    a password inside a URL)."""
    whole = str(text).strip()
    if len(whole) >= MIN_LENGTH:
        values.add(whole)
    lines = whole.splitlines()
    parts = [key_value(line) for line in lines] + csv_fields(lines)
    for line in lines:
        line = line.strip()
        if len(line) >= MIN_LENGTH:
            values.add(line)
        parts += url_secrets(line)
    for part in parts:
        if part and len(part) >= MIN_LENGTH:
            values.add(part)


def walk(values, obj, key=''):
    """Values under credential-like keys (each item of a list under one too), and the passwords
    inside URLs under any key."""
    if isinstance(obj, dict):
        for name, value in obj.items():
            walk(values, value, str(name))
    elif isinstance(obj, list):
        for value in obj:
            walk(values, value, key)
    elif obj and CREDENTIAL_KEY.search(key):
        add(values, obj)
    elif isinstance(obj, str):
        values.update(url_secrets(obj))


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
            if not match or not match[2].strip():
                continue
            if ENV_CREDENTIAL_KEY.search(match[1]):
                add(values, match[2])
            else:
                values.update(url_secrets(match[2]))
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


def scrub(values_list, logs_dir, hosts=()):
    """Scrub every file under logs_dir in place: each credential value of the values list (longest
    first) becomes ***, the runner's host names <runner-host> and IPv4 addresses other than
    127.0.0.1 <ip>; journal and container logs also lose long mixed-case tokens (***). Returns the
    number of files changed. Any error propagates: collect.sh then prints and keeps no log."""
    values = [json.loads(line) for line in Path(values_list).read_text().splitlines() if line.strip()]
    values = [v for v in values if v]
    names = sorted({h for h in hosts if len(h) >= 4}, key=len, reverse=True)
    changed = 0
    for path in sorted(Path(logs_dir).rglob('*')):
        if not path.is_file():
            continue
        data = path.read_bytes().decode('utf-8', errors='replace')
        clean = data
        for value in values:
            clean = clean.replace(value, '***')
        for name in names:
            clean = clean.replace(name, '<runner-host>')
        clean = IPV4.sub('<ip>', clean)
        if path.name.startswith(('journal-', 'container-')):
            clean = TOKEN.sub('***', clean)
        if clean != data:
            path.write_text(clean)
            changed += 1
    return changed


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
    if len(argv) >= 4 and argv[1] == 'scrub':
        try:
            scrub(argv[2], argv[3], argv[4:])
        except Exception as error:  # the type only: an error message can quote a log line
            sys.stderr.write(f'collect.sh: the file scrub failed ({type(error).__name__}); '
                             'no log is printed or kept\n')
            return 1
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
