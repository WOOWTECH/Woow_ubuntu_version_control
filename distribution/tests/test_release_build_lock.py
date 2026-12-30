"""The release installer builds from the 2026.12.30-rc1 lock: plans, MCP builds, native CLIs; the EMQX backport of 2026.12.27-rc1."""
import argparse
import contextlib
import hashlib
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
FIXTURES = Path(__file__).resolve().parent / 'fixtures'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r = load('release_build_lock', DIST / 'installer/woow-release.py')
PROVENANCE = json.loads((DIST / 'releases' / r.RELEASE / 'provenance.json').read_text())
# The EMQX backport is recorded in 2026.12.27-rc1 only: 2026.12.29-rc1 and 2026.12.30-rc1 lock 6daacec498ca, which carries the line.
RC1_LOCK = json.loads((DIST / 'releases/2026.12.27-rc1/lock.json').read_text())
RC1_PROVENANCE = json.loads((DIST / 'releases/2026.12.27-rc1/provenance.json').read_text())


def git_blob(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def material_for(release):
    """The committed brand material lock bound to RELEASE, or None."""
    found = [p for p in sorted((DIST / 'brand-materials').glob('*.json'))
             if json.loads(p.read_text())['base_release'] == release]
    return found[-1] if found else None


class ReleaseSelection(unittest.TestCase):
    def test_the_installer_and_both_brand_profiles_use_the_new_lock(self):
        self.assertEqual(r.RELEASE, '2026.12.30-rc1')
        material = json.loads((DIST / 'brand-materials/2026.12.30-rc1-dual-brand.json').read_text())
        self.assertEqual(material['base_release'], r.RELEASE)
        for brand in r.brands.BRANDS:
            self.assertEqual(r.brands.profile(brand)['material_lock'], '2026.12.30-rc1-dual-brand.json')

    def test_every_committed_lock_plans_for_both_brands_without_commands(self):
        real_run = subprocess.run

        def read_only(args, **kwargs):  # only the committed-lock check of brand_profile may run
            self.assertEqual(args[:4], ['git', '-C', str(DIST.parent), 'show'])
            return real_run(args, **kwargs)

        self.assertEqual(r.RELEASES, sorted(p.parent.name for p in (DIST / 'releases').glob('*/lock.json')))
        self.assertIn(r.RELEASE, r.RELEASES)
        self.assertGreater(len(r.RELEASES), 1)
        for release in r.RELEASES:
            lock = json.loads((DIST / 'releases' / release / 'lock.json').read_text())
            material = material_for(release)
            for brand in r.brands.BRANDS:
                argv = ['woow-release.py', 'plan', '--release', release, '--brand', brand]
                if material is not None:
                    argv += ['--brand-lock', str(material)]
                with self.subTest(release=release, brand=brand), tempfile.TemporaryDirectory() as tmp, \
                        patch.object(r, 'STATE', Path(tmp) / 'state' / r.RELEASE), \
                        patch.object(r.subprocess, 'run', side_effect=read_only), \
                        patch('sys.argv', argv), contextlib.redirect_stdout(io.StringIO()) as out:
                    r.main()
                    plan = json.loads(out.getvalue())
                    self.assertFalse((Path(tmp) / 'state').exists())
                self.assertEqual(plan['release'], release)
                self.assertEqual(plan['containers'], len(lock['containers']))
                self.assertEqual(plan['pending_authorizations'], lock['external_authorizations'])
                self.assertEqual(plan['branding']['brand'], brand)
                self.assertEqual(plan['branding']['ready'], material is not None or brand == 'woowtech')

    def test_another_release_is_for_plan_only(self):
        other = next(name for name in r.RELEASES if name != r.RELEASE)
        material = material_for(other)  # a valid selection: only the plan-only rule may refuse
        for action in ('apply', 'verify', 'cockpit', 'images'):
            argv = ['woow-release.py', action, '--release', other, '--brand', 'woowtech', '--brand-lock', str(material)]
            with self.subTest(action=action), tempfile.TemporaryDirectory() as tmp, patch('sys.argv', argv), \
                    patch.object(r, 'STATE', Path(tmp) / 'state'), patch.object(r, 'run') as command, \
                    patch.object(r, 'device_address') as address, patch.object(r, 'preflight') as checks, \
                    patch.object(r, 'output') as query, contextlib.redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(SystemExit):
                r.main()
            self.assertIn('--release is for plan only', err.getvalue())
            for mock in (command, address, checks, query):
                mock.assert_not_called()

    def test_helper_scripts_take_the_release_from_the_installer(self):
        for path in sorted((DIST / 'installer').glob('*.py')):
            with self.subTest(script=path.name):
                self.assertNotIn('2026.11.15-rc1', path.read_text())
        for name in ('app-smoke.py', 'backup-catalog.py', 'bootstrap-ha.py', 'bootstrap-n8n.py', 'local-links.py',
                     'queue-smoke.py'):
            with self.subTest(script=name):
                self.assertEqual(load('helper_' + name.replace('-', '_'), DIST / 'installer' / name).STATE, r.STATE)
        self.assertEqual(load('helper_ingress', DIST / 'installer/parallel-ingress.py').RELEASE, r.RELEASE)


class McpBuilds(unittest.TestCase):
    def test_each_admin_is_installed_from_the_commit_its_image_was_built_from(self):
        checkouts = r.mcp_checkouts()
        shared = r.LOCK['sources'][r.MCP_REPO]
        self.assertEqual(set(checkouts), {product for product, _ in r.MCP_PRODUCTS})
        for product, (commit, path) in checkouts.items():
            with self.subTest(product=product):
                label = r.LOCK['mcp_provenance'][product + '-mcp-admin']['org.opencontainers.image.revision']
                self.assertEqual(commit, label)
                expected = r.MCP_REPO if commit == shared else r.MCP_REPO + '-' + commit[:12]
                self.assertEqual(path, r.SOURCES / expected)
        self.assertEqual(checkouts['odoo'][0], 'b17fa3d7e4b4695bc72a2303e959de62b1142411')
        self.assertEqual(checkouts['odoo'][1].name, 'Woow_podman__mcp_server-b17fa3d7e4b4')
        self.assertEqual({c for c, _ in checkouts.values()} - {shared}, {checkouts['odoo'][0]})
        # sources, modes and verification cover the extra checkout too
        trees = r.source_trees()
        self.assertEqual(len(trees), len(r.LOCK['sources']) + 1)
        self.assertIn((r.MCP_REPO, checkouts['odoo'][0], checkouts['odoo'][1]), trees)
        self.assertEqual(sorted(PROVENANCE['mcp_builds'], key=lambda b: b['commit'])[0]['commit'][:7], 'a63ba85')

    def test_admin_without_a_label_uses_the_shared_checkout_and_bad_labels_stop(self):
        lock = {'sources': {r.MCP_REPO: 'a' * 40}, 'mcp_provenance': {'odoo-mcp-admin': {}}}
        self.assertEqual({c for c, _ in r.mcp_checkouts(lock).values()}, {'a' * 40})
        self.assertEqual(r.mcp_checkouts({'sources': {}}), {})
        bad = {'sources': {r.MCP_REPO: 'a' * 40},
               'mcp_provenance': {'odoo-mcp-admin': {'org.opencontainers.image.revision': 'b17fa3d'}}}
        with self.assertRaises(SystemExit):
            r.mcp_checkouts(bad)


class NativeClis(unittest.TestCase):
    def test_release_pins_are_claude_code_2_1_346_and_codex_0_177_4(self):
        self.assertEqual({name: pin['version'] for name, pin in r.NATIVE_CLIS.items()},
                         {'claude': '2.1.346', 'codex': '0.177.4'})
        expected = r.native_expectations('PIN_NODE_VERSION=22.23.4\nPIN_CLAUDE_VERSION=2.1.296\nPIN_CODEX_VERSION=0.162.1\n')
        self.assertEqual(expected, {'node': '22.23.4', 'claude': '2.1.346', 'codex': '0.177.4',
                                    'pi': r.LOCK['native_pi_version']})
        self.assertEqual(r.native_expectations('PIN_NODE_VERSION=1\nPIN_CLAUDE_VERSION=2\nPIN_CODEX_VERSION=3\n',
                                               pins_override={})['claude'], '2')

    def test_committed_lockfiles_are_the_recorded_ones_and_pin_only_the_public_registry(self):
        release = DIST / 'releases' / r.RELEASE
        for name, pin in r.NATIVE_CLIS.items():
            with self.subTest(cli=name):
                for key in ('package_json', 'package_lock'):
                    self.assertEqual(hashlib.sha256((release / pin[key]['path']).read_bytes()).hexdigest(), pin[key]['sha256'])
                manifest = json.loads((release / pin['package_json']['path']).read_text())
                self.assertEqual(manifest, {'dependencies': {pin['package']: pin['version']}})
                lock = json.loads((release / pin['package_lock']['path']).read_text())
                main = lock['packages']['node_modules/' + pin['package']]
                self.assertEqual((main['version'], main['integrity']), (pin['version'], pin['integrity']))
                platform = lock['packages']['node_modules/' + pin['platform_package']['name']]
                self.assertEqual((platform['version'], platform['integrity']),
                                 (pin['platform_package']['version'], pin['platform_package']['integrity']))
                for path, package in lock['packages'].items():
                    if path:
                        self.assertTrue(package['resolved'].startswith('https://registry.npmjs.org/'), path)
                        self.assertRegex(package['integrity'], r'^sha512-[A-Za-z0-9+/]{86}==$')

    def fake_npm(self, version, musl=True, binary_version=None, needs_native_node=False):
        def command(args, **kwargs):
            args = [str(a) for a in args]
            self.calls.append(args)
            prefix = Path(args[args.index('--prefix') + 1])
            for name, pin in r.NATIVE_CLIS.items():
                if prefix.name == name:
                    package = prefix / 'node_modules' / pin['package']
                    package.mkdir(parents=True)
                    (package / 'package.json').write_text(json.dumps({'version': version}))
                    binary = prefix / 'node_modules/.bin' / pin['bin']
                    binary.parent.mkdir(parents=True)
                    answer = 'echo "' + (binary_version or version) + ' (fake)"'
                    if needs_native_node:  # like '#!/usr/bin/env node': only works with the native node first on PATH
                        node = Path(args[0]).parent
                        answer = ('case "$PATH" in "' + str(node) + ':"*) ' + answer + ';; '
                                  '*) echo "env: node: No such file or directory" >&2; exit 127;; esac')
                    binary.write_text('#!/bin/sh\n' + answer + '\n')
                    binary.chmod(0o755)
                    if musl:
                        (prefix / 'node_modules/@scope/pkg-linux-x64-musl').mkdir(parents=True)
            return subprocess.CompletedProcess(args, 0)
        return command

    def test_npm_ci_installs_each_cli_from_its_committed_lockfile(self):
        for name, pin in r.NATIVE_CLIS.items():
            with self.subTest(cli=name), tempfile.TemporaryDirectory() as tmp:
                root, log = Path(tmp) / 'pi-agent', io.StringIO()
                self.calls = []
                with patch.object(r, 'run', side_effect=self.fake_npm(pin['version'])):
                    r.install_native_clis(log, {name: pin}, root)
                prefix = root / pin['prefix']
                self.assertEqual(self.calls, [[str(root / 'node/bin/node'), str(root / 'node/bin/npm'), 'ci', '--prefix',
                                               str(prefix), '--no-audit', '--no-fund']])
                release = DIST / 'releases' / r.RELEASE
                self.assertEqual((prefix / 'package-lock.json').read_bytes(), (release / pin['package_lock']['path']).read_bytes())
                self.assertEqual((prefix / 'package.json').read_bytes(), (release / pin['package_json']['path']).read_bytes())
                self.assertFalse((prefix / 'node_modules/@scope/pkg-linux-x64-musl').exists())
                self.assertIn(f'{name} {pin["version"]} installed', log.getvalue())

    def test_the_installed_cli_is_asked_for_its_version_with_the_native_node_first_on_path(self):
        # codex starts with '#!/usr/bin/env node'; the system may have no node at all (or an older one)
        for name, pin in r.NATIVE_CLIS.items():
            with self.subTest(cli=name), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(os.environ, {'PATH': '/usr/bin:/bin'}):
                root, log = Path(tmp) / 'pi-agent', io.StringIO()
                self.calls = []
                with patch.object(r, 'run', side_effect=self.fake_npm(pin['version'], needs_native_node=True)):
                    r.install_native_clis(log, {name: pin}, root)
                self.assertIn(f'{name} {pin["version"]} installed', log.getvalue())

    def test_a_changed_lockfile_or_a_wrong_result_stops_the_native_step(self):
        name, pin = next(iter(sorted(r.NATIVE_CLIS.items())))
        cases = {'file differs from provenance': dict(pin, package_lock=dict(pin['package_lock'], sha256='0' * 64)),
                 'lockfile pins another version': dict(pin, version='9.9.9'),
                 'lockfile pins another tarball': dict(pin, integrity='sha512-' + 'A' * 86 + '==')}
        for case, changed in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, patch.object(r, 'run') as command, \
                    self.assertRaises(SystemExit):
                r.install_native_clis(io.StringIO(), {name: changed}, Path(tmp))
            command.assert_not_called()
        # after npm ci both the installed package and the command must report the release version
        for case, fake in {'both wrong': self.fake_npm('1.0.0'),
                           'package wrong': self.fake_npm('1.0.0', binary_version=pin['version']),
                           'command wrong': self.fake_npm(pin['version'], binary_version='1.0.0')}.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit):
                self.calls = []
                with patch.object(r, 'run', side_effect=fake):
                    r.install_native_clis(io.StringIO(), {name: pin}, Path(tmp))

    def test_native_runs_the_release_clis_right_after_the_pinned_installer(self):
        order = []
        with tempfile.TemporaryDirectory() as tmp:
            state, home = Path(tmp) / 'state', Path(tmp) / 'home'
            asset = r.LOCK['native_assets']['piweb']
            cached = state / 'assets' / asset['url'].rsplit('/', 1)[-1]
            cached.parent.mkdir(parents=True)
            cached.write_text('artifact')

            def installer(args, **kwargs):
                order.append('install.sh')
                return subprocess.CompletedProcess(args, 0)

            with patch.object(r, 'STATE', state), patch.object(r, 'SOURCES', state / 'sources'), \
                    patch.object(r.Path, 'home', return_value=home), patch.object(r, 'digest', return_value=asset['sha256']), \
                    patch.object(r.subprocess, 'run', side_effect=installer), \
                    patch.object(r, 'install_native_clis', side_effect=lambda log: order.append('clis')), \
                    patch.object(r, 'run', side_effect=lambda args, **kw: order.append(Path(str(args[1])).name if
                                                                                       str(args[0]) == 'python3' else ' '.join(map(str, args)))):
                r.native()
        self.assertEqual(order[:3], ['install.sh', 'clis', 'patch-native-startup.py'])

    def test_pi_web_password_file_exists_before_the_pinned_installer_starts_pi_web(self):
        # VM end-to-end run: on a flashed device the release drop-in names ~/.config/woow-release/piweb.env
        # as pi-web's EnvironmentFile while seal.py removed the build's file; the pinned installer started
        # pi-web.service before this step wrote the file, so it failed three times and hit its start limit.
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            state, home = Path(tmp) / 'state', Path(tmp) / 'home'
            asset = r.LOCK['native_assets']['piweb']
            cached = state / 'assets' / asset['url'].rsplit('/', 1)[-1]
            cached.parent.mkdir(parents=True)
            cached.write_text('artifact')
            envfile = home / '.config/woow-release/piweb.env'

            def installer(args, **kwargs):
                seen['env_at_install'] = envfile.read_text() if envfile.is_file() else None
                seen['mode'] = envfile.stat().st_mode & 0o777 if envfile.is_file() else None
                return subprocess.CompletedProcess(args, 0)

            with patch.object(r, 'STATE', state), patch.object(r, 'SOURCES', state / 'sources'), \
                    patch.object(r.Path, 'home', return_value=home), patch.object(r, 'digest', return_value=asset['sha256']), \
                    patch.object(r.subprocess, 'run', side_effect=installer), \
                    patch.object(r, 'install_native_clis', side_effect=lambda log: None), \
                    patch.object(r, 'run', side_effect=lambda args, **kw: None):
                r.native()
                password = (state / 'piweb-password').read_text()
                self.assertEqual(seen['env_at_install'], 'PI_WEB_PASSWORD=' + password + '\n')
                self.assertEqual(seen['mode'], 0o600)
                self.assertEqual(envfile.read_text(), 'PI_WEB_PASSWORD=' + password + '\n')
                r_auth = home / '.config/systemd/user/pi-web.service.d/release-auth.conf'
                self.assertIn('EnvironmentFile=%h/.config/woow-release/piweb.env', r_auth.read_text())
                # a second run keeps the device's password
                r.native()
                self.assertEqual((state / 'piweb-password').read_text(), password)

    def test_startup_overlay_only_for_the_reviewed_plugin_and_accepts_the_upstream_default(self):
        script = DIST / 'installer/patch-native-startup.py'
        old = 'const result = await run(command, args, { env, timeoutMs: 5_000 });'
        upstream = 'const result = await run(command, args, { env, timeoutMs: probeTimeoutMs(env) });'
        thirty = 'export const PROBE_TIMEOUT_MS = 30_000;\n'
        cases = {'0.3.31': (old, '', 'release-overlay'),
                 '0.3.51-antigravity.0': (upstream, thirty, 'upstream-default'),
                 '0.3.52': (upstream, 'export const PROBE_TIMEOUT_MS = 5_000;\n', None),
                 # the same two lines in a plugin nobody reviewed are refused too
                 '0.3.53': (upstream, thirty, None),
                 '0.3.51': (upstream, thirty, None),
                 '0.4.0': (old, '', None)}
        # the reviewed version is the plugin the release's native installer pins
        self.assertEqual(PROVENANCE['native']['pi_omnigent_plugin'], '0.3.51-antigravity.0')
        for version, (probe, common, source) in cases.items():
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                plugin = home / '.local/share/pi-agent/plugins/pi-omnigent-plugin'
                (plugin / 'src').mkdir(parents=True)
                (plugin / 'package.json').write_text(json.dumps({'version': version}))
                (plugin / 'src/installer.mjs').write_text('a\n' + probe + '\nb\n')
                (plugin / 'src/common.mjs').write_text(common)
                state = home / '.local/state/woow-release' / r.RELEASE
                state.mkdir(parents=True)
                module = load('startup_' + version.replace('.', '_').replace('-', '_'), script)
                with patch.object(module.Path, 'home', return_value=home), contextlib.redirect_stdout(io.StringIO()):
                    if source is None:
                        with self.assertRaises(SystemExit):
                            module.main()
                        self.assertFalse((state / 'native-startup-overlay.json').exists())
                        continue
                    module.main()
                report = json.loads((state / 'native-startup-overlay.json').read_text())
                self.assertEqual((report['source'], report['probe_timeout_ms']), (source, 30000))
                text = (plugin / 'src/installer.mjs').read_text()
                self.assertEqual(report['installed_sha256'], hashlib.sha256(text.encode()).hexdigest())
                self.assertEqual(module.NEW in text, version == '0.3.31')


class EmqxBackport(unittest.TestCase):
    def setUp(self):
        self.backport = next(b for b in RC1_PROVENANCE['backports'] if b['repo'] == 'Woow_podman_emqx')
        self.locked = (FIXTURES / 'emqx-unit-937ab4b.container').read_bytes()
        self.upstream = (FIXTURES / 'emqx-unit-a0f1eac.container').read_bytes()

    def test_the_backport_is_recorded_with_its_source_commit(self):
        self.assertEqual(self.backport['line'], r.EMQX_CLEANUP)
        self.assertEqual(self.backport['applies_to'], RC1_LOCK['sources']['Woow_podman_emqx'])
        self.assertEqual(self.backport['source_commit'], 'a0f1eac0f2959f2843a1d26248787f6ca00e76ed')
        self.assertEqual(self.backport['file'], 'quadlet/emqx.container')
        # the fixtures are the upstream files: the locked unit and the unit at the source commit
        self.assertEqual(git_blob(self.locked), self.backport['unit_blob'])
        self.assertEqual(git_blob(self.upstream), '579b5fa3bb77da40d3f086f880a78169cf3de3c4')
        self.assertEqual(self.upstream.decode().splitlines().count(r.EMQX_CLEANUP), 1)

    def test_the_installed_release_needs_no_backport(self):
        # 2026.12.30-rc1 (like 2026.12.29-rc1) locks the EMQX commit the reference machine runs since 2026-12-29; it is past the
        # merge of PR #18 (a28604d21cd9), so its unit carries the line and backport_emqx_cleanup leaves it alone
        # (test_pinned_sources checks the real unit of the locked commit).
        self.assertEqual(PROVENANCE['backports'], [])
        self.assertEqual(r.LOCK['sources']['Woow_podman_emqx'], '6daacec498ca691c5e672c96cfc531ff158d27c0')
        self.assertNotEqual(r.LOCK['sources']['Woow_podman_emqx'], self.backport['applies_to'])

    def test_the_line_is_added_once_and_nothing_else_in_the_unit_changes(self):
        text = self.locked.decode()
        self.assertNotIn(r.EMQX_CLEANUP, text)
        patched = r.backport_emqx_cleanup(text)
        lines, before = patched.splitlines(keepends=True), text.splitlines(keepends=True)
        self.assertEqual(lines.count(r.EMQX_CLEANUP + '\n'), 1)
        at = lines.index(r.EMQX_CLEANUP + '\n')
        self.assertEqual(lines[at - 1], '[Service]\n')  # where a0f1eac puts it
        self.assertEqual(lines[:at] + lines[at + 1:], before)
        self.assertEqual(r.backport_emqx_cleanup(patched), patched)
        # an upstream unit that already has it (a28604d21cd9 and later) is left alone
        self.assertEqual(r.backport_emqx_cleanup(self.upstream.decode()), self.upstream.decode())
        for broken in (text.replace('[Service]\n', ''), text + '\n[Service]\nRestart=always\n'):
            with self.assertRaises(SystemExit):
                r.backport_emqx_cleanup(broken)

    def test_patch_first_boot_applies_the_backport_to_the_locked_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            sources = Path(tmp)
            files = {
                'Woow_podman_emqx/quadlet/emqx.container': self.locked.decode(),
                'Woow_podman_emqx/config/acl.conf': '{deny, all}.\n',
                'Woow_podman_opendesign/quadlet/open-design.container': '[Service]\nRestart=always\n',
                'Woow_podman_odoo/scripts/common.sh': 'REPO_GATEWAY_IMAGE=old\n',
                'Woow_podman_odoo/scripts/odoo-helpers.sh': '',
                'Woow_podman_hermes/systemd/hermes-provision.service': 'ExecStart=woow-provision --wait 300\n',
                'Woow_podman_nextcloud/systemd/nextcloud-cron.service': 'ExecStart=/bin/true\n'}
            for name, text in files.items():
                (sources / name).parent.mkdir(parents=True, exist_ok=True)
                (sources / name).write_text(text)
            with patch.object(r, 'SOURCES', sources), patch.object(r, 'run'):
                r.patch_first_boot()
                r.patch_first_boot()  # resume: still exactly one line
            unit = (sources / 'Woow_podman_emqx/quadlet/emqx.container').read_text()
        self.assertEqual(unit.splitlines().count(r.EMQX_CLEANUP), 1)
        health = self.locked.decode().replace('HealthCmd=emqx ctl status', 'HealthCmd=curl -fsS --max-time 8 -o /dev/null '
                                              'http://127.0.0.1:18093/status')
        self.assertEqual(unit, r.backport_emqx_cleanup(health))


class PiEntrance(unittest.TestCase):
    def test_first_boot_maps_both_entrances_to_deploy_py_modes(self):
        plan = json.loads((DIST / 'image/first-boot-plan.json').read_text())
        gated = {e['id']: e for e in plan['account_gated']}
        public, vpn = gated['piweb-public'], gated['piweb-vpn']
        self.assertEqual((public['scope'], public['unit'], public['pi_mode']), ('system', r.PI_PUBLIC_UNIT, 'cloudflare'))
        self.assertEqual((vpn['scope'], vpn['unit'], vpn['pi_mode']), ('user', r.PI_VPN_PROXY + '.service', 'vpn'))
        self.assertEqual({e['pi_mode'] for e in gated.values() if 'pi_mode' in e}, set(r.PI_ENTRANCE_KEYS))
        self.assertFalse({e['unit'] for e in gated.values()} & set(r.LEGACY_PI_UNITS))
        self.assertEqual(plan['pi_entrance']['modes'], sorted(r.PI_ENTRANCE_KEYS))
        self.assertEqual(plan['pi_entrance']['config'], '~/' + str(r.PI_ENTRANCE.relative_to(Path.home())))
        self.assertNotIn('woowtech-piweb-gateway.service', json.dumps(plan))
        self.assertNotIn('woowtech-piweb-gateway-vpn.service', json.dumps(plan))
        build_plan = json.dumps(json.loads((DIST / 'image/build-plan.json').read_text()))
        self.assertNotIn('woowtech-piweb-gateway.service', build_plan)

    def test_deploy_arguments_follow_the_device_file(self):
        self.assertEqual(r.deploy_args({'mode': 'cloudflare', 'cockpit_origin': 'https://c.example.com'}),
                         ['--mode', 'cloudflare', '--cockpit-origin', 'https://c.example.com'])
        self.assertEqual(r.deploy_args({'mode': 'vpn', 'cockpit_origin': 'https://c.example.com',
                                        'vpn_origin': 'https://d.example.ts.net', 'tailnet_label': 'Lab'}),
                         ['--mode', 'vpn', '--cockpit-origin', 'https://c.example.com', '--vpn-origin',
                          'https://d.example.ts.net', '--tailnet-label', 'Lab'])

    def test_deployed_mode_is_read_from_the_cockpit_state_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'pi-web-mode.json'
            self.assertIsNone(r.deployed_pi_mode(state))
            for mode in ('cloudflare', 'vpn'):
                state.write_text(json.dumps({'schema': 1, 'mode': mode, 'cockpit_origin': 'https://c.example.com'}))
                self.assertEqual(r.deployed_pi_mode(state), mode)
            for text in (json.dumps({'schema': 1, 'mode': 'lan'}), '[]', 'not json',
                         json.dumps({'schema': 1, 'mode': ['vpn']})):  # a mode that is no text: never a TypeError
                state.write_text(text)
                with self.subTest(text=text), self.assertRaises(SystemExit):
                    r.deployed_pi_mode(state)
                with self.subTest(text=text), patch.object(r, 'PI_MODE_STATE', state), \
                        patch.object(r, 'pi_entrance', return_value=None):
                    self.assertFalse(r.pi_entrance_status()['passed'])  # verify reports it, never stops


class NodeJs20(unittest.TestCase):
    """The release's Node.js 20 (provenance.json vendor_packages), which the golden-image build installs first."""

    def test_the_installer_reads_the_release_pin(self):
        self.assertEqual(r.VENDOR_NODEJS, PROVENANCE['vendor_packages']['packages']['nodejs'])
        self.assertEqual(r.VENDOR_NODEJS['version'], '20.20.2-1nodesource1')
        self.assertEqual(set(r.UBUNTU_NODE_PACKAGES), {'nodejs', 'npm'})
        self.assertTrue(set(r.UBUNTU_NODE_PACKAGES) <= set(r.PLATFORM_APT_PACKAGES))

    def dpkg(self, answer, returncode=0):
        def command(args, **kwargs):
            self.assertEqual(args, ['dpkg-query', '-W', '-f=${db:Status-Status} ${Version}', 'nodejs'])
            return subprocess.CompletedProcess(args, returncode, answer, '')
        return command

    def test_only_the_installed_release_package_counts(self):
        cases = {'installed 20.20.2-1nodesource1': True,
                 'installed 18.19.1+dfsg-6ubuntu5': False,     # Ubuntu's nodejs
                 'installed 20.20.1-1nodesource1': False,      # another Node.js 20
                 'config-files 20.20.2-1nodesource1': False,   # removed, only its configuration is left
                 'installed ': False, '': False}
        for answer, expected in cases.items():
            with self.subTest(answer=answer), patch.object(r.subprocess, 'run', side_effect=self.dpkg(answer)):
                self.assertIs(r.vendor_nodejs_installed(), expected)
        with patch.object(r.subprocess, 'run', side_effect=self.dpkg('', returncode=1)):  # not known to dpkg
            self.assertIs(r.vendor_nodejs_installed(), False)
            self.assertIsNone(r.installed_version('nodejs'))
        with patch.object(r.subprocess, 'run', side_effect=AssertionError('no pin, no query')):
            self.assertIs(r.vendor_nodejs_installed({}), False)

    def test_platform_leaves_ubuntu_nodejs_and_npm_out_only_when_the_release_node_is_installed(self):
        for answer, pin, ubuntu_node in (('installed 20.20.2-1nodesource1', r.VENDOR_NODEJS, False),
                                         ('installed 18.19.1+dfsg-6ubuntu5', r.VENDOR_NODEJS, True),
                                         ('', r.VENDOR_NODEJS, True),
                                         ('installed 20.20.2-1nodesource1', None, True)):  # a release without the pin
            with self.subTest(answer=answer, pinned=bool(pin)), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(r, 'VENDOR_NODEJS', pin), patch.object(r, 'STATE', Path(tmp)), \
                    patch.object(r.subprocess, 'run', side_effect=self.dpkg(answer)), \
                    patch.object(r, 'output', return_value='service'), patch.object(r, 'run') as command, \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                r.platform_install()
                installs = [[str(a) for a in c.args[0]] for c in command.call_args_list
                            if [str(a) for a in c.args[0][:4]] == ['sudo', 'apt-get', 'install', '-y']]
                [install] = installs  # one apt-get run
                pins = [k + '=' + v for k, v in r.LOCK['platform_packages'].items()]
                ubuntu = install[4:len(install) - len(pins)]
                self.assertEqual('nodejs' in ubuntu, ubuntu_node)
                self.assertEqual('npm' in ubuntu, ubuntu_node)
                self.assertEqual(set(ubuntu) | {'nodejs', 'npm'}, set(r.PLATFORM_APT_PACKAGES) - set(r.LOCK['platform_packages']))
                # the locked platform packages are installed at their versions in the same run, and held
                self.assertEqual(install[len(install) - len(pins):], pins)
                self.assertEqual('cannot get a cloudflare Pi entrance' in out.getvalue(), bool(pin) and ubuntu_node)

    def test_the_cloudflare_refusal_names_the_release_package(self):
        with patch.object(r.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'v18.19.1\n', '')):
            problem = r.public_node_problem()
        self.assertIn('nodejs 20.20.2-1nodesource1 from provenance.json vendor_packages', problem)
        self.assertIn('vendor-nodejs', problem)
        with patch.object(r, 'VENDOR_NODEJS', None), \
                patch.object(r.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'v18.19.1\n', '')):
            self.assertIn('a newer nodejs package', r.public_node_problem())


class ApplyVendorStep(unittest.TestCase):
    """apply's vendor step: a later release's vendor pin reaches the devices made from the image (2026-12-28).

    A device made from the image stays an image build (it keeps /etc/woow-image/image.json), where verify requires
    the release's vendor pin, so apply installs it there the way the golden-image build step vendor-nodejs does.
    """
    EARLIER = '20.19.5-1nodesource1'  # another build of the same vendor (a made-up earlier pin)
    NEWER = '22.11.0-1nodesource1'
    UBUNTU = '18.19.1+dfsg-6ubuntu5'
    IMAGE = Path('/etc/woow-image/image.json')

    def pin(self, **changes):
        return dict(r.VENDOR_NODEJS, **changes)

    @staticmethod
    def kind(args):
        """fetch, update, install or rm: what one command of the vendor step is."""
        if args[0] == 'python3':
            return 'fetch'
        if args == [str(a) for a in r.APT_UPDATE]:
            return 'update'
        return 'install' if args[:3] == ['sudo', 'apt-get', 'install'] else 'rm'

    def vendor(self, installed, image_build=None, returncodes=None, packages=None, after=None):
        """vendor_install with nodejs at installed (None: not installed); returns (commands, output, refusal).

        returncodes: exit status by command kind (fetch, update, install, rm), 0 when missing; after: the version
        dpkg reports for nodejs once apt-get ran (the release's by default). Another package is not installed
        until apt-get installs its staged file."""
        returncodes = returncodes or {}
        state = {'nodejs': installed}
        pins = r.VENDOR_PACKAGES if packages is None else packages
        files = {Path(p['url']).name: (n, p.get('version')) for n, p in pins.items()
                 if isinstance(p, dict) and isinstance(p.get('url'), str)}
        commands = []

        def command(args, **kwargs):
            args = [str(a) for a in args]
            commands.append(args)
            kind = self.kind(args)
            if kind == 'install' and not returncodes.get('install'):
                name, version = files[Path(args[-1]).name]
                state[name] = (after or version) if name == 'nodejs' else version
            self.assertEqual(kwargs, {'check': False})
            return subprocess.CompletedProcess(args, returncodes.get(kind, 0), '', '')

        def older(version, than):
            return [version, than] == sorted([version, than], key=lambda v: tuple(int(x) for x in re.findall(r'\d+', v)[:3]))

        refusal = None
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'run', side_effect=command), \
                patch.object(r, 'installed_version', side_effect=lambda name: state.get(name)), \
                patch.object(r, 'image_build_file', return_value=image_build), \
                patch.object(r, 'version_older', side_effect=older), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                r.vendor_install(packages, home=tmp)
            except SystemExit as error:
                refusal = str(error)
            self.home = Path(tmp)
        return commands, out.getvalue(), refusal

    def staged(self, pin=None):
        return str(self.home / r.VENDOR_DOWNLOADS / Path((pin or r.VENDOR_NODEJS)['url']).name)

    def test_apply_runs_the_vendor_step_before_the_platform_step(self):
        self.assertEqual(r.APPLY_STEPS[:2], ['vendor', 'platform'])
        calls = []
        steps = ['vendor_install', 'platform_install', 'fetch_sources', 'source_modes', 'import_images', 'patch_images',
                 'patch_first_boot', 'configure', 'install_apps', 'office', 'native', 'cockpit', 'mcp',
                 'install_components', 'verify']
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)  # main() sets its own umask
        for argv, expected in ((['vendor'], ['vendor_install']),
                               (['apply'], ['vendor_install', 'platform_install', 'fetch_sources', 'source_modes',
                                            'import_images', 'patch_images', 'patch_first_boot', 'patch_first_boot',
                                            'configure', 'install_apps', 'office', 'native', 'cockpit', 'mcp',
                                            'local-links.py', 'backup-catalog.py', 'install_components', 'verify'])):
            calls.clear()
            with self.subTest(argv=argv), tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(r, 'STATE', Path(tmp) / 'state'))
                stack.enter_context(patch.object(r, 'preflight'))
                stack.enter_context(patch.object(r, 'device_address', return_value='192.0.2.10'))
                # the brand selection reads the committed brand lock with git; the mutation check runs in a copy
                stack.enter_context(patch.object(r.brands, 'select', return_value={'ready': True, 'mode': 'production'}))
                stack.enter_context(patch.object(r.brands, 'prepare_source'))
                stack.enter_context(patch.object(r, 'run', side_effect=lambda args, **kw: calls.append(Path(str(args[1])).name)))
                for name in steps:
                    stack.enter_context(patch.object(r, name, side_effect=lambda *a, _name=name, **k: calls.append(_name) or True))
                stack.enter_context(patch('sys.argv', ['woow-release.py', *argv]))
                r.main()
                self.assertEqual(calls, expected)

    def test_what_apply_does_with_each_installed_version(self):
        pin = r.VENDOR_NODEJS
        # (installed, image build, the installed version is older, action)
        cases = [(pin['version'], None, False, 'current'), (pin['version'], self.IMAGE, False, 'current'),
                 (self.EARLIER, self.IMAGE, True, 'install'), (self.UBUNTU, self.IMAGE, True, 'install'),
                 (None, self.IMAGE, True, 'install'), (self.NEWER, self.IMAGE, False, 'refuse'),
                 (self.EARLIER, None, True, 'install'),   # the vendor's own package, at an older version
                 (self.NEWER, None, False, 'report'),     # never downgraded after a direct apply
                 (self.UBUNTU, None, True, 'report'), (None, None, True, 'report')]
        for installed, image_build, older, action in cases:
            with self.subTest(installed=installed, image_build=image_build):
                self.assertEqual(r.vendor_action(pin, installed, image_build, older), action)
        self.assertEqual([r.vendor_tag(v) for v in (pin['version'], self.EARLIER, self.UBUNTU, '1.0', None)],
                         ['nodesource', 'nodesource', 'ubuntu', '', ''])
        # a pin without a vendor revision never counts another package without one as the vendor's
        self.assertEqual(r.vendor_action({'version': '2.0.0'}, '1.0.0', None, True), 'report')

    def test_versions_are_compared_by_dpkg(self):
        with patch.object(r.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as command:
            self.assertIs(r.version_older(self.EARLIER, r.VENDOR_NODEJS['version']), True)
        command.assert_called_once_with(['dpkg', '--compare-versions', self.EARLIER, 'lt', r.VENDOR_NODEJS['version']])
        with patch.object(r.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)):
            self.assertIs(r.version_older(self.NEWER, r.VENDOR_NODEJS['version']), False)

    def test_the_commands_are_the_build_step_vendor_nodejs(self):
        build = load('build_for_apply_vendor', DIST / 'image/build.py')
        options = argparse.Namespace(materials=Path('/nonexistent'), address=None, brand=None, dry_run=True,
                                     plan_only=False, only=None, force=None, allow_pending=True, allow_dirty=True,
                                     temporary_sudo=False, min_free_gib=0, step_timeout=60)
        with tempfile.TemporaryDirectory() as tmp:
            builder = build.Build(options, home=tmp, identity=('0' * 40, False), marked=lambda: True)
            [step] = [s for s in builder.plan['steps'] if s['id'] == 'vendor-nodejs']
            expected = [[str(a) for a in c] for c in builder.commands(step)]
            commands = [[str(a) for a in c] for c in r.vendor_commands(r.VENDOR_NODEJS, Path(tmp) / r.VENDOR_DOWNLOADS)]
        self.assertEqual(commands, expected)
        self.assertEqual(r.VENDOR_DOWNLOADS, build.DOWNLOADS)
        self.assertEqual(r.FETCH_VERIFIED, build.FETCH)
        self.assertEqual(commands[0][-4:-2], ['--size', str(r.VENDOR_NODEJS['size'])])
        self.assertEqual(commands[0][commands[0].index('--sha256') + 1], r.VENDOR_NODEJS['sha256'])

    def test_an_image_device_gets_the_release_package_the_build_way(self):
        for installed in (self.EARLIER, self.UBUNTU, None):
            with self.subTest(installed=installed):
                commands, out, refusal = self.vendor(installed, self.IMAGE)
                self.assertIsNone(refusal)
                fetch, install, remove = [[str(a) for a in c] for c in r.vendor_commands(r.VENDOR_NODEJS, self.home / r.VENDOR_DOWNLOADS)]
                # the build step's commands, with the package lists refreshed before apt-get installs the file
                self.assertEqual(commands, [fetch, [str(a) for a in r.APT_UPDATE], install, remove])
                self.assertIn(f'nodejs: installing the release package {r.VENDOR_NODEJS["version"]} from its vendor '
                              f'(found {installed or "none"}; image build {self.IMAGE})', out)
        # a direct apply install with the vendor's package at an older version is updated too
        commands, out, refusal = self.vendor(self.EARLIER)
        self.assertIsNone(refusal)
        self.assertEqual([c[:3] for c in commands], [['python3', str(r.FETCH_VERIFIED), '--url'], ['sudo', 'apt-get', 'update'],
                                                     ['sudo', 'apt-get', 'install'], ['rm', '-f', self.staged()]])
        self.assertIn("the vendor's package is installed", out)

    def test_the_package_lists_are_refreshed_after_the_downloads_and_before_the_first_install(self):
        # apt-get resolves the .deb's dependencies from the package lists; the build refreshes them in its apt step
        # (desktop-extras) before vendor-nodejs, and a device's lists are as old as its image or its last apt run
        self.assertEqual(r.APT_UPDATE, ['sudo', 'apt-get', 'update'])
        build_plan = json.loads((DIST / 'image/build-plan.json').read_text())
        ids = [s['id'] for s in build_plan['steps']]
        self.assertTrue(any(s['kind'] == 'apt' and s.get('packages') for s in build_plan['steps'][:ids.index('vendor-nodejs')]))
        second = self.pin(url='https://deb.example.com/pool/b/second_1.0-1vendor1_amd64.deb', version='1.0-1vendor1')
        commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, packages={'nodejs': r.VENDOR_NODEJS, 'second': second})
        self.assertIsNone(refusal)
        # every download verified first, then one refresh, then each install with its staged file removed
        self.assertEqual([self.kind(c) for c in commands], ['fetch', 'fetch', 'update', 'install', 'rm', 'install', 'rm'])
        # nothing to install: no refresh (the release package installed, or a direct apply install that only reports)
        for installed, image_build in ((r.VENDOR_NODEJS['version'], self.IMAGE), (self.UBUNTU, None)):
            with self.subTest(installed=installed, image_build=image_build):
                self.assertEqual(self.vendor(installed, image_build)[0], [])
        # a failed download: no refresh and no install
        commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, returncodes={'fetch': 1})
        self.assertEqual([self.kind(c) for c in commands], ['fetch'])
        # a failed refresh: every verified file is removed, nothing is installed, apply stops
        for packages, expected in ((None, ['fetch', 'update', 'rm']),
                                   ({'nodejs': r.VENDOR_NODEJS, 'second': second}, ['fetch', 'fetch', 'update', 'rm', 'rm'])):
            with self.subTest(packages=sorted(packages or r.VENDOR_PACKAGES)):
                commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, returncodes={'update': 100}, packages=packages)
                self.assertEqual([self.kind(c) for c in commands], expected)
                staged = sorted(Path(c[-1]).name for c in commands if self.kind(c) == 'rm')
                self.assertEqual(staged, sorted(Path(c[-1]).name for c in commands if self.kind(c) == 'fetch'))
                self.assertIn('apt-get update could not refresh the package lists', refusal)
                self.assertTrue(refusal.endswith('No package was changed.'), refusal)

    def test_a_direct_apply_install_is_report_only_and_the_release_package_is_never_fetched_twice(self):
        for installed, image_build, message in ((self.UBUNTU, None, 'is not installed (found ' + self.UBUNTU),
                                                (None, None, 'is not installed (found none)'),
                                                (self.NEWER, None, 'is not installed (found ' + self.NEWER),
                                                (r.VENDOR_NODEJS['version'], self.IMAGE, 'is the installed one'),
                                                (r.VENDOR_NODEJS['version'], None, 'is the installed one')):
            with self.subTest(installed=installed, image_build=image_build):
                commands, out, refusal = self.vendor(installed, image_build)
                self.assertEqual((commands, refusal), ([], None))
                self.assertIn(message, out)

    def test_a_failed_download_or_check_changes_nothing(self):
        commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, returncodes={'fetch': 1})
        self.assertEqual([c[0] for c in commands], ['python3'])  # no apt-get run
        self.assertIn('could not be downloaded, or its size or SHA-256 differs from provenance.json', refusal)
        self.assertTrue(refusal.endswith('Nothing was changed.'))
        # with two packages, the second failing: the first verified file is removed and nothing is installed
        second = self.pin(url='https://deb.example.com/pool/b/second_1.0-1vendor1_amd64.deb', version='1.0-1vendor1')
        packages = {'nodejs': r.VENDOR_NODEJS, 'second': second}
        fetches = iter([0, 1])
        state = {}

        def command(args, **kwargs):
            args = [str(a) for a in args]
            state.setdefault('commands', []).append(args)
            return subprocess.CompletedProcess(args, next(fetches) if args[0] == 'python3' else 0, '', '')
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'run', side_effect=command), \
                patch.object(r, 'installed_version', return_value=None), \
                patch.object(r, 'image_build_file', return_value=self.IMAGE), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop:
            r.vendor_install(packages, home=tmp)
        self.assertEqual([c[0] for c in state['commands']], ['python3', 'python3', 'rm'])
        self.assertTrue(state['commands'][2][-1].endswith('nodejs_' + r.VENDOR_NODEJS['version'] + '_amd64.deb'))
        self.assertIn('second 1.0-1vendor1', str(stop.exception))
        self.assertIn('Nothing was changed.', str(stop.exception))

    # pins apply cannot install the way the build does (vendor_pin_problem)
    BAD_PINS = {'http URL': {'url': 'http://deb.example.com/x.deb'}, 'not a .deb': {'url': 'https://deb.example.com/x'},
                'short sha256': {'sha256': 'abc'}, 'size true': {'size': True}, 'size 0': {'size': 0},
                'no version': {'version': ''},
                'apt repository': {'apt_repository': {'files': [{'url': 'https://deb.example.com/key.gpg'}]}}}

    def test_a_bad_pin_or_a_newer_version_on_an_image_build_changes_nothing(self):
        for name, changes in self.BAD_PINS.items():
            with self.subTest(name):
                commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, packages={'nodejs': self.pin(**changes)})
                self.assertEqual(commands, [])
                self.assertTrue(refusal.startswith('nodejs: '), refusal)
                self.assertTrue(refusal.endswith('Nothing was changed.'))
        commands, out, refusal = self.vendor(self.NEWER, self.IMAGE)
        self.assertEqual(commands, [])
        self.assertIn(f'nodejs {self.NEWER} is newer than the release package', refusal)
        self.assertTrue(refusal.endswith('Nothing was changed.'))
        self.assertEqual(out, '')  # nothing announced before the refusal
        # one bad pin on an image build stops apply before the first download of any package
        other = self.pin(url='https://deb.example.com/pool/o/other_1.0-1vendor1_amd64.deb', version='1.0-1vendor1',
                         apt_repository={'files': [{'url': 'https://deb.example.com/key.gpg'}]})
        commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, packages={'nodejs': r.VENDOR_NODEJS, 'other': other})
        self.assertEqual(commands, [])
        self.assertTrue(refusal.startswith('other: a vendor package with its own apt repository'), refusal)

    def test_a_pin_apply_does_not_install_never_stops_apply(self):
        """What apply does is decided per package before its pin is checked: only a package it installs needs a pin
        it can install. After a direct apply nothing is required (verify only reports), so such a package is
        reported and apply goes on; an installed release version needs nothing either."""
        version = r.VENDOR_NODEJS['version']
        for name, changes in self.BAD_PINS.items():
            pin = self.pin(**changes)
            problem = r.vendor_pin_problem('nodejs', pin)
            self.assertIsNotNone(problem, name)
            # a direct apply install: Ubuntu's nodejs, none, a newer one, or the vendor's own older package
            for installed in (self.UBUNTU, None, self.NEWER, self.EARLIER):
                with self.subTest(name, installed=installed, image_build=None):
                    commands, out, refusal = self.vendor(installed, None, packages={'nodejs': pin})
                    self.assertEqual((commands, refusal), ([], None))
                    self.assertIn(f'{problem}: apply does not install it, so this direct apply install keeps what it '
                                  f'has (found {installed or "none"}) and verify only reports it.', out)
            if changes.get('version') == '':
                continue  # without a version nothing is ever the installed release package
            for image_build in (self.IMAGE, None):
                with self.subTest(name, installed=version, image_build=image_build):
                    commands, out, refusal = self.vendor(version, image_build, packages={'nodejs': pin})
                    self.assertEqual((commands, refusal), ([], None))
                    self.assertIn(f'nodejs {version} (provenance.json vendor_packages) is the installed one.', out)
        # decided per package: a reported package does not keep another one from being installed
        other = self.pin(url='https://deb.example.com/pool/o/other_1.0-1vendor1_amd64.deb', version='1.0-1vendor1',
                         apt_repository={'files': [{'url': 'https://deb.example.com/key.gpg'}]})
        commands, out, refusal = self.vendor(self.EARLIER, None, packages={'nodejs': r.VENDOR_NODEJS, 'other': other})
        self.assertIsNone(refusal)
        self.assertEqual([self.kind(c) for c in commands], ['fetch', 'update', 'install', 'rm'])
        self.assertIn('other: a vendor package with its own apt repository is installed by the golden-image build only: '
                      'apply does not install it', out)
        self.assertIn(f'nodejs: installing the release package {version} from its vendor', out)

    def test_an_apt_failure_or_another_version_after_it_stops_apply(self):
        for returncodes, after in (({'install': 100}, None), ({}, self.EARLIER)):
            with self.subTest(returncodes=returncodes, after=after):
                commands, out, refusal = self.vendor(self.EARLIER, self.IMAGE, returncodes=returncodes, after=after)
                self.assertEqual([self.kind(c) for c in commands], ['fetch', 'update', 'install', 'rm'])  # the staged file is removed
                self.assertIsNotNone(refusal, 'apply went on')
                self.assertIn('apt-get did not install the verified release package', refusal)
                self.assertNotIn('Nothing was changed', refusal)


class PlatformPackages(unittest.TestCase):
    """The lock's platform packages, with netavark and aardvark-dns (container networking) since 2026-12-28."""

    def platform_commands(self, vendor_node):
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'STATE', Path(tmp)), \
                patch.object(r, 'vendor_nodejs_installed', return_value=vendor_node), \
                patch.object(r, 'output', return_value='service'), patch.object(r, 'run') as command, \
                contextlib.redirect_stdout(io.StringIO()):
            r.platform_install()
        return [[str(a) for a in c.args[0]] for c in command.call_args_list]

    def test_the_platform_step_installs_every_lock_pin_in_one_apt_run_and_holds_it(self):
        self.assertEqual({k: r.LOCK['platform_packages'][k] for k in ('netavark', 'aardvark-dns', 'podman')},
                         {'netavark': '1.4.0-4', 'aardvark-dns': '1.4.0-5', 'podman': '4.9.3+ds1-1ubuntu0.2'})
        for vendor_node in (True, False):
            with self.subTest(vendor_node=vendor_node):
                commands = self.platform_commands(vendor_node)
                [install] = [c for c in commands if c[:4] == ['sudo', 'apt-get', 'install', '-y']]
                for package, version in r.LOCK['platform_packages'].items():
                    self.assertIn(package + '=' + version, install)
                    self.assertNotIn(package, install)  # never also unpinned, which would let apt pick its candidate
                # podman, which pulls netavark and aardvark-dns, is in the same run as their pins
                self.assertIn('podman=4.9.3+ds1-1ubuntu0.2', install)
                [hold] = [c for c in commands if c[:3] == ['sudo', 'apt-mark', 'hold']]
                self.assertEqual(hold[3:], list(r.LOCK['platform_packages']))
                self.assertLess(commands.index(['sudo', 'apt-get', 'update']), commands.index(install))
                self.assertLess(commands.index(install), commands.index(hold))

    def test_a_locked_package_is_never_also_listed_unpinned(self):
        lock = {'platform_packages': {'git': '1:2.43.0-1ubuntu7', 'podman': '1', 'netavark': '2'}}
        args = r.platform_apt_install(True, lock)
        self.assertEqual(args[-3:], ['git=1:2.43.0-1ubuntu7', 'podman=1', 'netavark=2'])
        self.assertFalse({'git', 'podman', 'netavark'} & set(args))
        self.assertEqual(args[:-3], [p for p in r.platform_apt_packages(True) if p not in ('git', 'podman')])

    def test_verify_reads_every_locked_package_and_the_holds(self):
        lock = {'platform_packages': {'netavark': '1.4.0-4', 'aardvark-dns': '1.4.0-5'}}
        for installed, holds, matches, held in (({'netavark': '1.4.0-4', 'aardvark-dns': '1.4.0-5'}, 'netavark\naardvark-dns\n', True, True),
                                                ({'netavark': '1.9.0-1', 'aardvark-dns': '1.4.0-5'}, 'netavark\naardvark-dns\n', False, True),
                                                ({'aardvark-dns': '1.4.0-5'}, 'aardvark-dns\n', False, False)):
            def command(args, **kwargs):
                if args[0] == 'dpkg-query':
                    version = installed.get(args[-1])
                    return subprocess.CompletedProcess(args, 0 if version else 1, version or '', '')
                self.assertEqual(args, ['apt-mark', 'showhold'])
                return subprocess.CompletedProcess(args, 0, holds, '')
            with self.subTest(installed=installed), patch.object(r.subprocess, 'run', side_effect=command):
                packages, all_held = r.platform_status(lock)
            self.assertEqual(all(p['matches'] for p in packages.values()), matches)
            self.assertEqual(set(packages), set(lock['platform_packages']))
            self.assertIs(all_held, held)


class Materials(unittest.TestCase):
    def test_private_images_need_a_committed_checksum_index(self):
        # every private image but the optional internal-only one (woowtechbot), which the materials may leave out
        private = [i for i, rec in r.LOCK['images'].items() if rec['private_material'] and i not in r.optional_images()]
        self.assertTrue(private)
        self.assertEqual(r.optional_images(), {r.LOCK['containers']['woowtechbot']['image_id']})
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'MATERIALS', None), \
                patch.object(r, 'image_exists', return_value=False), patch.object(r, 'run') as command, \
                patch.object(r.subprocess, 'Popen') as stream, self.assertRaises(SystemExit) as refused:
            r.import_images(Path(tmp))
        command.assert_not_called()
        stream.assert_not_called()
        self.assertIn(f'{len(private)} private images', str(refused.exception))


if __name__ == '__main__':
    unittest.main()
