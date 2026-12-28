"""The CI-only reduced build (build.py --ci-scope) used by the golden-image VM run on GitHub runners."""
import argparse
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

IMAGE = Path(__file__).resolve().parents[1] / 'image'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, IMAGE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load('golden_build_ci_scope_test', 'build.py')

FRESH = {'os': {'ID': 'ubuntu', 'VERSION_ID': '24.04'}, 'machine': 'x86_64', 'uid': 1000, 'free_bytes': 200 * 1024 ** 3,
         'desktop_packages': ['ubuntu-desktop-minimal'], 'markers': [], 'containers': 0, 'images': 0,
         'occupied_ports': [], 'build_marker_matches': False, 'in_sudo_group': True, 'uefi': True,
         'root_fs': {'fstype': 'ext4', 'plain_partition': True}, 'swap_partitions': [],
         'root_disk_ext_partitions': ['/dev/vda1'],
         'root_disk_fat_partitions': [{'name': '/dev/vda15', 'parttype': 'c12a7328-f81f-11d2-ba4b-00a0c93ec93b'}],
         'root_disk_other_partitions': []}


def args(**kw):
    base = dict(materials=Path('/mnt/materials/images'), address='198.51.100.15', brand='woowtech', dry_run=False,
                plan_only=False, only=None, force=None, allow_pending=False, allow_dirty=False, temporary_sudo=False,
                min_free_gib=150, step_timeout=60, ci_scope=None, ci_throwaway_vm=False)
    base.update(kw)
    return argparse.Namespace(**base)


class RecordingRunner:
    def __init__(self):
        self.dry_run = False
        self.log = None
        self.calls = []
        self.inputs = {}

    def run(self, args, check=True, input=None, env=None, capture=False, timeout=None, cwd=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        if input is not None:
            self.inputs[' '.join(args)] = input
        out = 'sha256:' + 'a' * 64 + '\n' if args[:2] == ['podman', 'images'] else ''
        return subprocess.CompletedProcess(args, 0, out, '')


class CiScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.release = build.load_release()
        vendor = Path(self.tmp.name) / 'systemd-user.pam'
        vendor.write_text('@include common-account\nsession optional pam_systemd.so\n')
        for name, value in (('USER_MANAGER_PAM_VENDOR', str(vendor)),
                            ('USER_MANAGER_PAM', str(Path(self.tmp.name) / 'local-systemd-user.pam'))):
            patcher = mock.patch.object(build, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make(self, runner=None, marked=True, **kw):
        return build.Build(args(**kw), home=self.tmp.name, release=self.release, identity=('c' * 40, False),
                           runner=runner or RecordingRunner(), gather=lambda: dict(FRESH), marked=lambda: marked)

    def test_ci_scope_without_the_ci_flag_is_refused_before_anything_runs(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(build.main(['--ci-scope', 'stage1', '--plan-only']), 2)
        self.assertIn('REFUSED', err.getvalue())
        self.assertIn('--ci-throwaway-vm', err.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(build.main(['--ci-scope', 'stage1', '--dry-run']), 2)
        self.assertIn('throwaway CI virtual machines only', err.getvalue())
        builder = self.make(ci_scope='stage1')
        with self.assertRaises(build.lib.Refusal) as refused:
            builder.run()
        self.assertIn('--ci-throwaway-vm', str(refused.exception))
        self.assertEqual(builder.runner.calls, [])
        self.assertFalse((Path(self.tmp.name) / build.lib.USER_STATE / 'build').exists())

    def test_the_ci_flag_alone_and_unknown_scopes_are_refused(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(build.main(['--ci-throwaway-vm', '--plan-only']), 2)
        self.assertIn('only accompanies --ci-scope', err.getvalue())
        self.assertEqual(build.ci_scope_problem('stage9', True), "unknown CI scope 'stage9'.")
        self.assertIsNone(build.ci_scope_problem(None, False))
        self.assertIsNone(build.ci_scope_problem('stage1', True))
        with self.assertRaises(build.lib.Refusal):
            self.make(ci_throwaway_vm=True).run()

    def test_a_normal_build_is_unchanged(self):
        view = self.make().view()
        self.assertNotIn('ci_scope', view)
        self.assertTrue(all('in_ci_scope' not in row for row in view['steps']))
        self.assertTrue(all(self.make().in_scope(step) for step in self.make().plan['steps']))

    def test_stage1_runs_platform_remote_access_native_and_cockpit_only_and_is_never_release_eligible(self):
        builder = self.make(ci_scope='stage1', ci_throwaway_vm=True, temporary_sudo=True)
        view = builder.view()
        self.assertFalse(view['release_eligible'])
        self.assertEqual(view['ci_scope']['name'], 'stage1')
        scoped = {row['id'] for row in view['steps'] if row['in_ci_scope']}
        self.assertEqual(scoped, {'preflight', 'mark-build-machine', 'desktop-extras', 'purge-unneeded-packages',
                                  'vendor-nodejs', 'release-platform', 'release-sources', 'release-native',
                                  'release-cockpit', 'remote-tailscale', 'remote-rustdesk',
                                  'plant-canary', 'install-first-boot', 'build-record'})
        with mock.patch.object(build.lib, 'machine_id_sha256', return_value='e' * 64), \
                mock.patch.object(build.subprocess, 'run',
                                  return_value=subprocess.CompletedProcess([], 0, 'c' * 40 + '\n', '')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            builder.run()
        actions = [c[2] for c in builder.runner.calls if len(c) > 2 and c[1].endswith('woow-release.py')]
        self.assertEqual(actions, ['platform', 'sources', 'native', 'cockpit'])
        # remote access and Node.js 20 come from provenance.json, each file checked by fetch-verified.py
        fetched = [c[c.index('--url') + 1] for c in builder.runner.calls
                   if c[0] == 'python3' and len(c) > 2 and str(c[1]) == str(build.FETCH)]
        for package in ('tailscale', 'rustdesk'):
            url = builder.remote_package({'package': package})['url']
            self.assertIn(url, fetched)
        nodejs = builder.remote_package({'kind': 'vendor', 'package': 'nodejs'})
        self.assertEqual(nodejs['version'], '20.20.2-1nodesource1')
        self.assertIn(nodejs['url'], fetched)
        # the release's Node.js is installed before the platform step, which then leaves Ubuntu's nodejs and npm out
        order = [' '.join(c) for c in builder.runner.calls]
        install = next(i for i, c in enumerate(order) if c.startswith('sudo apt-get install -y ') and
                       c.endswith(Path(nodejs['url']).name))
        platform = next(i for i, c in enumerate(order) if c.endswith('woow-release.py platform'))
        self.assertLess(install, platform)
        cockpit = next(c for c in builder.runner.calls if len(c) > 2 and c[1].endswith('woow-release.py') and c[2] == 'cockpit')
        self.assertEqual(cockpit[3:], ['--address', '198.51.100.15', '--brand', 'woowtech'])
        for skipped in ('release-images', 'release-apps', 'release-verify', 'component-woowtechbot'):
            self.assertIn(f'[ci-scope] {skipped}: outside the CI scope stage1', out.getvalue())
        record = json.loads((Path(self.tmp.name) / build.lib.USER_STATE / 'build/record.json').read_text())
        self.assertEqual(record['ci_scope'], 'stage1')
        self.assertFalse(record['release_eligible'])
        self.assertEqual(record['steps']['release-apps'], 'outside-ci-scope')
        self.assertEqual(record['steps']['component-woowtechbot'], 'outside-ci-scope')
        self.assertEqual(record['steps']['release-cockpit'], 'done')
        self.assertEqual(record['steps']['vendor-nodejs'], 'done')

    def test_stage1_installs_a_first_boot_plan_with_only_its_own_release_actions(self):
        runner = RecordingRunner()
        builder = self.make(runner=runner, ci_scope='stage1', ci_throwaway_vm=True)
        with mock.patch.object(build.subprocess, 'run',
                               return_value=subprocess.CompletedProcess([], 0, 'c' * 40 + '\n', '')):
            builder.install_first_boot()
        plan_target = build.TOOLS_DIR + '/first-boot-plan.json'
        plan = json.loads(runner.inputs['sudo tee ' + plan_target])
        # builtin steps stay: mcp-edge-tokens records that stage 1 has no MCP edge
        self.assertEqual([s['id'] for s in plan['user_steps']], ['device-record', 'native', 'cockpit', 'mcp-edge-tokens'])
        self.assertEqual(plan['ci_scope'], 'stage1')
        full = json.loads((IMAGE / 'first-boot-plan.json').read_text())
        self.assertEqual(plan['account_gated'], full['account_gated'])
        self.assertEqual(plan['ssh'], full['ssh'])
        # the scoped plan replaces the copy; the repository file itself is never installed as it is
        self.assertNotIn(plan_target, [c[-1] for c in runner.calls if c[:2] == ['sudo', 'install']])
        image = json.loads(runner.inputs['sudo tee /etc/woow-image/image.json'])
        self.assertEqual(image['ci_scope'], 'stage1')
        self.assertEqual(image['first_boot_plan_sha256'],
                         build.lib.sha256_bytes(runner.inputs['sudo tee ' + plan_target].encode()))
        # a normal build installs the plan file as it is and records no scope
        plain = RecordingRunner()
        with mock.patch.object(build.subprocess, 'run',
                               return_value=subprocess.CompletedProcess([], 0, 'c' * 40 + '\n', '')):
            self.make(runner=plain).install_first_boot()
        self.assertIn(plan_target, [c[-1] for c in plain.calls if c[:2] == ['sudo', 'install']])
        image = json.loads(plain.inputs['sudo tee /etc/woow-image/image.json'])
        self.assertNotIn('ci_scope', image)
        self.assertEqual(image['first_boot_plan_sha256'], build.lib.sha256_file(IMAGE / 'first-boot-plan.json'))

    def test_stage2_adds_only_the_public_image_packages_and_components_and_names_them(self):
        builder = self.make(ci_scope='stage2', ci_throwaway_vm=True, temporary_sudo=True)
        view = builder.view()
        self.assertFalse(view['release_eligible'])
        scoped = {row['id'] for row in view['steps'] if row['in_ci_scope']}
        components = list(build.CI_SCOPES['stage2']['components'])
        self.assertEqual(components, ['mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress'])
        self.assertEqual(scoped, {'preflight', 'mark-build-machine', 'desktop-extras', 'purge-unneeded-packages',
                                  'vendor-nodejs', 'release-platform', 'release-sources', 'release-images',
                                  'release-apps', 'release-native', 'release-cockpit', 'remote-tailscale',
                                  'remote-rustdesk', 'plant-canary', 'install-first-boot', 'build-record',
                                  *('component-' + name for name in components)})
        apps = list(build.CI_SCOPES['stage2']['apps'])
        # every container of these packages runs a public image the lock pins by digest
        installer = build._load('woow_release_stage2_test', '../installer/woow-release.py')
        lock = installer.LOCK
        self.assertEqual(sorted(apps), sorted(set(apps) & set(installer.APPS)))
        public = {name for name, c in lock['containers'].items()
                  if not lock['images'][c['image_id']]['private_material']
                  and '@sha256:' in lock['images'][c['image_id']]['reference']}
        for name in ('woow-emqx', 'woow-emqx-entrance', 'n8n', 'n8n-postgres', 'n8n-runners', 'n8n-valkey',
                     'n8n-webhook', 'n8n-worker', 'n8n-worker-runners', 'code-server'):
            self.assertIn(name, public)
        with mock.patch.object(build.lib, 'machine_id_sha256', return_value='e' * 64), \
                mock.patch.object(build.subprocess, 'run',
                                  return_value=subprocess.CompletedProcess([], 0, 'c' * 40 + '\n', '')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            builder.run()
        calls = [c for c in builder.runner.calls if len(c) > 2 and c[1].endswith('woow-release.py')]
        self.assertEqual([c[2] for c in calls], ['platform', 'sources', 'images', 'apps', 'native', 'cockpit',
                                                 'components', 'components', 'components', 'components'])
        for call in calls:
            if call[2] in ('images', 'apps'):
                self.assertEqual(call[call.index('--apps') + 1:call.index('--apps') + 1 + len(apps)], apps)
            else:
                self.assertNotIn('--apps', call)
        # images loads the component images too, public ones only; each component step installs one component
        images = next(c for c in calls if c[2] == 'images')
        self.assertEqual(images[images.index('--components') + 1:], [*components, '--public-images-only'])
        self.assertEqual([c[3:] for c in calls if c[2] == 'components'],
                         [['--components', name, '--public-images-only'] for name in components])
        # no private image material: every container of these components runs a public image, except the Apporo
        # tunnel, whose private image the scope leaves out (verify.py names it outside the CI scope)
        private = {name for spec in installer.COMPONENTS.values() if spec['repo'] for name in spec['containers']
                   if lock['images'][lock['containers'][name]['image_id']]['private_material']}
        in_scope = {name for c in components for name in installer.COMPONENTS[c]['containers']}
        self.assertEqual(private & in_scope, {'apporo-cockpit-tunnel'})
        for skipped in ('release-office', 'release-mcp', 'release-local-links', 'release-backup-catalog',
                        'release-verify', 'component-woowtechbot'):
            self.assertIn(f'[ci-scope] {skipped}: outside the CI scope stage2', out.getvalue())
        # the stage 2 first-boot plan re-runs the installers of the same packages only
        plan = build.scoped_first_boot_plan(json.loads((IMAGE / 'first-boot-plan.json').read_text()), 'stage2')
        self.assertEqual([s['id'] for s in plan['user_steps']], ['device-record', 'apps', 'native', 'cockpit',
                                                                 'components', 'mcp-edge-tokens'])
        self.assertEqual(plan['user_steps'][1]['args'], ['--apps', *apps])
        self.assertNotIn('args', plan['user_steps'][2])
        self.assertEqual(plan['user_steps'][4]['args'], ['--components', *components, '--public-images-only'])
        stage1 = build.scoped_first_boot_plan(json.loads((IMAGE / 'first-boot-plan.json').read_text()), 'stage1')
        self.assertTrue(all('args' not in s for s in stage1['user_steps']))

    def test_a_scoped_step_is_not_done_for_a_normal_build(self):
        scoped = self.make(ci_scope='stage1', ci_throwaway_vm=True)
        step = next(s for s in scoped.plan['steps'] if s['id'] == 'release-native')
        self.assertNotEqual(scoped.digest(step), self.make().digest(step))


if __name__ == '__main__':
    unittest.main()
