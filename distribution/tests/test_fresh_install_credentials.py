"""Masking of generated credentials in the fresh-install jobs (distribution/ci/fresh-install).

The job logs of a public repository are public. GitHub masks only the first line of a value given
to '::add-mask::', so multi-line podman secrets (the EMQX bootstrap CSV, the code-server config,
odoo.conf) must be masked line by line, and nothing but mask commands may reach the console
before the masks are registered. All values here are made up for the test.
"""
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

DIST = Path(__file__).resolve().parents[1]
HARNESS = DIST / 'ci/fresh-install'
spec = importlib.util.spec_from_file_location('fresh_install_credentials', HARNESS / 'credentials.py')
cred = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cred)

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

    def test_no_other_harness_script_prints_mask_commands(self):
        prints_mask = re.compile(r'''(echo|printf|print\(|write\()\s*f?["']::add-mask::''')
        self.assertTrue(prints_mask.search('print("::add-mask::" + json.loads(line))'))  # the old collect.sh
        for path in sorted(HARNESS.iterdir()):
            if path.suffix in ('.sh', '.py') and path.name not in ('credentials.py', 'mask-experiment.sh'):
                with self.subTest(path.name):
                    self.assertIsNone(prints_mask.search(code_of(path)))


if __name__ == '__main__':
    unittest.main()
