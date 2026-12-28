"""woow-release.py components: the five build components of the golden image (build-plan steps component-*).

Each is installed from its locked commit and locked image; nothing per device goes into an image. The account-gated
units get their account gate before the unit; woowtechbot is installed only when the materials include its image and
marks what has it INTERNAL-ONLY; verify reports gated, per-device and left-out components plainly.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

DIST = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r = load('release_components', DIST / 'installer/woow-release.py')
seal = load('seal_for_components', DIST / 'image/seal.py')
PLAN = json.loads((DIST / 'image/build-plan.json').read_text())
PROVENANCE = json.loads((DIST / 'releases' / r.RELEASE / 'provenance.json').read_text())
EDGE = r.LOCK['containers']['woow-mcp-edge']
NGROK = r.LOCK['containers']['headscale-ngrok']
TUNNEL = r.LOCK['containers']['apporo-cockpit-tunnel']
BOT = r.LOCK['containers']['woowtechbot']
# the lines of woowtechbot's scripts/install.sh (74aea20ac030) around the base-image step the overlay replaces
WTB_INSTALL = ('for f in "$WORK/out"/*; do\n  u=$(ql_unit_for "$f")\n  [[ -z $u ]] || ql_check_unit_shadow "$u" "$APP"\n'
               'done\n\n' + r.WTB_PULL_BASE + 'image_rebuilt=0\nif ((rebuild)); then\n'
               '  if wtb_build_image --force; then image_rebuilt=1; fi\nfi\n')


class Home(unittest.TestCase):
    """A temporary home: the release state, the Quadlet and user unit folders and the account markers point into it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        state = self.home / '.local/state/woow-release' / r.RELEASE
        state.mkdir(parents=True)
        for name, value in (('STATE', state), ('SOURCES', state / 'sources'), ('QDIR', self.home / '.config/containers/systemd'),
                            ('USER_UNITS', self.home / '.config/systemd/user'),
                            ('ACCOUNT_MARKERS', self.home / '.config/woow-image/accounts'),
                            ('APPORO_TUNNEL_DIR', self.home / '.config/apporo-cockpit-tunnel')):
            patcher = patch.object(r, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.commands = []

    def record(self, args, **kwargs):
        self.commands.append([str(a) for a in args])
        return subprocess.CompletedProcess(args, 0, '', '')


class Registry(unittest.TestCase):
    def test_every_component_is_pinned_by_the_lock_and_named_once_by_the_build_plan(self):
        steps = {s['component']: s for s in PLAN['steps'] if s['kind'] == 'component'}
        self.assertEqual(set(steps), set(r.COMPONENTS))
        self.assertEqual(len([s for s in PLAN['steps'] if s['kind'] == 'component']), len(r.COMPONENTS))
        for name, spec in r.COMPONENTS.items():
            with self.subTest(component=name):
                self.assertEqual(steps[name]['id'], 'component-' + name)
                self.assertEqual(steps[name]['repo'], spec['repo'])
                self.assertNotIn('status', steps[name])
                self.assertIn(spec['repo'], r.LOCK['sources'])
                for container in (*spec['containers'], *spec.get('per_device', ())):
                    self.assertIn(container, r.LOCK['containers'])
                for unit in spec.get('gated', ()):
                    self.assertIn(unit, r.ACCOUNT_GATES)
                self.assertEqual(len(spec.get('gated', ())) <= len(spec['containers']), True)
        # the gated units are the user units first-boot-plan.json gates, with the ids seal.py writes
        self.assertEqual(r.ACCOUNT_GATES['headscale-ngrok.service']['id'], 'headscale-ngrok')
        self.assertEqual(r.ACCOUNT_GATES['apporo-cockpit-tunnel.service']['id'], 'apporo-tunnel')
        # the only internal-only component is the one provenance.json lists (Google Antigravity terms)
        internal = [n for n, s in r.COMPONENTS.items() if s.get('internal_only')]
        self.assertEqual(internal, ['woowtechbot'])
        self.assertIn(BOT['image_id'][:12], ' '.join(PROVENANCE['internal_only']['images']))
        self.assertTrue(r.LOCK['images'][BOT['image_id']]['private_material'])
        # the apply step runs after every application and before verify
        self.assertEqual(r.APPLY_STEPS[-2:], ['components', 'verify'])

    def test_the_component_images_and_the_optional_one(self):
        self.assertEqual(r.component_images(['mcp-edge']), {EDGE['image_id']})
        self.assertEqual(r.component_images(['hc-watchdog']), set())
        self.assertEqual(r.component_images(['apporo-ingress']),
                         {TUNNEL['image_id'], r.LOCK['containers']['apporo-cockpit-pwa']['image_id']})
        self.assertEqual(r.optional_images(), {BOT['image_id']})


class Images(Home):
    def setUp(self):
        super().setUp()
        version = r.SOURCES / 'Woow_podman_code_server_package/VERSION'
        version.parent.mkdir(parents=True)
        version.write_text('1.0.0\n')
        self.loaded = set()

    def output(self, args):
        args = [str(a) for a in args]
        self.assertEqual(args[:4], ['podman', 'image', 'inspect', '--format'])
        return 'sha256:' + args[-1]

    def import_images(self, *args, **kwargs):
        with patch.object(r, 'image_exists', side_effect=lambda ident: ident in self.loaded), \
                patch.object(r, 'run', side_effect=self.record), patch.object(r, 'output', side_effect=self.output), \
                patch.object(r.subprocess, 'Popen', side_effect=AssertionError('no archive is read')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            left = r.import_images(Path(self.tmp.name), *args, **kwargs)
        return left, out.getvalue()

    def test_without_materials_the_internal_only_image_is_left_out_and_nothing_else_changes(self):
        with patch.object(r, 'MATERIALS', None):
            left, out = self.import_images(components=['woowtechbot'])
        self.assertEqual(list(left), [BOT['image_id']])
        self.assertIn('the authorized materials do not include it', left[BOT['image_id']])
        self.assertIn(f"image {BOT['image_id'][:12]} not loaded", out)
        self.assertEqual(self.commands, [])
        # any other private image still needs the committed checksum index
        with patch.object(r, 'MATERIALS', None), self.assertRaises(SystemExit) as refused:
            self.import_images(components=['apporo-ingress'])
        self.assertIn('1 private images', str(refused.exception))

    def test_public_images_only_pulls_the_public_component_images_by_digest_and_never_private_material(self):
        with patch.object(r, 'MATERIALS', None):
            left, _ = self.import_images(components=['mcp-edge', 'headscale-ngrok', 'apporo-ingress'], public_only=True)
        self.assertEqual(set(left), {TUNNEL['image_id']})
        pulls = [c[-1] for c in self.commands if c[:2] == ['podman', 'pull']]
        self.assertEqual(sorted(pulls), sorted({r.LOCK['images'][EDGE['image_id']]['reference'],
                                                r.LOCK['images'][NGROK['image_id']]['reference']}))
        self.assertTrue(all('@sha256:' in pull for pull in pulls))
        self.assertIn(['podman', 'tag', NGROK['image_id'], NGROK['image']], self.commands)
        self.assertIn(['podman', 'tag', EDGE['image_id'], EDGE['image']], self.commands)
        # without the flag the tunnel's private image is required
        with patch.object(r, 'MATERIALS', None), self.assertRaises(SystemExit):
            self.import_images(components=['apporo-ingress'])

    def test_apps_and_components_select_together_and_no_selection_means_every_image(self):
        with patch.object(r, 'MATERIALS', None):
            left, _ = self.import_images(components=['headscale-ngrok'], public_only=True)
        self.assertEqual(left, {})
        self.assertEqual([c[-1] for c in self.commands if c[:2] == ['podman', 'pull']],
                         [r.LOCK['images'][NGROK['image_id']]['reference']])


class Installers(Home):
    def image(self, present=True, ident=None):
        """image_exists and the inspect of the deployment reference, as for a loaded locked image."""
        def run(args, **kwargs):
            args = [str(a) for a in args]
            self.commands.append(args)
            if args[:3] == ['podman', 'image', 'inspect']:
                container = next(n for n, c in r.LOCK['containers'].items() if c['image'] == args[-1])
                return subprocess.CompletedProcess(args, 0, 'sha256:' + (ident or r.LOCK['containers'][container]['image_id']) + '\n', '')
            return subprocess.CompletedProcess(args, 0, '', '')
        return (patch.object(r, 'image_exists', return_value=present), patch.object(r.subprocess, 'run', side_effect=run),
                patch.object(r, 'run', side_effect=self.record))

    def test_component_image_checks_the_content_id_and_only_ci_may_leave_private_material_out(self):
        first, second, third = self.image(ident='f' * 64)
        with first, second, third, self.assertRaises(SystemExit) as refused:
            r.component_image('woow-mcp-edge')
        self.assertIn('does not name the locked image', str(refused.exception))
        first, second, third = self.image()
        with first, second, third:
            self.assertEqual(r.component_image('woow-mcp-edge'), 'present')
        first, second, third = self.image(present=False)
        with first, second, third:
            self.assertEqual(r.component_image('apporo-cockpit-tunnel', public_only=True), 'not-in-this-build')
            for container, public_only in (('apporo-cockpit-tunnel', False), ('woow-mcp-edge', True)):
                with self.subTest(container=container), self.assertRaises(SystemExit):
                    r.component_image(container, public_only)

    def test_a_gated_unit_gets_the_seal_gate_first_and_is_never_started(self):
        order = []
        real_write = Path.write_text

        def write(path, text, *a, **k):
            order.append(Path(path).name)
            return real_write(path, text, *a, **k)
        with patch.object(r, 'run', side_effect=self.record), patch.object(Path, 'write_text', write):
            r.install_gated_unit('headscale-ngrok.container', '[Container]\nImage=x\n', 'headscale-ngrok.service')
        dropin = r.USER_UNITS / 'headscale-ngrok.service.d' / r.imagelib.ACCOUNT_DROPIN
        gate = r.ACCOUNT_GATES['headscale-ngrok.service']
        self.assertEqual(dropin.read_text(), seal.account_gate_text('user', gate))
        self.assertIn('ConditionPathExists=%h/.config/woow-image/accounts/headscale-ngrok.ready', dropin.read_text())
        self.assertEqual(order, [r.imagelib.ACCOUNT_DROPIN, 'headscale-ngrok.container'])
        self.assertEqual(self.commands, [['systemctl', '--user', 'daemon-reload']])
        self.assertFalse(any('start' in c for c in self.commands))

    def test_mcp_edge_runs_its_installer_only_on_the_pinned_unit(self):
        unit = r.SOURCES / 'Woow_podman_mcp_edge/quadlet/woow-mcp-edge.container'
        unit.parent.mkdir(parents=True)
        unit.write_text('[Container]\nContainerName=woow-mcp-edge\nImage=docker.io/nginxinc/nginx-unprivileged:1.29.3-alpine\nPull=never\n')
        first, second, third = self.image()
        with first, second, third, open(os.devnull, 'w') as log, self.assertRaises(SystemExit) as refused:
            r.component_mcp_edge(log)
        self.assertIn('Pull=never exactly once', str(refused.exception))
        self.assertFalse(any(c[0] == 'bash' for c in self.commands))
        unit.write_text(f"[Container]\nContainerName=woow-mcp-edge\nImage={EDGE['image']}\n")  # pinned, but may pull
        first, second, third = self.image()
        with first, second, third, open(os.devnull, 'w') as log, self.assertRaises(SystemExit):
            r.component_mcp_edge(log)
        unit.write_text(f"[Container]\nContainerName=woow-mcp-edge\nImage={EDGE['image']}\nPull=never\n")
        self.commands.clear()
        first, second, third = self.image()
        with first, second, third, open(os.devnull, 'w') as log:
            state = r.component_mcp_edge(log)
        self.assertEqual(state, {'state': 'running', 'containers': ['woow-mcp-edge']})
        self.assertEqual([c for c in self.commands if c[0] == 'bash'],
                         [['bash', str(r.SOURCES / 'Woow_podman_mcp_edge/scripts/install.sh'), '--yes']])

    def test_hc_watchdog_runs_its_installer_and_a_failure_stops_the_step(self):
        with patch.object(r.subprocess, 'run', side_effect=self.record), open(os.devnull, 'w') as log:
            self.assertEqual(r.component_hc_watchdog(log)['units'], ['podman-hc-watchdog.timer', 'podman-hc-watchdog.path'])
        self.assertEqual(self.commands, [['bash', str(r.SOURCES / 'Woow_podman_hc_watchdog/scripts/install.sh'), '--yes']])
        with patch.object(r.subprocess, 'run', return_value=subprocess.CompletedProcess([], 3)), \
                open(os.devnull, 'w') as log, self.assertRaises(SystemExit) as failed:
            r.component_hc_watchdog(log)
        self.assertIn('component hc-watchdog failed (exit 3)', str(failed.exception))

    def headscale_render(self, text):
        def run(args, **kwargs):
            args = [str(a) for a in args]
            self.commands.append(args)
            if args[:3] == ['podman', 'image', 'inspect']:
                return subprocess.CompletedProcess(args, 0, 'sha256:' + NGROK['image_id'] + '\n', '')
            if args[1] == str(r.HEADSCALE_NGROK_RENDER):
                out = Path(args[4]) / 'out'
                out.mkdir(parents=True)
                (out / 'headscale-ngrok.container').write_text(text)
            return subprocess.CompletedProcess(args, 0, '', '')
        return run

    def test_headscale_ngrok_is_rendered_by_the_package_and_installed_gated(self):
        settings = r.SOURCES / 'Woow_podman_vpn_headscale_package/config/headscale.env.example'
        settings.parent.mkdir(parents=True)
        settings.write_text('HEADSCALE_NGROK_ENABLED=false\n')
        unpinned = '[Container]\nContainerName=headscale-ngrok\nImage=docker.io/ngrok/ngrok:3.39.11-alpine\n'
        home = Path(self.tmp.name) / 'fakehome'  # no Headscale settings of its own: the package's example renders
        with patch.object(r.Path, 'home', return_value=home), patch.object(r, 'image_exists', return_value=True), \
                patch.object(r, 'run', side_effect=self.record), \
                patch.object(r.subprocess, 'run', side_effect=self.headscale_render(unpinned)), \
                open(os.devnull, 'w') as log, self.assertRaises(SystemExit):
            r.component_headscale_ngrok(log)
        self.assertFalse((r.QDIR / 'headscale-ngrok.container').exists())
        pinned = (f"[Container]\nContainerName=headscale-ngrok\nImage={NGROK['image']}\nPull=never\n"
                  'Secret=headscale-ngrok-authtoken,type=env,target=NGROK_AUTHTOKEN\n')
        self.commands.clear()
        with patch.object(r.Path, 'home', return_value=home), patch.object(r, 'image_exists', return_value=True), \
                patch.object(r, 'run', side_effect=self.record), \
                patch.object(r.subprocess, 'run', side_effect=self.headscale_render(pinned)), open(os.devnull, 'w') as log:
            state = r.component_headscale_ngrok(log)
        self.assertEqual(state['state'], 'account-gated')
        self.assertEqual(state['gates'], ['headscale-ngrok'])
        self.assertEqual((r.QDIR / 'headscale-ngrok.container').read_text(), pinned)
        render = next(c for c in self.commands if c[:2] == ['bash', str(r.HEADSCALE_NGROK_RENDER)])
        # without Headscale's own settings (CI) the package's example settings render it
        self.assertEqual(render[2:4], [str(r.SOURCES / 'Woow_podman_vpn_headscale_package'), str(settings)])
        self.assertTrue((r.USER_UNITS / 'headscale-ngrok.service.d' / r.imagelib.ACCOUNT_DROPIN).is_file())
        self.assertFalse(any(c[:3] == ['systemctl', '--user', 'start'] for c in self.commands))
        # the device's own Headscale settings win when Headscale is installed
        (home / '.config/headscale').mkdir(parents=True)
        (home / '.config/headscale/headscale.env').write_text('HEADSCALE_NGROK_ENABLED=false\n')
        self.commands.clear()
        with patch.object(r.Path, 'home', return_value=home), patch.object(r, 'image_exists', return_value=True), \
                patch.object(r, 'run', side_effect=self.record), \
                patch.object(r.subprocess, 'run', side_effect=self.headscale_render(pinned)), open(os.devnull, 'w') as log:
            r.component_headscale_ngrok(log)
        render = next(c for c in self.commands if c[:2] == ['bash', str(r.HEADSCALE_NGROK_RENDER)])
        self.assertEqual(render[3], str(home / '.config/headscale/headscale.env'))

    def test_the_apporo_tunnel_is_the_reviewed_overlay_on_the_locked_image_and_gated_without_a_token(self):
        # a folder left open by an earlier install: the step makes it private (whatever the umask or a default ACL)
        r.APPORO_TUNNEL_DIR.mkdir(parents=True)
        r.APPORO_TUNNEL_DIR.chmod(0o755)
        first, second, third = self.image(present=False)
        with first, second, third, open(os.devnull, 'w') as log:
            state = r.component_apporo_ingress(log, public_only=True)
        self.assertEqual(state['state'], 'account-gated')
        self.assertEqual(state['image'], 'not-in-this-build')
        self.assertEqual(state['per_device'], ['apporo-cockpit-pwa'])
        text = (r.QDIR / 'apporo-cockpit-tunnel.container').read_text()
        self.assertIsNone(r.pinned_unit_problem(text, 'apporo-cockpit-tunnel'))
        self.assertIn(f"Image={TUNNEL['image']}\n", text)
        self.assertIn('Exec=tunnel --no-autoupdate --metrics 127.0.0.1:20242 run --token-file /run/apporo-tunnel-token\n', text)
        self.assertIn('Volume=%h/.config/apporo-cockpit-tunnel/token:/run/apporo-tunnel-token:ro\n', text)
        self.assertNotRegex(text, r'(?m)^(Environment|Secret)=')  # no token, no account in the unit
        self.assertEqual(r.APPORO_TUNNEL_DIR.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(r.APPORO_TUNNEL_DIR.iterdir()), [])
        self.assertIn('apporo-tunnel.ready',
                      (r.USER_UNITS / 'apporo-cockpit-tunnel.service.d' / r.imagelib.ACCOUNT_DROPIN).read_text())
        # outside a CI scope the tunnel's locked image is required
        first, second, third = self.image(present=False)
        with first, second, third, open(os.devnull, 'w') as log, self.assertRaises(SystemExit):
            r.component_apporo_ingress(log)

    def test_an_apporo_overlay_without_exactly_one_image_placeholder_is_refused_before_anything_is_installed(self):
        reviewed = r.APPORO_TUNNEL_UNIT.read_text()
        self.assertEqual(reviewed.count('Image=@@IMAGE@@\n'), 1)
        overlay = Path(self.tmp.name) / 'apporo-cockpit-tunnel.container'
        for name, text in (('the image written in', reviewed.replace('Image=@@IMAGE@@', 'Image=' + TUNNEL['image'])),
                           ('two placeholders', reviewed.replace('Image=@@IMAGE@@', 'Image=@@IMAGE@@\nImage=@@IMAGE@@')),
                           ('no Image= line', reviewed.replace('Image=@@IMAGE@@\n', ''))):
            overlay.write_text(text)
            first, second, third = self.image()
            with self.subTest(name), patch.object(r, 'APPORO_TUNNEL_UNIT', overlay), first, second, third, \
                    open(os.devnull, 'w') as log, self.assertRaises(SystemExit) as refused:
                r.component_apporo_ingress(log)
            self.assertIn('the overlay must carry Image=@@IMAGE@@ once', str(refused.exception))
            self.assertFalse((r.QDIR / 'apporo-cockpit-tunnel.container').exists())
            self.assertFalse(r.APPORO_TUNNEL_DIR.exists())
            self.assertFalse((r.USER_UNITS / 'apporo-cockpit-tunnel.service.d').exists())

    def test_woowtechbot_only_with_its_image_with_the_overlay_and_the_installers_receipt(self):
        # a receipt folder and file left open by an earlier install: the step makes them private
        receipt = Path(self.tmp.name) / '.local/state/woow-quadlet/woowtechbot/verified-images' / BOT['image_id']
        receipt.parent.mkdir(parents=True)
        receipt.parent.chmod(0o755)
        receipt.write_text('old\n')
        receipt.chmod(0o644)
        repo = r.SOURCES / 'Woow_podman_woowtechbot'
        (repo / 'scripts').mkdir(parents=True)
        (repo / 'scripts/install.sh').write_text(WTB_INSTALL)
        (repo / 'scripts/common.sh').write_text('WTB_BASE_IMAGE=sha256:' + 'd' * 64 + '\n')
        (repo / 'VERSION').write_text('0.1.7-rc.31-2\n')
        first, second, third = self.image(present=False)
        with first, second, third, open(os.devnull, 'w') as log:
            self.assertEqual(r.component_woowtechbot(log), {'state': 'not-in-materials', 'internal_only': False})
        self.assertEqual(self.commands, [])
        self.assertEqual((repo / 'scripts/install.sh').read_text(), WTB_INSTALL)
        first, second, third = self.image()
        with first, second, third, patch.object(r, 'output', return_value='woow'), \
                patch.object(r.Path, 'home', return_value=Path(self.tmp.name)), open(os.devnull, 'w') as log:
            state = r.component_woowtechbot(log)
        self.assertEqual(state, {'state': 'running', 'containers': ['woowtechbot'], 'internal_only': True})
        script = (repo / 'scripts/install.sh').read_text()
        self.assertIn('podman image exists "$WTB_IMAGE" || wtb_pull_base\n', script)
        self.assertNotIn('\nwtb_pull_base\n', script)
        self.assertEqual(receipt.read_text().split('\n')[:4], ['wtb-antigravity-image-v1', BOT['image_id'],
                                                              '0.1.7-rc.31-2', 'sha256:' + 'd' * 64])
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        self.assertEqual(receipt.parent.stat().st_mode & 0o777, 0o700)
        runs = [c for c in self.commands if c[0] in ('bash', 'sudo')]
        self.assertEqual(runs, [['bash', str(repo / 'scripts/install.sh'), '--accept-defaults'],
                                ['sudo', 'bash', str(repo / 'scripts/cockpit-page.sh'), 'install', '--owner', 'woow']])

    def test_the_woowtechbot_receipt_needs_one_base_image_a_plain_version_and_a_content_id(self):
        repo = Path(self.tmp.name) / 'wtb'
        (repo / 'scripts').mkdir(parents=True)
        base = 'WTB_BASE_IMAGE=sha256:' + 'd' * 64 + '\n'
        folder = Path(self.tmp.name) / '.local/state/woow-quadlet/woowtechbot/verified-images'
        cases = {'no base image': ('BASE=x\n', '0.1.7-rc.31-2\n', BOT['image_id']),
                 'two base images': (base + base, '0.1.7-rc.31-2\n', BOT['image_id']),
                 'a base image by tag': ('WTB_BASE_IMAGE=docker.io/library/node:22\n', '0.1.7-rc.31-2\n', BOT['image_id']),
                 'a version with a space': (base, '0.1.7 rc\n', BOT['image_id']),
                 'a version with a slash': (base, '../0.1.7\n', BOT['image_id']),
                 'no content ID': (base, '0.1.7-rc.31-2\n', 'woowtechbot:latest')}
        for name, (common, version, ident) in cases.items():
            (repo / 'scripts/common.sh').write_text(common)
            (repo / 'VERSION').write_text(version)
            with self.subTest(name), patch.object(r.Path, 'home', return_value=Path(self.tmp.name)), \
                    self.assertRaises(SystemExit) as refused:
                r.woowtechbot_receipt(repo, ident)
            self.assertIn('does not name its base image and version', str(refused.exception))
            self.assertFalse(folder.exists())
        (repo / 'scripts/common.sh').write_text(base)
        (repo / 'VERSION').write_text('0.1.7-rc.31-2\n')
        with patch.object(r.Path, 'home', return_value=Path(self.tmp.name)):
            receipt = r.woowtechbot_receipt(repo, BOT['image_id'])
        self.assertEqual(receipt, folder / BOT['image_id'])

    def test_a_failing_woowtechbot_cockpit_page_stops_the_step_and_records_nothing(self):
        repo = r.SOURCES / 'Woow_podman_woowtechbot'
        (repo / 'scripts').mkdir(parents=True)
        (repo / 'scripts/install.sh').write_text(WTB_INSTALL)
        (repo / 'scripts/common.sh').write_text('WTB_BASE_IMAGE=sha256:' + 'd' * 64 + '\n')
        (repo / 'VERSION').write_text('0.1.7-rc.31-2\n')

        def run(args, **kwargs):
            args = [str(a) for a in args]
            self.commands.append(args)
            if args[:3] == ['podman', 'image', 'inspect']:
                return subprocess.CompletedProcess(args, 0, 'sha256:' + BOT['image_id'] + '\n', '')
            return subprocess.CompletedProcess(args, 4 if args[0] == 'sudo' else 0, '', '')
        with patch.object(r, 'image_exists', return_value=True), patch.object(r.subprocess, 'run', side_effect=run), \
                patch.object(r, 'output', return_value='woow'), patch.object(r, 'patch_images'), \
                patch.object(r.Path, 'home', return_value=Path(self.tmp.name)), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as failed:
            r.install_components(['woowtechbot'])
        self.assertIn('component woowtechbot: the Cockpit page failed (exit 4)', str(failed.exception))
        self.assertEqual([c[:2] for c in self.commands if c[0] in ('bash', 'sudo')], [['bash', str(repo / 'scripts/install.sh')],
                                                                                    ['sudo', 'bash']])
        self.assertEqual(r.components_record(), {})  # the step records nothing, so no INTERNAL-ONLY mark either

    def test_the_woowtechbot_overlay_refuses_a_source_it_does_not_fit_and_applies_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'scripts').mkdir()
            script = Path(tmp) / 'scripts/install.sh'
            script.write_text('wtb_pull_base\nimage_rebuilt=0\n')
            with self.assertRaises(SystemExit):
                r.patch_woowtechbot(tmp)
            script.write_text(WTB_INSTALL)
            self.assertTrue(r.patch_woowtechbot(tmp))
            once = script.read_text()
            self.assertFalse(r.patch_woowtechbot(tmp))
            self.assertEqual(script.read_text(), once)
            syntax = subprocess.run(['bash', '-n', str(script)], capture_output=True, text=True)
            self.assertEqual(syntax.returncode, 0, syntax.stderr)


class Steps(Home):
    def test_the_step_patches_the_units_first_and_records_each_component(self):
        calls = []
        installers = {name: (lambda log, public_only, _n=name: calls.append((_n, public_only)) or {'state': 'enabled'})
                      for name in r.COMPONENTS}
        installers['woowtechbot'] = lambda log, public_only: calls.append(('woowtechbot', public_only)) or \
            {'state': 'running', 'internal_only': True}
        with patch.object(r, 'patch_images', side_effect=lambda: calls.append('patch_images')), \
                patch.dict(r.COMPONENT_INSTALLERS, installers), contextlib.redirect_stdout(io.StringIO()) as out:
            r.install_components(['hc-watchdog', 'woowtechbot'], public_only=True)
        self.assertEqual(calls, ['patch_images', ('hc-watchdog', True), ('woowtechbot', True)])
        self.assertEqual(r.components_record(), {'hc-watchdog': {'state': 'enabled'},
                                                 'woowtechbot': {'state': 'running', 'internal_only': True}})
        self.assertIn('component woowtechbot: running (INTERNAL-ONLY)', out.getvalue())
        calls.clear()
        with patch.object(r, 'patch_images'), patch.dict(r.COMPONENT_INSTALLERS, installers), \
                contextlib.redirect_stdout(io.StringIO()):
            r.install_components()
        self.assertEqual([c[0] for c in calls], list(r.COMPONENTS))


class Verify(Home):
    def test_gated_per_device_and_left_out_components_are_reported_plainly(self):
        record = {'headscale-ngrok': {'state': 'account-gated'}, 'apporo-ingress': {'state': 'account-gated'},
                  'woowtechbot': {'state': 'not-in-materials'}}
        absent = r.component_absence('headscale-ngrok', record)
        self.assertEqual(absent['status'], 'account-gated')
        self.assertIn('headscale-ngrok.ready', absent['detail'])
        self.assertEqual(r.component_absence('apporo-cockpit-pwa', record)['status'], 'per-device')
        self.assertEqual(r.component_absence('woowtechbot', record)['status'], 'not-in-materials')
        self.assertIsNone(r.component_absence('woow-mcp-edge', record))
        self.assertIsNone(r.component_absence('homeassistant', record))
        # with its account set up, a gated container must run like any other
        r.ACCOUNT_MARKERS.mkdir(parents=True)
        (r.ACCOUNT_MARKERS / 'headscale-ngrok.ready').write_text('')
        self.assertIsNone(r.component_absence('headscale-ngrok', record))
        # a component the step never recorded is never excused
        self.assertIsNone(r.component_absence('woowtechbot', {}))
        self.assertIsNone(r.component_absence('apporo-cockpit-pwa', {}))
        for c, passes in (({'status': 'account-gated'}, True), ({'status': 'missing'}, False),
                          ({'running': True, 'image_matches': True, 'health': 'healthy'}, True),
                          ({'running': True, 'image_matches': True, 'health': 'unhealthy'}, False),
                          ({'running': True, 'image_matches': False, 'health': 'healthy'}, False)):
            self.assertEqual(r.container_passes(c), passes, c)

    def test_a_component_installed_without_its_image_passes_only_on_a_ci_scoped_device(self):
        record = {name: {'state': 'running'} for name in r.COMPONENTS}
        record['woowtechbot'] = {'state': 'not-in-materials', 'internal_only': False}
        record['apporo-ingress'] = {'state': 'account-gated', 'image': 'not-in-this-build'}
        image = Path(self.tmp.name) / 'image.json'
        image.write_text(json.dumps({'release': r.RELEASE}))  # a shippable image: no CI scope
        for files in ((Path(self.tmp.name) / 'build-machine.json', image), (image.parent / 'none', image.parent / 'none2')):
            with self.subTest(image_json=files[1].name), patch.object(r, 'IMAGE_BUILD_FILES', files), \
                    patch.object(r, 'unit_active', return_value=True):
                self.assertIsNone(r.device_ci_scope())
                absent = r.component_absence('apporo-cockpit-tunnel', record)
                self.assertEqual(absent['status'], 'image-not-in-this-build')
                self.assertIn('--public-images-only is for CI-scoped images only', absent['detail'])
                self.assertFalse(r.container_passes(absent))
                status = r.components_status(record)
                self.assertFalse(status['passed'])
                self.assertFalse(status['components']['apporo-ingress']['passed'])
                self.assertIn('installed without its locked image', status['components']['apporo-ingress']['problem'])
        image.write_text(json.dumps({'release': r.RELEASE, 'ci_scope': 'stage2'}))
        with patch.object(r, 'IMAGE_BUILD_FILES', (Path(self.tmp.name) / 'build-machine.json', image)), \
                patch.object(r, 'unit_active', return_value=True):
            self.assertEqual(r.device_ci_scope(), 'stage2')
            absent = r.component_absence('apporo-cockpit-tunnel', record)
            self.assertEqual(absent['status'], 'account-gated')
            self.assertIn('its locked image is private material, not in this CI-scoped image', absent['detail'])
            self.assertTrue(r.container_passes(absent))
            status = r.components_status(record)
            self.assertTrue(status['passed'])
            # visible in verify's output: which component the CI scope installed without its image, and why
            self.assertEqual(status['components']['apporo-ingress']['image'],
                             'not-in-this-build: installed with --public-images-only (CI scope stage2); its locked '
                             'image is private material, not in this image')
            self.assertNotIn('image', status['components']['mcp-edge'])
        for text in ('not json', json.dumps(['ci_scope']), json.dumps({'ci_scope': ''}), json.dumps({'ci_scope': 7})):
            image.write_text(text)
            with self.subTest(text=text):
                self.assertIsNone(r.device_ci_scope(image))

    def test_every_component_must_be_recorded_and_the_watchdog_units_active(self):
        everything = {name: {'state': 'running'} for name in r.COMPONENTS}
        everything['woowtechbot'] = {'state': 'not-in-materials', 'internal_only': False}
        with patch.object(r, 'unit_active', return_value=True):
            status = r.components_status(everything)
        self.assertTrue(status['passed'])
        self.assertEqual(status['internal_only'], [])
        self.assertEqual(status['components']['hc-watchdog']['units'],
                         {'podman-hc-watchdog.timer': True, 'podman-hc-watchdog.path': True})
        with patch.object(r, 'unit_active', side_effect=lambda unit, user=False: unit.endswith('.timer')):
            self.assertFalse(r.components_status(everything)['passed'])
        with patch.object(r, 'unit_active', return_value=True):
            missing = r.components_status({k: v for k, v in everything.items() if k != 'mcp-edge'})
            self.assertFalse(missing['passed'])
            self.assertEqual(missing['components']['mcp-edge']['state'], 'not-installed')
            marked = r.components_status(dict(everything, woowtechbot={'state': 'running', 'internal_only': True}))
        self.assertEqual(marked['internal_only'], ['woowtechbot'])
        # verify checks the components the lock pins: a lock without them (an older release) asks for none
        self.assertEqual(r.lock_components(), list(r.COMPONENTS))
        older = json.loads((DIST / 'releases/2026.11.15-rc1/lock.json').read_text())
        self.assertNotIn('mcp-edge', r.lock_components(older))
        with patch.object(r, 'LOCK', older), patch.object(r, 'unit_active', return_value=False):
            self.assertTrue(r.components_status({})['passed'])



class McpInstall(Home):
    """woow-release.py mcp: headscale-mcp-admin gets an origin of its own port on every install (its installer refuses
    a local origin on another port, and an existing settings file keeps its origin unless --origin replaces it)."""

    def install(self, env_text=None):
        env = self.home / r.HEADSCALE_MCP_ENV
        if env_text is not None:
            env.parent.mkdir(parents=True)
            env.write_text(env_text)
        checkouts = {product: ('a' * 40, self.home / 'mcp') for product, _port in r.MCP_PRODUCTS}

        def run(args, **kwargs):
            self.commands.append([str(a) for a in args])
            return subprocess.CompletedProcess(args, 0, '', '')
        self.commands = []
        with patch.object(r, 'mcp_checkouts', return_value=checkouts), patch.object(r.subprocess, 'run', side_effect=run), \
                patch.object(r.Path, 'home', return_value=self.home):
            r.mcp()
        installs = {c[2]: c[3:] for c in self.commands if c[:2] == ['bash', str(self.home / 'mcp/products/deploy/manage.sh')]}
        self.assertEqual(sorted(installs), sorted(p for p, _ in r.MCP_PRODUCTS))
        return installs

    def test_the_headscale_origin_follows_the_port_with_and_without_earlier_settings(self):
        port = dict(r.MCP_PRODUCTS)['headscale']
        local = f'http://127.0.0.1:{port}'
        cases = {'no settings file yet': (None, local),
                 'settings of an install on 18509': ('MCP_ADMIN_PORT=18509\nHEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509\n', local),
                 'settings naming localhost': ('HEADSCALE_MCP_ALLOWED_ORIGINS=http://localhost:18509/\n', local),
                 'settings without an origin': ('MCP_ADMIN_PORT=18509\n', local),
                 # the installer's validator refuses a mixed list: HTTPS origins only with secure cookies
                 'a mixed list with secure cookies keeps only HTTPS': (
                     'HEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509,https://mcp.example.com\n'
                     'HEADSCALE_MCP_SECURE_COOKIE=true\n', 'https://mcp.example.com'),
                 'a mixed list without secure cookies keeps only the local one': (
                     'HEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509,https://mcp.example.com\n'
                     'HEADSCALE_MCP_SECURE_COOKIE=false\n', local),
                 'a reverse-proxy origin with secure cookies': (
                     'HEADSCALE_MCP_ALLOWED_ORIGINS="https://mcp.example.com,https://b.example.com"\n'
                     'HEADSCALE_MCP_SECURE_COOKIE=true\n', 'https://mcp.example.com,https://b.example.com'),
                 'a reverse-proxy origin without a cookie setting': ('HEADSCALE_MCP_ALLOWED_ORIGINS=https://mcp.example.com\n', local),
                 'secure cookies without an HTTPS origin': (
                     'HEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509\nHEADSCALE_MCP_SECURE_COOKIE=true\n', local)}
        for name, (env_text, expected) in cases.items():
            with self.subTest(name):
                self.setUp()
                args = self.install(env_text)['headscale']
                self.assertEqual(args[:4], ['install', '--skip-release-signature', '--port', str(port)])
                self.assertEqual(args[4:], ['--origin', expected])
                schemes = {origin.split(':', 1)[0] for origin in expected.split(',')}
                self.assertEqual(len(schemes), 1, 'never a mixed list of HTTPS and HTTP origins')
                if schemes == {'http'}:
                    self.assertEqual(expected, local, 'a local origin must name the port the admin listens on')
        # no other product takes an origin
        installs = self.install()
        for product, port in r.MCP_PRODUCTS:
            if product != 'headscale':
                self.assertEqual(installs[product], ['install', '--skip-release-signature', '--port', str(port)])


if __name__ == '__main__':
    unittest.main()
