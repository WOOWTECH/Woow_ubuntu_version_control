import contextlib
import importlib.util
import inspect
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_brands', ROOT / 'installer/woow-release.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def unconfigured_profile(brand):
    """An explicit legacy/pending fixture; never depends on production pins."""
    return {'schema_version': 1, 'id': brand, 'display_name': brand,
            'feature_profile': r.brands.FEATURE_PROFILE, 'material_lock': None}


class BrandIntegration(unittest.TestCase):
    def test_run_checks_failures_by_default_and_allows_explicit_status_probes(self):
        for kwargs, check in (({}, True), ({'check': False}, False)):
            with self.subTest(check=check), patch.object(r.subprocess, 'run') as command:
                result = r.run(['fixture-command', Path('/fixture')], **kwargs)
                command.assert_called_once_with(['fixture-command', '/fixture'], check=check, umask=0o022)
                self.assertIs(result, command.return_value)

    def test_unconfigured_brand_plans_preserve_runtime_and_do_not_run_commands(self):
        plans = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'STATE', Path(tmp) / 'state'), \
                patch.object(r.brands, 'profile', side_effect=unconfigured_profile), \
                patch.object(r.subprocess, 'run', side_effect=AssertionError('plan must not run commands')):
            for brand in ('woowtech', 'apporo'):
                out = io.StringIO()
                with patch('sys.argv', ['woow-release.py', 'plan', '--brand', brand]), contextlib.redirect_stdout(out):
                    r.main()
                plans.append(json.loads(out.getvalue()))
            self.assertFalse(r.STATE.exists())
        for key in ('release', 'applications', 'containers', 'pending_authorizations'):
            self.assertEqual(plans[0][key], plans[1][key])
        lock = json.loads((ROOT / 'releases' / plans[0]['release'] / 'lock.json').read_text())
        self.assertEqual(plans[0]['containers'], len(lock['containers']))
        self.assertTrue(plans[0]['branding']['ready'])
        self.assertFalse(plans[1]['branding']['ready'])

    def test_repository_brand_plans_share_material_and_only_read_committed_git(self):
        # Production plans must really validate the committed lock. Only the
        # exact read-only git show is permitted; sudo/network/deployment fail.
        profiles = [r.brands.profile(brand) for brand in r.brands.BRANDS]
        lock_name = profiles[0]['material_lock']
        self.assertIsNotNone(lock_name, 'dual-brand main requires a shared production pin')
        self.assertEqual(lock_name, profiles[1]['material_lock'])
        real_run = subprocess.run

        def read_only(args, **kwargs):
            self.assertEqual(args, ['git', '-C', str(ROOT.parent), 'show',
                                    'HEAD:distribution/brand-materials/' + lock_name])
            return real_run(args, **kwargs)

        plans = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'STATE', Path(tmp) / 'state'), \
                patch.object(r.subprocess, 'run', side_effect=read_only) as command:
            for args in ([], ['--brand', 'woowtech'], ['--brand', 'apporo']):
                out = io.StringIO()
                with patch('sys.argv', ['woow-release.py', 'plan', *args]), contextlib.redirect_stdout(out):
                    r.main()
                plans.append(json.loads(out.getvalue()))
            self.assertFalse(r.STATE.exists())
        self.assertEqual(plans[0], plans[1], 'new hosts still default to woowtech')
        for key in ('release', 'applications', 'containers', 'pending_authorizations'):
            self.assertEqual(plans[1][key], plans[2][key], key)
        self.assertEqual(command.call_count, 3)
        for plan in plans:
            self.assertEqual(plan['branding']['mode'], 'production')
            self.assertTrue(plan['branding']['ready'])
            self.assertTrue(plan['branding']['release_eligible'])
            self.assertEqual(plan['branding']['base_lock_sha256'], r.digest(ROOT / 'releases' / r.RELEASE / 'lock.json'))
        for key in ('material_lock', 'material_lock_sha256', 'commit', 'tree', 'main_commit'):
            self.assertEqual(plans[1]['branding'][key], plans[2]['branding'][key], key)

    def test_pending_apporo_apply_and_unmanaged_brand_action_stop_before_mutation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'STATE', Path(tmp) / 'state'), \
                patch.object(r.brands, 'profile', side_effect=unconfigured_profile), \
                patch.object(r, 'device_address') as address, patch.object(r, 'run') as command:
            for args in (['apply', '--brand', 'apporo'], ['brand'],
                         ['apply', '--development', '--cockpit-source', '/unused']):
                with self.subTest(args=args), patch('sys.argv', ['woow-release.py', *args]), \
                        contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    r.main()
            address.assert_not_called()
            command.assert_not_called()
            self.assertFalse(r.STATE.exists())

    def cockpit_source(self, tmp):
        repo = Path(tmp) / 'Woow_cockpit'
        (repo / 'pi-web-integration').mkdir(parents=True)
        (repo / 'pwa-gateway').mkdir()
        pwa_unit = repo / 'pwa-gateway/woow-cockpit-pwa.container'
        pwa_unit.write_text('[Container]\nContainerName=woow-cockpit-pwa\nImage=nginx:latest\nPull=always\n')
        return repo, pwa_unit

    def run_cockpit(self, repo, selection, entrance=None, deployed=None, presentation_only=False, node_problem=None):
        hashed_after = []  # how many commands had run when the VPN proxy files were hashed

        def proxy_files():
            hashed_after.append(len(command.call_args_list))
            return ('unit-sha256', 'nginx-sha256')
        with patch.object(r.brands, 'prepare_source', return_value=repo), \
                patch.object(r.brands, 'receipt_for', side_effect=lambda s, p, status: {'status': status}), \
                patch.object(r, 'pi_entrance', return_value=entrance), \
                patch.object(r, 'deployed_pi_mode', return_value=deployed), \
                patch.object(r, 'public_node_problem', return_value=node_problem), \
                patch.object(r, 'install_pi_vpn_proxy') as proxy, \
                patch.object(r, 'pi_vpn_proxy_files', side_effect=proxy_files), \
                patch.object(r, 'verify_presentation') as presentation, patch.object(r, 'save_json') as save, \
                patch.object(r, 'run') as command, \
                patch.object(r, 'output', side_effect=lambda a: '--brand' if '--help' in a else 'operator'), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            r.cockpit('192.0.2.20', selection, presentation_only=presentation_only)
        calls = [[str(a) for a in c.args[0]] for c in command.call_args_list]
        return {'calls': calls, 'kwargs': [c.kwargs for c in command.call_args_list], 'proxy': proxy,
                'presentation': presentation, 'save': save, 'out': out.getvalue(), 'hashed_after': hashed_after}

    @staticmethod
    def find(result, suffix):
        return [(c, k) for c, k in zip(result['calls'], result['kwargs']) if any(a.endswith(suffix) for a in c)]

    def test_cockpit_without_a_pi_entrance_installs_cockpit_and_the_pwa_only(self):
        # A new device (and the build machine) has no Pi entrance: no deploy.py, no legacy gateway, PWA in vpn mode.
        with tempfile.TemporaryDirectory() as tmp:
            repo, pwa_unit = self.cockpit_source(tmp)
            selection = {'brand': 'apporo', 'mode': 'production'}
            result = self.run_cockpit(repo, selection)
            unit_text = pwa_unit.read_text()
        install = next(c for c in result['calls'] if 'install' in c and any(a.endswith('scripts/manage.py') for a in c))
        self.assertIn('--brand', install)
        self.assertIn('apporo', install)
        self.assertEqual(install[install.index('--service-owner') + 1], 'operator')
        [(pwa, kwargs)] = self.find(result, 'pwa-gateway/install.sh')
        self.assertEqual(pwa[-2:], ['--pi-web-mode', 'vpn'])
        self.assertEqual(kwargs['env']['BRAND'], 'apporo')
        self.assertEqual(self.find(result, 'pi-web-integration/install.sh'), [])
        self.assertFalse(any('woowtech-piweb-gateway' in a for c in result['calls'] for a in c))
        self.assertFalse(any('/usr/local/lib/woow-node' in a for c in result['calls'] for a in c))
        result['proxy'].assert_not_called()
        self.assertIn('No Pi entrance configured', result['out'])
        self.assertEqual([c.args[1]['status'] for c in result['save'].call_args_list], ['installing', 'applied'])
        result['presentation'].assert_called_once_with(repo, selection)
        self.assertIn('Image=' + r.LOCK['containers']['woow-cockpit-pwa']['image'], unit_text)
        self.assertIn('Pull=never', unit_text)
        self.assertNotIn('latest', unit_text)
        self.assertFalse(any('podman' in c for c in result['calls']))

    def test_cockpit_installs_the_device_entrance_with_deploy_py(self):
        entrances = {
            'cloudflare': {'mode': 'cloudflare', 'cockpit_origin': 'https://console.example.com'},
            'vpn': {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com',
                    'vpn_origin': 'https://device.example.ts.net', 'tailnet_label': 'Example tailnet'}}
        for mode, entrance in entrances.items():
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                repo, _ = self.cockpit_source(tmp)
                result = self.run_cockpit(repo, {'brand': 'woowtech', 'mode': 'production'}, entrance=entrance)
                [(pwa, _)] = self.find(result, 'pwa-gateway/install.sh')
                self.assertEqual(pwa[-2:], ['--pi-web-mode', mode])
                [(pi, kwargs)] = self.find(result, 'pi-web-integration/install.sh')
                self.assertEqual(pi[:4], ['sudo', 'env', 'PYTHONDONTWRITEBYTECODE=1', 'BRAND=woowtech'])
                self.assertEqual(pi[pi.index('--mode') + 1], mode)
                self.assertEqual(pi[pi.index('--cockpit-origin') + 1], 'https://console.example.com')
                self.assertEqual(pi[pi.index('--pwa-config') + 1], str(r.PWA_DIR / 'nginx.conf'))
                self.assertEqual(pi[-1], '--apply')
                if mode == 'vpn':
                    self.assertEqual(pi[pi.index('--vpn-origin') + 1], 'https://device.example.ts.net')
                    self.assertEqual(pi[pi.index('--tailnet-label') + 1], 'Example tailnet')
                    # the proxy files are hashed right before deploy.py, and the proxy compares them afterwards
                    self.assertEqual(result['hashed_after'], [result['calls'].index(pi)])
                    result['proxy'].assert_called_once_with(before=('unit-sha256', 'nginx-sha256'))
                else:
                    self.assertNotIn('--vpn-origin', pi)
                    self.assertEqual(result['hashed_after'], [])
                    result['proxy'].assert_not_called()
                # the PWA is installed in the same mode before deploy.py checks its receipt
                self.assertLess(result['calls'].index(pwa), result['calls'].index(pi))

    def test_cockpit_refuses_before_any_change_when_modes_disagree_or_node_is_too_old(self):
        cloudflare = {'mode': 'cloudflare', 'cockpit_origin': 'https://console.example.com'}
        for entrance, deployed, problem in ((cloudflare, 'vpn', None), (None, 'cloudflare', None),
                                            (cloudflare, None, 'too old')):
            with self.subTest(deployed=deployed, problem=problem), tempfile.TemporaryDirectory() as tmp:
                repo, pwa_unit = self.cockpit_source(tmp)
                before = pwa_unit.read_text()
                with self.assertRaises(SystemExit):
                    self.run_cockpit(repo, {'brand': 'woowtech', 'mode': 'production'}, entrance=entrance,
                                     deployed=deployed, node_problem=problem)
                self.assertEqual(pwa_unit.read_text(), before)

    def test_brand_only_rerenders_the_entrance_without_owners_or_cockpit_settings(self):
        entrance = {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com',
                    'vpn_origin': 'https://device.example.ts.net'}
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self.cockpit_source(tmp)
            selection = {'brand': 'apporo', 'mode': 'development'}
            result = self.run_cockpit(repo, selection, entrance=entrance, deployed='vpn', presentation_only=True)
        joined = [' '.join(c) for c in result['calls']]
        self.assertFalse(any('--service-owner' in c or '/etc/cockpit/cockpit.conf' in c or 'cockpit.socket' in c
                             for c in joined))
        [(pwa, _)] = self.find(result, 'pwa-gateway/install.sh')
        self.assertEqual(pwa[-2:], ['--pi-web-mode', 'vpn'])
        [(pi, _)] = self.find(result, 'pi-web-integration/install.sh')
        self.assertIn('BRAND=apporo', pi)
        self.assertEqual(pi[pi.index('--mode') + 1], 'vpn')
        # the retired gateways are never restarted or refreshed by hand
        self.assertFalse(any('try-restart' in c or 'woowtech-piweb-gateway' in c for c in joined))
        result['presentation'].assert_called_once_with(repo, selection)

    def test_legacy_cockpit_retains_original_source_and_default_brand(self):
        with tempfile.TemporaryDirectory() as tmp:
            sources = Path(tmp)
            (sources / 'Woow_cockpit').mkdir()
            with patch.object(r, 'SOURCES', sources), patch.object(r.brands, 'prepare_source') as staging, \
                    patch.object(r, 'pi_entrance', return_value=None), patch.object(r, 'deployed_pi_mode', return_value=None), \
                    patch.object(r, 'run') as command, patch.object(r, 'output', return_value='operator'), \
                    patch.object(r, 'save_json') as receipt, patch.dict(r.os.environ, {'BRAND': 'apporo'}), \
                    contextlib.redirect_stdout(io.StringIO()):
                r.cockpit('192.0.2.20', {'mode': 'legacy', 'brand': 'woowtech'})
            staging.assert_not_called()
            receipt.assert_not_called()
            self.assertFalse(any('--brand' in c.args[0] for c in command.call_args_list))
            pwa = next(c for c in command.call_args_list if any(str(a).endswith('pwa-gateway/install.sh') for a in c.args[0]))
            self.assertEqual(pwa.kwargs['env']['BRAND'], 'woowtech')
            self.assertEqual([str(a) for a in pwa.args[0][-2:]], ['--pi-web-mode', 'vpn'])

    def test_pi_entrance_file_is_validated_and_never_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pi-entrance.json'
            self.assertIsNone(r.pi_entrance(path))
            good = [{'mode': 'cloudflare', 'cockpit_origin': 'https://console.example.com'},
                    {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com', 'vpn_origin': 'https://d.example.ts.net'},
                    {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com', 'vpn_origin': 'https://d.example.ts.net',
                     'tailnet_label': 'Example'}]
            for data in good:
                path.write_text(json.dumps(data))
                self.assertEqual(r.pi_entrance(path), data)
            bad = [{'mode': 'lan', 'cockpit_origin': 'https://console.example.com'},
                   {'mode': 'cloudflare'},
                   {'mode': 'cloudflare', 'cockpit_origin': 'http://console.example.com'},
                   {'mode': 'cloudflare', 'cockpit_origin': 'https://console.example.com', 'vpn_origin': 'https://x.example'},
                   {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com'},
                   {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com', 'vpn_origin': 'https://x.example',
                    'tailnet_label': 7},
                   ['cloudflare'], 'not json',
                   # a mode that is no text is refused like an unknown one (never a TypeError)
                   {'mode': ['vpn'], 'cockpit_origin': 'https://console.example.com'},
                   {'mode': {'vpn': 1}, 'cockpit_origin': 'https://console.example.com'},
                   {'mode': 7, 'cockpit_origin': 'https://console.example.com'}]
            for data in bad:
                path.write_text(data if isinstance(data, str) else json.dumps(data))
                with self.subTest(data=data), self.assertRaises(SystemExit):
                    r.pi_entrance(path)
            target = Path(tmp) / 'elsewhere.json'
            target.write_text(json.dumps(good[0]))
            path.unlink()
            path.symlink_to(target)
            with self.assertRaises(SystemExit):
                r.pi_entrance(path)

    def test_pwa_mode_follows_the_device_entrance(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / 'pi-web-mode.json'
            vpn = {'mode': 'vpn', 'cockpit_origin': 'https://c.example.com', 'vpn_origin': 'https://d.example.ts.net'}
            self.assertEqual(r.pwa_mode(None, None, receipt), 'vpn')
            self.assertEqual(r.pwa_mode(vpn, 'vpn', receipt), 'vpn')
            receipt.write_text(json.dumps({'schema': 1, 'mode': 'cloudflare'}))
            self.assertEqual(r.pwa_mode(None, None, receipt), 'cloudflare')  # an installed PWA keeps its mode
            self.assertEqual(r.pwa_mode(vpn, None, receipt), 'vpn')  # the device's choice wins
            for entrance, deployed in ((vpn, 'cloudflare'), (None, 'vpn')):
                with self.assertRaises(SystemExit):
                    r.pwa_mode(entrance, deployed, receipt)

    def test_a_broken_pwa_receipt_stops_with_a_clear_message_unless_the_device_chose_a_mode(self):
        vpn = {'mode': 'vpn', 'cockpit_origin': 'https://c.example.com', 'vpn_origin': 'https://d.example.ts.net'}
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / 'pi-web-mode.json'
            broken = {'not json': '{"mode": "vpn"', 'a list': '["vpn"]', 'a text': '"vpn"',
                      'mode is a list': json.dumps({'schema': 1, 'mode': ['vpn']}),
                      'unknown mode': json.dumps({'schema': 1, 'mode': 'lan'}), 'no mode': '{}'}
            for case, text in broken.items():
                receipt.write_text(text)
                with self.subTest(case=case):
                    with self.assertRaises(SystemExit) as stopped:
                        r.pwa_mode(None, None, receipt)
                    self.assertIn('is not a PWA receipt', str(stopped.exception))
                    self.assertIn('Nothing was changed', str(stopped.exception))
                    # the device's own entrance decides; the receipt is not needed then
                    self.assertEqual(r.pwa_mode(vpn, 'vpn', receipt), 'vpn')
                    self.assertEqual(r.pwa_mode(vpn, None, receipt), 'vpn')
            target = Path(tmp) / 'elsewhere.json'
            target.write_text(json.dumps({'schema': 1, 'mode': 'cloudflare'}))
            receipt.unlink()
            receipt.symlink_to(target)
            with self.assertRaises(SystemExit):
                r.pwa_mode(None, None, receipt)

    def test_vpn_proxy_runs_on_the_locked_pwa_image_by_id(self):
        pwa = r.LOCK['containers']['woow-cockpit-pwa']
        tag = next(t for t in r.LOCK['images'][pwa['image_id']]['tags'] if '@' not in t)
        unit = ('[Unit]\nDescription=proxy\n\n[Container]\nImage={}\nContainerName=woow-pi-vpn-proxy\nNetwork=host\n'
                'NoNewPrivileges=true\n\n[Service]\nRestart=on-failure\n')
        with tempfile.TemporaryDirectory() as tmp:
            source, qdir = Path(tmp) / 'woow-pi-vpn-proxy.container', Path(tmp) / 'quadlet'
            source.write_text(unit.format(tag))
            with patch.object(r, 'QDIR', qdir), patch.object(r, 'run') as command:
                r.install_pi_vpn_proxy(source)
            installed = (qdir / 'woow-pi-vpn-proxy.container').read_text()
            self.assertEqual(re.findall(r'^Image=(.+)$', installed, re.M), [pwa['image']])
            self.assertEqual(re.findall(r'^Pull=(.+)$', installed, re.M), ['never'])
            self.assertEqual(installed.replace('Image=' + pwa['image'] + '\nPull=never', 'Image=' + tag), source.read_text())
            # restart (which also starts a stopped proxy): a running proxy must pick up the new unit and the
            # vpn-nginx.conf deploy.py just replaced (the container mounts that file)
            self.assertEqual([[str(a) for a in c.args[0]] for c in command.call_args_list],
                             [['systemctl', '--user', 'daemon-reload'],
                              ['systemctl', '--user', 'restart', 'woow-pi-vpn-proxy.service']])
            for text in (unit.format('docker.io/library/nginx:latest'),
                         unit.format(tag).replace('ContainerName=woow-pi-vpn-proxy', 'ContainerName=other')):
                source.write_text(text)
                (qdir / 'woow-pi-vpn-proxy.container').unlink(missing_ok=True)
                with self.subTest(text=text), patch.object(r, 'QDIR', qdir), patch.object(r, 'run') as command, \
                        self.assertRaises(SystemExit):
                    r.install_pi_vpn_proxy(source)
                command.assert_not_called()
                self.assertFalse((qdir / 'woow-pi-vpn-proxy.container').exists())

    def test_vpn_proxy_is_restarted_only_when_its_unit_or_nginx_file_changed(self):
        pwa = r.LOCK['containers']['woow-cockpit-pwa']
        tag = next(t for t in r.LOCK['images'][pwa['image_id']]['tags'] if '@' not in t)
        unit = ('[Unit]\nDescription={}\n\n[Container]\nImage=' + tag + '\nContainerName=woow-pi-vpn-proxy\nNetwork=host\n'
                'Volume=/etc/woowtech-cockpit/pi-web/vpn-nginx.conf:/etc/nginx/nginx.conf:ro\n\n[Service]\nRestart=on-failure\n')
        with tempfile.TemporaryDirectory() as tmp:
            source, qdir, nginx = Path(tmp) / 'source.container', Path(tmp) / 'quadlet', Path(tmp) / 'vpn-nginx.conf'
            source.write_text(unit.format('proxy'))
            nginx.write_text('server { listen 127.0.0.1:19095; }\n')

            def install(deploy):
                """Hash, let 'deploy.py' change what it changes, install; the systemctl action used."""
                with patch.object(r, 'QDIR', qdir), patch.object(r, 'PI_VPN_NGINX', nginx), \
                        patch.object(r, 'run') as command:
                    before = r.pi_vpn_proxy_files()
                    deploy()
                    r.install_pi_vpn_proxy(source, before=before)
                calls = [[str(a) for a in c.args[0]] for c in command.call_args_list]
                self.assertEqual(calls[0], ['systemctl', '--user', 'daemon-reload'])
                self.assertEqual([c[:2] for c in calls[1:]], [['systemctl', '--user']])
                self.assertEqual(calls[1][3], 'woow-pi-vpn-proxy.service')
                return calls[1][2]

            nothing = lambda: None
            self.assertEqual(install(nothing), 'restart')  # first install: no unit before
            self.assertEqual(install(nothing), 'start')  # rerun, same unit and nginx file: a running proxy stays
            self.assertEqual(install(lambda: nginx.write_text('server { listen 127.0.0.1:19096; }\n')), 'restart')
            self.assertEqual(install(nothing), 'start')
            self.assertEqual(install(lambda: source.write_text(unit.format('proxy, new unit'))), 'restart')
            self.assertEqual(install(nothing), 'start')
            self.assertEqual(install(nginx.unlink), 'restart')  # a missing file counts as a change too
            # without a hash from before deploy.py (an older caller) the proxy is restarted, as before
            with patch.object(r, 'QDIR', qdir), patch.object(r, 'PI_VPN_NGINX', nginx), patch.object(r, 'run') as command:
                r.install_pi_vpn_proxy(source)
            self.assertEqual([str(a) for a in command.call_args_list[-1].args[0]],
                             ['systemctl', '--user', 'restart', 'woow-pi-vpn-proxy.service'])

    def test_public_gateway_node_must_be_20_or_later(self):
        for version, ok in (('v20.20.2', True), ('v22.23.4', True), ('v18.19.1', False), ('', False)):
            with self.subTest(version=version), patch.object(
                    r.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, version + '\n', '')):
                problem = r.public_node_problem()
                self.assertEqual(problem is None, ok)
                if not ok:
                    self.assertIn('Node.js 20 or later', problem)
        with patch.object(r.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertIn('found none', r.public_node_problem())

    def test_verify_reports_the_pi_entrance_instead_of_a_legacy_gateway(self):
        cloudflare = {'mode': 'cloudflare', 'cockpit_origin': 'https://console.example.com'}
        vpn = {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com', 'vpn_origin': 'https://d.example.ts.net'}
        cases = [  # entrance, deployed, active units, passed
            (None, None, set(), True),
            (None, None, {'woowtech-piweb-gateway.service'}, False),
            (cloudflare, 'cloudflare', {'woowtech-piweb-gateway-public.service'}, True),
            (cloudflare, 'cloudflare', set(), False),
            (cloudflare, None, set(), False),
            (None, 'cloudflare', {'woowtech-piweb-gateway-public.service'}, False),
            (vpn, 'vpn', {'woow-pi-vpn-proxy.service'}, True),
            (vpn, 'vpn', {'woow-pi-vpn-proxy.service', 'woowtech-piweb-gateway-vpn.service'}, False),
            (vpn, 'cloudflare', {'woowtech-piweb-gateway-public.service'}, False)]
        for entrance, deployed, active, passed in cases:
            with self.subTest(entrance=entrance and entrance['mode'], deployed=deployed, active=active), \
                    patch.object(r, 'pi_entrance', return_value=entrance), \
                    patch.object(r, 'deployed_pi_mode', return_value=deployed), \
                    patch.object(r, 'unit_active', side_effect=lambda unit, user=False: unit in active):
                status = r.pi_entrance_status()
                self.assertEqual(status['passed'], passed, status)
        self.assertNotIn('woowtech-piweb-gateway.service', inspect.getsource(r.verify))

    def test_verify_reports_a_broken_entrance_file_instead_of_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pi-entrance.json'
            path.write_text(json.dumps({'mode': ['vpn'], 'cockpit_origin': 'https://console.example.com'}))
            with patch.object(r, 'PI_ENTRANCE', path), patch.object(r, 'deployed_pi_mode', return_value=None), \
                    patch.object(r, 'unit_active', return_value=False):
                status = r.pi_entrance_status()
            self.assertEqual(status['passed'], False)
            self.assertIn('is not a valid Pi entrance', status['error'])
        for error in (TypeError('unhashable'), ValueError('bad'), OSError('io')):
            with self.subTest(error=type(error).__name__), patch.object(r, 'pi_entrance', side_effect=error), \
                    patch.object(r, 'unit_active', return_value=False):
                self.assertEqual(r.pi_entrance_status(), {'passed': False, 'error': str(error)})

    def test_presentation_checks_reject_pwa_entrance_unit_and_brand_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, system, home, state, qdir = [root / name for name in ('repo', 'system', 'home', 'state', 'quadlet')]
            state.mkdir()
            qdir.mkdir()
            marker = system / 'etc/cockpit/branding/brand.json'
            marker.parent.mkdir(parents=True)
            marker.write_text('{"id":"apporo"}')
            (repo / 'pwa-gateway').mkdir(parents=True)
            (repo / 'pi-web-integration').mkdir()
            unit = qdir / 'woow-cockpit-pwa.container'
            unit.write_text('locked unit')
            (repo / 'pwa-gateway/woow-cockpit-pwa.container').write_bytes(unit.read_bytes())

            def renderer(files):
                # Writes FILES under the --output folder; records the arguments it was called with.
                script = 'import json,pathlib,sys\nroot=pathlib.Path(sys.argv[-1])\n'
                script += 'open(sys.argv[0] + ".args", "a").write(json.dumps(sys.argv[1:-1]) + "\\n")\n'
                script += 'for name, data in ' + repr(files) + '.items():\n p=root/name\n p.parent.mkdir(parents=True,exist_ok=True)\n p.write_text(data)\n'
                return script

            pwa_files = {'nginx.conf': 'locked routes', 'assets/manifest.webmanifest': 'apporo',
                         'assets/icon-192.png': 'image192', 'assets/icon-512.png': 'image512'}
            vpn = {'mode': 'vpn', 'cockpit_origin': 'https://console.example.com', 'vpn_origin': 'https://d.example.ts.net'}
            deployed_state = json.dumps({'schema': 1, 'mode': 'vpn', 'cockpit_origin': vpn['cockpit_origin'],
                                         'vpn_origin': vpn['vpn_origin']}, indent=2) + '\n'
            pi_files = {'usr/local/share/cockpit/woowpiweb/index.html': 'pi page', 'usr/local/share/cockpit/woowpiweb/config.js':
                        'origins', 'etc/woowtech-cockpit/pi-web/vpn-nginx.conf': 'proxy',
                        'etc/woowtech-cockpit/pi-web-mode.json': deployed_state}
            (repo / 'pwa-gateway/render.py').write_text(renderer(pwa_files))
            (repo / 'pi-web-integration/deploy.py').write_text(renderer(pi_files))
            pwa = home / '.local/share/woowtech-cockpit-pwa'
            for name, data in {**pwa_files, 'pi-web-mode.json': json.dumps({'schema': 1, 'mode': 'vpn'})}.items():
                p = pwa / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(data)
            for name, data in pi_files.items():
                p = system / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(data)
            check = lambda entrance=vpn, deployed=None: r.verify_presentation(
                repo, {'brand': 'apporo'}, system, home, entrance=entrance, deployed=deployed)
            # deployed=None: read the mode deploy.py recorded in the device's state file
            with patch.object(r, 'STATE', state), patch.object(r, 'QDIR', qdir), \
                    patch.object(r, 'pi_entrance', return_value=None):
                check()
                args = [json.loads(line) for line in (repo / 'pwa-gateway/render.py.args').read_text().splitlines()]
                self.assertEqual(args[-1], ['--brand', 'apporo', '--pi-web-mode', 'vpn', '--output'])
                args = [json.loads(line) for line in (repo / 'pi-web-integration/deploy.py.args').read_text().splitlines()]
                self.assertEqual(args[-1], r.deploy_args(vpn) + ['--output'])
                for path in (marker, unit, pwa / 'assets/icon-192.png', system / 'usr/local/share/cockpit/woowpiweb/config.js'):
                    old = path.read_bytes()
                    path.write_text('{"id":"woowtech"}' if path == marker else 'drift')
                    with self.subTest(path=path), self.assertRaises(ValueError):
                        check()
                    path.write_bytes(old)
                proxy = system / 'etc/woowtech-cockpit/pi-web/vpn-nginx.conf'
                proxy.unlink()
                with self.assertRaises(ValueError):  # a file deploy.py renders is missing on the device
                    check()
                proxy.write_text('proxy')
                check()
                # a device without an entrance: the Pi files are not looked at, but the PWA still is
                state_file = system / 'etc/woowtech-cockpit/pi-web-mode.json'
                state_file.unlink()
                check(entrance=None)
                with self.assertRaises(ValueError):  # configured but never deployed
                    check()
                state_file.write_text(deployed_state)
                # deployed without a configuration, or deployed in another mode, fails
                for entrance, deployed in ((None, 'vpn'), (vpn, 'cloudflare')):
                    with self.subTest(entrance=entrance, deployed=deployed), self.assertRaises(ValueError):
                        check(entrance=entrance, deployed=deployed)
                # the PWA receipt must name the mode of the device
                (pwa / 'pi-web-mode.json').write_text(json.dumps({'schema': 1, 'mode': 'cloudflare'}))
                with self.assertRaises(ValueError):
                    check()
                for text in ('["vpn"]', '"vpn"', '{"mode": "vpn"'):  # reported (ValueError), never an AttributeError
                    (pwa / 'pi-web-mode.json').write_text(text)
                    with self.subTest(receipt=text), self.assertRaises(ValueError):
                        check()

    def test_brand_action_runs_full_runtime_verification_and_propagates_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'device.json').write_text('{}')
            selection = {'brand': 'apporo', 'mode': 'development', 'ready': True}
            with patch.object(r, 'STATE', state), patch.object(r.brands, 'select', return_value=selection), \
                    patch.object(r.brands, 'prepare_source'), patch.object(r, 'device_address', return_value='192.0.2.20'), \
                    patch.object(r, 'preflight'), patch.object(r.os, 'umask'), \
                    patch.object(r, 'cockpit') as cockpit, patch.object(r, 'verify', return_value=False) as verify, \
                    patch.object(r, 'install_apps') as apps, \
                    patch('sys.argv', ['woow-release.py', 'brand', '--brand', 'apporo', '--development', '--cockpit-source', str(state)]):
                with self.assertRaises(SystemExit) as error:
                    r.main()
            self.assertEqual(error.exception.code, 1)
            cockpit.assert_called_once_with('192.0.2.20', selection, presentation_only=True)
            verify.assert_called_once_with(selection, allow_development=True)
            apps.assert_not_called()

    def test_base_apps_resume_is_not_disabled_by_a_development_brand_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'device.json').write_text('{}')
            selection = {'brand': 'apporo', 'mode': 'pending', 'ready': False, 'reason': 'development receipt'}
            with patch.object(r, 'STATE', state), patch.object(r.brands, 'select', return_value=selection), \
                    patch.object(r, 'device_address', return_value='192.0.2.20'), \
                    patch.object(r, 'preflight'), patch.object(r.os, 'umask'), \
                    patch.object(r, 'patch_first_boot'), patch.object(r, 'configure'), \
                    patch.object(r, 'install_apps') as apps, patch.object(r, 'cockpit') as cockpit, \
                    patch('sys.argv', ['woow-release.py', 'apps']):
                r.main()
            apps.assert_called_once_with(list(r.APPS))
            cockpit.assert_not_called()

    def test_installed_brand_or_source_mismatch_cannot_pass_verification(self):
        installed = {'brand': 'woowtech', 'mode': 'production', 'commit': 'a' * 40, 'tree': 'b' * 40}
        selected = {**installed, 'brand': 'apporo'}
        with patch.object(r.brands, 'verify_receipt', return_value=(installed, Path('/unused'))), \
                patch.object(r.subprocess, 'run') as command:
            result = r.verify_brand(selected)
        self.assertFalse(result['passed'])
        command.assert_not_called()

    def test_missing_production_receipt_is_not_accepted_as_legacy_woow(self):
        with patch.object(r.brands, 'verify_receipt', return_value=(None, None)), \
                patch.object(r.subprocess, 'run') as command:
            for brand in ('woowtech', 'apporo'):
                result = r.verify_brand({'brand': brand, 'mode': 'production'})
                self.assertFalse(result['passed'])
                self.assertFalse(result['release_eligible'])
        command.assert_not_called()

    def test_runtime_failures_are_never_hidden_and_development_is_not_release_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / 'state'
            state.mkdir()
            sources = state / 'sources'
            pins = sources / 'Woow_native_os_pi_agent/lib/pins.sh'
            pins.parent.mkdir(parents=True)
            pins.write_text('PIN_NODE_VERSION=1.2.3\nPIN_CLAUDE_VERSION=1.2.3\nPIN_CODEX_VERSION=1.2.3\n')
            (state / 'native-startup-overlay.json').write_text(json.dumps({'probe_timeout_ms': 30000, 'installed_sha256': 'digest'}))
            lock = {'sources': {'Woow_native_os_pi_agent': 'a' * 40}, 'native_pi_version': '1.2.3',
                    'platform_packages': {'podman': '1'}, 'containers': {'app': {'image_id': 'b' * 64}},
                    'external_authorizations': []}
            response = Mock()
            response.__enter__ = Mock(return_value=Mock(status=200))
            response.__exit__ = Mock(return_value=False)
            for mode, correct_image, allow_dev, expected in [('production', True, False, True),
                    ('production', False, False, False), ('development', True, False, False),
                    ('development', True, True, True), ('development', False, True, False)]:
                def command(args, **kw):
                    if str(args[0]) == 'git':
                        stdout = 'a' * 40 if 'rev-parse' in args else ''
                    elif '--version' in args:
                        stdout = '1.2.3'
                    elif args[0] == 'dpkg-query':
                        stdout = '1'
                    elif args[0] == 'apt-mark':
                        stdout = 'podman'
                    elif args[0] == 'systemctl':
                        stdout = '180s' if 'show' in args else 'active'
                    elif args[0] == 'podman':
                        stdout = json.dumps([{'Name': 'app', 'Image': ('b' if correct_image else 'c') * 64,
                                              'State': {'Running': True, 'Health': {'Status': 'healthy'}}}])
                    else:
                        raise AssertionError(args)
                    return subprocess.CompletedProcess(args, 0, stdout, '')
                with self.subTest(mode=mode, image=correct_image, allow=allow_dev), \
                        patch.object(r, 'LOCK', lock), patch.object(r, 'STATE', state), patch.object(r, 'SOURCES', sources), \
                        patch.object(r, 'NATIVE_CLIS', {}), patch.object(r, 'pi_entrance_status', return_value={'passed': True}), \
                        patch.object(r, 'IMAGE_BUILD_FILES', (home / 'no-build-marker', home / 'no-image-record')), \
                        patch.object(r.Path, 'home', return_value=home), patch.object(r.Path, 'is_file', return_value=True), \
                        patch.object(r, 'digest', return_value='digest'), patch.object(r.subprocess, 'run', side_effect=command), \
                        patch.object(r.urllib.request, 'urlopen', return_value=response), patch.object(r, 'save_json') as save, \
                        patch.object(r, 'verify_brand', return_value={'passed': True, 'mode': mode, 'release_eligible': mode == 'production'}), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(r.verify(allow_development=allow_dev), expected)
                    report = save.call_args.args[1]
                    self.assertEqual(report['runtime_passed'], correct_image)
                    self.assertEqual(report['passed'], correct_image and mode == 'production')
                    # a direct apply: the release's Node.js is reported, not required (this fixture has none installed)
                    self.assertIsNone(report['image_build'])
                    self.assertEqual(report['vendor_packages'],
                                     {'nodejs': {'version': None, 'release': r.VENDOR_NODEJS['version'], 'matches': False,
                                                 'required': False}})

    def test_verify_requires_the_release_node_on_an_image_build_only(self):
        release = r.VENDOR_NODEJS['version']
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / 'state'
            pins = state / 'sources/Woow_native_os_pi_agent/lib/pins.sh'
            pins.parent.mkdir(parents=True)
            pins.write_text('PIN_NODE_VERSION=1.2.3\nPIN_CLAUDE_VERSION=1.2.3\nPIN_CODEX_VERSION=1.2.3\n')
            (state / 'native-startup-overlay.json').write_text(json.dumps({'probe_timeout_ms': 30000, 'installed_sha256': 'digest'}))
            lock = {'sources': {'Woow_native_os_pi_agent': 'a' * 40}, 'native_pi_version': '1.2.3',
                    'platform_packages': {'podman': '1'}, 'containers': {'app': {'image_id': 'b' * 64}},
                    'external_authorizations': []}
            response = Mock()
            response.__enter__ = Mock(return_value=Mock(status=200))
            response.__exit__ = Mock(return_value=False)
            marker, record = home / 'build-machine.json', home / 'image.json'
            # (build marker, image record, nodejs dpkg answer, verify passes)
            cases = [(False, False, '', True), (False, False, 'installed 18.19.1+dfsg-6ubuntu5', True),
                     (False, False, 'installed ' + release, True),
                     (True, False, 'installed ' + release, True), (True, False, '', False),
                     (True, False, 'installed 18.19.1+dfsg-6ubuntu5', False), (True, False, 'installed 20.20.1-1nodesource1', False),
                     (True, False, 'config-files ' + release, False),
                     (False, True, 'installed ' + release, True), (False, True, '', False)]
            for has_marker, has_record, answer, expected in cases:
                for path, present in ((marker, has_marker), (record, has_record)):
                    path.unlink(missing_ok=True)
                    if present:
                        path.write_text('{}')

                def command(args, **kw):
                    if str(args[0]) == 'git':
                        stdout = 'a' * 40 if 'rev-parse' in args else ''
                    elif '--version' in args:
                        stdout = '1.2.3'
                    elif args[:3] == ['dpkg-query', '-W', '-f=${db:Status-Status} ${Version}']:
                        self.assertEqual(args[3], 'nodejs')
                        return subprocess.CompletedProcess(args, 0 if answer else 1, answer, '')
                    elif args[0] == 'dpkg-query':
                        stdout = '1'
                    elif args[0] == 'apt-mark':
                        stdout = 'podman'
                    elif args[0] == 'systemctl':
                        stdout = '180s' if 'show' in args else 'active'
                    elif args[0] == 'podman':
                        stdout = json.dumps([{'Name': 'app', 'Image': 'b' * 64,
                                              'State': {'Running': True, 'Health': {'Status': 'healthy'}}}])
                    else:
                        raise AssertionError(args)
                    return subprocess.CompletedProcess(args, 0, stdout, '')
                with self.subTest(marker=has_marker, record=has_record, answer=answer), \
                        patch.object(r, 'LOCK', lock), patch.object(r, 'STATE', state), patch.object(r, 'SOURCES', state / 'sources'), \
                        patch.object(r, 'NATIVE_CLIS', {}), patch.object(r, 'pi_entrance_status', return_value={'passed': True}), \
                        patch.object(r, 'IMAGE_BUILD_FILES', (marker, record)), \
                        patch.object(r.Path, 'home', return_value=home), patch.object(r.Path, 'is_file', return_value=True), \
                        patch.object(r, 'digest', return_value='digest'), patch.object(r.subprocess, 'run', side_effect=command), \
                        patch.object(r.urllib.request, 'urlopen', return_value=response), patch.object(r, 'save_json') as save, \
                        patch.object(r, 'verify_brand', return_value={'passed': True, 'mode': 'production', 'release_eligible': True}), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertIs(r.verify(), expected)
                    report = save.call_args.args[1]
                    image_build = marker if has_marker else record if has_record else None
                    self.assertEqual(report['image_build'], str(image_build) if image_build else None)
                    node = report['vendor_packages']['nodejs']
                    self.assertIs(node['required'], image_build is not None)
                    self.assertIs(node['matches'], answer == 'installed ' + release)
                    self.assertEqual(report['passed'], expected)

    def test_the_image_build_files_are_the_marker_and_the_record_of_the_build(self):
        spec = importlib.util.spec_from_file_location('imagelib_for_release', ROOT / 'image/imagelib.py')
        lib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lib)
        marker, record = r.IMAGE_BUILD_FILES
        self.assertEqual(marker, Path('/') / lib.BUILD_MARKER)
        self.assertIn("self.sudo_write('" + str(record) + "'", (ROOT / 'image/build.py').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            files = (Path(tmp) / 'marker', Path(tmp) / 'record')
            self.assertIsNone(r.image_build_file(files))
            files[1].symlink_to(Path(tmp) / 'nowhere')  # even a dangling link counts: verify only gets stricter
            self.assertEqual(r.image_build_file(files), files[1])
            files[0].write_text('{}')
            self.assertEqual(r.image_build_file(files), files[0])


if __name__ == '__main__':
    unittest.main()
