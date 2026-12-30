"""Static checks of the owner block that retires the legacy Pi Web gateways (distribution/ci/piweb-retire)."""
import hashlib
import re
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / 'ci' / 'piweb-retire'
SCRIPT = HERE / 'owner-retire-legacy-piweb.sh'


class OwnerBlock(unittest.TestCase):
    def setUp(self):
        self.data = SCRIPT.read_bytes()
        self.text = self.data.decode('ascii')

    def test_paste_safe(self):
        self.assertTrue(all(32 <= b < 127 or b == 10 for b in self.data), 'printable ASCII and newlines only')
        self.assertIsNone(re.search(r'!(?![ =(]|$)', self.text, re.M), 'no history-expansion sequence')
        self.assertNotIn('WOOW_OWNER_STEP', self.text.splitlines(), 'no line that would end the paste early')

    def test_recorded_sha256(self):
        recorded = (HERE / 'owner-retire-legacy-piweb.sha256').read_text().split()[0]
        self.assertEqual(recorded, hashlib.sha256(self.data).hexdigest())

    def test_no_host_values(self):
        for pattern in (r'192\.168\.', r'\b10\.\d+\.\d+\.\d+', r'\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.', r'/home/'):
            self.assertIsNone(re.search(pattern, self.text), pattern)

    def test_pins(self):
        self.assertRegex(self.text, r'(?m)^PIN_COMMIT=[0-9a-f]{40}$')
        self.assertRegex(self.text, r'(?m)^PIN_TREE=[0-9a-f]{40}$')
        for name in ('SHA_GATEWAY', 'SHA_PUBLIC_TEMPLATE', 'SHA_DEPLOY'):
            self.assertRegex(self.text, r'(?m)^%s=[0-9a-f]{64}$' % name)

    def test_put_back_checks_every_step(self):
        body = re.search(r'(?ms)^put_files_back\(\) \{\n(.*?)^\}', self.text).group(1)
        for line in body.splitlines():
            if re.search(r'\b(cp -a|rm -f|rmdir) ', line):
                self.assertIn('|| {', line, line)
        self.assertIn('diff -r -q', body)
        self.assertIn('cmp --', body)
        self.assertIn('return $bad', body)
        self.assertRegex(self.text, r'"\$\{PLUGIN_FILES\[@\]/#/\$PLUGIN_DIR/\}" "\$MODE_STATE"\); fi')
        for call in re.findall(r'(?m)^.*put_files_back.*$', self.text.split('put_files_back() {', 1)[1]):
            self.assertTrue('if put_files_back' in call or 'put_files_back || pb=1' in call, call)

    def test_syntax_and_usage(self):
        subprocess.run(['bash', '-n', str(SCRIPT)], check=True)
        for args in ([], ['bogus'], ['check', 'extra']):
            result = subprocess.run(['bash', str(SCRIPT), *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, args)

    def test_real_options_need_root(self):
        import os
        if os.geteuid() == 0:
            self.skipTest('runs as root')
        for option in ('switch', 'retire-only'):
            result = subprocess.run(['bash', str(SCRIPT), option], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn('sudo', result.stderr)


if __name__ == '__main__':
    unittest.main()
