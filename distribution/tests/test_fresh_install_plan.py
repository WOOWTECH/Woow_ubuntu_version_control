"""What a fresh-install run selects (distribution/ci/fresh-install/plan.py)."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

PLAN = Path(__file__).resolve().parents[1] / 'ci/fresh-install/plan.py'


def plan(only):
    result = subprocess.run([sys.executable, '-I', str(PLAN), '--only', only],
                            capture_output=True, text=True)
    outputs = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    return result.returncode, outputs, result.stderr


class Plan(unittest.TestCase):
    def test_none_runs_nothing(self):
        rc, out, _ = plan('none')
        self.assertEqual(rc, 0)
        self.assertEqual(out['count'], '0')
        self.assertEqual(json.loads(out['matrix']), {'include': []})
        self.assertEqual(json.loads(out['experiments']), [])

    def test_none_with_other_ids_is_refused(self):
        rc, _, err = plan('none,emqx-backport')
        self.assertNotEqual(rc, 0)
        self.assertIn('unknown package or experiment ids: none', err)

    def test_package_and_experiment(self):
        rc, out, _ = plan('emqx-backport,experiment:mask')
        self.assertEqual(rc, 0)
        self.assertEqual(out['count'], '1')
        self.assertEqual([j['id'] for j in json.loads(out['matrix'])['include']], ['emqx-backport'])
        self.assertEqual(json.loads(out['experiments']), ['mask'])

    def test_unknown_id_is_refused(self):
        rc, _, err = plan('no-such-package')
        self.assertNotEqual(rc, 0)
        self.assertIn('no-such-package', err)


if __name__ == '__main__':
    unittest.main()
