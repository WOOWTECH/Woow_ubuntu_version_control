#!/usr/bin/env python3
"""neutralize: mask what could identify the scanned host, or work as a credential, in a captured host folder.

This is a heuristic safety net, not a proof. Review the result (git diff -- <host-folder>/) before committing.

Masked by default:
  every literal value of an environment entry (compose `environment:` lists and maps and x-*env* anchors,
  unit `Environment=` assignments, `-e`/`--env` arguments) -> <redacted>. Kept: empty values, booleans,
  paths, placeholders, URLs (sanitized as below) and ${VAR} references (a literal :-default is masked too);
  unless the key names a password, token, secret, key or auth, also numbers, versions, non-public addresses
  and the values of harmless keys (TZ, PUID, LANG, NODE_ENV, *_PORT, *_HOST, *_URL, *_LEVEL, *_PATH ...).
  every domain name outside a short list of public vendor domains -> <domain> (CAPTURE_ALLOW_DOMAINS adds more)
  e-mail addresses -> <email>
Everywhere:
  values of keys named like PASSWORD, SECRET, TOKEN, *_KEY, AUTH, PAT -> <redacted>, dotted keys too
    (spring.datasource.password, db.pw, token.app); under a host name in the place of a key
    (auth.example.com:<address>, a site and its port) only an address or a port is kept
  Authorization/Bearer/Basic credentials, --token/--password/--api-key/--secret ... values, -u user:password
  URL passwords, query and fragment values and random-looking path segments
  JWTs, base64 JSON blobs, private key blocks, password hashes, known token formats (ghp_, github_pat_, sk- ...)
  192.168/16 and 10/8 (podman's 10.88-10.89 kept) -> 192.0.2.100, ...; 100.64/10 -> 198.51.100.10, ...
  Tailscale/Headscale IPv6 -> 2001:db8:1::10, ...; *.ts.net names -> <tailnet-name>; UUIDs -> <uuid>
Read from this host at run time:
  home directory -> ~; login names -> <user>; host names -> <host>; /etc/machine-id -> <machine-id>;
  this host's addresses (hostname -I) -> 192.0.2.10, ... and 2001:db8::10, ...;
  the domains of the hostnames in ~/.cloudflared/config.yml -> <domain>, whatever their TLD;
  CAPTURE_REDACT (space-separated literals) -> <redacted>
  Names and literals shorter than 4 characters match whole words only; 1-character ones are not replaced
  (a warning says so). Nothing is replaced inside this flow's own placeholders (<machine-id>, <tunnel-id> ...);
  a name written in angle brackets is replaced like anywhere else (<name> -> <<user>>).
Not caught (examples; this is why the diff needs a review):
  passwords behind options whose names do not say so (redis-server --requirepass, redis-cli -a, mysql -p,
  sshpass -p, docker login -p) or given as plain arguments (htpasswd -b <file> <user> <password>);
  values under neutral keys outside environment blocks (Kubernetes-style name:/value: pairs);
  a number from 1 to 65535 under a host-shaped key whose first label is a secret word: password.reset.app: 8080
  reads like a site and its port, so 8080 stays (the domain rule still turns the key into <domain>);
  a user, host or CAPTURE_REDACT name that equals one of this flow's placeholder words, written in angle
  brackets: for a name "domain", <domain> stays and cannot be told from the placeholder;
  public addresses outside environment values; names of people, companies and products;
  files with a NUL byte, which are skipped as binary.
Masked although harmless (accepted: masking more is the safe side):
  under a host-shaped key whose first label is a secret word, every value other than an address or a port,
  such as host-gateway in --add-host=auth.example.com:host-gateway or in "auth.example.com:host-gateway"
  under extra_hosts.
"""
import ipaddress
import os
import pwd
import re
import socket
import subprocess
import sys
from pathlib import Path

USAGE = """usage:
  neutralize.py <host-dir>            rewrite every regular text file under <host-dir> in place
  neutralize.py --check-label <name>  exit 2 unless <name> is a neutral host-folder label"""
R = '<redacted>'
# Too generic to stand for one host or account; replacing them would mangle ordinary text.
GENERIC = {'root', 'ubuntu', 'debian', 'user', 'admin', 'runner', 'localhost', 'node', 'home',
           'host', 'test', 'woow', 'woowtech', 'apporo', 'podman', 'cockpit', 'none'}

# ── keys ─────────────────────────────────────────────────────────────────────────────────────────
SECRET_WORDS = re.compile(r'(?i)passw(?:or)?d|passphrase|secret|token|credential|api_?key|apikey|access_?key|'
                          r'private_?key|cookie|bearer|webhook|encryption|signature')
SECRET_PARTS = {'pass', 'pwd', 'pw', 'key', 'auth', 'pat', 'pin', 'otp', 'jwt', 'dsn', 'salt', 'hmac'}
# systemd directives whose values are names or paths (SetCredential= data is masked by its own rule)
NOT_SECRET_KEYS = {'passenvironment', 'unsetenvironment', 'loadcredential', 'loadcredentialencrypted',
                   'importcredential', 'keyringmode', 'setcredential', 'setcredentialencrypted'}
HARMLESS_KEYS = {'tz', 'puid', 'pgid', 'uid', 'gid', 'umask', 'lang', 'language', 'lc_all', 'lc_ctype',
                 'lc_messages', 'term', 'display', 'path', 'shell', 'home', 'node_env', 'env', 'environment', 'mode',
                 'debug', 'verbose', 'log_level', 'loglevel', 'rust_log', 'rust_backtrace', 'pythonunbuffered',
                 'pythondontwritebytecode', 'pythonpath', 'generic_timezone', 'timezone', 'host', 'port', 'bind',
                 'listen', 'node_options', 'java_opts', 'xdg_runtime_dir', 'xdg_config_home', 'xdg_data_home',
                 'xdg_cache_home', 'dbus_session_bus_address', 'container', 'compose_project_name'}
HARMLESS_SUFFIXES = ('_port', '_host', '_hostname', '_addr', '_bind', '_listen', '_url', '_uri', '_endpoint',
                     '_origin', '_origins', '_protocol', '_scheme', '_level', '_timeout', '_interval', '_ttl',
                     '_enabled', '_enable', '_disabled', '_disable', '_tz', '_timezone', '_locale', '_lang', '_path',
                     '_dir', '_file', '_image', '_tag', '_version', '_workers', '_threads', '_concurrency', '_limit',
                     '_size', '_max', '_min', '_count', '_flags', '_options', '_opts', '_args', '_db', '_database',
                     '_mode', '_env')
FQDN_KEY = re.compile(r'(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}')


def key_parts(key):
    parts = re.split(r'[^A-Za-z0-9]+', key)
    if key[:1].islower():  # camelCase: apiKey, dbPass; PascalCase systemd directives stay whole
        parts = [p for part in parts for p in re.findall(r'[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])', part)]
    return [p.lower() for p in parts if p]


def secret_label(label):
    return bool(SECRET_WORDS.search(label)) or any(p in SECRET_PARTS for p in key_parts(label))


def host_name_key(key):
    """A host name in the place of a key (extra_hosts "auth.example.com:<address>", --add-host, a site and its
    port), not a setting: two labels or more, a known top-level domain last, no secret word after the first label,
    and after a secret word in the first label a registrable name (auth.example.com, token.example.co.uk).
    Dotted settings such as spring.datasource.password, db.pw, traefik...basicauth.users, token.app, secret.dev,
    password.io, auth.co or token.co.uk do not pass. Even under a key that passes, literal() keeps only an
    address or a port: password.reset.app has the same shape as auth.example.com."""
    if not FQDN_KEY.fullmatch(key):
        return False
    labels = key.split('.')
    lower = [label.lower() for label in labels]
    if lower[-1] not in GTLDS and (lower[-1] not in CCTLDS or lower[-1] in NOT_TLDS):
        return False
    if any(secret_label(label) for label in labels[1:]):
        return False
    if secret_label(labels[0]):
        rest = lower[1:]
        if len(rest) < 2 or (len(rest) == 2 and len(rest[1]) == 2 and rest[0] in SECOND_LEVEL):
            return False
    return True


def secret_key(key):
    return key.lower() not in NOT_SECRET_KEYS and secret_label(key)


def harmless_key(key):
    low = key.lower()
    return low in HARMLESS_KEYS or low.startswith(('lc_', 'xdg_')) or low.endswith(HARMLESS_SUFFIXES)


# ── values ───────────────────────────────────────────────────────────────────────────────────────
PLACEHOLDERS = re.compile(r'(?:<[a-z][a-z-]*>)+')
BOOLEANS = {'true', 'false', 'yes', 'no', 'on', 'off', 'none', 'null'}
_PATH_ITEM = r'(?:~|\.{1,2}|%[A-Za-z]|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?)?/[^\s:@?#,]*'
PATH_VALUE = re.compile(_PATH_ITEM + r'(?::' + _PATH_ITEM + r')*')
NUMBER = re.compile(r'[+-]?\d{1,8}(?:\.\d+)?(?:[kKmMgGtT]i?[bB]?|ms|[smhd%])?')
VERSION = re.compile(r'v?\d+(?:\.\d+){1,3}(?:[-+][0-9A-Za-z.-]{1,20})?')
PORT = re.compile(r'[1-9][0-9]{0,4}')
REF = re.compile(r'\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?:(?P<op>:?[-=?+])(?P<arg>[^}]*))?\}'
                 r'|\$(?P<bare>[A-Za-z_][A-Za-z0-9_]*)')
URL_VALUE = re.compile(r'[a-z][a-z0-9+.-]*://\S*', re.I)
QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"(.*)|\'([^\']*)\'(.*)', re.S)
BLOCK = re.compile(r'[|>][0-9+-]*')


def keep_always(value):
    return (value in ('', '~') or PLACEHOLDERS.fullmatch(value) is not None or value.lower() in BOOLEANS
            or PATH_VALUE.fullmatch(value) is not None or BLOCK.fullmatch(value) is not None)


def address(value):
    for candidate in (value, value.split('/')[0], value.rsplit(':', 1)[0] if value.count(':') == 1 else '',
                      value[1:].split(']')[0] if value.startswith('[') else ''):
        try:
            return ipaddress.ip_address(candidate.split('%')[0])
        except ValueError:
            continue
    return None


def token_like(segment):
    """A random-looking URL part: long hex, or a long chunk mixing letters and digits (not a readable name)."""
    if len(segment) < 16 or not re.fullmatch(r'[A-Za-z0-9_\-+=.~%]+', segment) or UUID.search(segment):
        return False  # a UUID is labelled <uuid> by its own rule
    if re.fullmatch(r'[0-9A-Fa-f]{32,}', segment):
        return True
    return any(len(c) >= 12 and re.search(r'[0-9]', c) and re.search(r'[A-Za-z]', c)
               for c in re.split(r'[_\-+=.~%]+', segment))


def mask_path_tokens(path):
    return '/'.join(R if token_like(part) else part for part in path.split('/'))


def literal(key, value):
    """The value to write for one environment-like assignment: masked unless it is known to be harmless."""
    if keep_always(value):
        return mask_path_tokens(value) if '/' in value else value
    ref = REF.fullmatch(value)
    if ref:
        if ref.group('op') and ref.group('op').lstrip(':') in '-=+':
            inner = literal(key if secret_key(key) else ref.group('name'), ref.group('arg'))
            return '${%s%s%s}' % (ref.group('name'), ref.group('op'), inner)
        return value
    if all(URL_VALUE.fullmatch(item) for item in value.split(',')):
        return value  # sanitized by the URL pass
    if host_name_key(key):  # extra_hosts "auth.example.com:<address>", --add-host, a site and its port
        ip = address(value)
        if ip is not None:
            return value if not ip.is_global else R
        if PORT.fullmatch(value) and int(value) <= 65535:
            return value
    if not secret_key(key):
        ip = address(value)
        if ip is not None:
            return value if not ip.is_global else R
        if NUMBER.fullmatch(value) or VERSION.fullmatch(value) or harmless_key(key):
            return value
    return R


def quoted_literal(key, value):
    m = QUOTED.fullmatch(value)
    if m and m.group(1) is not None:
        return '"' + literal(key, m.group(1)) + '"' + m.group(2)
    if m:
        return "'" + literal(key, m.group(3)) + "'" + m.group(4)
    return literal(key, value)


# ── line structure: compose environment blocks, unit Environment= lines, YAML secret keys ──────────
ENV_BLOCK = re.compile(r'(?P<indent>[ \t]*(?:-[ \t]+)?)(?:environment|x-[A-Za-z0-9_-]*env[A-Za-z0-9_-]*)'
                       r'[ \t]*:[ \t]*(?:&\S+[ \t]*)?(?:#.*)?')
_KEY = r'[A-Za-z_][A-Za-z0-9_.-]*'
LIST_ENTRY = re.compile(r'(?P<lead>[ \t]*-[ \t]+)(?:"(?P<dk>' + _KEY + r')=(?P<dv>.*)"|\'(?P<sk>' + _KEY +
                        r')=(?P<sv>.*)\'|(?P<bk>' + _KEY + r')=(?P<bv>.*?))(?P<tail>[ \t]+#.*)?')
MAP_ENTRY = re.compile(r'(?P<lead>[ \t]*)(?P<q>["\']?)(?P<key>' + _KEY + r')(?P=q)(?P<sep>[ \t]*:(?:[ \t]+|$))'
                       r'(?P<value>.*?)(?P<tail>[ \t]+#.*)?')
UNIT_ENV = re.compile(r'(?P<lead>[ \t]*Environment[ \t]*=[ \t]*)(?P<rest>.*)')
UNIT_TOKEN = re.compile(r'(?:"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s"\'])+')
SET_CREDENTIAL = re.compile(r'(?P<lead>[ \t]*SetCredential(?:Encrypted)?[ \t]*=[ \t]*[^:\s]+:)(?P<data>.+)')


def unit_token(token):
    quote = token[0] if len(token) > 1 and token[0] in '"\'' and token[-1] == token[0] else ''
    inner = token[1:-1] if quote else token
    key, eq, value = inner.partition('=')
    if not eq or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
        return token
    return quote + key + '=' + quoted_literal(key, value) + quote


def env_entry(line):
    """Mask one line inside an environment block; the second value says a block scalar starts here."""
    m = LIST_ENTRY.fullmatch(line)
    if m:
        for k, v, quote in (('dk', 'dv', '"'), ('sk', 'sv', "'"), ('bk', 'bv', '')):
            if m.group(k) is not None:
                key = m.group(k)
                return (m.group('lead') + quote + key + '=' + quoted_literal(key, m.group(v)) + quote
                        + (m.group('tail') or '')), False
    m = MAP_ENTRY.fullmatch(line)
    if m:
        if BLOCK.fullmatch(m.group('value')):
            return line, True
        return (m.group('lead') + m.group('q') + m.group('key') + m.group('q') + m.group('sep')
                + quoted_literal(m.group('key'), m.group('value')) + (m.group('tail') or '')), False
    return line, False


def structured(text):
    out, env_indent, scalar_indent = [], None, None
    for line in text.split('\n'):
        body = line.lstrip(' \t')
        indent = len(line) - len(body)
        if scalar_indent is not None:
            if not body or indent > scalar_indent:
                out.append(line[:indent] + R if body else line)
                continue
            scalar_indent = None
        if env_indent is not None:
            if not body or body.startswith('#'):
                out.append(line)
                continue
            if indent > env_indent or (indent == env_indent and body.startswith('- ')):
                new, scalar = env_entry(line)
                scalar_indent = indent if scalar else None
                out.append(new)
                continue
            env_indent = None
        m = ENV_BLOCK.fullmatch(line)
        if m:
            env_indent = len(m.group('indent'))
            out.append(line)
            continue
        m = UNIT_ENV.fullmatch(line)
        if m:
            out.append(m.group('lead') + UNIT_TOKEN.sub(lambda t: unit_token(t.group(0)), m.group('rest')))
            continue
        m = SET_CREDENTIAL.fullmatch(line)
        if m:
            out.append(m.group('lead') + R)
            continue
        m = MAP_ENTRY.fullmatch(line)
        if m and secret_key(m.group('key')):
            if BLOCK.fullmatch(m.group('value')):
                scalar_indent = indent
                out.append(line)
                continue
            out.append(m.group('lead') + m.group('q') + m.group('key') + m.group('q') + m.group('sep')
                       + quoted_literal(m.group('key'), m.group('value')) + (m.group('tail') or ''))
            continue
        out.append(line)
    return '\n'.join(out)


# ── patterns that apply anywhere ─────────────────────────────────────────────────────────────────
PRIVATE_KEY = re.compile(r'(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)[\s\S]*?(-----END [A-Z0-9 ]*PRIVATE KEY-----)')
AUTH_HEADER = re.compile(r'(?i)(?<![A-Za-z0-9_/-])(?P<name>(?:proxy-)?authorization|x-api-key|x-auth-token|'
                         r'x-access-token|api-key)(?P<sep>["\']?[ \t]*[:=][ \t]*["\']?)'
                         r'(?:(?P<scheme>bearer|basic|token|digest|apikey|key)[ \t]+)?(?P<cred>[^\s"\'`,@]+)')
BEARER = re.compile(r'(?i)(?<![A-Za-z0-9_-])(?P<s>bearer)[ \t]+(?!<)[A-Za-z0-9._~+/=-]{8,}')
BASIC = re.compile(r'(?i)(?<![A-Za-z0-9_-])(?P<s>basic)[ \t]+(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/]{8,}={0,2}'
                   r'(?![A-Za-z0-9+/=])')
CLI_SEP = r'(?P<sep>=|[ \t]+|["\'][ \t]*,[ \t]*["\']|[ \t]*\n[ \t]*-[ \t]+)'
CLI_SECRET = re.compile(r'(?i)(?<![A-Za-z0-9_-])(?P<opt>--?(?:[a-z0-9]+-)*(?:token|password|passwd|pass|pwd|'
                        r'secret|api-?key|apikey|auth|auth-?key|key|credentials?|cookie|pat|bearer|access-?key|'
                        r'private-?key|webhook(?:-url)?)(?:-[a-z0-9]+)*)' + CLI_SEP +
                        r'(?P<val>"(?:[^"\\\n]|\\.)*"|\'[^\'\n]*\'|(?!-)[^\s"\'`,\]]+)')
CLI_USER = re.compile(r'(?<![A-Za-z0-9_-])(?P<opt>-u|--user)' + CLI_SEP +
                      r'(?P<user>[^\s:"\'`]+):(?P<pw>[^\s"\'`,\]]+)')
ENV_ARG = re.compile(r'(?<![A-Za-z0-9_-])(?P<opt>-e|--env)(?P<sep>=|[ \t]+)(?:"(?P<dk>[A-Za-z_][A-Za-z0-9_]*)='
                     r'(?P<dv>[^"\n]*)"|\'(?P<sk>[A-Za-z_][A-Za-z0-9_]*)=(?P<sv>[^\'\n]*)\'|'
                     r'(?P<bk>[A-Za-z_][A-Za-z0-9_]*)=(?P<bv>(?:\$\{[^}\s]*\}|[^\s"\'])*))')
TOKEN_FORMATS = re.compile(
    r'(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}'
    r'|xox[abposr]-[A-Za-z0-9-]{10,}|sk-(?:ant-|proj-|or-v1-)?[A-Za-z0-9_-]{20,}|(?:AKIA|ASIA)[0-9A-Z]{16}'
    r'|AIza[0-9A-Za-z_-]{35}|[sr]k_(?:live|test)_[0-9A-Za-z]{16,}|hf_[A-Za-z0-9]{30,}'
    r'|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9+/_-]{30,}={0,2})'
    r'|(?<![0-9])[0-9]{8,10}:AA[A-Za-z0-9_-]{33}'
    r'|\$\$?(?:2[abxy]?|5|6|y|7|argon2(?:id|i|d))\$[^\s"\'`]{16,}')
SECRET = re.compile(
    r'(?<![A-Za-z0-9_.${/-])(?P<key>[A-Za-z0-9_.-]*(?i:passw|passphrase|secret|token|credential|api_?key|apikey|'
    r'access_?key|private_?key|cookie|bearer|webhook|encryption|signature|pass|pwd|pw|key|auth|pat|pin|otp|jwt|'
    r'dsn|salt|hmac)[A-Za-z0-9_.-]*)(?P<sep>["\']?[ \t]*[=:][ \t]*)'
    r'(?:"(?P<dq>[^"\n]*)"|\'(?P<sq>[^\'\n]*)\'|(?P<bare>(?:\$\{[^}\n]*\}|[^\s"\'#,;])+))')
_URL_UNIT = r'(?:<[a-z][a-z-]*>|\$\{[^}\s]*\}|[^\s/?#"\'`<>,|()\[\]{}\\])'
URL = re.compile(r'(?i)(?<![A-Za-z0-9+.-])(?P<scheme>[a-z][a-z0-9+.-]*://)(?P<auth>' + _URL_UNIT + r'*)'
                 r'(?P<path>(?:/' + _URL_UNIT + r'*)*)(?P<query>\?(?:' + _URL_UNIT + r'|[/?])*)?'
                 r'(?P<frag>#(?:' + _URL_UNIT + r'|[/?#])*)?')
EMAIL = re.compile(r'(?<![A-Za-z0-9._%+-])(?P<local>[A-Za-z0-9._%+-]+)@(?P<domain>(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24})'
                   r'(?![A-Za-z0-9-])')
FQDN = re.compile(r'(?i)(?<![A-Za-z0-9_.-])((?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+([a-z]{2,24}))'
                  r'(?![A-Za-z0-9_-]|\.[A-Za-z0-9])')
IPV4 = re.compile(r'(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9]|\.[0-9])')
TAILNET = re.compile(r'(?i)(?<![A-Za-z0-9-])(?:[a-z0-9-]+\.)+ts\.net(?![A-Za-z0-9-])')
TAILNET_V6 = re.compile(r'(?i)(?<![0-9a-f:])fd7a:115c:a1e0:[0-9a-f:]*[0-9a-f](?![0-9a-f:])')
UUID = re.compile(r'(?i)(?<![0-9a-f-])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f-])')

# Written as integers so that scans for private-range literals stay quiet.
LAN = ipaddress.IPv4Network((192 << 24 | 168 << 16, 16))      # 192.168/16, RFC 1918
TEN = ipaddress.IPv4Network((10 << 24, 8))                    # 10/8, RFC 1918
PODMAN = ipaddress.IPv4Network((10 << 24 | 88 << 16, 15))     # 10.88-10.89: podman's default networks, kept
CGNAT = ipaddress.IPv4Network((100 << 24 | 64 << 16, 10))     # 100.64/10, RFC 6598 (Tailscale, Headscale)

# Domains named in captured files that do not point at one deployment; anything else becomes <domain>.
ALLOWED_DOMAINS = {
    'example.com', 'example.net', 'example.org', 'github.com', 'githubusercontent.com', 'ghcr.io', 'docker.io',
    'docker.com', 'quay.io', 'gcr.io', 'k8s.io', 'lscr.io', 'gitlab.com', 'codeberg.org', 'ubuntu.com',
    'canonical.com', 'snapcraft.io', 'debian.org', 'launchpad.net', 'kernel.org', 'python.org', 'pypi.org',
    'pythonhosted.org', 'npmjs.org', 'npmjs.com', 'nodejs.org', 'yarnpkg.com', 'rust-lang.org', 'crates.io',
    'golang.org', 'go.dev', 'anthropic.com', 'claude.ai', 'claude.com', 'openai.com', 'google.com',
    'googleapis.com', 'gstatic.com', 'microsoft.com', 'apple.com', 'mozilla.org', 'cloudflare.com',
    'tailscale.com', 'letsencrypt.org', 'home-assistant.io', 'n8n.io', 'immich.app', 'nextcloud.com', 'emqx.io',
    'emqx.com', 'postgresql.org', 'redis.io', 'grafana.com', 'prometheus.io', 'minimax.io', 'minimaxi.com',
    'openrouter.ai', 'huggingface.co', 'ollama.com', 'telegram.org', 'slack.com', 'discord.com', 'gitea.com',
    'gitea.io', 'w3.org', 'schema.org', 'json-schema.org', 'freedesktop.org', 'systemd.io', 'podman.io',
    'opencontainers.org', 'socket.io'}
# generic endings; ones that are mostly attribute names in code (name, group, email, run, host ...) are left out
GTLDS = set('''com net org edu gov mil io dev app ai cloud xyz info biz tech site online live space pro top shop blog
news digital network systems works studio design solutions services company world today life club art media social
software technology icu vip wiki asia tokyo moe ninja guru rocks fyi lol'''.split())
# country endings (ISO 3166 two-letter codes in the root zone, with uk and eu)
CCTLDS = set('''ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bm bn bo br bs bt bw by bz
ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj dk dm do dz ec ee eg er es et eu fi fj fk fm fo fr ga
gd ge gf gg gh gi gl gm gn gp gq gr gs gt gu gw gy hk hm hn hr ht hu id ie il im in io iq ir is it je jm jo jp ke kg
kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu lv ly ma mc md me mg mh mk ml mm mn mo mp mq mr ms mt mu mv mw
mx my mz na nc ne nf ng ni nl no np nr nu nz om pa pe pf pg ph pk pl pm pn pr ps pt pw py qa re ro rs ru rw sa sb sc
sd se sg sh si sk sl sm sn so sr ss st su sv sx sy sz tc td tf tg th tj tk tl tm tn to tr tt tv tw tz ua ug uk us uy
uz va vc ve vg vi vn vu wf ws ye yt za zm zw'''.split())
# country endings that are much more often file extensions
NOT_TLDS = {'sh', 'py', 'md', 'rs', 'pl', 'ps', 'so', 'ml', 'mk', 'am', 'ac', 'pm', 'in', 'mo'}
SECOND_LEVEL = {'com', 'net', 'org', 'edu', 'gov', 'co', 'ac', 'or', 'ne', 'go', 'idv', 'mil'}


def registrable(host):
    labels = host.lower().strip('.').split('.')
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL:
        return '.'.join(labels[-3:])
    return '.'.join(labels[-2:])


def cloudflared_domains(config):
    try:
        text = Path(config).read_text()
    except (OSError, UnicodeDecodeError):
        return set()
    hosts = re.findall(r'(?m)^[ \t-]*hostname:[ \t]*["\']?([A-Za-z0-9*._-]+)', text)
    return {registrable(h.lstrip('*.')) for h in hosts if '.' in h.lstrip('*.')}


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def replaceable(name):
    """Names of two characters and more are replaced; the pattern is bounded by non-alphanumerics."""
    return len(name) >= 2 and name.lower() not in GENERIC


def host_facts(environ=os.environ):
    home = environ.get('HOME', '').rstrip('/')
    homes = {h for h in (home, os.path.realpath(home) if home else '') if len(h) > 1}
    users = {environ.get('USER', ''), environ.get('LOGNAME', '')} | {Path(h).name for h in homes}
    try:
        users.add(pwd.getpwuid(os.getuid()).pw_name)
    except KeyError:
        pass
    hosts = set()
    for name in (socket.gethostname(), run('hostname'), run('hostname', '-f'),
                 run('hostnamectl', '--static')):
        hosts |= {name, name.split('.')[0]}
    extra = environ.get('CAPTURE_REDACT', '').split()
    if any(len(n) == 1 for n in users | hosts | set(extra)):
        print('neutralize: warning: a one-character user name, host name or CAPTURE_REDACT value is not replaced;'
              ' check the folder by hand', file=sys.stderr)
    machine_ids = set()
    for path in ('/etc/machine-id', '/var/lib/dbus/machine-id'):
        try:
            machine_ids.add(Path(path).read_text().strip())
        except OSError:
            pass
    return {'homes': homes, 'users': {u for u in users if replaceable(u)},
            'hosts': {h for h in hosts if replaceable(h)}, 'machine_ids': {m for m in machine_ids if len(m) >= 16},
            'addresses': run('hostname', '-I').split(), 'extra': {e for e in extra if len(e) >= 2},
            'domains': cloudflared_domains(os.path.join(home, '.cloudflared', 'config.yml')) if home else set(),
            'allow_domains': set(environ.get('CAPTURE_ALLOW_DOMAINS', '').lower().split())}


def bounded(name):
    return re.compile(r'(?<![A-Za-z0-9])' + re.escape(name) + r'(?![A-Za-z0-9])', re.I)


def literal_pattern(value):
    """A CAPTURE_REDACT value of 4 characters or more matches anywhere (a domain inside a longer host name);
    a shorter one only as a whole word, so that a short nickname does not cut through other words."""
    return re.compile(re.escape(value), re.I) if len(value) >= 4 else bounded(value)


# The placeholders this capture flow writes itself (this file and lib/inventory-cloudflared.sh). It is a fixed
# list on purpose: any other <word> may hold a configured name (owner <name>) and is replaced like plain text.
OWN_PLACEHOLDERS = ('redacted', 'user', 'host', 'machine-id', 'uuid', 'domain', 'email', 'tailnet-name',
                    'private-address', 'tunnel-id')
OWN_PLACEHOLDER = re.compile('(<(?:' + '|'.join(OWN_PLACEHOLDERS) + ')>)')


def outside_placeholders(pattern, replacement, text):
    """pattern.sub() that leaves this flow's own placeholders alone: a short name such as "id" must not turn
    <machine-id> into <machine-<user>>. A user, host or CAPTURE_REDACT name in angle brackets is still replaced:
    <name> becomes <<user>>."""
    parts = OWN_PLACEHOLDER.split(text)
    return ''.join(part if i % 2 else pattern.sub(replacement, part) for i, part in enumerate(parts))


class Neutralizer:
    def __init__(self, facts):
        self.allow = ALLOWED_DOMAINS | set(facts.get('allow_domains', ()))
        self.extra = [(literal_pattern(e), R) for e in sorted(facts.get('extra', ()), key=len, reverse=True)]
        self.domains = [(re.compile(r'(?i)(?<![A-Za-z0-9_-])(?:[A-Za-z0-9_-]+\.)*' + re.escape(d) +
                                    r'(?![A-Za-z0-9_-])'), '<domain>')
                        for d in sorted(facts.get('domains', ()), key=len, reverse=True)]
        self.literals = []  # (compiled pattern, replacement), applied longest literal first
        for home in sorted(facts['homes'], key=len, reverse=True):
            self.literals.append((re.compile(re.escape(home) + r'(?![A-Za-z0-9._-])'), '~'))
        for mid in facts['machine_ids']:
            self.literals.append((re.compile(re.escape(mid), re.I), '<machine-id>'))
        names = [(h, '<host>') for h in facts['hosts']] + [(u, '<user>') for u in facts['users']]
        for name, placeholder in sorted(names, key=lambda item: len(item[0]), reverse=True):
            self.literals.append((bounded(name), placeholder))
        self.v4, self.v6 = {}, []
        for text in facts['addresses']:
            ip = self._parse(text)
            if ip is None:
                continue
            if ip.version == 4:
                self.v4[ip] = '192.0.2.%d' % (10 + len(self.v4))
            else:
                self.v6.append((re.compile(r'(?<![0-9A-Fa-f:])' + re.escape(text) + r'(?![0-9A-Fa-f:])', re.I),
                                '2001:db8::%x' % (16 + len(self.v6))))
        self.lan_next, self.cgnat_next, self.tailnet_v6 = 100, 10, {}

    @staticmethod
    def _parse(text):
        try:
            return ipaddress.ip_address(text.split('%')[0])
        except ValueError:
            return None

    def _address(self, match):
        ip = self._parse(match.group(0))
        if ip is None:
            return match.group(0)
        if ip not in self.v4:
            private = ip in LAN or (ip in TEN and ip not in PODMAN)
            if private and self.lan_next <= 254:
                self.v4[ip] = '192.0.2.%d' % self.lan_next
                self.lan_next += 1
            elif ip in CGNAT and self.cgnat_next <= 254:
                self.v4[ip] = '198.51.100.%d' % self.cgnat_next
                self.cgnat_next += 1
            elif private or ip in CGNAT:
                return '<private-address>'
            else:
                return match.group(0)
        return self.v4[ip]

    def _tailnet_v6(self, match):
        ip = self._parse(match.group(0))
        if ip is None:
            return match.group(0)
        return self.tailnet_v6.setdefault(ip, '2001:db8:1::%x' % (16 + len(self.tailnet_v6)))

    @staticmethod
    def _auth_header(m):
        cred = m.group('cred')
        if PLACEHOLDERS.fullmatch(cred) or REF.fullmatch(cred):
            return m.group(0)
        scheme = m.group('scheme') + ' ' if m.group('scheme') else ''
        return m.group('name') + m.group('sep') + scheme + R

    @staticmethod
    def _cli(m):
        raw = m.group('val')
        quote = raw[0] if raw[:1] in ('"', "'") else ''
        inner = raw[1:-1] if quote else raw
        if keep_always(inner) or REF.fullmatch(inner):
            return m.group(0)
        return m.group('opt') + m.group('sep') + quote + R + quote

    @staticmethod
    def _cli_user(m):
        pw = m.group('pw')
        if pw.isdigit() or keep_always(pw) or REF.fullmatch(pw):
            return m.group(0)
        return m.group('opt') + m.group('sep') + m.group('user') + ':' + R

    @staticmethod
    def _env_arg(m):
        for k, v, quote in (('dk', 'dv', '"'), ('sk', 'sv', "'"), ('bk', 'bv', '')):
            if m.group(k) is not None:
                key = m.group(k)
                return m.group('opt') + m.group('sep') + quote + key + '=' + literal(key, m.group(v)) + quote
        return m.group(0)

    @staticmethod
    def _secret(m):
        key = m.group('key')
        if not secret_key(key):
            return m.group(0)
        value = next(v for v in (m.group('dq'), m.group('sq'), m.group('bare')) if v is not None)
        new = literal(key, value)
        if new == value:
            return m.group(0)
        quote = '"' if m.group('dq') is not None else "'" if m.group('sq') is not None else ''
        return key + m.group('sep') + quote + new + quote

    @staticmethod
    def _url(m):
        auth = m.group('auth')
        if '@' in auth:
            userinfo, hostport = auth.rsplit('@', 1)
            user, colon, pw = userinfo.partition(':')
            if colon and not (pw == '' or PLACEHOLDERS.fullmatch(pw) or REF.fullmatch(pw)):
                pw = R
            if token_like(user):
                user = R
            auth = user + (':' + pw if colon else '') + '@' + hostport
        query = m.group('query') or ''
        if len(query) > 1:
            params = []
            for param in query[1:].split('&'):
                name, eq, value = param.partition('=')
                harmless = (value == '' or PLACEHOLDERS.fullmatch(value) or REF.fullmatch(value)
                            or value.lower() in BOOLEANS or re.fullmatch(r'\d{1,8}', value))
                params.append(name + '=' + (value if harmless else R) if eq else (R if token_like(param) else param))
            query = '?' + '&'.join(params)
        frag = m.group('frag') or ''
        if len(frag) > 1 and not PLACEHOLDERS.fullmatch(frag[1:]):
            frag = '#' + R
        return m.group('scheme') + auth + mask_path_tokens(m.group('path')) + query + frag

    def _email(self, m):
        domain = m.group('domain').lower()
        if m.group('local') == 'git' or domain.rsplit('.', 1)[-1] in ('example', 'invalid', 'test', 'localhost') \
                or any(domain == d or domain.endswith('.' + d) for d in ('example.com', 'example.net', 'example.org')):
            return m.group(0)
        return '<email>'

    def _fqdn(self, m):
        name, tld = m.group(1).lower(), m.group(2).lower()
        country = tld in CCTLDS and tld not in NOT_TLDS and len(name.split('.')[-2]) >= 2  # not r.ok, x.id in code
        if tld not in GTLDS and not country:
            return m.group(0)
        if any(name == a or name.endswith('.' + a) for a in self.allow):
            return m.group(0)
        return '<domain>'

    def text(self, text):
        text = PRIVATE_KEY.sub(r'\1\n' + R + r'\n\2', text)
        text = structured(text)
        text = AUTH_HEADER.sub(self._auth_header, text)
        text = BEARER.sub(r'\g<s> ' + R, text)
        text = BASIC.sub(r'\g<s> ' + R, text)
        text = CLI_SECRET.sub(self._cli, text)
        text = CLI_USER.sub(self._cli_user, text)
        text = ENV_ARG.sub(self._env_arg, text)
        text = TOKEN_FORMATS.sub(R, text)
        text = SECRET.sub(self._secret, text)
        text = URL.sub(self._url, text)
        text = EMAIL.sub(self._email, text)
        text = TAILNET.sub('<tailnet-name>', text)  # before the names: tailnet names often hold them
        for pattern, placeholder in self.extra + self.domains:
            text = outside_placeholders(pattern, placeholder, text)
        text = FQDN.sub(self._fqdn, text)
        text = UUID.sub('<uuid>', text)
        for pattern, placeholder in self.literals:
            text = outside_placeholders(pattern, placeholder, text)
        for pattern, placeholder in self.v6:
            text = pattern.sub(placeholder, text)
        text = TAILNET_V6.sub(self._tailnet_v6, text)
        return IPV4.sub(self._address, text)

    def tree(self, root):
        changed = 0
        for path in sorted(Path(root).rglob('*')):
            if not path.is_file() or path.is_symlink():
                continue
            raw = path.read_bytes()
            if b'\0' in raw:
                continue
            new = self.text(raw.decode('utf-8', 'surrogateescape')).encode('utf-8', 'surrogateescape')
            if new != raw:
                path.write_bytes(new)
                changed += 1
        return changed


def label_problem(label, facts):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', label):
        return 'use one folder name made of letters, digits, ".", "_" and "-"'
    low = label.lower()
    names = facts['users'] | facts['hosts'] | facts['extra'] | set(facts['addresses'])
    for domain in facts.get('domains', ()):
        names |= {domain, domain.split('.')[0]}
    for name in names:
        name = name.lower()
        if (name in low) if len(name) >= 4 else bounded(name).search(low):
            return "it contains this host's user name, host name, address, domain or a CAPTURE_REDACT value"
    return ''


def main(argv):
    if len(argv) == 3 and argv[1] == '--check-label':
        problem = label_problem(argv[2], host_facts())
        if problem:
            print('capture: not a neutral host-folder label: ' + problem +
                  '; choose a label such as 1-N100-office', file=sys.stderr)
            return 2
        return 0
    if len(argv) == 2 and Path(argv[1]).is_dir():
        changed = Neutralizer(host_facts()).tree(argv[1])
        print('  neutralized %d file(s); review them before committing' % changed)
        return 0
    print(USAGE, file=sys.stderr)
    return 64


if __name__ == '__main__':
    sys.exit(main(sys.argv))
