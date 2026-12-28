#!/usr/bin/env python3
"""CI only: facts for the golden-image VM end-to-end run (Python 3 standard library, run as root).

facts         on the build VM before sealing, or on the device: identities and secrets as
              hashes, names and counts only, never values.
build-checks  on the build VM before sealing: checklist items B5 to B9 and F11.
sealed-tree   on the runner, against the sealed build disk mounted read-only: the build access
              (the job's SSH key, password and sudo rule) and the other build identities are gone.
offline-journal  on the runner, against a device disk mounted read-only after a timeout: the
              first-boot journal, with the device's secret values replaced by '***'.
device-hook   on the flashed device VM (started by woow-ci-device-check.service, a CI-only unit
              added to the CI copy of the flashed disk, never to the captured image): waits for
              the boot to settle, collects the facts, runs verify.py dynamic and the negative
              tests, writes everything to the results disk (serial 'ciresults') and powers off.
              Values that are secrets on the device are replaced by '***' in every text it
              writes; reports carry hashes only. Boot 1 starts the account-gated units (two
              CI-only stand-ins) without and with their .ready marker; boot 2 ends with the
              PAM account checks of login option A and a password change of the service
              account (a throwaway password, never written), after which the first-login check
              must restore the vendor systemd-user PAM file. Started again on the same boot (for
              example by needrestart), it keeps writing into that boot's folder instead of failing on
              the already-mounted results disk.
force-upgrade on the device VM, boot 1 only (woow-ci-force-upgrade.service, CI only, added like the
              device check): as soon as woow-first-boot.service is running, starts an unattended-upgrades
              run (apt-daily-upgrade.service) without waiting, and records how systemd queued it; the
              device hook later shows that first boot was neither restarted nor interrupted and that the
              upgrade ran after first boot had finished (checklist item F17).
"""
import argparse
import base64
import ctypes
import ctypes.util
import grp
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
import urllib.parse
import urllib.request

SERVICE_USER = 'woow'
TOOLS = Path('/usr/local/lib/woow-image')
RESULTS_DEVICE = Path('/dev/disk/by-id/virtio-ciresults')
RESULTS_MOUNT = Path('/run/woow-ci-results')
PREVIEW_FILES = ('.next/server/preview-props.json', '.next/prerender-manifest.json')
PREVIEW_KEYS = ('previewModeId', 'previewModeSigningKey', 'previewModeEncryptionKey')
FORCE_RECORD = Path('/run/woow-ci/force-upgrade.json')
FIRST_BOOT_UNIT = 'woow-first-boot.service'
UPGRADE_UNITS = ('apt-daily.service', 'apt-daily-upgrade.service')
UPGRADE_TIMERS = ('apt-daily.timer', 'apt-daily-upgrade.timer')
# systemd's catalog IDs of the job messages of a unit: starting, stopping
JOB_STARTING = '7d4958e842da4a758f6c1cdc7b36dcc5'
JOB_STOPPING = 'de5b426a63be47a7b6ac3eaac82e2f6f'
UNIT_PROPS = ('ActiveState', 'Result', 'InvocationID', 'NRestarts', 'InactiveExitTimestampMonotonic',
              'ActiveEnterTimestampMonotonic', 'ExecMainStartTimestampMonotonic', 'ExecMainExitTimestampMonotonic',
              'ExecMainStatus')
HTTP = {'cockpit': 'http://127.0.0.1:9090/ping', 'pi-web': 'http://127.0.0.1:30141/',
        'cockpit-pwa': 'http://127.0.0.1:29091/'}


def sha256(data):
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def run(args, timeout=120, user=None, input=None):
    """(exit code, stdout, stderr); never raises for a failing or missing program."""
    if user is not None:
        entry = pwd.getpwnam(user)
        args = ['runuser', '-u', user, '--', 'env', f'HOME={entry.pw_dir}', f'XDG_RUNTIME_DIR=/run/user/{entry.pw_uid}',
                f'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{entry.pw_uid}/bus', *args]
    try:
        result = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout, input=input)
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return 124, '', 'timeout'
    except OSError as error:
        return 127, '', type(error).__name__


def read(path, default=''):
    try:
        return Path(path).read_text(errors='replace')
    except OSError:
        return default


def key_blob_hash(line):
    fields = line.split()
    for index, field in enumerate(fields):
        if field.startswith(('ssh-', 'ecdsa-', 'sk-')) and index + 1 < len(fields):
            return sha256(fields[index + 1])
    return None


def listening_ports(root='/'):
    ports = set()
    for name in ('proc/net/tcp', 'proc/net/tcp6'):
        for line in read(Path(root) / name).splitlines()[1:]:
            fields = line.split()
            if len(fields) > 3 and fields[3] == '0A':
                ports.add(int(fields[1].rsplit(':', 1)[1], 16))
    return sorted(ports)


def accounts(root='/'):
    rows = []
    for line in read(Path(root) / 'etc/passwd').splitlines():
        fields = line.split(':')
        if len(fields) >= 7 and fields[2].isdigit() and 1000 <= int(fields[2]) < 65534:
            rows.append({'name': fields[0], 'uid': int(fields[2]), 'shell': fields[6]})
    return rows


def shadow_summary(root='/', user=SERVICE_USER):
    rows = {}
    for line in read(Path(root) / 'etc/shadow').splitlines():
        fields = line.split(':')
        if len(fields) < 3:
            continue
        value = fields[1]
        bare = value.lstrip('!')
        has_hash = bool(bare) and bare != '*'
        if has_hash or fields[0] == user:
            rows[fields[0]] = {'has_hash': has_hash, 'locked': value.startswith(('!', '*')),
                               'hash_sha256': sha256(value) if has_hash else None,
                               'scheme': bare.split('$')[1] if has_hash and bare.startswith('$') else None,
                               'last_change': fields[2]}
    return rows


def authorized_keys(root='/'):
    found = []
    homes = [Path(root) / 'root'] + sorted((Path(root) / 'home').glob('*'))
    for home in homes:
        ssh_dir = home / '.ssh'
        if not ssh_dir.is_dir() or ssh_dir.is_symlink():
            continue
        for path in sorted(ssh_dir.iterdir()):
            hashes = [h for h in (key_blob_hash(line) for line in read(path).splitlines()) if h] if path.is_file() else []
            found.append({'path': '/' + str(path.relative_to(root)) if str(root) != '/' else str(path),
                          'key_blob_sha256': hashes})
    return found


def preview_hashes(home):
    """Hashes of Pi Web's Next.js preview keys (previewModeId and its two keys), per file; never values."""
    out = {}
    base = Path(home) / '.local/share/pi-agent/piweb'
    for rel in PREVIEW_FILES:
        for path in sorted(base.glob('lib/node_modules/*/*/' + rel)) + sorted(base.glob('lib/node_modules/*/' + rel)):
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                out[str(path.relative_to(base))] = {'readable': False}
                continue
            values = data.get('preview', data) if isinstance(data, dict) else {}
            out[str(path.relative_to(base))] = {'file_sha256': sha256(path.read_bytes()),
                                                **{k + '_sha256': sha256(str(values.get(k))) if values.get(k) else None
                                                   for k in PREVIEW_KEYS}}
    return out


# login material of the agents and browsers (file names; the files are never read, except the key
# names of ~/.claude.json)
LOGIN_FILE_NAMES = ('auth.json', '.credentials.json', 'credentials.json', 'oauth_creds.json', 'google_accounts.json',
                    'auth_tokens.json', 'logins.json', 'key4.db', 'Login Data', 'Cookies')
CLAUDE_LOGIN_KEYS = ('oauthAccount', 'primaryApiKey', 'customApiKeyResponses')


def agent_files(home, present, limit=40):
    """File names below each present agent folder, and the paths that are login material."""
    names, logins = {}, []
    for name in present:
        path = home / name
        if path.is_file() and not path.is_symlink():
            names[name] = []
            if name == '.claude.json':
                try:
                    keys = set(json.loads(path.read_text()))
                except (OSError, ValueError, TypeError):
                    keys = set()
                logins += [f'{name}:{key}' for key in CLAUDE_LOGIN_KEYS if key in keys]
            continue
        found = []
        for folder, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))]
            for file_name in files:
                rel = os.path.relpath(os.path.join(folder, file_name), path)
                found.append(rel)
                if file_name in LOGIN_FILE_NAMES:
                    logins.append(f'{name}/{rel}')
        names[name] = sorted(found)[:limit]
    return names, sorted(logins)


def systemctl_value(unit, prop, user=None):
    args = ['systemctl', *(['--user'] if user else []), 'show', '-p', prop, '--value', unit]
    return run(args, user=user)[1].strip()


SECRET_NAME = re.compile(r'PASS|PWD|SECRET|TOKEN|KEY|SALT|AUTH|CRED|PRIVATE', re.I)


def env_values(text):
    """KEY=VALUE lines of an env file (comments, blanks and other lines skipped, quotes removed)."""
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('export '):
            line = line[len('export '):].lstrip()
        key, sep, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if not sep or line.startswith('#') or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
            value = value[1:-1]
        values[key] = value
    return values


def random_looking(value):
    """Long, mixed letters and digits; lower-case hex is left out (commit and image IDs); a hex secret
    under a secret-like name still counts through SECRET_NAME."""
    return (len(value) >= 16 and re.fullmatch(r'[A-Za-z0-9+/=_.~-]+', value) is not None
            and re.fullmatch(r'[0-9a-f]+', value) is None
            and sum(bool(re.search(p, value)) for p in ('[a-z]', '[A-Z]', '[0-9]')) >= 2)


def url_credential(value):
    """True when a URL value carries a credential: a password in its user-info part, or a query value that
    looks like a secret or sits under a secret-like name (a URL counts as a setting otherwise)."""
    if '://' not in value:
        return False
    try:
        parts = urllib.parse.urlsplit(value)
        password = parts.password
    except ValueError:
        return True  # not parseable: do not call it a setting
    if password:
        return True
    return any(SECRET_NAME.search(name) or random_looking(item)
               for name, item in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if item)


def env_value_facts(home):
    """G5 at the level of values: per ~/.config/<app>/<app>.env, every non-empty value that is not the
    package example's (config/<app>.env.example in the pinned sources), as a hash with its key name and
    whether it looks like a secret. Never a value. Settings the installer derives the same way on every
    device are told apart from generated secrets copied from the build."""
    out = {}
    for path in sorted(home.glob('.config/*/*.env')):
        app = path.parent.name
        examples = sorted(home.glob(f'.local/state/woow-release/*/sources/*/config/{app}.env.example'))
        base = env_values(read(examples[0])) if examples else {}
        entries = {}
        for key, value in env_values(read(path)).items():
            if value and base.get(key) != value:
                entries[key] = {'sha256': sha256(value), 'secret_name': bool(SECRET_NAME.search(key)),
                                'random_looking': random_looking(value),
                                'path_like': value.startswith(('/', '~/', './')) or '://' in value,
                                'url_credential': url_credential(value)}
        out[str(path.relative_to(home))] = {'example_found': bool(examples), 'values': entries}
    return out


def facts(user=SERVICE_USER):
    entry = pwd.getpwnam(user)
    home = Path(entry.pw_dir)
    out = {'service_user': user}
    machine_id = read('/etc/machine-id').strip()
    out['machine_id_sha256'] = sha256(machine_id) if machine_id else None
    out['hostname'] = read('/etc/hostname').strip()
    etc_ssh = Path('/etc/ssh')
    out['ssh_host_key_files'] = sorted(p.name for p in etc_ssh.glob('ssh_host_*'))
    out['ssh_host_keys_sha256'] = sorted(h for h in (key_blob_hash(read(p)) for p in etc_ssh.glob('ssh_host_*_key.pub')) if h)
    out['ssh_units'] = {u: run(['systemctl', 'is-enabled', u])[1].strip() for u in ('ssh.service', 'ssh.socket')}
    out['tcp_listen_ports'] = listening_ports()
    out['sudoers_d'] = sorted(os.listdir('/etc/sudoers.d')) if Path('/etc/sudoers.d').is_dir() else []
    out['sudoers_nopasswd_files'] = sorted(p.name for p in Path('/etc/sudoers.d').glob('*')
                                           if p.is_file() and 'NOPASSWD' in read(p))
    out['authorized_keys'] = authorized_keys()
    out['accounts'] = accounts()
    out['shadow'] = shadow_summary(user=user)
    code, text, _ = run(['passwd', '-S', user])
    out['passwd_status'] = text.split()[1:3] if code == 0 and text.split() else None
    out['piweb_preview'] = preview_hashes(home)
    out['netplan'] = sorted(os.listdir('/etc/netplan')) if Path('/etc/netplan').is_dir() else []
    code, text, _ = run(['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show'])
    out['nm_connections'] = text.splitlines() if code == 0 else None
    code, text, _ = run(['ip', '-j', '-4', 'addr', 'show'])
    try:
        out['ipv4'] = sorted(a['local'] for link in json.loads(text or '[]') for a in link.get('addr_info', [])
                             if not a['local'].startswith('127.'))
    except (ValueError, KeyError):
        out['ipv4'] = None
    code, text, _ = run(['swapon', '--show', '--noheadings', '--raw', '--output', 'NAME,TYPE'])
    out['swap'] = text.split('\n')[:-1] if code == 0 else None
    code, text, _ = run(['podman', 'images', '--no-trunc', '--format', '{{.ID}}'], user=user)
    out['podman_images'] = sorted({line.removeprefix('sha256:') for line in text.split()}) if code == 0 else None
    code, text, _ = run(['podman', 'ps', '-a', '--format', 'json'], user=user)
    try:
        out['containers'] = sorted(({'name': (c.get('Names') or ['?'])[0], 'state': c.get('State'), 'status': c.get('Status')}
                                    for c in json.loads(text or '[]')), key=lambda c: c['name'])
    except ValueError:
        out['containers'] = None
    code, text, _ = run(['podman', 'secret', 'ls', '--noheading', '--format', '{{.Name}}'], user=user)
    out['podman_secret_names'] = sorted(text.split()) if code == 0 else None
    # G5: hashes of the values (never the values), to show the device made its own
    out['podman_secret_sha256'] = {}
    for name in out['podman_secret_names'] or []:
        code, value, _ = run(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}', name], user=user)
        if code == 0:
            out['podman_secret_sha256'][name] = sha256(value.strip())
    out['tailscale'] = tailscale_state()
    out['rustdesk'] = rustdesk_state()
    out['nodejs'] = nodejs_facts()
    cloud = Path('/var/lib/cloud')
    out['cloud_init'] = {'disabled_file': Path('/etc/cloud/cloud-init.disabled').is_file(),
                         'var_lib_cloud_entries': len(os.listdir(cloud)) if cloud.is_dir() else 0}
    seal = Path('/etc/woow-image/seal.json')
    try:
        record = json.loads(seal.read_text()) if seal.is_file() else {}
    except ValueError:
        record = {}
    out['seal'] = {'state': record.get('state'), 'ssh': record.get('ssh')} if record else None
    image = Path('/etc/woow-image/image.json')
    try:
        meta = json.loads(image.read_text()) if image.is_file() else {}
    except ValueError:
        meta = {}
    out['image'] = {k: meta.get(k) for k in ('release', 'repo_commit', 'ci_scope', 'lock_sha256')} if meta else None
    native = home / '.local/share/pi-agent'
    out['native_versions'] = {}
    for name, executable in (('pi', native / 'bin/pi'), ('claude', native / 'bin/claude'), ('codex', native / 'bin/codex'),
                             ('node', native / 'node/bin/node')):
        code, text, _ = run([executable, '--version'], user=user, timeout=60) if executable.exists() else (127, '', '')
        match = re.search(r'\d+\.\d+\.\d+', text)
        out['native_versions'][name] = match[0] if code == 0 and match else None
    out['pi_version'] = out['native_versions']['pi']
    # service secrets as hashes only (G5): env files and the release installer's password files
    out['secret_files_sha256'] = {str(path.relative_to(home)): sha256(path.read_bytes())
                                  for path in sorted(list(home.glob('.config/*/*.env')) +
                                                     list(home.glob('.local/state/woow-release/*/*password*')))
                                  if path.is_file()}
    out['env_values'] = env_value_facts(home)
    out['tunnel_dirs_non_empty'] = sorted(name for name in ('.cloudflared', '.config/ngrok', '.config/apporo-cockpit-tunnel')
                                          if (home / name).is_dir() and any((home / name).iterdir()))
    out['agent_logins_present'] = sorted(name for name in ('.claude', '.claude.json', '.codex', '.gemini', '.antigravity',
                                                           '.config/antigravity', '.config/claude', '.config/openai',
                                                           '.mozilla', '.config/google-chrome', '.config/chromium')
                                         if os.path.lexists(home / name))
    out['agent_dir_files'], out['agent_login_files'] = agent_files(home, out['agent_logins_present'])
    out['user_folders_non_empty'] = sorted(name for name in ('Desktop', 'Documents', 'Downloads', 'Music', 'Pictures',
                                                             'Public', 'Templates', 'Videos')
                                           if (home / name).is_dir() and any((home / name).iterdir()))
    history = home / '.bash_history'
    out['bash_history_bytes'] = history.stat().st_size if history.is_file() else 0
    return out


NODE_PACKAGES = ('nodejs', 'npm', 'libnode109')  # Ubuntu 24.04's nodejs 18 depends on libnode109
NODE_BINARY = Path('/usr/bin/node')
APT_SOURCES_LIST = Path('/etc/apt/sources.list')
APT_SOURCE_PLACES = (Path('/etc/apt/sources.list.d'), Path('/etc/apt/keyrings'), Path('/usr/share/keyrings'))


def nodejs_facts():
    """Node.js (checklist B10): the dpkg state of nodejs, npm and Ubuntu's libnode, the version of the system
    node, and any NodeSource apt source or key (the build installs the vendor package file only)."""
    packages = {}
    for name in NODE_PACKAGES:
        code, text, _ = run(['dpkg-query', '-W', '-f=${db:Status-Status} ${Version}', name])
        status, _, version = text.strip().partition(' ')
        packages[name] = {'status': status or None, 'version': version or None} if code == 0 else None
    code, text, _ = run([NODE_BINARY, '--version']) if NODE_BINARY.exists() else (127, '', '')
    sources = [str(path) for place in APT_SOURCE_PLACES for path in sorted(place.glob('*'))
               if 'nodesource' in path.name.lower() or (path.is_file() and path.suffix in ('.list', '.sources')
                                                        and 'nodesource' in read(path).lower())]
    if 'nodesource' in read(APT_SOURCES_LIST).lower():
        sources.append(str(APT_SOURCES_LIST))
    return {'packages': packages, 'node_version': text.strip() if code == 0 else None, 'nodesource_apt': sources}


def tailscale_state():
    if not Path('/usr/bin/tailscale').exists():
        return {'installed': False}
    code, text, _ = run(['tailscale', 'status', '--json'], timeout=30)
    try:
        state = json.loads(text or '{}').get('BackendState')
    except ValueError:
        state = None
    return {'installed': True, 'backend_state': state}


def rustdesk_state():
    if not Path('/usr/bin/rustdesk').exists():
        return {'installed': False}
    code, text, _ = run(['rustdesk', '--get-id'], timeout=60)
    rid = text.strip()
    return {'installed': True, 'id_sha256': sha256(rid) if code == 0 and rid else None}


# -- build VM ---------------------------------------------------------------------------------
def build_checks(user=SERVICE_USER):
    entry = pwd.getpwnam(user)
    home = Path(entry.pw_dir)
    out = {}
    # B5 as an operator checks it: after the containers with a health check have finished starting
    deadline = time.monotonic() + 15 * 60
    while True:
        code, text, _ = run(['podman', 'ps', '-a', '--format', '{{.Names}}\t{{.Status}}'], user=user)
        if code != 0 or '(starting)' not in text or time.monotonic() > deadline:
            break
        time.sleep(15)
    out['B5_containers'] = [line.split('\t') for line in text.splitlines()] if code == 0 else None
    out['B6_first_boot_enabled'] = run(['systemctl', 'is-enabled', 'woow-first-boot.service'])[1].strip()
    out['B6_image_json'] = Path('/etc/woow-image/image.json').is_file()
    logs = home / '.local/state/woow-image/build/logs'
    out['B7_logs'] = {p.name: oct(p.stat().st_mode & 0o777) for p in sorted(logs.glob('*.log'))} if logs.is_dir() else None
    out['B7_logs_private'] = bool(out['B7_logs']) and all(int(m, 8) & 0o077 == 0 for m in out['B7_logs'].values())
    canary = Path('/etc/woow-image/canary.json')
    try:
        record = json.loads(canary.read_text())
        out['B8_canary'] = {'recorded': bool(record.get('needle_reversed')), 'locations': record.get('locations')}
    except (OSError, ValueError):
        out['B8_canary'] = {'recorded': False}
    code, text, _ = run(['dpkg-query', '-W', '-f=${Status}', 'popularity-contest'])
    out['B9_popularity_contest'] = text.strip() if code == 0 else 'no such package'
    record = home / '.local/state/woow-image/build/steps/purge-unneeded-packages.json'
    out['B9_step_done'] = record.is_file()
    # F11: first boot refuses the build machine (no seal record yet) and changes nothing.
    before = sorted(os.listdir('/var/lib/woow-image')) if Path('/var/lib/woow-image').is_dir() else []
    code, _, err = run(['python3', '-I', TOOLS / 'first-boot.py', 'identity'])
    after = sorted(os.listdir('/var/lib/woow-image')) if Path('/var/lib/woow-image').is_dir() else []
    out['F11_first_boot_on_build_machine'] = {'exit_code': code, 'refused': 'first boot step failed' in err,
                                              'message': err.strip()[-300:], 'unchanged': before == after and
                                              not Path('/etc/woow-image/seal.json').exists()}
    # C1: no desktop session of the service account while sealing
    code, text, _ = run(['loginctl', 'list-sessions', '--no-legend'])
    sessions = []
    for line in text.splitlines() if code == 0 else []:
        fields = line.split()
        if not fields:
            continue
        code2, info, _ = run(['loginctl', 'show-session', fields[0], '-p', 'Name', '-p', 'Type', '-p', 'Class'])
        sessions.append(dict(item.split('=', 1) for item in info.split() if '=' in item))
    out['C1_sessions'] = sessions
    out['C1_desktop_session_of_service_account'] = any(s.get('Name') == user and s.get('Type') in ('x11', 'wayland', 'mir')
                                                       for s in sessions)
    out['pi_web_http'] = http_status(HTTP['pi-web'])
    out['cockpit_http'] = http_status(HTTP['cockpit'])
    out['cockpit_pwa_http'] = http_status(HTTP['cockpit-pwa'])
    out['units'] = {u: run(['systemctl', 'is-active', u])[1].strip()
                    for u in ('cockpit.socket', 'woowtech-piweb-gateway.service')}
    out['user_units'] = {u: run(['systemctl', '--user', 'is-active', u], user=user)[1].strip()
                         for u in ('pi-web.service', 'woow-cockpit-pwa.service', 'woow-native-connection.service')}
    return out


def http_status(url, timeout=15):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception as error:  # only the error type is reported
        return type(error).__name__


# -- device VM ----------------------------------------------------------------------------------
class Scrubber:
    """Replaces this device's secret values in text with '***' (values come from the device itself).

    root and home name the device tree (/ and the service account's home on the device; a mounted
    disk on the runner). Podman secrets are read only on the running device.
    """

    def __init__(self, user=SERVICE_USER, root='/', home=None, live=True):
        self.values = set()
        root = Path(root)
        home = Path(home) if home else Path(pwd.getpwnam(user).pw_dir)
        handover = root / 'var/lib/woow-image/handover/device-handover.json'
        try:
            data = json.loads(handover.read_text())
            self.values |= {str(v) for k, v in data.items() if 'password' in k and v and len(str(v)) >= 6}
        except (OSError, ValueError):
            pass
        for path in list(home.glob('.config/*/*.env')) + list(home.glob('.local/state/woow-release/*/*password*')):
            for line in read(path).splitlines():
                value = line.split('=', 1)[1].strip().strip('"\'') if '=' in line else line.strip()
                if len(value) >= 8:
                    self.values.add(value)
        if not live:
            return
        code, text, _ = run(['podman', 'secret', 'ls', '--noheading', '--format', '{{.Name}}'], user=user)
        for name in text.split() if code == 0 else []:
            code, value, _ = run(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}', name], user=user)
            if code == 0 and len(value.strip()) >= 8:
                self.values.add(value.strip())

    def __call__(self, text):
        for value in sorted(self.values, key=len, reverse=True):
            text = text.replace(value, '***')
        return text


def wait_settled(user, deadline):
    """Wait for the boot to finish, the service account's user manager and its containers; every wait
    is bounded, and a user manager that failed ends the wait at once (its journal is collected)."""
    code, text, _ = run(['systemctl', 'is-system-running', '--wait'], timeout=max(60, int(deadline - time.monotonic())))
    system = text.strip()
    manager_unit = f'user@{pwd.getpwnam(user).pw_uid}.service'
    for _ in range(36):  # logind starts it for the lingering account; up to 3 minutes
        manager = systemctl_value(manager_unit, 'ActiveState')
        if manager in ('active', 'failed'):
            break
        time.sleep(5)
    if manager != 'active':
        return {'system': system, 'user_manager': f'{manager_unit} {manager}'}
    code, text, _ = run(['systemctl', '--user', 'is-system-running', '--wait'], user=user,
                        timeout=max(60, int(deadline - time.monotonic())))
    session = text.strip() or f'exit {code}'
    # containers with a health check: wait while any is still starting; give up when Podman keeps failing
    failures = 0
    while time.monotonic() < deadline and failures < 4:
        code, text, _ = run(['podman', 'ps', '-a', '--format', '{{.Status}}'], user=user)
        if code == 0 and '(starting)' not in text:
            break
        failures += code != 0
        time.sleep(15)
    return {'system': system, 'user_manager': session}


def wait_http(deadline, interval=5):
    """Seconds until each entry point in HTTP first answered 200 (None: not before the deadline). A
    native service (Pi Web) opens its port a while after its unit became active; the checks look
    after that, as an operator would."""
    started = time.monotonic()
    ready = {}
    while True:
        for name, url in HTTP.items():
            if name not in ready and http_status(url) == 200:
                ready[name] = int(time.monotonic() - started)
        if len(ready) == len(HTTP) or time.monotonic() >= deadline:
            return {name: ready.get(name) for name in HTTP}
        time.sleep(interval)


def handover_facts(user):
    path = Path('/var/lib/woow-image/handover/device-handover.json')
    out = {'exists': path.is_file()}
    if not path.is_file():
        return out
    info = path.stat()
    out.update({'mode': oct(info.st_mode & 0o777), 'owner': pwd.getpwuid(info.st_uid).pw_name,
                'dir_mode': oct(path.parent.stat().st_mode & 0o777), 'sha256': sha256(path.read_bytes())})
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return out
    out['keys'] = sorted(data)
    out['must_change_at_first_login'] = data.get('must_change_at_first_login')
    password = data.get('initial_password')
    out['initial_password_present'] = bool(password)
    shadow = next((line.split(':') for line in read('/etc/shadow').splitlines() if line.split(':')[0] == user), None)
    if password and shadow and len(shadow) > 2:
        try:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', DeprecationWarning)
                import crypt
            out['initial_password_matches_shadow'] = crypt.crypt(password, shadow[1]) == shadow[1]
        except (ImportError, OSError):
            out['initial_password_matches_shadow'] = None
        out['shadow_last_change'] = shadow[2]
    out['rustdesk_id_present'] = bool(data.get('rustdesk_id'))
    out['rustdesk_password_present'] = bool(data.get('rustdesk_password'))
    return out


def login_screen_facts(password_present):
    banner = Path('/etc/dconf/db/gdm.d/01-woow-initial-login')
    database = Path('/etc/dconf/db/gdm')
    out = {'banner_source': banner.is_file(), 'profile': Path('/etc/dconf/profile/gdm').is_file(),
           'compiled_database': database.is_file()}
    if banner.is_file():
        out['banner_source_mode'] = oct(banner.stat().st_mode & 0o777)
        out['banner_enabled'] = 'banner-message-enable=true' in read(banner)
    if database.is_file():
        handover = Path('/var/lib/woow-image/handover/device-handover.json')
        try:
            password = json.loads(handover.read_text()).get('initial_password') or ''
        except (OSError, ValueError):
            password = ''
        out['compiled_database_shows_initial_password'] = bool(password) and password.encode() in database.read_bytes()
        out['compiled_database_mode'] = oct(database.stat().st_mode & 0o777)
    return out


STAND_IN = 'CI-only stand-in for an account-gated unit'  # Description of guest/woow-ci-gate-stand-in.*.service
GATE_PROPS = ('LoadState', 'ActiveState', 'SubState', 'ConditionResult', 'ConditionTimestampMonotonic',
              'FragmentPath', 'DropInPaths', 'Description', 'UnitFileState')


def unit_props(unit, user=None, props=GATE_PROPS):
    """systemctl show of the given properties as a dict ('' for an empty value)."""
    args = ['systemctl', *(['--user'] if user else []), 'show', *[f'--property={p}' for p in props], unit]
    out = {}
    for line in run(args, user=user)[1].splitlines():
        key, sep, value = line.partition('=')
        if sep:
            out[key] = value.strip()
    return out


def unmet_conditions(unit, user=None):
    """The condition lines of systemctl status (which condition was not met), at most four."""
    text = run(['systemctl', *(['--user'] if user else []), 'status', '--no-pager', '--lines=0', unit], user=user)[1]
    return [line.strip(' \u2514\u2500') for line in text.splitlines() if 'Condition' in line][:4]


def gate_start(unit, user=None):
    """One start request of a gated unit: whether its conditions were checked anew, and the outcome."""
    before = unit_props(unit, user, ('ConditionTimestampMonotonic',)).get('ConditionTimestampMonotonic')
    code, _, _ = run(['systemctl', *(['--user'] if user else []), 'start', unit], user=user, timeout=60)
    after = unit_props(unit, user, ('ConditionResult', 'ConditionTimestampMonotonic', 'ActiveState', 'SubState'))
    checked = after.get('ConditionTimestampMonotonic')
    return {'start_exit': code, 'condition': after.get('ConditionResult'),
            'condition_checked_anew': checked not in (None, '', '0', before),
            'active': after.get('ActiveState'), 'sub': after.get('SubState')}


def gate_functional(gate, user, marker):
    """Start the unit without its .ready marker, with it (made as the checklist says: the service account
    for a user unit, root for a system unit), and once more after the marker is gone again."""
    unit, out = gate['unit'], {}
    base = ['systemctl', *(['--user'] if user else [])]
    try:
        out['without_marker'] = gate_start(unit, user)
        out['without_marker']['unmet'] = unmet_conditions(unit, user)
        if user:
            run(['mkdir', '-p', marker.parent], user=user)
            run(['touch', marker], user=user)
        else:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text('ci\n')
        out['marker_made'] = marker.is_file()
        out['with_marker'] = gate_start(unit, user)
        run([*base, 'stop', unit], user=user, timeout=60)
        marker.unlink()
        out['marker_removed_again'] = gate_start(unit, user)
    finally:
        run([*base, 'stop', unit], user=user, timeout=60)
        if marker.exists():
            marker.unlink()
    return out


def gate_tests(user, functional):
    entry = pwd.getpwnam(user)
    home = Path(entry.pw_dir)
    plan_path = TOOLS / 'first-boot-plan.json'
    try:
        plan = json.loads(plan_path.read_text())
    except (OSError, ValueError):
        return {'error': 'no first-boot plan'}
    rows = []
    for gate in plan.get('account_gated', []):
        scope_user = user if gate['scope'] == 'user' else None
        unit_dir = home / '.config/systemd/user' if scope_user else Path('/etc/systemd/system')
        dropins = unit_dir / (gate['unit'] + '.d')
        marker = (home / '.config/woow-image/accounts' if scope_user else Path('/etc/woow-image/accounts')) / (gate['id'] + '.ready')
        props = unit_props(gate['unit'], scope_user)
        loaded = props.get('LoadState') == 'loaded'
        row = {'id': gate['id'], 'scope': gate['scope'], 'unit': gate['unit'],
               'dropins': sorted(p.name for p in dropins.glob('*.conf')) if dropins.is_dir() else [],
               'load_state': props.get('LoadState'), 'active_state': props.get('ActiveState'),
               'stand_in': loaded and STAND_IN in props.get('Description', ''),
               'fragment_path': props.get('FragmentPath') if loaded else None,
               'drop_in_paths': props.get('DropInPaths', '').split() if loaded else [],
               'marker_present': marker.exists()}
        if loaded:
            # what the boot did with it: an enabled stand-in was started by its target and skipped
            row['at_boot'] = {'condition': props.get('ConditionResult'), 'active': props.get('ActiveState'),
                              'condition_checked': props.get('ConditionTimestampMonotonic') not in (None, '', '0'),
                              'unit_file_state': props.get('UnitFileState')}
        gate_file = dropins / '10-woow-account-gate.conf'
        row['gate_condition_names_marker'] = gate_file.is_file() and 'ConditionPathExists=' in read(gate_file) and \
            (gate['id'] + '.ready') in read(gate_file)
        # only the CI stand-ins are started: a real gated unit (stage 2: headscale-ngrok, apporo-cockpit-tunnel) has
        # no account here and cannot start; verify.py checks that it stays off (component-account-gated)
        if functional and row['stand_in'] and not marker.exists():
            row.update(gate_functional(gate, scope_user, marker))
        rows.append(row)
    return {'gates': rows}


# -- login option A after the first login (boot 2, the last boot) -----------------------------
PAM_SILENT = 0x8000
PAM_RESULTS = {0: 'PAM_SUCCESS', 3: 'PAM_SERVICE_ERR', 4: 'PAM_SYSTEM_ERR', 6: 'PAM_PERM_DENIED', 7: 'PAM_AUTH_ERR',
               9: 'PAM_AUTHINFO_UNAVAIL', 10: 'PAM_USER_UNKNOWN', 12: 'PAM_NEW_AUTHTOK_REQD', 13: 'PAM_ACCT_EXPIRED',
               19: 'PAM_CONV_ERR'}


class _PamMessage(ctypes.Structure):
    _fields_ = [('msg_style', ctypes.c_int), ('msg', ctypes.c_char_p)]


class _PamResponse(ctypes.Structure):
    _fields_ = [('resp', ctypes.c_char_p), ('resp_retcode', ctypes.c_int)]


_CONV = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.POINTER(_PamMessage)),
                         ctypes.POINTER(ctypes.POINTER(_PamResponse)), ctypes.c_void_p)


class _PamConv(ctypes.Structure):
    _fields_ = [('conv', _CONV), ('appdata_ptr', ctypes.c_void_p)]


def pam_account(service, user):
    """The account phase of a PAM service for a user, as systemd runs it before it starts a user manager:
    pam_acct_mgmt with PAM_SILENT, no authentication, a conversation that answers nothing."""
    try:
        libpam = ctypes.CDLL(ctypes.util.find_library('pam') or 'libpam.so.0')
    except OSError as error:
        return 'no libpam (' + type(error).__name__ + ')'
    libpam.pam_start.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(_PamConv), ctypes.POINTER(ctypes.c_void_p)]
    libpam.pam_acct_mgmt.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libpam.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
    callback = _CONV(lambda count, messages, responses, data: 19)  # PAM_CONV_ERR, like systemd's null_conv
    conv = _PamConv(callback, None)
    handle = ctypes.c_void_p()
    code = libpam.pam_start(service.encode(), user.encode(), ctypes.byref(conv), ctypes.byref(handle))
    if code != 0:
        return 'pam_start ' + PAM_RESULTS.get(code, str(code))
    code = libpam.pam_acct_mgmt(handle, PAM_SILENT)
    libpam.pam_end(handle, code)
    return PAM_RESULTS.get(code, str(code))


def load_imagelib():
    spec = importlib.util.spec_from_file_location('woow_imagelib', TOOLS / 'imagelib.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def shadow_last_change(user):
    line = next((line.split(':') for line in read('/etc/shadow').splitlines() if line.split(':')[0] == user), None)
    return line[2] if line and len(line) > 2 else None


PAM_LOCAL = Path('/etc/pam.d/systemd-user')
PAM_VENDOR = Path('/usr/lib/pam.d/systemd-user')
CI_PAM_VENDOR = Path('/etc/pam.d/woow-ci-vendor-systemd-user')
CI_PAM_EXCEPTION = Path('/etc/pam.d/woow-ci-account-exception')
CI_OTHER_ACCOUNT = 'woowci-pam'
LOGIN_CHECK = 'woow-first-login-check.service'
GDM_BANNER = Path('/etc/dconf/db/gdm.d/01-woow-initial-login')
GDM_DATABASE = Path('/etc/dconf/db/gdm')
BANNER_MARKER = Path('/var/lib/woow-image/handover/initial-password-shown')
HANDOVER = Path('/var/lib/woow-image/handover/device-handover.json')


def pam_scope_tests(user, scrub):
    """Who the local systemd-user PAM file of build.py lets through while a password must change: the
    service account (the vendor file alone would refuse it), not another account with an expired initial
    password, and with the same two rules no account that has expired. Throwaway account and PAM files;
    all removed again."""
    out = {'local_file_before': PAM_LOCAL.is_file(), 'service_account': pam_account('systemd-user', user),
           'service_account_last_change': shadow_last_change(user)}
    try:
        shutil.copyfile(PAM_VENDOR, CI_PAM_VENDOR)
        out['vendor_only_service_account'] = pam_account(CI_PAM_VENDOR.name, user)
        out['other_account_created'] = run(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin',
                                            CI_OTHER_ACCOUNT])[0] == 0
        password = secrets.token_urlsafe(24)
        scrub.values.add(password)
        run(['chpasswd'], input=f'{CI_OTHER_ACCOUNT}:{password}\n')
        run(['chage', '-d', '0', CI_OTHER_ACCOUNT])
        out['other_account_last_change'] = shadow_last_change(CI_OTHER_ACCOUNT)
        out['other_account_systemd_user'] = pam_account('systemd-user', CI_OTHER_ACCOUNT)
        CI_PAM_EXCEPTION.write_text(load_imagelib().user_manager_pam(PAM_VENDOR.read_text(), CI_OTHER_ACCOUNT))
        out['exception_password_expired'] = pam_account(CI_PAM_EXCEPTION.name, CI_OTHER_ACCOUNT)
        run(['chage', '-E', '1', CI_OTHER_ACCOUNT])  # the account itself expired (1970-01-02)
        out['exception_account_expired'] = pam_account(CI_PAM_EXCEPTION.name, CI_OTHER_ACCOUNT)
    except (OSError, ValueError) as error:  # reported; the evaluation fails on the missing results
        out['error'] = type(error).__name__ + ': ' + str(error)[:200]
    finally:
        for path in (CI_PAM_VENDOR, CI_PAM_EXCEPTION):
            if path.exists():
                path.unlink()
        if CI_OTHER_ACCOUNT in read('/etc/passwd'):
            run(['userdel', CI_OTHER_ACCOUNT])
        out['cleaned_up'] = not CI_PAM_VENDOR.exists() and not CI_PAM_EXCEPTION.exists() and \
            (CI_OTHER_ACCOUNT + ':') not in read('/etc/passwd')
    return out


def password_change_tests(user, scrub):
    """Login option A after the first login, without a screen: the service account's password is changed
    as root (a throwaway password, never written), then the first-login check runs; it must hide the
    initial password and remove build.py's systemd-user PAM file, after which the vendor file lets the
    service account's user manager start. verify.py dynamic runs again afterwards."""
    try:
        old = json.loads(HANDOVER.read_text()).get('initial_password') or ''
    except (OSError, ValueError):
        old = ''
    out = {'before': {'local_file': PAM_LOCAL.is_file(), 'banner_source': GDM_BANNER.exists(),
                      'banner_marker': BANNER_MARKER.exists(), 'last_change': shadow_last_change(user),
                      'handover_initial_password_present': bool(old)}}
    password = secrets.token_urlsafe(24)
    scrub.values.add(password)
    code, _, err = run(['chpasswd'], input=f'{user}:{password}\n')
    out['chpasswd'] = {'exit_code': code, 'stderr': scrub(err)[-200:], 'last_change': shadow_last_change(user)}
    code, _, err = run(['systemctl', 'start', LOGIN_CHECK], timeout=180)
    out['login_check'] = {'start_exit': code, **unit_props(LOGIN_CHECK, None, ('Result', 'ConditionResult', 'ActiveState',
                                                                              'ExecMainStatus')),
                          'timer_unit_file_state': systemctl_value('woow-first-login-check.timer', 'UnitFileState')}
    try:
        data = json.loads(HANDOVER.read_text())
    except (OSError, ValueError):
        data = {}
    database = GDM_DATABASE.read_bytes() if GDM_DATABASE.is_file() else None
    out['after'] = {'local_file': os.path.lexists(PAM_LOCAL), 'vendor_file': PAM_VENDOR.is_file(),
                    'service_account': pam_account('systemd-user', user),
                    'banner_source': GDM_BANNER.exists(), 'banner_marker': BANNER_MARKER.exists(),
                    # None: nothing to look for (no initial password before) or no compiled database
                    'compiled_database_shows_old_password': old.encode() in database if old and database is not None
                    else None,
                    'handover_initial_password_present': bool(data.get('initial_password')),
                    'handover_must_change': data.get('must_change_at_first_login')}
    # the whole report, as verify-dynamic.json of each boot (details masked): the evaluation fails on a non-zero exit
    code, text, err = run(['python3', '-I', TOOLS / 'verify.py', 'dynamic'], timeout=900)
    try:
        report = json.loads(text[text.find('{'):])
        for item in report.get('checks', []):
            item['detail'] = scrub(str(item.get('detail', '')))
        out['verify_after'] = {'exit_code': code, 'output': report}
    except ValueError:
        out['verify_after'] = {'exit_code': code, 'output': None, 'error': scrub(err)[-500:]}
    return out


def canary_search():
    seal = Path('/etc/woow-image/seal.json')
    try:
        reversed_text = json.loads(seal.read_text()).get('canary', {}).get('needle_reversed')
    except (OSError, ValueError, AttributeError):
        reversed_text = None
    if not reversed_text:
        return {'searched': False, 'reason': 'no canary in the seal record'}
    needle = reversed_text[::-1].encode()
    patterns = [needle, base64.b64encode(needle[:48])]
    found, searched = [], 0
    skip = ('overlay', 'overlay-layers', 'overlay-images')
    for base in ('/etc', '/home', '/root', '/var', '/usr/local', '/opt', '/srv', '/tmp'):
        for folder, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in skip and not os.path.islink(os.path.join(folder, d))]
            for name in files:
                path = os.path.join(folder, name)
                try:
                    if not stat.S_ISREG(os.lstat(path).st_mode) or os.path.getsize(path) > 512 * 1024 ** 2:
                        continue
                    searched += 1
                    with open(path, 'rb') as stream:
                        tail = b''
                        for chunk in iter(lambda: stream.read(8 * 1024 ** 2), b''):
                            data = tail + chunk
                            if any(p in data for p in patterns):
                                found.append(path)
                                break
                            tail = data[-64:]
                except OSError:
                    continue
    return {'searched': True, 'files_searched': searched, 'files_with_canary': found[:20],
            'skipped': 'container image layers (searched by capture.py in the image stream)'}


def negative_tests(user):
    entry = pwd.getpwnam(user)
    out = {}
    marker = Path('/etc/woow-image/build-machine.json')
    if marker.exists():
        return {'skipped': 'a build marker exists on this device; seal.py is never run here'}
    seal_before = read('/etc/woow-image/seal.json')
    machine_before = read('/etc/machine-id')
    code, _, err = run(['python3', '-I', TOOLS / 'seal.py', '--user', user], timeout=120)
    out['C4_seal_refuses'] = {'exit_code': code, 'refused': 'REFUSED' in err, 'message': err.strip()[-300:],
                              'unchanged': read('/etc/woow-image/seal.json') == seal_before and
                              read('/etc/machine-id') == machine_before}
    repo = Path(entry.pw_dir) / '.local/share/woow-image/repo'
    code, _, err = run(['python3', '-I', repo / 'distribution/image/build.py', '--allow-pending', '--allow-dirty',
                        '--only', 'mark-build-machine', '--temporary-sudo'], user=user, timeout=300)
    out['A9_build_refuses'] = {'exit_code': code, 'refused': 'Preflight refused' in err, 'message': err.strip()[-300:],
                               'no_marker': not marker.exists(),
                               'no_sudo_rule': not os.path.lexists('/etc/sudoers.d/woow-image-build')}
    return out


def disk_facts():
    out = {}
    code, text, _ = run(['findmnt', '-n', '-o', 'SOURCE', '/'])
    source = text.strip()
    out['root_source'] = source
    code, text, _ = run(['lsblk', '-J', '-b', '-o', 'NAME,SIZE,TYPE,FSTYPE,PARTTYPE,MOUNTPOINT'])
    try:
        out['lsblk'] = json.loads(text)
    except ValueError:
        out['lsblk'] = None
    disk = Path('/sys/class/block') / Path(source).name
    if (disk / 'partition').is_file():
        parent = Path(os.path.realpath(disk)).parent.name
        code, text, err = run(['sgdisk', '-v', '/dev/' + parent])
        out['sgdisk_verify'] = {'exit_code': code, 'problems_found': 'No problems found' not in text,
                                'text': (text + err).strip()[-1500:]}
    return out


def first_boot_facts(scrub):
    out = {}
    code, text, err = run(['python3', '-I', TOOLS / 'first-boot.py', 'status'])
    try:
        out['status'] = json.loads(text)
    except ValueError:
        out['status'] = {'exit_code': code, 'error': scrub(err)[-500:]}
    for unit in ('woow-first-boot-identity.service', 'woow-first-boot.service', 'woow-first-login-check.timer'):
        out[unit] = {p: systemctl_value(unit, p) for p in ('ActiveState', 'Result', 'ConditionResult', 'ExecMainStatus',
                                                           'UnitFileState')}
    steps = Path('/var/lib/woow-image/first-boot')
    out['system_step_records'] = {}
    for path in sorted(steps.glob('*.json')) if steps.is_dir() else []:
        try:
            out['system_step_records'][path.stem] = json.loads(path.read_text())
        except ValueError:
            out['system_step_records'][path.stem] = 'unreadable'
    done = Path('/var/lib/woow-image/first-boot.done')
    try:
        out['first_boot_done'] = json.loads(done.read_text()) if done.is_file() else None
    except ValueError:
        out['first_boot_done'] = 'unreadable'
    return out


def journal_text(scrub, units, lines=2000):
    args = ['journalctl', '-b', '0', '--no-pager', '-o', 'short-monotonic', '-n', str(lines)]
    for unit in units:
        args += ['-u', unit]
    return scrub(run(args, timeout=60)[1])


def step_logs(user, scrub, lines=80):
    home = Path(pwd.getpwnam(user).pw_dir)
    text = []
    for path in sorted((home / '.local/state/woow-image/logs').glob('*.log')):
        text.append('== ' + path.name)
        text.extend(read(path).splitlines()[-lines:])
    return scrub('\n'.join(text) + '\n')


def scoped_apps(plan_path=TOOLS / 'first-boot-plan.json'):
    """The packages a CI-scoped image installs: the --apps of its first-boot apps step ([] for stage 1)."""
    try:
        plan = json.loads(Path(plan_path).read_text())
    except (OSError, ValueError):
        return []
    for step in plan.get('user_steps', []):
        args = [str(a) for a in step.get('args') or []]
        if step.get('release_action') == 'apps' and '--apps' in args:
            return args[args.index('--apps') + 1:]
    return []


# check lines of the packages' smoke tests: 'PASS x' (EMQX), '  PASS  x' (code-server),
# 'smoke: ok   x' and 'smoke: WARNING: FAIL x' (n8n, through quadlet-lib's ql_info/ql_warn)
SMOKE_LINE = re.compile(r'\s*(?:[\w.-]+:\s+)?(?:WARNING:\s+)?(PASS|FAIL|WARN|ok|not ok)\b')


def smoke_check_lines(text):
    """The check lines of a smoke log, each starting with its verdict (PASS, ok, FAIL, not ok, WARN)."""
    lines = []
    for line in text.splitlines():
        match = SMOKE_LINE.match(line)
        if match:
            lines.append(' '.join(line[match.start(1):].split()))
    return lines


def app_smoke(user, apps, scrub):
    """Each package's own tests/smoke.sh through the release installer's smoke.py, as the service account.
    Images a smoke test pulls (EMQX's pinned MQTT client) are removed again afterwards and named, so the
    later checks of this device see the images of the golden image only."""
    entry = pwd.getpwnam(user)
    home = Path(entry.pw_dir)
    repo = home / '.local/share/woow-image/repo'
    before = run(['podman', 'images', '--no-trunc', '--format', '{{.ID}}'], user=user)[1].split()
    started = time.monotonic()
    code, text, err = run(['python3', repo / 'distribution/installer/smoke.py', '--apps', *apps], user=user, timeout=3000)
    out = {'apps': apps, 'exit_code': code, 'seconds': int(time.monotonic() - started),
           'output_tail': scrub(text)[-2000:], 'stderr_tail': scrub(err)[-2000:]}
    states = sorted(home.glob('.local/state/woow-release/*/smoke-results.json'))
    if states:
        try:
            out['results'] = json.loads(states[-1].read_text())
        except ValueError:
            out['results'] = None
        out['checks'] = {}
        for app in apps:
            log = states[-1].parent / f'smoke-{app}.log'
            out['checks'][app] = scrub('\n'.join(smoke_check_lines(read(log))[-80:]))
    after = run(['podman', 'images', '--no-trunc', '--format', '{{.ID}}'], user=user)[1].split()
    pulled = sorted(set(after) - set(before))
    for image in pulled:
        run(['podman', 'rmi', '--force', image], user=user)
    out['images_pulled_by_the_smoke_tests_and_removed'] = [i.removeprefix('sha256:')[:12] for i in pulled]
    return out


def unit_values(unit, props=UNIT_PROPS):
    _, text, _ = run(['systemctl', 'show', *(f'--property={p}' for p in props), unit])
    return dict(line.partition('=')[::2] for line in text.splitlines() if '=' in line)


def job_lines(units):
    """The queued jobs of these units (systemctl list-jobs: id, unit, type, state)."""
    _, text, _ = run(['systemctl', 'list-jobs', '--no-legend', '--plain'])
    return [' '.join(line.split()) for line in text.splitlines() if any(f' {u} ' in f' {line} ' for u in units)]


def force_upgrade(record=FORCE_RECORD, wait_seconds=1200):
    """Boot 1: start an unattended-upgrades run while first boot runs; record what systemd did with it."""
    out = {'schema': 1}
    begin = time.monotonic()
    while time.monotonic() - begin < wait_seconds:
        state = unit_values(FIRST_BOOT_UNIT, ('ActiveState',)).get('ActiveState')
        if state in ('activating', 'active', 'failed'):
            break
        time.sleep(1)
    out['first_boot_at_start'] = unit_values(FIRST_BOOT_UNIT)
    out['monotonic_usec'] = int(time.monotonic() * 1_000_000)
    code, _, err = run(['systemctl', 'start', '--no-block', 'apt-daily-upgrade.service'])
    out['start_exit'] = code
    out['start_error'] = err.strip()[-300:]
    time.sleep(3)
    out['jobs_after_start'] = job_lines(UPGRADE_UNITS)
    out['upgrade_after_start'] = {u: unit_values(u, ('ActiveState',)).get('ActiveState') for u in UPGRADE_UNITS}
    out['first_boot_after_start'] = unit_values(FIRST_BOOT_UNIT, ('ActiveState', 'InvocationID'))
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(out, indent=2, sort_keys=True) + '\n')
    return 0


def job_message_counts(unit):
    """How often systemd started and stopped the unit on this boot (its job messages in the journal)."""
    _, text, _ = run(['journalctl', '-b', '0', '-o', 'json', '--no-pager', '_PID=1', f'UNIT={unit}'], timeout=120)
    counts = {'starting': 0, 'stopping': 0}
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message_id = entry.get('MESSAGE_ID')
        counts['starting'] += message_id == JOB_STARTING
        counts['stopping'] += message_id == JOB_STOPPING
    return counts


def upgrade_hold_facts(deadline, record=FORCE_RECORD):
    """F17: the forced upgrade waited for first boot; first boot ran once, uninterrupted; the upgrade ran after."""
    out = {'forced': None}
    try:
        out['forced'] = json.loads(record.read_text()) if record.is_file() else None
    except ValueError:
        out['forced'] = 'unreadable'
    while time.monotonic() < deadline and job_lines(UPGRADE_UNITS):
        time.sleep(10)
    out['jobs_left'] = job_lines(UPGRADE_UNITS)
    out['first_boot'] = unit_values(FIRST_BOOT_UNIT)
    out['first_boot_jobs'] = job_message_counts(FIRST_BOOT_UNIT)
    out['upgrade'] = {u: unit_values(u, (*UNIT_PROPS, 'After', 'DropInPaths')) for u in UPGRADE_UNITS}
    for values in out['upgrade'].values():
        values['After'] = [u for u in values.get('After', '').split() if u.startswith('woow-')]
    out['timers'] = {t: unit_values(t, ('ActiveState', 'UnitFileState')) for t in UPGRADE_TIMERS}
    log = read('/var/log/unattended-upgrades/unattended-upgrades.log')
    out['unattended_upgrades_log'] = {'lines': len(log.splitlines()),
                                      'upgrade_lines': [line[-200:] for line in log.splitlines()
                                                        if 'Packages that will be upgraded' in line or
                                                        'All upgrades installed' in line or 'No packages found' in line][-6:]}
    return out


def results_folder(boot_id):
    """(number, folder, restarted) of this boot on the mounted results disk: a check started again on the same boot
    (needrestart, by hand) finds the folder of its boot by the boot ID and continues there."""
    folders = sorted((p for p in RESULTS_MOUNT.glob('boot*') if p.is_dir() and p.name[4:].isdigit()),
                     key=lambda p: int(p.name[4:]))
    for folder in folders:
        if read(folder / 'boot_id').strip() == boot_id:
            return int(folder.name[4:]), folder, True
    number = 1 + len(folders)
    folder = RESULTS_MOUNT / f'boot{number}'
    folder.mkdir()
    (folder / 'boot_id').write_text(boot_id + '\n')
    return number, folder, False


def device_hook(user=SERVICE_USER):
    started = time.monotonic()
    deadline = started + 20 * 60  # settling; the runner allows each boot well over this (device.sh run_boot)
    try:
        RESULTS_MOUNT.mkdir(parents=True, exist_ok=True)
        for _ in range(60):
            if RESULTS_DEVICE.exists():
                break
            time.sleep(2)
        # started again on this boot: the results disk is still mounted from the first start
        if not os.path.ismount(RESULTS_MOUNT):
            subprocess.run(['mount', str(RESULTS_DEVICE), str(RESULTS_MOUNT)], check=True)
        number, out_dir, restarted = results_folder(read('/proc/sys/kernel/random/boot_id').strip())
    except (OSError, subprocess.CalledProcessError):
        # no results disk: power off now instead of letting the runner wait for its time limit
        subprocess.run(['systemctl', 'poweroff', '--no-block'], check=False)
        return 1
    progress = out_dir / 'progress.txt'
    if restarted and re.search(r'(?m)^\d+s done$', read(progress)):
        # the checks of this boot are complete; only the power-off is left
        with progress.open('a') as stream:
            stream.write('started again after the checks were done; powering off\n')
        os.sync()
        subprocess.run(['umount', str(RESULTS_MOUNT)], check=False)
        subprocess.run(['systemctl', 'poweroff', '--no-block'], check=False)
        return 0

    def note(text):
        with progress.open('a') as stream:
            stream.write(f'{int(time.monotonic() - started)}s {text}\n')
        os.sync()

    def write(name, data):
        path = out_dir / name
        path.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + '\n' if not isinstance(data, str) else data)
        os.sync()

    try:
        note('started again on the same boot; the checks run again in this folder' if restarted else
             'started; waiting for the boot to settle')
        settled = wait_settled(user, deadline)
        note('settled: ' + json.dumps(settled))
        if settled.get('user_manager') != f'user@{pwd.getpwnam(user).pw_uid}.service failed':
            settled['http_ready_seconds'] = wait_http(time.monotonic() + 600)
            note('entry points: ' + json.dumps(settled['http_ready_seconds']))
        scrub = Scrubber(user)
        report = {'boot': number, 'settled': settled, 'seconds_until_settled': int(time.monotonic() - started),
                  'check_started_again': restarted}
        report['first_boot'] = first_boot_facts(scrub)
        report['upgrade_hold'] = upgrade_hold_facts(time.monotonic() + 900)
        note('upgrade hold facts: ' + json.dumps({'forced': bool(report['upgrade_hold'].get('forced')),
                                                  'jobs_left': report['upgrade_hold']['jobs_left']}))
        write('device.json', report)
        note('first boot facts written')
        report['facts'] = facts(user)
        report['handover'] = handover_facts(user)
        report['login_screen'] = login_screen_facts(report['handover'].get('initial_password_present'))
        report['http'] = {name: http_status(url) for name, url in HTTP.items()}
        report['units'] = {u: systemctl_value(u, 'ActiveState') for u in (
            'woowtech-piweb-gateway.service', 'woowtech-piweb-gateway-vpn.service', 'woowtech-piweb-gateway-public.service',
            'cockpit.socket', 'NetworkManager.service', 'gdm.service', 'ssh.service', 'ssh.socket', 'rustdesk.service',
            'tailscaled.service')}
        report['user_units'] = {u: systemctl_value(u, 'ActiveState', user) for u in (
            'pi-web.service', 'woow-cockpit-pwa.service', 'woow-native-connection.service', 'woow-pi-vpn-proxy.service')}
        report['disk'] = disk_facts()
        write('device.json', report)
        note('facts written; running verify.py dynamic')
        code, text, err = run(['python3', '-I', TOOLS / 'verify.py', 'dynamic'], timeout=900)
        try:
            write('verify-dynamic.json', {'exit_code': code, 'output': json.loads(text[text.find('{'):])})
        except ValueError:
            write('verify-dynamic.json', {'exit_code': code, 'output': None, 'error': scrub(err)[-2000:]})
        note('verify.py dynamic done')
        if number == 1:
            report['gates'] = gate_tests(user, functional=True)
            report['negative'] = negative_tests(user)
            note('gates and negative tests done')
            apps = scoped_apps()
            if apps:
                note('smoke checks: ' + ' '.join(apps))
                report['smoke'] = app_smoke(user, apps, scrub)
                write('device.json', report)
                note('smoke checks done')
        else:
            report['gates'] = gate_tests(user, functional=False)
            # last: these change the device (a throwaway account for a while, the service account's password)
            note('PAM account checks of login option A')
            report['pam_scope'] = pam_scope_tests(user, scrub)
            write('device.json', report)
            note('initial password change and first-login check')
            report['password_change'] = password_change_tests(user, scrub)
            write('device.json', report)
            note('password change done')
        report['canary'] = canary_search()
        report['seconds_total'] = int(time.monotonic() - started)
        write('device.json', report)
        write('journal-first-boot.txt', journal_text(scrub, ['woow-first-boot-identity.service', 'woow-first-boot.service',
                                                             'woow-ci-device-check.service', 'woow-ci-force-upgrade.service',
                                                             *UPGRADE_UNITS, LOGIN_CHECK,
                                                             'cockpit-apporo-pi-public.service',
                                                             f'user@{pwd.getpwnam(user).pw_uid}.service']))
        write('first-boot-step-logs.txt', step_logs(user, scrub))
        failed = run(['systemctl', '--failed', '--plain', '--no-legend'])[1]
        write('failed-units.txt', scrub(failed))
        note('done')
    except Exception as error:  # report and power off; the runner reads whatever is on the results disk
        note('hook error: ' + type(error).__name__ + ': ' + str(error)[:300])
    finally:
        os.sync()
        subprocess.run(['umount', str(RESULTS_MOUNT)], check=False)
        subprocess.run(['systemctl', 'poweroff', '--no-block'], check=False)
    return 0


# -- runner: sealed tree and offline journal ------------------------------------------------------
def link_target(path):
    try:
        return os.readlink(path)
    except OSError:
        return None


def search_text(root, needle, bases=('etc', 'home', 'root', 'var', 'usr/local', 'opt', 'srv', 'tmp'), limit=256 * 1024 ** 2):
    """Paths below root (relative, with a leading /) of regular files that contain needle."""
    found = []
    data_needle = needle.encode()
    for base in bases:
        for folder, dirs, files in os.walk(Path(root) / base):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))]
            for name in files:
                path = os.path.join(folder, name)
                try:
                    info = os.lstat(path)
                    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                        continue
                    with open(path, 'rb') as stream:
                        tail = b''
                        for chunk in iter(lambda: stream.read(8 * 1024 ** 2), b''):
                            if data_needle in tail + chunk:
                                found.append('/' + os.path.relpath(path, root))
                                break
                            tail = chunk[-len(data_needle):]
                except OSError:
                    continue
    return found


def sealed_tree(root, user, throwaway_public_key):
    """The build access and the other build identities are gone from the sealed tree."""
    root = Path(root)
    fields = Path(throwaway_public_key).read_text().split()
    blob = fields[1]
    blob_sha = sha256(blob)
    out = {'throwaway_key_blob_sha256': blob_sha}
    keys = authorized_keys(root)
    out['ssh_dir_files'] = keys
    out['throwaway_key_in_ssh_dirs'] = any(blob_sha in k['key_blob_sha256'] for k in keys)
    out['throwaway_key_elsewhere'] = search_text(root, blob)
    out['shadow'] = shadow_summary(root, user)
    out['shadow_backups'] = sorted(p.name for p in (root / 'etc').glob('*shadow-'))
    sudoers = root / 'etc/sudoers.d'
    out['sudoers_d'] = sorted(os.listdir(sudoers)) if sudoers.is_dir() else []
    out['sudoers_nopasswd_files'] = sorted(p.name for p in sudoers.glob('*') if p.is_file() and 'NOPASSWD' in read(p)) \
        if sudoers.is_dir() else []
    out['accounts'] = accounts(root)
    cloud = root / 'var/lib/cloud'
    out['cloud_init'] = {'disabled_file': (root / 'etc/cloud/cloud-init.disabled').is_file(),
                         'var_lib_cloud_entries': len(os.listdir(cloud)) if cloud.is_dir() else 0}
    out['ssh_units'] = {u: link_target(root / 'etc/systemd/system' / u) for u in ('ssh.service', 'ssh.socket')}
    out['ssh_host_key_files'] = sorted(p.name for p in (root / 'etc/ssh').glob('ssh_host_*'))
    machine_id = read(root / 'etc/machine-id').strip()
    out['machine_id'] = 'empty' if not machine_id else ('uninitialized' if machine_id == 'uninitialized' else 'set')
    try:
        seal = json.loads(read(root / 'etc/woow-image/seal.json') or '{}')
    except ValueError:
        seal = {}
    out['seal'] = {'state': seal.get('state'), 'ssh': seal.get('ssh'), 'images': len(seal.get('images', []))}
    wants = []
    for folder in sorted((root / 'etc/systemd/system').glob('*.wants')):
        wants += [f'{folder.name}/{p.name}' for p in folder.glob('woow-first-boot*')]
    out['first_boot_units_enabled'] = sorted(wants)
    out['netplan'] = sorted(os.listdir(root / 'etc/netplan')) if (root / 'etc/netplan').is_dir() else []
    connections = root / 'etc/NetworkManager/system-connections'
    out['nm_system_connections'] = len(os.listdir(connections)) if connections.is_dir() else 0
    out['build_marker'] = (root / 'etc/woow-image/build-machine.json').exists()
    out['bash_history'] = sorted('/' + str(p.relative_to(root)) for p in list((root / 'home').glob('*/.bash_history')) +
                                 [root / 'root/.bash_history'] if p.is_file() and p.stat().st_size)
    out['build_logs_left'] = (root / 'home' / user / '.local/state/woow-image/build/logs').is_dir()
    return out


def offline_journal(root, user):
    """The first-boot journal of a device disk mounted read-only, with the device's secrets masked."""
    root = Path(root)
    home = root / 'home' / user
    scrub = Scrubber(user, root=root, home=home, live=False)
    for value in sorted(scrub.values):
        print('::add-mask::' + value)
    code, text, err = run(['journalctl', '-D', root / 'var/log/journal', '--no-pager', '-o', 'short-monotonic',
                           '-u', 'woow-first-boot-identity.service', '-u', 'woow-first-boot.service',
                           '-u', 'woow-ci-device-check.service', '-n', '400'], timeout=120)
    print(scrub(text or err))
    logs = home / '.local/state/woow-image/logs'
    for path in sorted(logs.glob('*.log')) if logs.is_dir() else []:
        print('== ' + path.name)
        print(scrub('\n'.join(read(path).splitlines()[-60:])))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['facts', 'build-checks', 'device-hook', 'force-upgrade', 'sealed-tree',
                                            'offline-journal'])
    parser.add_argument('--user', default=SERVICE_USER)
    parser.add_argument('--root', help='sealed-tree, offline-journal: the mounted tree')
    parser.add_argument('--throwaway-public-key', help='sealed-tree: the job\'s throwaway public key file')
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print('run as root', file=sys.stderr)
        return 2
    if args.command == 'device-hook':
        return device_hook(args.user)
    if args.command == 'force-upgrade':
        return force_upgrade()
    if args.command in ('sealed-tree', 'offline-journal') and not args.root:
        parser.error('--root is required')
    if args.command == 'offline-journal':
        return offline_journal(args.root, args.user)
    if args.command == 'sealed-tree':
        if not args.throwaway_public_key:
            parser.error('--throwaway-public-key is required')
        print(json.dumps(sealed_tree(args.root, args.user, args.throwaway_public_key), indent=2, sort_keys=True))
        return 0
    data = facts(args.user) if args.command == 'facts' else build_checks(args.user)
    print(json.dumps(data, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
