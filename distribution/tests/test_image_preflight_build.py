import argparse
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

IMAGE = Path(__file__).resolve().parents[1] / 'image'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, IMAGE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


preflight = load('golden_preflight_test', 'preflight.py')
build = load('golden_build_test', 'build.py')

FRESH = {'os': {'ID': 'ubuntu', 'VERSION_ID': '24.04'}, 'machine': 'x86_64', 'uid': 1000, 'free_bytes': 200 * 1024 ** 3,
         'desktop_packages': ['ubuntu-desktop-minimal'], 'markers': [], 'containers': 0, 'images': 0,
         'occupied_ports': [], 'build_marker_matches': False, 'in_sudo_group': True}


class PreflightTests(unittest.TestCase):
    def test_fresh_desktop_passes(self):
        report = preflight.evaluate(dict(FRESH))
        self.assertTrue(report['passed'])
        self.assertFalse(report['changes_made'])

    def test_used_host_is_refused_with_reasons(self):
        used = dict(FRESH, free_bytes=16 * 1024 ** 3, markers=['existing Quadlet directory with units'], containers=55,
                    images=60, occupied_ports=[9090, 8123])
        report = preflight.evaluate(used)
        self.assertFalse(report['passed'])
        failed = {c['name'] for c in report['checks'] if not c['ok']}
        self.assertEqual(failed, {'free-disk', 'no-woow-services', 'no-containers', 'no-images', 'profile-ports-free'})

    def test_wrong_platform_is_refused(self):
        for change in ({'os': {'ID': 'ubuntu', 'VERSION_ID': '22.04'}}, {'machine': 'aarch64'}, {'uid': 0},
                       {'desktop_packages': []}, {'in_sudo_group': False}):
            self.assertFalse(preflight.evaluate(dict(FRESH, **change))['passed'], change)

    def test_marked_build_machine_may_resume(self):
        report = preflight.evaluate(dict(FRESH, containers=52, images=39, markers=['x'], build_marker_matches=True))
        self.assertTrue(report['passed'])
        self.assertTrue(report['resuming_marked_build'])

    def test_gather_finds_markers_in_a_fake_root(self):
        with tempfile.TemporaryDirectory() as root:
            for rel in ('srv/woow/.config/containers/systemd/app.container', 'etc/woow-image/seal.json'):
                path = Path(root) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('{}')
            (Path(root) / 'etc/os-release').write_text('ID=ubuntu\nVERSION_ID="24.04"\n')

            def runner(args):
                return subprocess.CompletedProcess(args, 0, 'woow sudo\n' if args[0] == 'id' else '', '')

            facts = preflight.gather(root=root, home='/srv/woow', runner=runner, port_probe=lambda port: port == 9090)
            self.assertEqual(facts['os']['VERSION_ID'], '24.04')
            self.assertEqual(len(facts['markers']), 2)
            self.assertEqual(facts['occupied_ports'], [9090])
            self.assertTrue(facts['in_sudo_group'])


def args(**kw):
    base = dict(materials=Path('/mnt/materials/images'), address=None, brand=None, dry_run=True, plan_only=False,
                only=None, force=None, allow_pending=False, allow_dirty=False, temporary_sudo=False,
                min_free_gib=150, step_timeout=60)
    base.update(kw)
    return argparse.Namespace(**base)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.release = build.load_release()

    def make(self, identity=('c' * 40, False), **kw):
        return build.Build(args(**kw), home=self.tmp.name, release=self.release, identity=identity)

    def test_plan_reuses_release_actions_and_blocks_unpinned_components(self):
        view = self.make(address='198.51.100.9', brand='woowtech').view()
        steps = {row['id']: row for row in view['steps']}
        self.assertIn('woow-release.py apps --address 198.51.100.9', steps['release-apps']['commands'][0])
        self.assertTrue(steps['release-cockpit']['commands'][0].endswith('cockpit --address 198.51.100.9 --brand woowtech'))
        self.assertIn('--materials /mnt/materials/images', steps['release-images']['commands'][0])
        self.assertTrue(steps['component-woowtechbot']['blocked'])
        self.assertIsNone(steps['release-apps']['blocked'])
        self.assertFalse(view['release_eligible'])
        order = [row['id'] for row in view['steps']]
        self.assertLess(order.index('preflight'), order.index('mark-build-machine'))
        self.assertLess(order.index('release-verify'), order.index('install-first-boot'))

    def test_release_build_refuses_pending_steps_and_dirty_checkouts(self):
        with self.assertRaises(build.lib.Refusal):
            self.make().run()
        with self.assertRaises(build.lib.Refusal):
            self.make(identity=('c' * 40, True), allow_pending=True).run()

    def test_steps_are_logged_recorded_and_skipped_when_done(self):
        builder = self.make(allow_pending=True, only=['desktop-extras'])
        with contextlib.redirect_stdout(io.StringIO()):
            builder.run()
        calls = [c[:3] for c in builder.runner.calls]
        self.assertEqual(calls, [['sudo', 'apt-get', 'update'], ['sudo', 'apt-get', 'install']])
        marker = Path(self.tmp.name) / build.lib.USER_STATE / 'build/steps/desktop-extras.json'
        self.assertTrue(marker.is_file())
        log = next((Path(self.tmp.name) / build.lib.USER_STATE / 'build/logs').glob('*desktop-extras.log'))
        self.assertEqual(log.stat().st_mode & 0o077, 0)
        again = self.make(allow_pending=True, only=['desktop-extras'])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            again.run()
        self.assertEqual(again.runner.calls, [])
        self.assertIn('[done] desktop-extras', out.getvalue())

    def test_changed_commands_invalidate_a_done_step(self):
        first = self.make(allow_pending=True, only=['release-apps'], address='198.51.100.9')
        with contextlib.redirect_stdout(io.StringIO()):
            first.run()
        moved = self.make(allow_pending=True, address='198.51.100.10')
        self.assertFalse(moved.done(next(s for s in moved.plan['steps'] if s['id'] == 'release-apps')))

    def test_plan_only_main_prints_json(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build.main(['--plan-only']), 0)
        self.assertIn('steps', json.loads(out.getvalue()))


if __name__ == '__main__':
    unittest.main()
