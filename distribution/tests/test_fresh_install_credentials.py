"""Masking of generated credentials in the fresh-install jobs (distribution/ci/fresh-install).

The job logs of a public repository are public. GitHub masks only the first line of a value given
to '::add-mask::', so multi-line podman secrets (the EMQX bootstrap CSV, the code-server config,
odoo.conf) must be masked line by line, and nothing but mask commands may reach the console
before the masks are registered. All values here are made up for the test.
"""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

DIST = Path(__file__).resolve().parents[1]
HARNESS = DIST / 'ci/fresh-install'
spec = importlib.util.spec_from_file_location('fresh_install_credentials', HARNESS / 'credentials.py')
cred = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cred)
check_spec = importlib.util.spec_from_file_location('fresh_install_mask_check', HARNESS / 'mask-check.py')
mask_check = importlib.util.module_from_spec(check_spec)
check_spec.loader.exec_module(mask_check)

PW_MQTT = 'Qm7vT2xLp9RkW4sNa8Zc3YdHf6Jb1Ue0'
PW_CODE = 'r4N8kq2LwX7pZ5tB9mC3vH6y'
PW_DB = 'Tg5Wn8Ld2Qs6Xk9Vb3Mh7Jr4Pc1Fz0Ay'
PW_ADMIN = 'Hy3Kd8Ns5Lq2Wv7Bx4Mt9Rc6Jp1Gf0Ez'
EMQX_CSV = f'user_id,password,is_superuser\nwoow-mqtt,{PW_MQTT},false'
CODE_SERVER_YAML = f'auth: password\npassword: "{PW_CODE}"\ncert: false'
ODOO_CONF = f'[options]\ndb_host = odoo18-postgres\ndb_user = odoo\ndb_password = {PW_DB}\nadmin_passwd = {PW_ADMIN}\nproxy_mode = True\n'


def values_for(*secrets, env=None, configs=()):
    with tempfile.TemporaryDirectory() as tmp:
        root, config = Path(tmp, 'values'), Path(tmp, 'config')
        root.mkdir()
        for i, text in enumerate(secrets, 1):
            Path(root, f'secret-{i}').write_text(text)
        for i, obj in enumerate(configs, 1):
            Path(root, f'config-admin{i}.json').write_text(json.dumps(obj))
        if env:
            Path(config, 'app').mkdir(parents=True)
            Path(config, 'app/app.env').write_text(env)
        return cred.collect_values(root, config)


def old_mask_output(values):
    """What collect.sh printed up to fea0b2c: the whole multi-line value after one prefix."""
    return ''.join('::add-mask::' + v + '\n' for v in values) + f'masked {len(values)} generated credential values\n'


def run_guard(text):
    out = io.StringIO()
    rc = cred.guard(io.BytesIO(text.encode()), out)
    return rc, out.getvalue()


class SingleLineMasks(unittest.TestCase):
    def masks(self, values):
        lines = cred.mask_lines(values)
        self.assertRegex(lines[-1], cred.SUMMARY)
        commands = lines[:-1]
        for line in commands:
            self.assertTrue(line.startswith('::add-mask::'))
            self.assertNotIn('\n', line)
            self.assertNotIn('\r', line)
        return [c.removeprefix('::add-mask::') for c in commands]

    def test_emqx_bootstrap_csv_is_masked_line_by_line(self):
        values = values_for(EMQX_CSV, PW_MQTT)
        self.assertIn(EMQX_CSV, values)  # the joined value stays for the file scrub
        masks = self.masks(values)
        self.assertIn('user_id,password,is_superuser', masks)
        self.assertIn(f'woow-mqtt,{PW_MQTT},false', masks)
        self.assertIn(PW_MQTT, masks)
        self.assertEqual(len(masks), len(set(masks)))

    def test_a_csv_credential_column_is_masked_alone(self):
        masks = self.masks(values_for(EMQX_CSV))  # no separate password secret this time
        self.assertIn(PW_MQTT, masks)
        self.assertNotIn('woow-mqtt', masks)  # the user column is not a credential (and is short)
        self.assertNotIn('false', masks)

    def test_code_server_config_masks_the_password_itself(self):
        masks = self.masks(values_for(CODE_SERVER_YAML))
        self.assertIn(f'password: "{PW_CODE}"', masks)
        self.assertIn(PW_CODE, masks)
        self.assertIn('auth: password', masks)

    def test_odoo_conf_masks_every_password_value(self):
        masks = self.masks(values_for(ODOO_CONF))
        for value in (PW_DB, PW_ADMIN, f'db_password = {PW_DB}', f'admin_passwd = {PW_ADMIN}'):
            self.assertIn(value, masks)
        self.assertNotIn('odoo', masks)  # shorter than 8: never masked

    def test_every_line_of_every_value_has_its_own_mask(self):
        values = values_for(EMQX_CSV, CODE_SERVER_YAML, ODOO_CONF)
        masks = set(self.masks(values))
        for value in values:
            for line in value.splitlines():
                if len(line.strip()) >= cred.MIN_LENGTH:
                    self.assertIn(line.strip(), masks)

    def test_env_files_and_admin_configs(self):
        env = 'APP_PORT=18000\nAPP_ADMIN_PASSWORD=Zx8Cv7Bn6Mm5Ll4Kk3\nAPP_SECRET_KEY="Pp0Oo9Ii8Uu7Yy6Tt"\nAPP_NAME=example-name\n'
        config = {'connection': {'api_token': 'Aa1Bb2Cc3Dd4Ee5Ff6', 'url': 'http://127.0.0.1:1'}, 'port': 18501}
        masks = self.masks(values_for(env=env, configs=[config]))
        self.assertIn('Zx8Cv7Bn6Mm5Ll4Kk3', masks)
        self.assertIn('"Pp0Oo9Ii8Uu7Yy6Tt"', masks)
        self.assertIn('Aa1Bb2Cc3Dd4Ee5Ff6', masks)
        self.assertNotIn('example-name', masks)
        self.assertNotIn('http://127.0.0.1:1', masks)

    def test_percent_is_escaped_for_the_runner(self):
        self.assertEqual(cred.mask_command('ab%0Acd%25ef'), '::add-mask::ab%250Acd%2525ef')

    def test_control_characters_split_a_value(self):
        masks = self.masks(['abcdefgh\x1bijklmnop\x00qrstuvwx'])
        self.assertEqual(sorted(masks), ['abcdefgh', 'ijklmnop', 'qrstuvwx'])
        with self.assertRaises(ValueError):
            cred.mask_command('abc\ndefghijk')

    def test_no_values(self):
        self.assertEqual(cred.mask_lines([]), ['masked 0 generated credential values (0 single-line masks)'])


class Guard(unittest.TestCase):
    def test_new_output_passes_unchanged(self):
        text = '\n'.join(cred.mask_lines(values_for(EMQX_CSV, PW_MQTT, CODE_SERVER_YAML))) + '\n'
        rc, out = run_guard(text)
        self.assertEqual(rc, 0)
        self.assertEqual(out, text)

    def test_the_old_output_is_stopped_and_its_second_lines_are_not_shown(self):
        values = values_for(EMQX_CSV, PW_MQTT, CODE_SERVER_YAML, ODOO_CONF)
        rc, out = run_guard(old_mask_output(values))
        self.assertEqual(rc, 1)
        for line in out.splitlines():
            self.assertTrue(line.startswith('::add-mask::') or line.startswith('collect.sh: '), line)
        self.assertIn('no log is printed or kept', out)
        self.assertNotIn(f'\nwoow-mqtt,{PW_MQTT},false\n', '\n' + out)
        self.assertNotIn(f'\npassword: "{PW_CODE}"\n', '\n' + out)

    def test_any_other_line_stops_the_logs(self):
        good = cred.mask_lines([PW_DB])
        cases = {
            'stray output first': ['Traceback (most recent call last):'] + good,
            'stray output between': [good[0], f'db_password = {PW_DB}', good[1]],
            'no summary': good[:-1],
            'line after the summary': good + ['more'],
            'count mismatch': [good[0], good[0], good[1]],
            'empty mask': ['::add-mask::', good[1]],
            'carriage return': [good[0] + '\rhidden', good[1]],
        }
        for name, lines in cases.items():
            with self.subTest(name):
                rc, out = run_guard('\n'.join(lines) + '\n')
                self.assertEqual(rc, 1)
                self.assertNotIn(f'db_password = {PW_DB}', out)
                self.assertNotIn('Traceback', out)
                self.assertNotIn('hidden', out)


class CommandLine(unittest.TestCase):
    def test_values_masks_and_guard_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, config = Path(tmp, 'values'), Path(tmp, 'config')
            root.mkdir()
            config.mkdir()
            Path(root, 'secret-1').write_text(EMQX_CSV)
            Path(root, 'secret-2').write_text(ODOO_CONF)
            listing = Path(tmp, 'list')
            with listing.open('w') as f:
                subprocess.run([sys.executable, '-I', HARNESS / 'credentials.py', 'values', root, config],
                               stdout=f, check=True)
            masks = subprocess.run([sys.executable, '-I', HARNESS / 'credentials.py', 'masks', listing],
                                   capture_output=True, check=True).stdout
            guarded = subprocess.run([sys.executable, '-I', HARNESS / 'credentials.py', 'guard'],
                                     input=masks, capture_output=True)
            self.assertEqual(guarded.returncode, 0)
            self.assertEqual(guarded.stdout, masks)
            self.assertIn(f'::add-mask::{PW_DB}\n'.encode(), masks)


PW_URL = 'Fake-Url-Pass-1234'  # made up, like every value here
PW_URL_ENCODED = 'Env%40Url-Fake-5678'
PW_URL_DECODED = 'Env@Url-Fake-5678'


class UrlPasswords(unittest.TestCase):
    """A password inside a URL gets its own mask whatever key holds the URL (or none)."""

    def masks(self, values):
        return {line.removeprefix('::add-mask::').replace('%25', '%') for line in cred.mask_lines(values)[:-1]}

    def test_a_url_password_under_any_key_gets_its_own_mask(self):
        url = f'postgres://woow:{PW_URL}@db/x'
        cases = {
            'secret, key = value': values_for(f'db_uri = {url}'),
            'secret, key: value': values_for(f'database:\n  uri: "{url}"\n'),
            'secret, the URL alone': values_for(url),
            'config.json, plain key': values_for(configs=[{'db_uri': url, 'port': 18501}]),
            'config.json, nested list': values_for(configs=[{'servers': [{'name': 'main', 'url': url}], 'urls': [url]}]),
            'env file, plain key': values_for(env=f'APP_PORT=18000\nAPP_DATABASE_URL={url}\n'),
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.assertIn(PW_URL, values)
                self.assertIn(PW_URL, self.masks(values))
                self.assertNotIn('woow', self.masks(values))  # the user name is no secret (and short)

    def test_percent_encoded_passwords_are_masked_as_written_and_decoded(self):
        values = values_for(env=f'APP_DATABASE_URL=postgresql://woow:{PW_URL_ENCODED}@db:5432/app\n')
        self.assertTrue({PW_URL_ENCODED, PW_URL_DECODED} <= self.masks(values))
        self.assertIn('::add-mask::Env%2540Url-Fake-5678', cred.mask_lines(values))  # % escaped for the runner

    def test_credential_like_query_parameters_and_the_last_at_sign(self):
        self.assertEqual(cred.url_secrets(f'https://api.example/x?user=woow&password={PW_URL}&mode=ro'), [PW_URL])
        self.assertEqual(cred.url_secrets(f'"https://api.example/x?api_token={PW_URL}"'), [PW_URL])
        self.assertEqual(cred.url_secrets('postgres://woow:p@ss@word-fake@db/x'), ['p@ss@word-fake'])
        self.assertEqual(cred.url_secrets(f'a=postgres://u:{PW_URL}@h1 b=redis://:Redis-Fake-99@h2/0'),
                         [PW_URL, 'Redis-Fake-99'])

    def test_a_url_in_one_line_json_or_yaml_gives_the_bare_value(self):
        # the punctuation after a URL in JSON or YAML is not part of the value (made-up token)
        token = 'FakeTok3n-abcdef'
        self.assertEqual(cred.url_secrets(f'{{"url":"https://h.example/x?token={token}"}}'), [token])
        self.assertEqual(cred.url_secrets(f"url: 'https://h.example/x?mode=ro&token={token}'"), [token])
        self.assertEqual(cred.url_secrets(f'{{url: https://h.example/x?token={token}, mode: ro}}'), [token])
        self.assertEqual(cred.url_secrets(f'{{"url":"https://h.example/x?token={token}","mode":"ro"}}'), [token])
        # a later @ in another JSON string does not end the user-information password
        self.assertEqual(cred.url_secrets(f'{{"db":"postgres://u:{PW_URL}@db","tag":"build@nightly"}}'), [PW_URL])
        # a password that holds a quote is still read in full
        self.assertEqual(cred.url_secrets("postgres://u:it's-a-Fake-1@db/x"), ["it's-a-Fake-1"])
        secret = f'{{"name":"fresh-api","url":"https://h.example/v1/hook?mode=ro&token={token}"}}'
        values = values_for(secret)
        self.assertIn(token, values)
        self.assertIn(token, self.masks(values))
        self.assertNotIn(token + '"}', self.masks(values))
        with tempfile.TemporaryDirectory() as tmp:
            listing, logs = Path(tmp, 'list'), Path(tmp, 'logs')
            logs.mkdir()
            listing.write_text(''.join(json.dumps(v) + '\n' for v in values))
            Path(logs, 'install.log').write_text(f'calling the hook with token={token}\n{secret}\n')
            self.assertEqual(cred.scrub(listing, logs), 1)
            self.assertEqual(Path(logs, 'install.log').read_text(), 'calling the hook with token=***\n***\n')

    def test_a_url_inside_an_escaped_json_string_gives_the_bare_value(self):
        # JSON inside a JSON string (backslash-escaped quotes), also nested, and the escapes \/ and &
        # that JSON encoders write inside a URL (made-up token)
        token = 'FakeTok3n-abcdef'
        cases = {
            'escaped quotes': f'{{\\"url\\":\\"https://h.example/x?token={token}\\"}}',
            'escaped quotes, more keys': f'{{\\"name\\":\\"api\\",\\"url\\":\\"https://h.example/x?token={token}\\",\\"on\\":true}}',
            'escaped twice': f'{{\\\\\\"url\\\\\\":\\\\\\"https://h.example/x?token={token}\\\\\\"}}',
            'escaped slashes': f'{{"url":"https:\\/\\/h.example\\/x?token={token}"}}',
            'escaped ampersand': f'{{"url":"https://h.example/x?mode=ro\\u0026token={token}"}}',
            'in a JSON string value': json.dumps({'config': json.dumps({'url': f'https://h.example/x?token={token}'})}),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertEqual(cred.url_secrets(text), [token])
        userinfo = f'{{\\"db\\":\\"postgres://u:{PW_URL}@db\\",\\"tag\\":\\"build@nightly\\"}}'
        self.assertEqual(cred.url_secrets(userinfo), [PW_URL])
        # an escaped control character is not undone (it would split the value)
        self.assertEqual(cred.json_unescaped('a\\u000ab\\u0041'), 'a\\u000abA')
        secret = f'{{"name":"fresh-api","config":"{{\\"url\\":\\"https://h.example/v1/hook?mode=ro&token={token}\\"}}"}}'
        values = values_for(secret)
        self.assertIn(token, values)
        self.assertIn(token, self.masks(values))
        self.assertFalse([v for v in values if v != secret and v.endswith('\\')])
        with tempfile.TemporaryDirectory() as tmp:
            listing, logs = Path(tmp, 'list'), Path(tmp, 'logs')
            logs.mkdir()
            listing.write_text(''.join(json.dumps(v) + '\n' for v in values))
            Path(logs, 'install.log').write_text(f'calling the hook with token={token}\n{secret}\n')
            self.assertEqual(cred.scrub(listing, logs), 1)
            self.assertEqual(Path(logs, 'install.log').read_text(), 'calling the hook with token=***\n***\n')

    def test_no_value_keeps_the_punctuation_or_backslash_around_a_url(self):
        token = 'FakeTok3n-abcdef'
        self.assertEqual(cred.url_secrets(f'url=https://h.example/x?token={token}\\'), [token])
        self.assertEqual(cred.url_secrets(f'(see https://h.example/x?token={token});'), [token])
        # percent-encoded: as written, and decoded without the backslash it ends with
        self.assertEqual(cred.url_secrets('https://h.example/x?token=Fake-Tok3n%5C'), ['Fake-Tok3n%5C', 'Fake-Tok3n'])
        texts = [
            f'{{"url":"https://h.example/x?token={token}","mode":"ro"}}',
            f'{{url: https://h.example/x?token={token}, mode: ro}}',
            f'[{{"u": "https://h.example/x?token={token}"}}, {{"u": "postgres://u:{PW_URL}@db"}}]',
            f'{{\\"url\\":\\"https://h.example/x?token={token}\\"}}',
            f'{{\\"db\\":\\"postgres://u:{PW_URL}@db\\",\\"tag\\":\\"build@nightly\\"}}',
            f"db: 'postgres://u:{PW_URL}@db'",
            f'"postgres://u:{PW_URL}@db",',
            f'url=https://h.example/x?token={token}\\',
            "postgres://u:it's-a-Fake-1@db/x",
        ]
        for text in texts:
            with self.subTest(text):
                found = cred.url_secrets(text)
                self.assertTrue(found)
                for value in found:
                    self.assertFalse(value.endswith(tuple(cred.AROUND + '\\')), value)
                    self.assertFalse(value.startswith(('"', "'")), value)
                    self.assertIsNone(cred.STRING_END.search(value), value)

    def test_urls_without_a_password_give_nothing(self):
        for text in ('https://example.com/x', 'ssh://git@localhost:22/x', 'redis://default@cache:6379',
                     'postgres://woow:short@db/x', 'https://example.com/x?page=not-a-secret-at-all',
                     'http://127.0.0.1:18083/', 'db_host = fresh-postgres'):
            with self.subTest(text):
                self.assertEqual(cred.url_secrets(text), [])

    def test_the_scrub_replaces_the_password_inside_any_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            listing, logs = Path(tmp, 'list'), Path(tmp, 'logs')
            logs.mkdir()
            values = values_for(f'db_uri = postgres://woow:{PW_URL}@db/x')
            listing.write_text(''.join(json.dumps(v) + '\n' for v in values))
            log = Path(logs, 'container-app.log')
            log.write_text(f'connecting to postgresql://other:{PW_URL}@elsewhere:5432/app?sslmode=disable\n'
                           'peer 198.51.100.7, local 127.0.0.1, runner fresh-runner-name\n')
            self.assertEqual(cred.scrub(listing, logs, ['fresh-runner-name']), 1)
            self.assertEqual(log.read_text(), 'connecting to postgresql://other:***@elsewhere:5432/app?sslmode=disable\n'
                                              'peer <ip>, local 127.0.0.1, runner <runner-host>\n')


class Scrub(unittest.TestCase):
    def test_a_failing_scrub_exits_1_and_names_only_the_error_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp, 'logs')
            logs.mkdir()
            Path(logs, 'install.log').write_text(f'password {PW_DB}\n')
            listing = Path(tmp, 'list')
            listing.write_text(json.dumps(PW_DB) + '\n')
            cases = {
                'no values list': [str(Path(tmp, 'missing')), str(logs)],
                'a file cannot be written': [str(listing), str(logs)],
            }
            for name, args in cases.items():
                with self.subTest(name), mock.patch.object(cred.Path, 'write_text',
                                                           side_effect=OSError(f'disk full near {PW_DB}')):
                    err = io.StringIO()
                    with mock.patch.object(cred.sys, 'stderr', err):
                        self.assertEqual(cred.main(['credentials.py', 'scrub', *args]), 1)
                    self.assertRegex(err.getvalue(), r'^collect\.sh: the file scrub failed \((FileNotFoundError|OSError)\); '
                                                     r'no log is printed or kept\n$')
                    self.assertNotIn(PW_DB, err.getvalue())
            self.assertEqual(cred.main(['credentials.py', 'scrub', str(listing), str(logs)]), 0)
            self.assertEqual(Path(logs, 'install.log').read_text(), 'password ***\n')


PODMAN_STAND_IN = """case "$1 $2" in
  'secret ls') echo fresh-db-url ;;
  'secret inspect') cat "$FAKE/secret" ;;
  'ps -a') echo fresh-app ;;
  'logs --tail') cat "$FAKE/container.log" ;;
esac
exit 0"""


def stand_in(path, body):
    path.write_text(f'#!{shutil.which("bash")}\n{body}\n')
    path.chmod(0o755)


class CollectRun(unittest.TestCase):
    """collect.sh itself, run by bash with stand-ins for every outside command (podman, sudo,
    systemctl, hostname, df, free). PATH holds only the stand-ins and links to the few plain tools
    the script needs, so no real podman, sudo or systemctl can be reached. All values are made up."""

    TOOLS = ('basename', 'cat', 'chmod', 'dirname', 'find', 'grep', 'head', 'id', 'kill', 'ls', 'mkdir',
             'mktemp', 'mv', 'rm', 'sleep', 'tail', 'wc')
    PASSWORDS = (PW_URL, PW_URL_ENCODED, PW_URL_DECODED)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.bin, tools, self.fake = root / 'bin', root / 'tools', root / 'fake'
        self.home, self.temp = root / 'home', root / 'runner-temp'
        for d in (self.bin, tools, self.fake, self.home / '.config/fresh-app', self.temp / 'fresh-out/logs'):
            d.mkdir(parents=True)
        for name in self.TOOLS:
            found = shutil.which(name)
            if found is None:
                self.skipTest(f'{name} is not installed')
            os.symlink(found, tools / name)
        os.symlink(sys.executable, tools / 'python3')
        stand_in(self.bin / 'podman', PODMAN_STAND_IN)
        for name in ('sudo', 'systemctl', 'df', 'free'):
            stand_in(self.bin / name, 'exit 0')
        stand_in(self.bin / 'hostname', 'echo fresh-runner-name')
        (self.fake / 'secret').write_text(f'db_uri = postgres://fresh:{PW_URL}@fresh-db:5432/app')
        (self.home / '.config/fresh-app/fresh-app.env').write_text(
            f'FRESH_PORT=18000\nFRESH_DATABASE_URL=postgresql://fresh:{PW_URL_ENCODED}@fresh-db/app\n')
        (self.fake / 'container.log').write_text(
            f'connecting to postgresql://other:{PW_URL}@elsewhere:5432/app?sslmode=disable\n'
            f'retrying with {PW_URL_DECODED} and {PW_URL_ENCODED}\n')
        (self.temp / 'fresh-out/logs/install.log').write_text(f'install printed {PW_URL}\n')
        (self.temp / 'fresh-out/result.json').write_text('{"result": "pass"}\n')
        self.env = {'PATH': f'{self.bin}:{tools}', 'HOME': str(self.home), 'RUNNER_TEMP': str(self.temp),
                    'FAKE': str(self.fake), 'LANG': 'C.UTF-8'}

    def collect(self):
        return subprocess.run([shutil.which('bash'), HARNESS / 'collect.sh', 'test-pkg'], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def assert_no_password_outside_the_masks(self, *texts):
        for text in texts:
            for line in text.splitlines():
                if not line.startswith('::add-mask::'):
                    for value in self.PASSWORDS:
                        self.assertNotIn(value, line)
        for path in (self.temp / 'fresh-out').rglob('*'):
            if path.is_file():
                for value in self.PASSWORDS:
                    self.assertNotIn(value, path.read_text(), path.name)

    def test_the_logs_are_printed_and_kept_only_scrubbed(self):
        run = self.collect()
        self.assertEqual(run.returncode, 0, run.stderr)
        for value in (PW_URL, PW_URL_DECODED, 'Env%2540Url-Fake-5678'):
            self.assertIn(f'::add-mask::{value}\n', run.stdout)
        self.assertIn('::group::container-fresh-app.log', run.stdout)
        self.assertIn('postgresql://other:***@elsewhere:5432/app?sslmode=disable', run.stdout)
        self.assertIn('retrying with *** and ***', run.stdout)
        self.assertEqual((self.temp / 'fresh-out/logs/install.log').read_text(), 'install printed ***\n')
        self.assertTrue((self.temp / 'fresh-out/result.json').is_file())
        self.assert_no_password_outside_the_masks(run.stdout, run.stderr)

    def failing_scrub_checks(self, run):
        """mask-check.py's checks of the self-test run whose file scrub fails, on this run."""
        console = (run.stdout + run.stderr).splitlines()
        checks, _, _ = mask_check.failing_scrub_checks(console, run.returncode, self.temp / 'fresh-out', self.PASSWORDS)
        return checks

    def test_a_failed_scrub_prints_and_keeps_no_log(self):
        stand_in(self.bin / 'python3', f'for a in "$@"; do [[ $a == scrub ]] && exit 3; done\nexec {sys.executable} "$@"')
        run = self.collect()
        self.assertEqual(run.returncode, 1)
        self.assertIn('the file scrub did not exit 0: logs withheld', run.stderr)
        self.assertNotIn('::group::', run.stdout)
        self.assertFalse((self.temp / 'fresh-out/logs').exists())  # the upload step finds no log
        self.assertTrue((self.temp / 'fresh-out/result.json').is_file())  # the result stays
        self.assertTrue((self.temp / 'withheld-logs/logs/container-fresh-app.log').is_file())
        self.assert_no_password_outside_the_masks(run.stdout, run.stderr)
        checks = self.failing_scrub_checks(run)
        self.assertEqual(len(checks), 5)
        self.assertTrue(all(checks.values()), checks)
        self.assertIn(f"echo '{mask_check.SCRUB_FAILED}' >&2", (HARNESS / 'collect.sh').read_text())

    def test_mask_check_fails_a_run_withheld_because_a_secret_could_not_be_read(self):
        stand_in(self.bin / 'podman', PODMAN_STAND_IN.replace("""'secret inspect') cat "$FAKE/secret" ;;""",
                                                              "'secret inspect') exit 1 ;;"))
        run = self.collect()
        self.assertEqual(run.returncode, 1)
        self.assertIn('cannot read podman secret fresh-db-url: logs withheld', run.stderr)
        self.assertFalse((self.temp / 'fresh-out/logs').exists())
        checks = self.failing_scrub_checks(run)
        self.assertTrue(checks['failing file scrub: the guard passed first (a "masked N" line was printed)'])
        self.assertFalse(checks['failing file scrub: collect.sh named the failed file scrub'])

    def test_mask_check_fails_a_run_the_guard_stopped(self):
        stand_in(self.bin / 'python3', 'for a in "$@"; do [[ $a == masks ]] && echo "a stray line" >&2; done\n'
                                       f'exec {sys.executable} "$@"')
        run = self.collect()
        self.assertEqual(run.returncode, 1)
        self.assertIn('1 unexpected console line(s)', run.stdout)
        self.assertNotIn('a stray line', run.stdout + run.stderr)
        self.assertFalse((self.temp / 'fresh-out/logs').exists())
        checks = self.failing_scrub_checks(run)
        self.assertFalse(checks['failing file scrub: the guard passed first (a "masked N" line was printed)'])
        self.assertFalse(checks['failing file scrub: collect.sh named the failed file scrub'])

    def test_a_step_stopped_during_the_scrub_leaves_no_log_to_upload(self):
        stand_in(self.bin / 'python3', 'for a in "$@"; do [[ $a == scrub ]] && { exec >/dev/null 2>&1; '
                                       f'kill -TERM "$PPID"; sleep 1; exit 3; }}; done\nexec {sys.executable} "$@"')
        run = self.collect()
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn('::group::', run.stdout)
        self.assertFalse((self.temp / 'fresh-out/logs').exists())
        self.assert_no_password_outside_the_masks(run.stdout, run.stderr)


def code_of(path):
    """A script without its comment lines."""
    return '\n'.join(line for line in path.read_text().splitlines() if not line.lstrip().startswith('#'))


class CollectScript(unittest.TestCase):
    def test_collect_sh_registers_masks_only_through_the_guard(self):
        code = code_of(HARNESS / 'collect.sh')
        self.assertNotIn('add-mask', code)  # mask commands come from credentials.py only
        self.assertRegex(code, r'read_credentials 2>&1 \| python3 -I "\$HERE/credentials.py" guard')
        self.assertRegex(code, r'credentials\.py" values ')
        self.assertRegex(code, r'credentials\.py" masks ')
        self.assertRegex(code, r'if ! python3 -I "\$HERE/credentials\.py" scrub ')  # its exit status decides

    def test_no_other_harness_script_prints_mask_commands(self):
        prints_mask = re.compile(r'''(echo|printf|print\(|write\()\s*f?["']::add-mask::''')
        self.assertTrue(prints_mask.search('print("::add-mask::" + json.loads(line))'))  # the old collect.sh
        for path in sorted(HARNESS.iterdir()):
            if path.suffix in ('.sh', '.py') and path.name not in ('credentials.py', 'mask-experiment.sh'):
                with self.subTest(path.name):
                    self.assertIsNone(prints_mask.search(code_of(path)))


if __name__ == '__main__':
    unittest.main()
