#!/usr/bin/env python3
"""neutralize — keep what identifies the scanned host out of a captured host folder.

Usage:
  neutralize.py <host-dir>            rewrite every regular text file under <host-dir> in place
  neutralize.py --check-label <name>  exit 2 unless <name> is a neutral host-folder label

Values read from this host at run time are replaced:
  home directory                         -> ~
  login names (USER, LOGNAME, home name) -> <user>
  host names (hostname, hostnamectl)     -> <host>
  /etc/machine-id                        -> <machine-id>
  this host's addresses (hostname -I)    -> 192.0.2.10, 192.0.2.11, ... and 2001:db8::10, ...
and, whatever the host:
  other RFC 1918 192.168/16 addresses    -> 192.0.2.100, 192.0.2.101, ...
  RFC 6598 100.64/10 (CGNAT, VPN)        -> 198.51.100.10, 198.51.100.11, ...
  the Tailscale/Headscale IPv6 /48       -> 2001:db8:1::10, 2001:db8:1::11, ...
  *.ts.net names                         -> <tailnet-name>
  UUIDs (tunnel ids and the like)        -> <uuid>
  literal values of keys named like PASSWORD, SECRET, TOKEN, API_KEY ... -> <redacted>
  the password in scheme://user:password@ -> <redacted>
${VAR} references, paths and <placeholders> are kept. CAPTURE_REDACT (space-separated) adds
literals such as a deployment domain, replaced by <redacted>.
"""
import ipaddress
import os
import pwd
import re
import socket
import subprocess
import sys
from pathlib import Path

# Too generic to stand for one host or account; replacing them would mangle ordinary text.
GENERIC = {'root', 'ubuntu', 'debian', 'user', 'admin', 'runner', 'localhost', 'node', 'home',
           'host', 'test', 'woow', 'woowtech', 'apporo', 'podman', 'cockpit', 'none'}
KEYWORDS = (r'PASSW(?:OR)?D|PASS|PWD|SECRET|TOKEN|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|_KEY\b|'
            r'ENCRYPTION|CREDENTIALS?|AUTH_?KEY|SALT|COOKIE')
SECRET = re.compile(
    r'(?<![A-Za-z0-9_.${-])(?P<key>[A-Za-z0-9_.-]*(?:' + KEYWORDS + r')[A-Za-z0-9_.-]*)'
    r'(?P<sep>["\']?[ \t]*[=:][ \t]*)'
    r'(?:"(?P<dq>[^"\n]*)"|\'(?P<sq>[^\'\n]*)\'|(?P<bare>[^\s"\'#,;]+))', re.I)
SCHEME = re.compile(r'[a-z][a-z0-9+.-]*://', re.I)  # a URL value: its password part is handled below
URL_PASSWORD = re.compile(r'(?i)\b(?P<head>[a-z][a-z0-9+.-]*://[^\s/:@]*):(?P<pw>[^\s/@]+)@')
IPV4 = re.compile(r'(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9]|\.[0-9])')
TAILNET = re.compile(r'(?i)(?<![A-Za-z0-9-])(?:[a-z0-9-]+\.)+ts\.net(?![A-Za-z0-9-])')
TAILNET_V6 = re.compile(r'(?i)(?<![0-9a-f:])fd7a:115c:a1e0:[0-9a-f:]*[0-9a-f](?![0-9a-f:])')
UUID = re.compile(r'(?i)(?<![0-9a-f-])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f-])')
KEEP_VALUES = {'', 'true', 'false', 'yes', 'no', 'on', 'off', 'none', 'null'}
LAN = ipaddress.ip_network('192.168.0.0/16')
CGNAT = ipaddress.ip_network('100.64.0.0/10')


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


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
    machine_ids = set()
    for path in ('/etc/machine-id', '/var/lib/dbus/machine-id'):
        try:
            machine_ids.add(Path(path).read_text().strip())
        except OSError:
            pass
    addresses = run('hostname', '-I').split()
    extra = environ.get('CAPTURE_REDACT', '').split()
    keep = lambda n: len(n) >= 4 and n.lower() not in GENERIC
    return {'homes': homes, 'users': {u for u in users if keep(u)},
            'hosts': {h for h in hosts if keep(h)}, 'machine_ids': {m for m in machine_ids if len(m) >= 16},
            'addresses': addresses, 'extra': {e for e in extra if len(e) >= 3}}


class Neutralizer:
    def __init__(self, facts):
        self.literals = []  # (compiled pattern, replacement), applied longest literal first
        for home in sorted(facts['homes'], key=len, reverse=True):
            self.literals.append((re.compile(re.escape(home) + r'(?![A-Za-z0-9._-])'), '~'))
        for mid in facts['machine_ids']:
            self.literals.append((re.compile(re.escape(mid), re.I), '<machine-id>'))
        names = [(h, '<host>') for h in facts['hosts']] + [(u, '<user>') for u in facts['users']]
        names += [(e, '<redacted>') for e in facts['extra']]
        for name, placeholder in sorted(names, key=lambda item: len(item[0]), reverse=True):
            bounded = placeholder != '<redacted>'
            pattern = re.escape(name)
            if bounded:
                pattern = r'(?<![A-Za-z0-9])' + pattern + r'(?![A-Za-z0-9])'
            self.literals.append((re.compile(pattern, re.I), placeholder))
        self.v4, self.v6 = {}, []
        own = [a for a in facts['addresses'] if self._parse(a)]
        for address in own:
            ip = self._parse(address)
            if ip.version == 4:
                self.v4[ip] = '192.0.2.%d' % (10 + len(self.v4))
            else:
                self.v6.append((re.compile(r'(?<![0-9A-Fa-f:])' + re.escape(address) + r'(?![0-9A-Fa-f:])', re.I),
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
            if ip in LAN and self.lan_next <= 254:
                self.v4[ip] = '192.0.2.%d' % self.lan_next
                self.lan_next += 1
            elif ip in CGNAT and self.cgnat_next <= 254:
                self.v4[ip] = '198.51.100.%d' % self.cgnat_next
                self.cgnat_next += 1
            elif ip in LAN or ip in CGNAT:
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
    def _secret(match):
        value = next(v for v in (match.group('dq'), match.group('sq'), match.group('bare')) if v is not None)
        if value.lower() in KEEP_VALUES or value[0] in '$<%/~{' or SCHEME.match(value):
            return match.group(0)
        quote = '"' if match.group('dq') is not None else "'" if match.group('sq') is not None else ''
        return match.group('key') + match.group('sep') + quote + '<redacted>' + quote

    def text(self, text):
        text = SECRET.sub(self._secret, text)
        text = URL_PASSWORD.sub(lambda m: m.group(0) if m.group('pw')[0] in '$<'
                                else m.group('head') + ':<redacted>@', text)
        text = TAILNET.sub('<tailnet-name>', text)  # before the names: tailnet names often hold them
        text = UUID.sub('<uuid>', text)
        for pattern, placeholder in self.literals:
            text = pattern.sub(placeholder, text)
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
    if any(name.lower() in low for name in names):
        return "it contains this host's user name, host name, address or a CAPTURE_REDACT value"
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
        print('  neutralized %d file(s)' % changed)
        return 0
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 64


if __name__ == '__main__':
    sys.exit(main(sys.argv))
