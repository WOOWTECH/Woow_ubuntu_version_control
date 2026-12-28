"""The root-level capture flow (scripts/capture.sh, scripts/lib/neutralize.py) writes neutral, masked files,
and scripts/restore.sh reads them back without installing placeholders.

capture.sh and restore.sh run against a fake home directory. PATH holds only a stub directory and a
directory of links to a fixed list of harmless tools, so no real podman, systemctl, loginctl or
hostnamectl can be reached; a check refuses to run restore.sh otherwise. The only real file they read is
/etc/machine-id, which must not reach the output either. The fake values are unique strings, so a leak
cannot hide in common text. Private-range addresses, the podman subnet, the tailnet name and every
token-shaped value are assembled at run time, so this file holds no literal of those kinds for hygiene or
secret scans to flag; they are synthetic all the same.
"""
import ast
import importlib.util
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import unittest
import uuid

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('neutralize', REPO / 'scripts/lib/neutralize.py')
neutralize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(neutralize)

USER = 'zqxowner77'
HOST = USER + '-Box-string'  # firmware-default host names hold the account name
MACHINE_ID_FILE = Path('/etc/machine-id')
MACHINE_ID = MACHINE_ID_FILE.read_text().strip() if MACHINE_ID_FILE.is_file() else ''
dotted = '.'.join
LAN_OWN, LAN_OTHER = dotted(('192', '168', '77', '5')), dotted(('192', '168', '77', '6'))
TEN_OTHER = dotted(('10', '0', '5', '7'))
POD_NET = dotted(('10', '89', '7', '0')) + '/24'  # podman's default range: generic, kept
VPN_OWN, VPN_OTHER = dotted(('100', '64', '9', '9')), dotted(('100', '100', '1', '2'))
V6_OWN, V6_OTHER = ':'.join(('fd7a', '115c', 'a1e0', '', '99')), ':'.join(('fd7a', '115c', 'a1e0', '', '7'))
TAILNET_NAME = dotted((USER + '-box', 'tail1234', 'ts', 'net'))
DEPLOY = 'zqx-deploy.tw'              # a deployment domain the generic domain rule catches
TUNNEL_DOMAIN = 'zqx-tunnel.coffee'   # an ending that rule does not know: found through cloudflared's config
MAIL = '@'.join(('zqx.person', 'zqx-mail.tw'))
GIT_REMOTE = 'git' + '@' + 'github.com:WOOWTECH/x.git'  # an SSH remote, not an e-mail address
EMPTY = {'homes': set(), 'users': set(), 'hosts': set(), 'machine_ids': set(), 'addresses': [], 'extra': set(),
         'domains': set(), 'allow_domains': set()}


def jwt():
    return 'eyJ' + secrets.token_urlsafe(12) + '.eyJ' + secrets.token_urlsafe(12) + '.' + secrets.token_urlsafe(16)


def bcrypt():
    return '$2b$12$' + secrets.token_hex(27)[:53]


def url_token():
    return 'Wh7' + secrets.token_hex(12)  # long, mixes letters and digits: a webhook-style path token


CAPTURE_TOOLS = ('bash', 'python3', 'git', 'cat', 'cp', 'mkdir', 'mktemp', 'rm', 'ls', 'date', 'dirname',
                 'basename', 'head', 'tail', 'tr', 'wc', 'sort', 'sed', 'awk', 'grep', 'find', 'lscpu', 'nproc',
                 'free', 'df', 'uname', 'sha256sum')
RESTORE_TOOLS = ('dirname', 'basename', 'grep', 'sha256sum', 'awk', 'mktemp', 'rm', 'mkdir', 'cp', 'find',
                 'chmod', 'tail', 'head', 'cat', 'ls')
CAPTURE_STUBS = {
    'hostname': f'case "$1" in -I) echo "{LAN_OWN} {VPN_OWN} {V6_OWN}" ;;'
                ' -f) echo "$FAKE_HOST.lan" ;; *) echo "$FAKE_HOST" ;; esac',
    'hostnamectl': 'echo "$FAKE_HOST"',
    'loginctl': 'echo Linger=yes',
    'apt-mark': '[ "$1" = showmanual ] && echo zqx-demo-pkg; exit 0',
    'dpkg-query': 'echo 1.0-1',
    'apt-cache': 'echo "  Candidate: 1.0-1"',
    'ss': '[ -n "$FAIL_SS" ] && exit 1; exit 0',
    'tar': 'exit 2',  # the backup tar is never written, as on a full disk: step 4 then fails
    'systemctl': 'case "$2" in is-enabled) echo enabled ;; is-active) echo active ;; esac; exit 0',
    'podman': r'''case "$1 $2" in
  "images --format") printf 'docker.io/library/demo\tlatest\t1 MB\tsha256:%064d\n' 0 ;;
  "ps -a") if [ "$4" = '{{.Names}}' ]; then echo demo
           else printf 'demo\tdocker.io/library/demo:latest\t0.0.0.0:8080->80/tcp\tdemo_net\tUp 1 hour\n'; fi ;;
  "inspect demo") case "$4" in
      *RestartPolicy*) echo always ;;
      *) printf '| demo | %s/.local/share/containers/storage/volumes/demo_data/_data → /data | rw |\n' "$HOME" ;;
    esac ;;
  "volume ls") printf 'demo_data\tlocal\t%s/.local/share/containers/storage/volumes/demo_data/_data\n' "$HOME" ;;
  "network ls") printf 'demo_net\tbridge\n' ;;
  "network inspect") echo '@POD_NET@ ' ;;
esac
exit 0'''.replace('@POD_NET@', POD_NET),
}
RESTORE_STUBS = {
    'podman': 'exit 0',
    'podman-compose': 'echo "podman-compose $*" >> "$STUB_LOG"; exit 0',
    'curl': 'exit 0',
    'zstd': 'exit 0',
    'tar': 'while [ $# -gt 0 ]; do [ "$1" = -C ] && dir="$2"; shift; done; cp -a "$FAKE_TAR_TREE/." "$dir/"',
    # like git clone: a folder that already has files in it is refused
    'git': 'echo "git $*" >> "$STUB_LOG"; [ "$1" = clone ] || exit 0\n'
           'if [ -e "$3" ] && [ -n "$(ls -A "$3")" ]; then echo "fatal: $3 is not empty" >&2; exit 128; fi\n'
           'mkdir -p "$3/.git"',
    'systemctl': 'echo "systemctl $*" >> "$STUB_LOG"; exit 0',
}


def sandbox_path(stubs, tools, stub_bodies, tool_names):
    """A PATH with the stubs first and links to the named real tools; nothing else is reachable."""
    stubs.mkdir(parents=True)
    tools.mkdir(parents=True)
    for name, body in stub_bodies.items():
        (stubs / name).write_text('#!/bin/sh\n' + body + '\n')
        (stubs / name).chmod(0o755)
    for name in tool_names:
        real = shutil.which(name)
        if real:
            (tools / name).symlink_to(real)
    return f'{stubs}:{tools}'


def sandbox_problem(path, stubs, names):
    for name in names:
        found = shutil.which(name, path=path)
        if found is None or Path(found).parent != stubs:
            return name + ' would not resolve to its stub'
    if any(d in ('/usr/bin', '/bin', '/usr/sbin', '/sbin', '/usr/local/bin') for d in path.split(':')):
        return 'PATH reaches a system directory'
    return ''


class LegacyCaptureWritesNeutralFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.repo, cls.home, cls.tmpdir = root / 'repo', root / 'home' / USER, root / 'tmp'
        cls.backups = root / 'backups'
        shutil.copytree(REPO / 'scripts', cls.repo / 'scripts')
        cls.tmpdir.mkdir()
        # stubs and tool links live under the fake home, so their paths in the output become ~ too
        stubs = cls.home / '.local/stub-bin'
        path = sandbox_path(stubs, cls.home / '.local/tool-bin', CAPTURE_STUBS, CAPTURE_TOOLS)
        cls.unsafe = sandbox_problem(path, stubs, ('systemctl', 'podman', 'loginctl', 'hostname', 'hostnamectl',
                                                   'tar'))
        cls.secret = {'token': secrets.token_hex(32), 'password': secrets.token_urlsafe(12),
                      'unit_password': secrets.token_urlsafe(12), 'url_password': secrets.token_hex(8),
                      'uuid': str(uuid.uuid4()), 'tunnel_uuid': str(uuid.uuid4()),
                      'pat': 'gh' + 'p_' + secrets.token_hex(18), 'session': jwt(), 'login_jwt': jwt(),
                      'plain': 'c' + secrets.token_hex(5), 'cli_token': secrets.token_hex(8),
                      'cli_key': secrets.token_hex(8), 'env_arg': 'e' + secrets.token_hex(6),
                      'bearer': secrets.token_hex(16), 'curl_pw': 'pw' + secrets.token_hex(6),
                      'webhook': url_token(), 'query': secrets.token_hex(8), 'default_pw': 'd' + secrets.token_hex(6),
                      'basic_pw': secrets.token_hex(6), 'bcrypt': bcrypt(), 'cmd_token': secrets.token_hex(10),
                      'map_plain': 'm' + secrets.token_hex(5), 'map_query': secrets.token_hex(8),
                      'blob1': secrets.token_hex(12), 'blob2': secrets.token_hex(12)}
        s = cls.secret
        unit = cls.home / '.config/systemd/user/zqx-demo.service'
        unit.parent.mkdir(parents=True)
        unit.write_text(
            f'[Unit]\nDescription=Demo for {USER} on {HOST} via {TAILNET_NAME}\n[Service]\n'
            f'Environment=DEMO_API_TOKEN={s["token"]}\n'
            f'Environment="DEMO_PASSWORD={s["unit_password"]}"\n'
            f'Environment=DEMO_ORIGINS=http://{LAN_OWN}:7456,https://{USER}-demo.{DEPLOY},http://{LAN_OTHER}:80\n'
            f'Environment=TUNNEL_ORIGIN=https://app.{TUNNEL_DOMAIN}\n'
            f'Environment=GITHUB_PAT={s["pat"]} DEMO_SESSION={s["session"]}\n'
            f'Environment=DEMO_COLOR={s["plain"]} DEMO_PORT=8080 DEMO_LEVEL=debug\n'
            'PassEnvironment=DISPLAY XAUTHORITY\n'
            f'ExecStart={cls.home}/bin/demo --listen {VPN_OWN} --token {s["cli_token"]} --api-key {s["cli_key"]}'
            f' -e DEMO_E={s["env_arg"]}\n'
            f'ExecStartPre=/usr/bin/demo-login {s["login_jwt"]}\n'
            f'ExecStartPost=/usr/bin/curl -H "Authorization: Bearer {s["bearer"]}" -u demo:{s["curl_pw"]}'
            f' https://hooks.{DEPLOY}/hook/{s["webhook"]}?token={s["query"]}\n')
        compose = cls.home / 'projects/demo/docker-compose.yml'
        compose.parent.mkdir(parents=True)
        compose.write_text(
            f'# demo stack of {USER} on {HOST} ({LAN_OWN}), owner {MAIL}, tunnel {s["uuid"]}, '
            f'machine {MACHINE_ID or "none"}\n'
            'services:\n  demo:\n    image: docker.io/library/demo:latest\n    environment:\n'
            f'      - WEBUI_PASSWORD={s["password"]}\n'
            '      - DB_URL=postgres://demo:${DB_PASSWORD}@db:5432/demo\n'
            f'      - RAW_URL=postgres://demo:{s["url_password"]}@db:5432/demo\n'
            f'      - DEFAULTED=${{POSTGRES_PASSWORD:-{s["default_pw"]}}}\n'
            f'      - VPN_PEER={VPN_OWN}\n      - OTHER_PEER={VPN_OTHER}\n'
            f'      - OWN6={V6_OWN}\n      - PEER6={V6_OTHER}\n      - LAN10={TEN_OTHER}\n'
            f'      - POD_NET={POD_NET}\n      - BASIC_AUTH=demo:{s["basic_pw"]}\n'
            f'      - WEB_ADMIN_HASH={s["bcrypt"]}\n      - TZ=Asia/Taipei\n      - DB_TYPE=postgresdb\n'
            f'    labels:\n      - traefik.http.routers.demo.rule=Host(`app.{DEPLOY}`)\n'
            f'    volumes:\n      - {cls.home}/demo-data:/data\n'
            '  side:\n    image: ghcr.io/woowtech/side:1.0\n'
            f'    command: ["tunnel", "--token", "{s["cmd_token"]}"]\n'
            f'    environment:\n      PLAIN_SETTING: {s["map_plain"]}\n'
            f'      CALLBACK_TOKEN_URL: "https://cb.example.com/x?token={s["map_query"]}"\n'
            f'      SESSION_BLOB: |\n        {s["blob1"]}\n        {s["blob2"]}\n      LOG_LEVEL: info\n')
        tunnel = cls.home / '.cloudflared/config.yml'
        tunnel.parent.mkdir(parents=True)
        tunnel.write_text(
            f'tunnel: {s["tunnel_uuid"]}\ncredentials-file: {cls.home}/.cloudflared/{s["tunnel_uuid"]}.json\n'
            f'ingress:\n  - hostname: app.{TUNNEL_DOMAIN}\n    service: http://localhost:8080\n'
            '  - service: http_status:404\n')
        cls.env = {'PATH': path, 'HOME': str(cls.home), 'USER': USER, 'LOGNAME': USER, 'FAKE_HOST': HOST,
                   'SKIP_TAR': '1', 'STOP_SERVICES': '0', 'TMPDIR': str(cls.tmpdir),
                   'CAPTURE_REDACT': 'demo.example.net', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'}
        git = ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'init.defaultBranch=main',
               '-c', 'commit.gpgsign=false']
        clone = cls.home / 'Woow_demo'
        subprocess.run(git + ['init', '-q', str(clone)], check=True, env=cls.env)
        subprocess.run(git + ['-C', str(clone), 'remote', 'add', 'origin',
                              'https://github.com/WOOWTECH/Woow_demo.git'], check=True, env=cls.env)
        subprocess.run(git + ['-C', str(clone), 'commit', '-q', '--allow-empty', '-m', 'init'],
                       check=True, env=cls.env)
        cls.bash = shutil.which('bash')
        cls.result = cls.capture('1-N100-demo') if not cls.unsafe else None
        cls.out = cls.repo / '1-N100-demo'
        cls.files = {p.relative_to(cls.out).as_posix(): p.read_text()
                     for p in sorted(cls.out.rglob('*')) if p.is_file()} if cls.out.is_dir() else {}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        if self.unsafe:
            self.fail('test sandbox not safe: ' + self.unsafe)

    @classmethod
    def capture(cls, label, env=None):
        return subprocess.run([cls.bash, str(cls.repo / 'scripts/capture.sh'), label], cwd=cls.repo,
                              env=env or cls.env, capture_output=True, text=True, timeout=300)

    def test_capture_succeeds_and_writes_the_host_folder(self):
        self.assertEqual(self.result.returncode, 0, self.result.stdout[-2000:] + self.result.stderr[-2000:])
        self.assertEqual(sorted(self.files), ['cloudflared-config/config.yml', 'compose/projects_demo.yml',
                                              'install-list.md', 'system-manifest.md',
                                              'systemd-units/zqx-demo.service', 'wish-list.md'])

    def test_no_name_path_address_domain_or_credential_of_the_host_is_left(self):
        self.assertTrue(self.files)
        names = [USER, HOST, 'tail1234', DEPLOY, TUNNEL_DOMAIN, 'zqx-mail', 'zqx.person', 'demo.example.net']
        exact = [str(self.home), self.tmp.name, LAN_OWN, LAN_OTHER, TEN_OTHER, VPN_OWN, VPN_OTHER, V6_OWN,
                 V6_OTHER, *self.secret.values()]
        for name, text in self.files.items():
            for value in names:
                with self.subTest(file=name, value=value):
                    self.assertNotIn(value.lower(), text.lower())
            for value in exact:
                with self.subTest(file=name, value=value):
                    self.assertNotIn(value, text)

    def test_placeholders_replace_them_and_harmless_values_stay(self):
        expected = {
            'install-list.md': ['| demo | ~/.local/share/containers/storage/volumes/demo_data/_data → /data | rw |',
                                '| demo_data | local | ~/.local/share/containers/storage/volumes/demo_data/_data |',
                                '| zqx-demo.service | Demo for <user> on <host> via <tailnet-name> | enabled/active |',
                                '| ~/Woow_demo | https://github.com/WOOWTECH/Woow_demo.git | main |',
                                '| <domain> | http://localhost:8080 |', '| demo_net | bridge | ' + POD_NET],
            'system-manifest.md': ['| hostname | <host> |', '| static hostname | <host> |',
                                   '| projects_demo | ~/projects/demo/docker-compose.yml | compose/projects_demo.yml |',
                                   '## External Secrets Required'],
            'cloudflared-config/config.yml': ['tunnel: <uuid>', 'credentials-file: ~/.cloudflared/<uuid>.json',
                                              '  - hostname: <domain>', 'service: http://localhost:8080'],
            'systemd-units/zqx-demo.service': [
                'Description=Demo for <user> on <host> via <tailnet-name>',
                'Environment=DEMO_API_TOKEN=<redacted>', 'Environment="DEMO_PASSWORD=<redacted>"',
                re.compile(r'Environment=DEMO_ORIGINS=http://192\.0\.2\.10:7456,https://<domain>,'
                           r'http://192\.0\.2\.1\d\d:80\n'),
                'Environment=TUNNEL_ORIGIN=https://<domain>\n',
                'Environment=GITHUB_PAT=<redacted> DEMO_SESSION=<redacted>\n',
                'Environment=DEMO_COLOR=<redacted> DEMO_PORT=8080 DEMO_LEVEL=debug\n',
                'PassEnvironment=DISPLAY XAUTHORITY\n',
                'ExecStart=~/bin/demo --listen 192.0.2.11 --token <redacted> --api-key <redacted> -e DEMO_E=<redacted>',
                'ExecStartPre=/usr/bin/demo-login <redacted>\n',
                'ExecStartPost=/usr/bin/curl -H "Authorization: Bearer <redacted>" -u demo:<redacted>'
                ' https://<domain>/hook/<redacted>?token=<redacted>\n'],
            'compose/projects_demo.yml': [
                '# demo stack of <user> on <host> (192.0.2.10), owner <email>, tunnel <uuid>, machine ',
                '- WEBUI_PASSWORD=<redacted>\n', '- DB_URL=postgres://demo:${DB_PASSWORD}@db:5432/demo\n',
                '- RAW_URL=postgres://demo:<redacted>@db:5432/demo\n', '- DEFAULTED=${POSTGRES_PASSWORD:-<redacted>}\n',
                '- VPN_PEER=192.0.2.11\n', '- OTHER_PEER=198.51.100.10\n', '- OWN6=2001:db8::10\n',
                '- PEER6=2001:db8:1::10\n', re.compile(r'- LAN10=192\.0\.2\.1\d\d\n'), '- POD_NET=' + POD_NET + '\n',
                '- BASIC_AUTH=<redacted>\n', '- WEB_ADMIN_HASH=<redacted>\n', '- TZ=Asia/Taipei\n',
                '- DB_TYPE=<redacted>\n', '- traefik.http.routers.demo.rule=Host(`<domain>`)\n',
                '- ~/demo-data:/data\n', 'image: docker.io/library/demo:latest\n', 'image: ghcr.io/woowtech/side:1.0\n',
                'command: ["tunnel", "--token", "<redacted>"]\n', 'PLAIN_SETTING: <redacted>\n',
                'CALLBACK_TOKEN_URL: "https://cb.example.com/x?token=<redacted>"\n',
                'SESSION_BLOB: |\n        <redacted>\n        <redacted>\n      LOG_LEVEL: info\n'],
        }
        for name, lines in expected.items():
            for line in lines:
                with self.subTest(file=name, line=getattr(line, 'pattern', line)):
                    if isinstance(line, str):
                        self.assertIn(line, self.files.get(name, ''))
                    else:
                        self.assertRegex(self.files.get(name, ''), line)

    def test_machine_id_is_replaced(self):
        if not MACHINE_ID:
            self.skipTest('this machine has no /etc/machine-id')
        self.assertIn('| machine-id | <machine-id> |', self.files.get('system-manifest.md', ''))
        self.assertIn('machine <machine-id>\n', self.files.get('compose/projects_demo.yml', ''))

    def test_restore_and_list_secrets_still_read_the_neutral_folder(self):
        # restore.sh selects the cloned repositories by the install-list rows that start with "| ~/";
        # the neutral home path (~) must not turn any other row into such a row.
        self.assertIn("awk '/^\\| ~\\// ", (REPO / 'scripts/restore.sh').read_text())
        rows = [line for line in self.files.get('install-list.md', '').splitlines() if line.startswith('| ~/')]
        self.assertEqual(len(rows), 1, rows)
        self.assertTrue(rows[0].startswith('| ~/Woow_demo | https://github.com/WOOWTECH/Woow_demo.git | main | '), rows)
        listed = subprocess.run([self.bash, 'scripts/list-secrets.sh', '1-N100-demo'], cwd=self.repo, env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn('ANTHROPIC_API_KEY', listed.stdout)

    def test_a_second_pass_changes_nothing(self):
        before = dict(self.files)
        again = subprocess.run(['python3', str(self.repo / 'scripts/lib/neutralize.py'), str(self.out)],
                               env=self.env, capture_output=True, text=True, check=True)
        self.assertIn('neutralized 0 file(s)', again.stdout)
        self.assertEqual({p.relative_to(self.out).as_posix(): p.read_text()
                          for p in sorted(self.out.rglob('*')) if p.is_file()}, before)

    def tree(self):
        """Every file of the test repository outside scripts/, with its bytes."""
        return {p.relative_to(self.repo).as_posix(): p.read_bytes() for p in sorted(self.repo.rglob('*'))
                if p.is_file() and p.relative_to(self.repo).parts[0] != 'scripts'}

    def raw_hits(self):
        raw = [USER, HOST, str(self.home), self.tmp.name, LAN_OWN, LAN_OTHER, TEN_OTHER, VPN_OWN, VPN_OTHER, V6_OWN,
               V6_OTHER, DEPLOY, TUNNEL_DOMAIN, *self.secret.values()]
        return [(name, value) for name, data in self.tree().items() for value in raw if value.encode() in data]

    def assert_failed_without_a_trace(self, failed, step, before):
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        self.assertIn(step, failed.stdout)
        self.assertNotIn('[5/6]', failed.stdout)
        self.assertEqual(self.tree(), before, 'the failed capture changed the working tree')
        self.assertEqual(self.raw_hits(), [])
        self.assertEqual(list(self.tmpdir.iterdir()), [], 'a staging or work folder was left')

    def test_a_capture_that_fails_in_step_2_leaves_no_folder(self):
        # step 2 fails after step 1 has copied the raw unit and written the raw inventory: both were staged only
        before = self.tree()
        failed = self.capture('1-N100-failed', dict(self.env, FAIL_SS='1'))
        self.assert_failed_without_a_trace(failed, '[2/6]', before)
        self.assertFalse((self.repo / '1-N100-failed').exists())

    def test_a_failed_recapture_leaves_the_existing_folder_as_it_was(self):
        # step 2 fails with raw files staged; step 4 fails with every raw file staged, just before the pass
        for step, env in (('[2/6]', dict(self.env, FAIL_SS='1')),
                          ('[4/6]', dict(self.env, SKIP_TAR='0', BACKUP_DEST=str(self.backups)))):
            with self.subTest(step=step):
                before = self.tree()
                self.assertIn('1-N100-demo/install-list.md', before)
                failed = self.capture('1-N100-demo', env)
                self.assert_failed_without_a_trace(failed, step, before)

    def test_a_staging_folder_inside_the_repository_is_refused(self):
        inside = self.repo / 'tmp-inside'
        inside.mkdir()
        try:
            before = self.tree()
            refused = self.capture('1-N100-staged', dict(self.env, TMPDIR=str(inside)))
            self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
            self.assertIn('staging folder would be inside the repository', refused.stderr)
            self.assertEqual(list(inside.iterdir()), [])
            self.assertEqual(self.tree(), before)
        finally:
            inside.rmdir()

    def test_folder_names_with_the_user_name_or_a_path_are_refused(self):
        for label in ('1-N100-' + USER.upper(), '1-N100-' + HOST, '1-N100-zqx-tunnel', '../escape', 'a/b'):
            with self.subTest(label=label):
                refused = self.capture(label)
                self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
                self.assertIn('not a neutral host-folder label', refused.stderr)
                self.assertFalse((self.repo / label).exists())
        self.assertFalse((self.repo.parent / 'escape').exists())

    def test_short_names_match_whole_words_only_and_are_refused_in_labels(self):
        self.assertTrue(neutralize.replaceable('k7q'))
        self.assertTrue(neutralize.replaceable('q7'))
        self.assertFalse(neutralize.replaceable('ubuntu'))
        n = neutralize.Neutralizer(dict(EMPTY, hosts={'k7q'}, users={'q7'}))
        self.assertEqual(n.text('| hostname | k7q |\nk7q.lan q7 k7qx pi-q7 K7Q'),
                         '| hostname | <host> |\n<host>.lan <user> k7qx pi-<user> <host>')
        # short CAPTURE_REDACT values are whole words too, and nothing changes inside a placeholder
        mid = '0123456789abcdef' * 2
        n = neutralize.Neutralizer(dict(EMPTY, users={'id'}, extra={'pq1', 'zq'}, machine_ids={mid}))
        line = 'machine ' + mid + ' id x-id ids pq1 api1 pq1x zq zqx <uuid> <tunnel-id>'
        want = 'machine <machine-id> <user> x-<user> ids <redacted> api1 pq1x <redacted> zqx <uuid> <tunnel-id>'
        self.assertEqual(n.text(line), want)
        self.assertEqual(n.text(want), want)
        for facts in (dict(EMPTY, hosts={'k7q'}), dict(EMPTY, users={'k7q'}), dict(EMPTY, extra={'k7q'})):
            with self.subTest(facts=facts):
                self.assertTrue(neutralize.label_problem('1-N100-k7q', facts))
                self.assertTrue(neutralize.label_problem('1-N100-K7Q', facts))
                self.assertTrue(neutralize.label_problem('k7q-N100', facts))
                self.assertFalse(neutralize.label_problem('1-N100-k7qx', facts))
        for env in (dict(self.env, FAKE_HOST='k7q'), dict(self.env, CAPTURE_REDACT='pq')):
            label = '1-N100-' + ('k7q' if env['FAKE_HOST'] == 'k7q' else 'pq')
            with self.subTest(label=label):
                refused = self.capture(label, env)
                self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
                self.assertFalse((self.repo / label).exists())

    def test_short_names_of_this_host_are_read_and_replaced(self):
        folder = Path(self.tmp.name) / 'short-names'
        folder.mkdir()
        (folder / 'notes.md').write_text('host k7q (k7q.lan) at k7q.local, user q7x, nick pq; words k7qa apq q7xy\n')
        env = dict(self.env, FAKE_HOST='k7q', USER='q7x', LOGNAME='q7x', CAPTURE_REDACT='pq z')
        done = subprocess.run(['python3', str(self.repo / 'scripts/lib/neutralize.py'), str(folder)], env=env,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        # the stub's hostname -f answers k7q.lan: a host name of its own, replaced whole
        self.assertEqual((folder / 'notes.md').read_text(),
                         'host <host> (<host>) at <host>.local, user <user>, nick <redacted>; words k7qa apq q7xy\n')
        self.assertIn('one-character', done.stderr)  # "z" is too short to replace safely: it is reported


# One repository unit per kind of placeholder the capture pass writes; restore.sh must install none of them.
PLACEHOLDER_UNITS = {
    'redacted': 'Environment=DEMO_TOKEN=<redacted>', 'user': 'Description=Demo of <user>',
    'host': 'Environment=PEER=<host>.lan', 'machine-id': 'Environment=MID=<machine-id>',
    'uuid': 'Environment=TUNNEL=<uuid>', 'tunnel-id': 'ExecStart=/usr/bin/cloudflared tunnel run <tunnel-id>',
    'tailnet-name': 'Environment=PEER=<tailnet-name>', 'private-address': 'Environment=PEER=<private-address>',
    'domain': 'Environment=ORIGIN=https://<domain>', 'email': 'Environment=ADMIN=<email>',
    'home-path': 'ExecStart=~/bin/demo --serve', 'home-dir': 'WorkingDirectory=~',
    'home-in-list': 'Environment=PATH=/usr/bin:~/.local/bin', 'doc-v4': 'Environment=PEER=192.0.2.10:80',
    'doc-v4-b': 'Environment=PEER=198.51.100.10', 'doc-v4-c': 'Environment=PEER=203.0.113.10',
    'doc-v6': 'Environment=PEER=[2001:db8::10]:80', 'example-domain': 'Environment=ORIGIN=https://app.example.com',
}
# Real units do not look like that: these are installed from the repository copy.
PLAIN_UNITS = {
    'zqx-plain.service': '[Service]\nExecStart=/usr/bin/sleep infinity\n',
    'zqx-plain-home.service': ('[Unit]\nDescription=Backup~ rotation\n[Service]\nWorkingDirectory=%h\n'
                               'Environment=PATH=%h/.local/bin:/usr/bin TZ=Asia/Taipei BIND=127.0.0.1:8080\n'
                               'ExecStart=%h/.local/bin/demo --config %h/.config/demo.yml\n'),
}


def restore_folder(folder, rows, units):
    (folder / 'systemd-units').mkdir(parents=True)
    (folder / 'install-list.md').write_text(
        '## User Repos Cloned\n\n| Path | Remote | Branch | Commit |\n|------|--------|--------|--------|\n'
        + ''.join('| %s | %s | main | abc1234 |\n' % row for row in rows))
    for name, text in units.items():
        (folder / 'systemd-units' / name).write_text(text)


class RestoreReadsTheNeutralFolderSafely(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.repo, cls.home, cls.tmpdir = root / 'repo', root / 'home' / USER, root / 'tmp'
        shutil.copytree(REPO / 'scripts', cls.repo / 'scripts')
        cls.tmpdir.mkdir()
        cls.units = cls.home / '.config/systemd/user'
        cls.placeholder_units = {'zqx-ph-%s.service' % kind: '[Service]\n%s\n' % line
                                 for kind, line in PLACEHOLDER_UNITS.items()}
        restore_folder(cls.repo / '1-N100-restoredemo', [
            ('~/Woow_demo', 'https://github.com/WOOWTECH/Woow_demo.git'), ('~/no-remote', '-'),
            ('~/zqx-hand', 'https://github.com/WOOWTECH/zqx-hand.git')], {
            'zqx-backed.service': '[Service]\nEnvironment=DEMO_TOKEN=<redacted>\nExecStart=~/bin/demo\n',
            'zqx-present.service': '[Service]\nExecStart=/usr/bin/true\n',
            'zqx-present-ph.service': '[Service]\nExecStart=~/bin/present --peer 192.0.2.10\n',
            **PLAIN_UNITS, **cls.placeholder_units})
        restore_folder(cls.repo / '1-N100-cleandemo', [], {'zqx-clean.service': PLAIN_UNITS['zqx-plain.service']})
        # a folder without install-list.md: nothing to clone, the restore must still go on
        restore_folder(cls.repo / '1-N100-nolistdemo', [], {'zqx-nolist.service': PLAIN_UNITS['zqx-plain.service']})
        (cls.repo / '1-N100-nolistdemo/install-list.md').unlink()
        # the private backup: a real unit and a real .env file inside a listed repository folder
        cls.real_unit = '[Service]\nEnvironment=DEMO_TOKEN=' + secrets.token_hex(8) + '\nExecStart=/opt/demo/bin/demo\n'
        cls.real_env = 'DEMO_TOKEN=' + secrets.token_hex(8) + '\n'
        tar_tree = root / 'tar-tree'
        in_tar = tar_tree / str(cls.home).lstrip('/')
        (in_tar / '.config/systemd/user').mkdir(parents=True)
        (in_tar / '.config/systemd/user/zqx-backed.service').write_text(cls.real_unit)
        (in_tar / 'Woow_demo').mkdir()
        (in_tar / 'Woow_demo/.env').write_text(cls.real_env)
        # already on this host before the restore: two units and a folder with files but no .git
        cls.units.mkdir(parents=True)
        cls.present = {'zqx-present.service': '[Service]\nExecStart=/opt/present/bin/a\n',
                       'zqx-present-ph.service': '[Service]\nExecStart=/opt/present/bin/b\n'}
        for name, text in cls.present.items():
            (cls.units / name).write_text(text)
        (cls.home / 'zqx-hand').mkdir()
        (cls.home / 'zqx-hand/notes.txt').write_text('kept\n')
        backup = root / 'backup.tar.zst'
        backup.write_bytes(b'stub')
        stubs = cls.home / '.local/stub-bin'
        path = sandbox_path(stubs, cls.home / '.local/tool-bin', RESTORE_STUBS, RESTORE_TOOLS)
        cls.log, cls.clean_log, cls.nolist_log = root / 'stub.log', root / 'clean.log', root / 'nolist.log'
        cls.env = {'PATH': path, 'HOME': str(cls.home), 'USER': USER, 'TAR': str(backup),
                   'FAKE_TAR_TREE': str(tar_tree), 'STUB_LOG': str(cls.log), 'TMPDIR': str(cls.tmpdir),
                   'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8'}
        # restore.sh changes systemd and podman state: run it only when every such command is a stub
        cls.unsafe = sandbox_problem(path, stubs, ('systemctl', 'podman', 'podman-compose', 'git', 'tar', 'curl', 'zstd'))
        cls.result = cls.clean = cls.nolist = None
        if not cls.unsafe:
            cls.result = cls.restore('1-N100-restoredemo', cls.env)
            cls.clean = cls.restore('1-N100-cleandemo', dict(cls.env, STUB_LOG=str(cls.clean_log)))
            cls.nolist = cls.restore('1-N100-nolistdemo', dict(cls.env, STUB_LOG=str(cls.nolist_log)))
        cls.calls = cls.log.read_text().splitlines() if cls.log.is_file() else []

    @classmethod
    def restore(cls, folder, env):
        return subprocess.run([shutil.which('bash'), 'scripts/restore.sh', folder], cwd=cls.repo, env=env,
                              capture_output=True, text=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        if self.unsafe:
            self.fail('test sandbox not safe: ' + self.unsafe)

    def test_a_restore_with_units_left_to_copy_by_hand_ends_with_status_4_and_lists_them(self):
        self.assertEqual(self.result.returncode, 4, self.result.stdout[-2000:] + self.result.stderr[-2000:])
        self.assertIn('restore incomplete', self.result.stderr)
        self.assertNotIn('restore done', self.result.stdout)
        listed = self.result.stderr[self.result.stderr.index('restore incomplete'):]
        for unit in self.placeholder_units:
            with self.subTest(unit=unit):
                self.assertIn('  ' + unit + '\n', listed)
        self.assertIn('Not installed: %d unit(s)' % len(self.placeholder_units), listed)
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_a_restore_with_nothing_left_to_copy_ends_with_status_0(self):
        self.assertEqual(self.clean.returncode, 0, self.clean.stdout[-2000:] + self.clean.stderr[-2000:])
        self.assertIn('restore done', self.clean.stdout)
        self.assertEqual((self.units / 'zqx-clean.service').read_text(), PLAIN_UNITS['zqx-plain.service'])
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_a_folder_without_install_list_is_reported_and_the_restore_goes_on(self):
        # before: awk failed quietly on the missing file and set -e with pipefail ended the restore with status 2
        out = self.nolist.stdout[-2000:] + self.nolist.stderr[-2000:]
        self.assertEqual(self.nolist.returncode, 0, out)
        self.assertIn('install-list.md is missing or unreadable: no repositories cloned', self.nolist.stderr)
        for step in ('[3/6]', '[4/6]', '[5/6]', '[6/6]', 'restore done'):
            with self.subTest(step=step):
                self.assertIn(step, self.nolist.stdout, out)
        calls = self.nolist_log.read_text().splitlines() if self.nolist_log.is_file() else []
        self.assertEqual([c for c in calls if c.startswith('git ')], [])
        self.assertIn('systemctl --user enable zqx-nolist.service', calls)
        self.assertEqual((self.units / 'zqx-nolist.service').read_text(), PLAIN_UNITS['zqx-plain.service'])
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    def test_listed_repositories_are_cloned_before_the_backup_files_land_in_them(self):
        # step 3a puts the private .env into ~/Woow_demo: the clone must come first, or git refuses the folder
        self.assertEqual([c for c in self.calls if c.startswith('git ')], [
            f'git clone https://github.com/WOOWTECH/Woow_demo.git {self.home}/Woow_demo'])
        self.assertTrue((self.home / 'Woow_demo/.git').is_dir())
        self.assertEqual((self.home / 'Woow_demo/.env').read_text(), self.real_env)
        self.assertIn(f'{self.home}/zqx-hand already has files but no .git: not cloned', self.result.stderr)
        self.assertEqual(sorted(p.name for p in (self.home / 'zqx-hand').iterdir()), ['notes.txt'])
        self.assertFalse((self.home / 'no-remote').exists())

    def test_installed_units_are_never_replaced_by_repository_copies(self):
        self.assertEqual((self.units / 'zqx-backed.service').read_text(), self.real_unit)  # from the backup tar
        for name, text in self.present.items():  # there before the restore, with or without placeholders here
            with self.subTest(unit=name):
                self.assertEqual((self.units / name).read_text(), text)

    def test_copies_with_placeholders_are_not_installed_and_plain_ones_are(self):
        for name in self.placeholder_units:
            with self.subTest(unit=name):
                self.assertFalse((self.units / name).exists())
                self.assertIn(name + ': not installed, the repository copy still has placeholders', self.result.stderr)
        for name, text in PLAIN_UNITS.items():
            with self.subTest(unit=name):
                self.assertEqual((self.units / name).read_text(), text)
        enabled = sorted(c for c in self.calls if c.startswith('systemctl --user enable '))
        self.assertEqual(enabled, sorted('systemctl --user enable ' + name for name in
                                         ['zqx-backed.service', *self.present, *PLAIN_UNITS]))


class SecretValues(unittest.TestCase):
    def setUp(self):
        self.n = neutralize.Neutralizer(dict(EMPTY))

    def check(self, cases):
        for line, want in cases.items():
            with self.subTest(line=line):
                self.assertEqual(self.n.text(line), want)
                self.assertEqual(self.n.text(want), want)  # a second pass changes nothing

    def test_literal_values_are_redacted_and_references_kept(self):
        self.check({
            '  password: "two words"': '  password: "<redacted>"',
            "  db_secret: 'x y'": "  db_secret: '<redacted>'",
            '{"api_key": "abc123", "n": 1}': '{"api_key": "<redacted>", "n": 1}',
            '- N8N_ENCRYPTION_KEY=abcdef0123': '- N8N_ENCRYPTION_KEY=<redacted>',
            '- API_SERVER_KEY=xyz789': '- API_SERVER_KEY=<redacted>',
            'redis://:hunter2@cache:6379': 'redis://:<redacted>@cache:6379',
            'amqp://app:hunter2@mq/vhost': 'amqp://app:<redacted>@mq/vhost',
            '- N8N_SECURE_COOKIE=false': '- N8N_SECURE_COOKIE=false',
            'POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-n8n_password}': 'POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-<redacted>}',
            'token_url: https://auth.example.com/token': 'token_url: https://auth.example.com/token',
            'credentials-file: /run/secrets/tunnel.json': 'credentials-file: /run/secrets/tunnel.json',
            'TOKEN=<redacted>': 'TOKEN=<redacted>',
            '| `CF_API_TOKEN` | cf tunnel routes |': '| `CF_API_TOKEN` | cf tunnel routes |',
        })

    def test_forms_that_a_keyword_list_misses_are_masked(self):
        t = [secrets.token_hex(10) for _ in range(8)]
        hook = 'https://hooks.' + 'slack.com/services/T' + '0' * 8 + '/B' + '0' * 8 + '/'
        token = url_token()
        session, hashed = jwt(), bcrypt()
        self.check({
            'Authorization: Bearer ' + t[0]: 'Authorization: Bearer <redacted>',
            'GITHUB_PAT=' + t[1]: 'GITHUB_PAT=<redacted>',
            'run --token ' + t[2] + ' --api-key ' + t[3] + ' --port 8080':
                'run --token <redacted> --api-key <redacted> --port 8080',
            hook + token: hook + '<redacted>',
            'BASIC_AUTH=demo:' + t[4]: 'BASIC_AUTH=<redacted>',
            'WEB_ADMIN_HASH=' + hashed: 'WEB_ADMIN_HASH=<redacted>',
            'WEB_PASSWORD=' + hashed: 'WEB_PASSWORD=<redacted>',
            'CALLBACK_TOKEN_URL=https://cb.example.com/x?token=' + t[5] + '&page=2':
                'CALLBACK_TOKEN_URL=https://cb.example.com/x?token=<redacted>&page=2',
            'SESSION_DATA=' + session: 'SESSION_DATA=<redacted>',
            'origin https://app.' + DEPLOY + '/x': 'origin https://<domain>/x',
            'curl -u admin:' + t[6] + ' && podman run -u 1000:1000 img':
                'curl -u admin:<redacted> && podman run -u 1000:1000 img',
            'mail ' + MAIL + ' and ' + GIT_REMOTE: 'mail <email> and ' + GIT_REMOTE,
            'SetCredential=pw:' + t[7]: 'SetCredential=pw:<redacted>',
            'Environment=DEMO_COLOR=blue DEMO_PORT=8080': 'Environment=DEMO_COLOR=<redacted> DEMO_PORT=8080',
            'peer ' + TEN_OTHER + ' net ' + POD_NET: 'peer 192.0.2.100 net ' + POD_NET,
        })

    def test_harmless_text_is_not_masked(self):
        self.check({line: line for line in (
            'PassEnvironment=DISPLAY XAUTHORITY', 'KeyringMode=shared', 'LoadCredential=tls:/etc/demo/tls.pem',
            'image ghcr.io/woowtech/demo:1.0 from https://example.com/', 'Basic setup instructions',
            'files: install.sh deploy.py README.md node.js config.yml demo.service', 'PATH=/usr/bin:/bin',
            '| ~/Woow_demo | https://github.com/WOOWTECH/Woow_demo.git | main | abc1234 |')})

    def test_compose_environment_values_are_masked_by_default(self):
        t1, t2 = secrets.token_hex(8), secrets.token_hex(8)
        text = ('services:\n  demo:\n    environment:\n      - DB_TYPE=postgresdb\n      - TZ=Asia/Taipei\n'
                '      - COUNT=3\n    command:\n      - --password\n      - ' + t1 + '\n  other:\n'
                '    environment:\n      PLAIN: literal1\n      SESSION_BLOB: |\n        ' + t2 + '\n'
                '      LOG_LEVEL: info\nx-env: &env\n  SHARED: abc\n')
        want = ('services:\n  demo:\n    environment:\n      - DB_TYPE=<redacted>\n      - TZ=Asia/Taipei\n'
                '      - COUNT=3\n    command:\n      - --password\n      - <redacted>\n  other:\n'
                '    environment:\n      PLAIN: <redacted>\n      SESSION_BLOB: |\n        <redacted>\n'
                '      LOG_LEVEL: info\nx-env: &env\n  SHARED: <redacted>\n')
        self.check({text: want})

    def test_dotted_keys_with_a_secret_word_are_secret(self):
        for key in ('spring.datasource.password', 'smtp.auth.password', 'jwt.secret', 'ssl.keystore.password',
                    'db.pw', 'traefik.http.middlewares.auth.basicauth.users', 'stripe.key.live', 'app.secret.io'):
            with self.subTest(key=key):
                self.assertTrue(neutralize.secret_key(key))
        t = [secrets.token_hex(8) for _ in range(3)]
        users = 'admin:$$apr1$$' + secrets.token_hex(4) + '$$' + secrets.token_urlsafe(16)  # htpasswd in a label
        self.check({
            'spring.datasource.password=' + t[0]: 'spring.datasource.password=<redacted>',
            '  smtp.auth.password: "' + t[1] + '"': '  smtp.auth.password: "<redacted>"',
            '  jwt.secret: 12345678': '  jwt.secret: <redacted>',  # numbers are kept only under harmless keys
            '      - "traefik.http.middlewares.auth.basicauth.users=' + users + '"':
                '      - "traefik.http.middlewares.auth.basicauth.users=<redacted>"',
        })
        self.assertNotIn(t[2], self.n.text('  db.pw: ' + t[2]))

    def test_a_secret_word_and_a_top_level_domain_alone_are_a_setting(self):
        # a secret word first and a TLD-like word last, with no registrable name between: not a host name
        for key in ('token.app', 'secret.dev', 'password.io', 'auth.co', 'pin.app', 'secret.live', 'pass.me',
                    'key.id', 'dbPass.io', 'token.co.uk', 'auth.com.tw'):
            with self.subTest(key=key):
                self.assertFalse(neutralize.host_name_key(key))
                self.assertTrue(neutralize.secret_key(key))
        t = [secrets.token_hex(8) for _ in range(5)]
        self.check({  # the key itself reads like a domain, so the domain rule rewrites it too
            '  token.app: ' + t[0]: '  <domain>: <redacted>',
            'secret.dev=' + t[1]: '<domain>=<redacted>',
            '  password.io: "' + t[2] + '"': '  <domain>: "<redacted>"',
            '  auth.co: 4711': '  <domain>: <redacted>',
            '  pin.app: 1234': '  <domain>: <redacted>',
            # shaped like a host name, but only an address or a port is kept under such a key
            '  password.reset.app: ' + t[3]: '  <domain>: <redacted>',
            '  auth.client.id: ' + t[4]: '  <domain>: <redacted>',
            '  auth.example.com: backend7': '  auth.example.com: <redacted>',
            '  auth.example.com: 70000': '  auth.example.com: <redacted>',
        })

    def test_host_names_in_the_place_of_a_key_keep_their_values(self):
        for key in ('auth.example.com', 'token.example.org', 'pat.example.net', 'auth.' + DEPLOY,
                    'API-KEY.Example.COM', 'token.example.co.uk', 'secret.example.io'):
            with self.subTest(key=key):
                self.assertTrue(neutralize.host_name_key(key))
        lan = dotted(('192', '168', '77', '40'))
        self.check({
            '      - "auth.example.com:' + lan + '"': '      - "auth.example.com:192.0.2.100"',
            '  token.example.org: ' + lan: '  token.example.org: 192.0.2.100',
            'podman run --add-host=pat.example.net:' + lan + ' img':
                'podman run --add-host=pat.example.net:192.0.2.100 img',
            'proxy auth.' + DEPLOY + ':443': 'proxy <domain>:443',
            '  token.example.co.uk: ' + lan: '  <domain>: 192.0.2.100',
            'secret.example.io:8443 {': '<domain>:8443 {',
        })

    def test_private_key_blocks_are_masked(self):
        begin, end = '-----BEGIN ' + 'OPENSSH PRIVATE' + ' KEY-----', '-----END ' + 'OPENSSH PRIVATE' + ' KEY-----'
        self.check({begin + '\n' + secrets.token_urlsafe(24) + '\n' + end: begin + '\n<redacted>\n' + end})


# The placeholders this capture flow writes, listed here and found again in the code that writes them
# (placeholders_in_the_code); neither comes from neutralize.OWN_PLACEHOLDERS, the list under test.
FLOW_PLACEHOLDERS = {'redacted', 'user', 'host', 'machine-id', 'uuid', 'domain', 'email', 'tailnet-name',
                     'private-address', 'tunnel-id'}


def placeholders_in_the_code():
    """The placeholders the flow writes, read from the code that writes them: each string literal of
    neutralize.py that is one <word> (R = '<redacted>', '<domain>' ...) and each <word> outside comment lines
    of scripts/lib/*.sh (inventory-cloudflared.sh prints <tunnel-id>). Usage texts and docstrings, which name
    other <words>, are not written into a host folder and do not count."""
    found = set()
    for node in ast.walk(ast.parse((REPO / 'scripts/lib/neutralize.py').read_text())):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            whole = re.fullmatch(r'<([a-z][a-z-]*)>', node.value)
            if whole:
                found.add(whole.group(1))
    for script in sorted((REPO / 'scripts/lib').glob('*.sh')):
        for line in script.read_text().splitlines():
            if not line.lstrip().startswith('#'):
                found.update(re.findall(r'<([a-z][a-z-]*)>', line))
    return found


class ConfiguredNames(unittest.TestCase):
    def test_names_written_in_angle_brackets_are_replaced(self):
        # lowercase letters and hyphens only, like many account names: such a <name> is not a placeholder
        n = neutralize.Neutralizer(dict(EMPTY, users={'zeus'}, hosts={'kronos-box'}, extra={'acme', 'pq'}))
        line = 'owner <zeus>, host <kronos-box>, nick <pq>, co <acme>, data <zeus-data>, plain zeus pq'
        want = ('owner <<user>>, host <<host>>, nick <<redacted>>, co <<redacted>>, data <<user>-data>,'
                ' plain <user> <redacted>')
        self.assertEqual(n.text(line), want)
        self.assertEqual(n.text(want), want)

    def test_the_flow_writes_the_placeholders_listed_here(self):
        # a placeholder added to the code fails here until it is listed above, and the next test until it is
        # protected; the list above also keeps that test from running on nothing if the scan breaks
        self.assertEqual(placeholders_in_the_code(), FLOW_PLACEHOLDERS)

    def test_names_never_break_the_placeholders_of_this_flow(self):
        words = sorted(FLOW_PLACEHOLDERS | placeholders_in_the_code())
        text = ' '.join('<%s>' % word for word in words)
        # every piece of every placeholder word, two characters or more, as a user, host and CAPTURE_REDACT name:
        # users and hosts match whole words, CAPTURE_REDACT values of 4 characters or more match anywhere
        names = {word[i:j] for word in words for i in range(len(word)) for j in range(i + 2, len(word) + 1)}
        for name in sorted(names):
            for kind in ('users', 'hosts', 'extra'):
                with self.subTest(name=name, kind=kind):
                    self.assertEqual(neutralize.Neutralizer(dict(EMPTY, **{kind: {name}})).text(text), text)


if __name__ == '__main__':
    unittest.main()
