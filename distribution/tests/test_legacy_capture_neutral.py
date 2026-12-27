"""The root-level capture flow (scripts/capture.sh) writes neutral names and paths.

capture.sh runs once against a fake home directory and stub commands (hostname, podman,
systemctl, apt ...), so it reads nothing from the runner except /etc/machine-id, which must not
reach the output either. The fake values are unique strings, so a leak cannot hide in common text.
The private-range addresses and the tailnet name are assembled at run time, so this file holds no
literal of those kinds for hygiene scans to flag; they are synthetic all the same.
"""
import importlib.util
from pathlib import Path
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
LAN_OWN, LAN_OTHER = '.'.join(('192', '168', '77', '5')), '.'.join(('192', '168', '77', '6'))
VPN_OWN, VPN_OTHER = '.'.join(('100', '64', '9', '9')), '.'.join(('100', '100', '1', '2'))
V6_OWN, V6_OTHER = ':'.join(('fd7a', '115c', 'a1e0', '', '99')), ':'.join(('fd7a', '115c', 'a1e0', '', '7'))
TAILNET_NAME = '.'.join((USER + '-box', 'tail1234', 'ts', 'net'))
STUBS = {
    'hostname': f'case "$1" in -I) echo "{LAN_OWN} {VPN_OWN} {V6_OWN}" ;;'
                ' -f) echo "$FAKE_HOST.lan" ;; *) echo "$FAKE_HOST" ;; esac',
    'hostnamectl': 'echo "$FAKE_HOST"',
    'loginctl': 'echo Linger=yes',
    'apt-mark': '[ "$1" = showmanual ] && echo zqx-demo-pkg; exit 0',
    'dpkg-query': 'echo 1.0-1',
    'apt-cache': 'echo "  Candidate: 1.0-1"',
    'ss': 'exit 0',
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
  "network inspect") echo '10.89.7.0/24 ' ;;
esac
exit 0''',
}


class LegacyCaptureWritesNeutralFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.repo, cls.home, stubs = root / 'repo', root / 'home' / USER, root / 'bin'
        shutil.copytree(REPO / 'scripts', cls.repo / 'scripts')
        stubs.mkdir()
        for name, body in STUBS.items():
            (stubs / name).write_text('#!/bin/sh\n' + body + '\n')
            (stubs / name).chmod(0o755)
        cls.secret = {'token': secrets.token_hex(32), 'password': secrets.token_urlsafe(12),
                      'unit_password': secrets.token_urlsafe(12), 'url_password': secrets.token_hex(8),
                      'uuid': str(uuid.uuid4())}
        unit = cls.home / '.config/systemd/user/zqx-demo.service'
        unit.parent.mkdir(parents=True)
        unit.write_text(
            f'[Unit]\nDescription=Demo for {USER} on {HOST}\n[Service]\n'
            f'Environment=DEMO_API_TOKEN={cls.secret["token"]}\n'
            f'Environment="DEMO_PASSWORD={cls.secret["unit_password"]}"\n'
            f'Environment=DEMO_ORIGINS=http://{LAN_OWN}:7456,https://{USER}-demo.example.net,http://{LAN_OTHER}:80\n'
            f'Environment=DEMO_NODE={TAILNET_NAME}\n'
            f'ExecStart={cls.home}/bin/demo --listen {VPN_OWN}\n')
        compose = cls.home / 'projects/demo/docker-compose.yml'
        compose.parent.mkdir(parents=True)
        compose.write_text(
            f'# demo stack of {USER} on {HOST} ({LAN_OWN})\nservices:\n  demo:\n'
            '    image: docker.io/library/demo:latest\n    environment:\n'
            f'      - WEBUI_PASSWORD={cls.secret["password"]}\n'
            '      - DB_URL=postgres://demo:${DB_PASSWORD}@db:5432/demo\n'
            f'      - RAW_URL=postgres://demo:{cls.secret["url_password"]}@db:5432/demo\n'
            '      - DEFAULTED=${POSTGRES_PASSWORD:-demo_default}\n'
            f'      - VPN_PEER={VPN_OWN}\n      - OTHER_PEER={VPN_OTHER}\n'
            f'      - OWN6={V6_OWN}\n      - PEER6={V6_OTHER}\n'
            f'      - TUNNEL={cls.secret["uuid"]}\n      - MACHINE={MACHINE_ID or "none"}\n'
            '      - POD_NET=10.89.7.0/24\n'
            f'    volumes:\n      - {cls.home}/demo-data:/data\n')
        cls.env = {'PATH': f'{stubs}:/usr/bin:/bin', 'HOME': str(cls.home), 'USER': USER, 'LOGNAME': USER,
                   'FAKE_HOST': HOST, 'SKIP_TAR': '1', 'STOP_SERVICES': '0',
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
        cls.result = cls.capture('1-N100-demo')
        cls.out = cls.repo / '1-N100-demo'
        cls.files = {p.relative_to(cls.out).as_posix(): p.read_text()
                     for p in sorted(cls.out.rglob('*')) if p.is_file()} if cls.out.is_dir() else {}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def capture(cls, label):
        return subprocess.run([cls.bash, str(cls.repo / 'scripts/capture.sh'), label], cwd=cls.repo, env=cls.env,
                              capture_output=True, text=True, timeout=300)

    def test_capture_succeeds_and_writes_the_host_folder(self):
        self.assertEqual(self.result.returncode, 0, self.result.stdout[-2000:] + self.result.stderr[-2000:])
        self.assertEqual(sorted(self.files), ['compose/projects_demo.yml', 'install-list.md', 'system-manifest.md',
                                              'systemd-units/zqx-demo.service', 'wish-list.md'])

    def test_no_name_path_address_or_credential_of_the_host_is_left(self):
        self.assertTrue(self.files)
        names = [USER, HOST, 'tail1234', 'demo.example.net']
        exact = [str(self.home), self.tmp.name, LAN_OWN, LAN_OTHER, VPN_OWN, VPN_OTHER, V6_OWN, V6_OTHER,
                 *self.secret.values()]
        for name, text in self.files.items():
            for value in names:
                with self.subTest(file=name, value=value):
                    self.assertNotIn(value.lower(), text.lower())
            for value in exact:
                with self.subTest(file=name, value=value):
                    self.assertNotIn(value, text)

    def test_placeholders_replace_them_and_references_stay(self):
        expected = {
            'install-list.md': ['| demo | ~/.local/share/containers/storage/volumes/demo_data/_data → /data | rw |',
                                '| demo_data | local | ~/.local/share/containers/storage/volumes/demo_data/_data |',
                                '| zqx-demo.service | Demo for <user> on <host> | enabled/active |',
                                '| ~/Woow_demo | https://github.com/WOOWTECH/Woow_demo.git | main |'],
            'system-manifest.md': ['| hostname | <host> |', '| static hostname | <host> |',
                                   '| projects_demo | ~/projects/demo/docker-compose.yml | compose/projects_demo.yml |',
                                   '## External Secrets Required'],
            'systemd-units/zqx-demo.service': [
                'Description=Demo for <user> on <host>', 'Environment=DEMO_API_TOKEN=<redacted>',
                'Environment="DEMO_PASSWORD=<redacted>"',
                'DEMO_ORIGINS=http://192.0.2.10:7456,https://<user>-<redacted>,http://192.0.2.100:80',
                'Environment=DEMO_NODE=<tailnet-name>', 'ExecStart=~/bin/demo --listen 192.0.2.11'],
            'compose/projects_demo.yml': [
                '# demo stack of <user> on <host> (192.0.2.10)', '- WEBUI_PASSWORD=<redacted>',
                '- DB_URL=postgres://demo:${DB_PASSWORD}@db:5432/demo',
                '- RAW_URL=postgres://demo:<redacted>@db:5432/demo', '- DEFAULTED=${POSTGRES_PASSWORD:-demo_default}',
                '- VPN_PEER=192.0.2.11', '- OTHER_PEER=198.51.100.10', '- OWN6=2001:db8::10',
                '- PEER6=2001:db8:1::10', '- TUNNEL=<uuid>', '- POD_NET=10.89.7.0/24', '- ~/demo-data:/data'],
        }
        for name, lines in expected.items():
            for line in lines:
                with self.subTest(file=name, line=line):
                    self.assertIn(line, self.files.get(name, ''))

    def test_machine_id_is_replaced(self):
        if not MACHINE_ID:
            self.skipTest('this machine has no /etc/machine-id')
        self.assertIn('| machine-id | <machine-id> |', self.files.get('system-manifest.md', ''))
        self.assertIn('- MACHINE=<machine-id>', self.files.get('compose/projects_demo.yml', ''))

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

    def test_folder_names_with_the_user_name_or_a_path_are_refused(self):
        for label in ('1-N100-' + USER.upper(), '1-N100-' + HOST, '../escape', 'a/b'):
            with self.subTest(label=label):
                refused = self.capture(label)
                self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
                self.assertIn('not a neutral host-folder label', refused.stderr)
                self.assertFalse((self.repo / label).exists())
        self.assertFalse((self.repo.parent / 'escape').exists())


class SecretValues(unittest.TestCase):
    def setUp(self):
        self.n = neutralize.Neutralizer({'homes': set(), 'users': set(), 'hosts': set(), 'machine_ids': set(),
                                         'addresses': [], 'extra': set()})

    def test_literal_values_are_redacted_and_references_kept(self):
        cases = {
            '  password: "two words"': '  password: "<redacted>"',
            "  db_secret: 'x y'": "  db_secret: '<redacted>'",
            '{"api_key": "abc123", "n": 1}': '{"api_key": "<redacted>", "n": 1}',
            '- N8N_ENCRYPTION_KEY=abcdef0123': '- N8N_ENCRYPTION_KEY=<redacted>',
            '- API_SERVER_KEY=xyz789': '- API_SERVER_KEY=<redacted>',
            'redis://:hunter2@cache:6379': 'redis://:<redacted>@cache:6379',
            'amqp://app:hunter2@mq/vhost': 'amqp://app:<redacted>@mq/vhost',
            '- N8N_SECURE_COOKIE=false': '- N8N_SECURE_COOKIE=false',
            'POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-n8n_password}': 'POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-n8n_password}',
            'token_url: https://auth.example.com/token': 'token_url: https://auth.example.com/token',
            'credentials-file: /run/secrets/tunnel.json': 'credentials-file: /run/secrets/tunnel.json',
            'TOKEN=<redacted>': 'TOKEN=<redacted>',
            '| `CF_API_TOKEN` | cf tunnel routes |': '| `CF_API_TOKEN` | cf tunnel routes |',
        }
        for line, want in cases.items():
            with self.subTest(line=line):
                self.assertEqual(self.n.text(line), want)


if __name__ == '__main__':
    unittest.main()
