"""scrub.py of the update path run: generated credentials never reach a public job log in plain text."""
import contextlib
import importlib.util
import io
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    'update_path_scrub', Path(__file__).resolve().parents[1] / 'ci/update-path/scrub.py')
scrub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scrub)

# Made up for these tests: 32 characters like a generated MQTT password, and a podman secret shaped like the EMQX
# bootstrap CSV (a header line, then the user line with that password).
PASSWORD = 'tQ3vR8wY1zK6mN4pB7cX2jL5hG9fD0sA'
USER_LINE = 'woow,' + PASSWORD + ',false'
BOOTSTRAP_CSV = 'user_id,password,is_superuser\n' + USER_LINE


def runner_reads(output):
    """What the Actions runner makes of stdout: it reads line by line (CR, LF or CRLF ends a line); the data of an
    ::add-mask:: line is registered after unescaping (%0D, %0A, then %25); every other line is shown in the log."""
    masks, shown = [], []
    for line in re.split(r'\r\n|\r|\n', output):
        if line.startswith('::add-mask::'):
            masks.append(line[len('::add-mask::'):].replace('%0D', '\r').replace('%0A', '\n').replace('%25', '%'))
        elif line:
            shown.append(line)
    return masks, shown


class Mask(unittest.TestCase):
    def mask(self, podman_values, secret_files=()):
        out, err = io.StringIO(), io.StringIO()
        argv = ['mask']
        for path in secret_files:
            argv += ['--secret-file', str(path)]
        with mock.patch.object(scrub, 'podman_secret_values', return_value=list(podman_values)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(scrub.main(argv), 0)
        self.assertNotIn(PASSWORD, err.getvalue())
        return runner_reads(out.getvalue())

    def test_a_two_line_secret_is_masked_line_by_line_and_never_shown(self):
        masks, shown = self.mask([BOOTSTRAP_CSV])
        self.assertEqual(shown, [])  # the defect: the user line came out right after a two-line ::add-mask::
        self.assertIn(USER_LINE, masks)
        self.assertIn('user_id,password,is_superuser', masks)
        self.assertNotIn(BOOTSTRAP_CSV, masks)
        for value in masks:
            self.assertEqual(value.splitlines(), [value])

    def test_crlf_and_trailing_line_breaks(self):
        masks, shown = self.mask(['header-line\r\n' + USER_LINE + '\r\n', PASSWORD + '\n'])
        self.assertEqual(shown, [])
        self.assertIn(USER_LINE, masks)
        self.assertIn(PASSWORD, masks)
        self.assertFalse(any('\r' in value or '\n' in value for value in masks))

    def test_secret_files_and_podman_secrets_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'mqtt-password'
            path.write_text(PASSWORD + '\n', encoding='utf-8')
            masks, shown = self.mask([BOOTSTRAP_CSV], [path, Path(tmp) / 'not-there'])
        self.assertEqual(shown, [])
        self.assertIn(PASSWORD, masks)
        self.assertIn(USER_LINE, masks)

    def test_percent_is_escaped_like_the_toolkit(self):
        secret = 'ab%0Acd%25ef-' + PASSWORD
        self.assertEqual(scrub.mask_commands([secret]), ['::add-mask::ab%250Acd%2525ef-' + PASSWORD])
        masks, shown = self.mask([secret])
        self.assertEqual((masks, shown), ([secret], []))

    def test_short_pieces_are_not_masked(self):
        masks, _ = self.mask(['false\n' + PASSWORD])
        self.assertEqual(masks, [PASSWORD])


class Files(unittest.TestCase):
    def test_whole_values_and_each_line_are_scrubbed(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'results' / 'journal-user.log'
            log.parent.mkdir()
            log.write_text(f'{BOOTSTRAP_CSV}\nconnect {USER_LINE} ok\npassword => <<"{PASSWORD}">>\n'
                           'GET /x?access_token=abc123&a=1\n', encoding='utf-8')
            with mock.patch.object(scrub, 'podman_secret_values', return_value=[BOOTSTRAP_CSV, PASSWORD]), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(scrub.main(['files', str(log.parent)]), 0)
            text = log.read_text(encoding='utf-8')
        self.assertNotIn(PASSWORD, text)
        self.assertIn('password => <<"***">>', text)
        self.assertIn('access_token=<redacted>&a=1', text)


if __name__ == '__main__':
    unittest.main()
