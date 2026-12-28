"""The Nextcloud overlay and patch_first_boot on the commits the selected release lock pins.

woow-release.py images and apps run patch_first_boot on the pinned sources; it applies
overlays/nextcloud-rootless-backup.patch with installer/patch-nextcloud-backup.py, which refuses a
source the overlay does not fit. The VM end-to-end run of 2026.12.27-rc1 found the overlay still made
for the 2026.11.15-rc1 pin: every build and install stopped at release-images. test_installer_overlays
reads the overlay's own lines and its Base header, which agree with themselves even when the overlay no
longer fits the real source; these tests apply it to the real source so it cannot drift again.

The checkouts come from WOOW_PINNED_SOURCES: one folder per repository at the commit the selected lock
pins (ci/build-lock/fetch-pinned-sources.py makes them). distribution.yml and the mutation check fetch
them and set WOOW_REQUIRE_PINNED_SOURCES=1, so there these tests fail instead of skipping without them.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

DIST = Path(__file__).resolve().parents[1]
PINNED = 'WOOW_PINNED_SOURCES'
REQUIRED = 'WOOW_REQUIRE_PINNED_SOURCES'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


overlays = load('installer_overlays_for_pinned_sources', Path(__file__).resolve().parent / 'test_installer_overlays.py')


def selected_lock():
    """The lock woow-release.py installs, which build.py builds from too."""
    return json.loads((DIST / 'releases' / overlays.installer_release() / 'lock.json').read_text())


class PinnedSources(unittest.TestCase):
    """Each checkout in WOOW_PINNED_SOURCES must be at its pinned commit and clean; the tests work on copies."""

    def setUp(self):
        self.root = os.environ.get(PINNED)
        if not self.root:
            if os.environ.get(REQUIRED) == '1':
                self.fail(f'{REQUIRED}=1 but {PINNED} is not set')
            self.skipTest(f'{PINNED} is not set (distribution.yml fetches the pinned sources)')
        if not shutil.which('git'):
            self.fail('git is not installed')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lock = selected_lock()

    def pinned_copy(self, repo, dest):
        source = Path(self.root) / repo
        commit = self.lock['sources'][repo]
        head = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'], capture_output=True, text=True)
        self.assertEqual(head.stdout.strip(), commit,
                         f'{repo}: the checkout in {PINNED} is not at the commit the selected lock pins')
        status = subprocess.run(['git', '-C', str(source), 'status', '--porcelain', '--untracked-files=all'],
                                capture_output=True, text=True)
        self.assertEqual((status.returncode, status.stdout), (0, ''), f'{repo}: the checkout is not clean')
        shutil.copytree(source, dest, symlinks=True)
        return dest

    @staticmethod
    def snapshot(root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*')
                if p.is_file() and not p.is_symlink() and '.git' not in p.relative_to(root).parts}

    def test_the_overlay_applies_to_the_nextcloud_commit_the_selected_lock_pins(self):
        source = self.pinned_copy('Woow_podman_nextcloud', Path(self.tmp.name) / 'nextcloud')
        before = self.snapshot(source)
        first = subprocess.run(['python3', '-I', str(overlays.SCRIPT), str(source)], capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, 'the overlay does not apply to the Nextcloud commit the selected lock '
                         'pins, so woow-release.py images stops every build and install there: rebase '
                         'overlays/nextcloud-rootless-backup.patch onto that commit. ' + first.stderr)
        after = self.snapshot(source)
        self.assertEqual(sorted(name for name in after if before.get(name) != after[name]),
                         sorted(overlays.pre_images(overlays.OVERLAY.read_text())))  # exactly the overlay's files
        self.assertEqual(set(after), set(before))
        backup, app = (source / 'scripts/backup.sh').read_text(), (source / 'scripts/app.sh').read_text()
        # PR #8's behaviour on the pinned source: one helper archives the configuration inside the
        # Podman user namespace and stops the backup when it cannot read it
        self.assertIn('app_backup_config "$html_dir" "$dest/config.tgz"', backup)
        self.assertNotIn('the backup has no config.tgz', backup)
        self.assertIn('ql_die "cannot access Nextcloud config in the Podman user namespace"', app)
        again = subprocess.run(['python3', '-I', str(overlays.SCRIPT), str(source)], capture_output=True, text=True)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.snapshot(source), after)
        for script in ('scripts/backup.sh', 'scripts/app.sh'):
            syntax = subprocess.run(['bash', '-n', str(source / script)], capture_output=True, text=True)
            self.assertEqual(syntax.returncode, 0, script + ': ' + syntax.stderr)

    def test_patch_first_boot_completes_on_the_pinned_sources_and_a_second_run_changes_nothing(self):
        release = load('woow_release_pinned_sources', DIST / 'installer/woow-release.py')
        sources = Path(self.tmp.name) / 'sources'
        for checkout in sorted(Path(self.root).iterdir()):
            self.pinned_copy(checkout.name, sources / checkout.name)
        script = ['python3', str(release.ROOT / 'installer/patch-nextcloud-backup.py')]
        real_run = release.run

        def run(args, **kwargs):  # the overlay script is the only command patch_first_boot runs
            self.assertEqual([str(a) for a in args[:2]], script, 'patch_first_boot ran another command')
            return real_run(args, **kwargs)
        with mock.patch.object(release, 'SOURCES', sources), mock.patch.object(release, 'run', side_effect=run):
            release.patch_first_boot()
            first = self.snapshot(sources)
            release.patch_first_boot()
        self.assertEqual(self.snapshot(sources), first)

        def text(path):
            return (sources / path).read_text()
        self.assertIn('app_backup_config "$html_dir" "$dest/config.tgz"', text('Woow_podman_nextcloud/scripts/backup.sh'))
        self.assertEqual(text('Woow_podman_nextcloud/systemd/nextcloud-cron.service').count('ExecCondition=/usr/bin/podman exec'), 1)
        for repo in ('Woow_podman_opendesign', 'Woow_podman_code_server_package', 'Woow_podman_omnigent_package'):
            for unit in sorted((sources / repo / 'quadlet').glob('*.container')):
                if 'UserNS=keep-id' in unit.read_text():
                    self.assertNotRegex(unit.read_text(), r'(?m)^TimeoutStartSec=(180|300)$', unit.name)
        cleanup = 'ExecStartPre=/usr/bin/podman rm --ignore --force open-design-nginx open-design-terminal open-design-mcp'
        self.assertEqual(text('Woow_podman_opendesign/quadlet/open-design.container').splitlines().count(cleanup), 1)
        gateway = re.findall(r'(?m)^REPO_GATEWAY_IMAGE=(.*)$', text('Woow_podman_odoo/scripts/common.sh'))
        self.assertEqual(gateway, [self.lock['containers']['odoo18-gateway']['image']])
        self.assertNotIn('  [[ $initialized == t ]] || odoo_tenant_init_base "$db"', text('Woow_podman_odoo/scripts/odoo-helpers.sh'))
        self.assertIn('{allow, {username, "woow"}, all, ["homeassistant/#"]}.\n', text('Woow_podman_emqx/config/acl.conf'))
        broker = text('Woow_podman_emqx/quadlet/emqx.container')
        self.assertEqual(broker.splitlines().count(release.EMQX_CLEANUP), 1)  # the recorded backport of a0f1eac
        self.assertNotIn('HealthCmd=emqx ctl status', broker)
        provision = text('Woow_podman_hermes/systemd/hermes-provision.service')
        self.assertIn('woow-provision --wait 900', provision)
        self.assertIn('TimeoutStartSec=1020', provision)

    def test_the_component_steps_fit_the_sources_the_selected_lock_pins(self):
        """woow-release.py components on the pinned MCP edge, watchdog and Headscale package: patch_images pins the
        units it installs, the package's own renderer renders the optional ngrok unit from its example settings
        (CI has no Headscale), the installers take the options the steps pass, and woow-release.py mcp installs each
        MCP product on the port the edge passes that product's token URLs to."""
        release = load('woow_release_pinned_components', DIST / 'installer/woow-release.py')
        sources = Path(self.tmp.name) / 'sources'
        for repo in ('Woow_podman_mcp_edge', 'Woow_podman_hc_watchdog', 'Woow_podman_vpn_headscale_package'):
            self.pinned_copy(repo, sources / repo)
        with mock.patch.object(release, 'SOURCES', sources), mock.patch.object(release, 'STATE', Path(self.tmp.name) / 'state'):
            release.patch_images()
            first = self.snapshot(sources)
            release.patch_images()
        self.assertEqual(self.snapshot(sources), first)
        edge = (sources / 'Woow_podman_mcp_edge/quadlet/woow-mcp-edge.container').read_text()
        self.assertIsNone(release.pinned_unit_problem(edge, 'woow-mcp-edge'))
        # the edge's own fixed product -> MCP admin port map: /<product>/private_<token>/mcp goes to 127.0.0.1:<port>
        conf = (sources / 'Woow_podman_mcp_edge/config/nginx.conf').read_text()
        block = re.search(r'map \$mcp_product \$mcp_port \{(.*?)\}', conf, re.S)
        self.assertIsNotNone(block, 'the pinned edge has no product -> MCP admin port map')
        ports = {product: int(port) for product, port in re.findall(r'(?m)^\s*([a-z0-9-]+)\s+(\d+);', block[1])}
        self.assertEqual(ports, dict(release.MCP_PRODUCTS),
                         'woow-release.py MCP_PRODUCTS must install each MCP product on the port the pinned edge maps it to')
        # headscale-mcp-admin's local origin names the port the edge passes its token URLs to, also over the settings
        # of an earlier install on another port (its installer keeps an existing origin unless --origin replaces it)
        stale = Path(self.tmp.name) / 'headscale-mcp-admin.env'
        for text in ('', 'MCP_ADMIN_PORT=18509\nHEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509\n'):
            stale.write_text(text)
            self.assertEqual(release.headscale_mcp_origins(dict(release.MCP_PRODUCTS)['headscale'], stale),
                             f"http://127.0.0.1:{ports['headscale']}")
        package = sources / 'Woow_podman_vpn_headscale_package'
        out = Path(self.tmp.name) / 'ngrok'
        rendered = subprocess.run(['bash', str(release.HEADSCALE_NGROK_RENDER), str(package),
                                   str(package / 'config/headscale.env.example'), str(out)], capture_output=True, text=True)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        text = (out / 'out/headscale-ngrok.container').read_text()
        self.assertIsNone(release.pinned_unit_problem(text, 'headscale-ngrok'))
        self.assertIn('Exec=http headscale-entrance:8081 --log stdout --inspect=false\n', text)
        self.assertIn('Secret=headscale-ngrok-authtoken,type=env,target=NGROK_AUTHTOKEN\n', text)  # the device's own token
        self.assertIn('Network=headscale.network\n', text)
        self.assertNotIn('@@', text)
        self.assertEqual(sorted(p.name for p in (out / 'out').iterdir()), ['headscale-ngrok.container'])
        # a settings file the package refuses (an unknown ngrok mode) stops the render
        bad = Path(self.tmp.name) / 'bad.env'
        bad.write_text((package / 'config/headscale.env.example').read_text().replace('HEADSCALE_NGROK_MODE=http',
                                                                                      'HEADSCALE_NGROK_MODE=udp'))
        refused = subprocess.run(['bash', str(release.HEADSCALE_NGROK_RENDER), str(package), str(bad),
                                  str(Path(self.tmp.name) / 'ngrok-bad')], capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        for repo in ('Woow_podman_mcp_edge', 'Woow_podman_hc_watchdog'):
            script = (sources / repo / 'scripts/install.sh').read_text()
            self.assertRegex(script, r'(?m)^\s+--yes(\s|\)| \|)', repo + ' install.sh no longer takes --yes')
            syntax = subprocess.run(['bash', '-n', str(sources / repo / 'scripts/install.sh')], capture_output=True, text=True)
            self.assertEqual(syntax.returncode, 0, repo + ': ' + syntax.stderr)
        watchdog = sources / 'Woow_podman_hc_watchdog/systemd'
        self.assertEqual(sorted(p.name for p in watchdog.iterdir()),
                         ['podman-hc-watchdog.path', 'podman-hc-watchdog.service', 'podman-hc-watchdog.timer'])

    def test_the_headscale_origin_passes_the_pinned_settings_validator(self):
        """The --origin woow-release.py mcp passes to the Headscale MCP admin, merged into its settings as the pinned
        installer does (the existing file, else its example), passes that installer's own validate_env.validate(): a
        mixed list of HTTPS origins and the local HTTP one is refused there, so it must never be produced."""
        release = load('woow_release_pinned_headscale_origin', DIST / 'installer/woow-release.py')
        mcp = self.pinned_copy(release.MCP_REPO, Path(self.tmp.name) / release.MCP_REPO)
        self.assertEqual(release.mcp_checkouts(self.lock)['headscale'][0], self.lock['sources'][release.MCP_REPO],
                         'headscale-mcp-admin is installed from the shared MCP checkout this test validates against')
        deploy = mcp / 'products/deploy/headscale'
        validator = load('pinned_headscale_validate_env', deploy / 'validate_env.py')
        example = (deploy / 'config/headscale-mcp-admin.env.example').read_text()
        port = str(dict(release.MCP_PRODUCTS)['headscale'])
        local, proxy = f'http://127.0.0.1:{port}', 'https://mcp.example.com'

        def setting(text, key):
            found = re.findall(rf'^{key}=(.*)$', text, re.M)
            return found[-1].strip().strip('"\'') if found else ''
        # the validator itself refuses a mixed list either way, so this test can fail
        for cookie in ('true', 'false'):
            with self.assertRaises(ValueError):
                validator.validate('127.0.0.1', port, f'{local},{proxy}', cookie, '')
        settings = Path(self.tmp.name) / 'headscale-mcp-admin.env'
        cases = {'a fresh install (the example)': None,
                 'an install on 18509': 'MCP_ADMIN_PORT=18509\nHEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509\n'
                                        'HEADSCALE_MCP_SECURE_COOKIE=false\n',
                 'a mixed list with secure cookies': f'HEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509,{proxy}\n'
                                                     'HEADSCALE_MCP_SECURE_COOKIE=true\n',
                 'a mixed list without secure cookies': f'HEADSCALE_MCP_ALLOWED_ORIGINS=http://127.0.0.1:18509,{proxy}\n'
                                                        'HEADSCALE_MCP_SECURE_COOKIE=false\n',
                 'a reverse proxy only, secure cookies': f'HEADSCALE_MCP_ALLOWED_ORIGINS={proxy}\nHEADSCALE_MCP_SECURE_COOKIE=true\n',
                 'a reverse proxy only, insecure cookies': f'HEADSCALE_MCP_ALLOWED_ORIGINS={proxy}\nHEADSCALE_MCP_SECURE_COOKIE=false\n'}
        for name, text in cases.items():
            with self.subTest(name):
                if text is None:
                    settings.unlink(missing_ok=True)
                else:
                    settings.write_text(text)
                origins = release.headscale_mcp_origins(int(port), settings)
                merged = example if text is None else text  # the installer starts from the file, else the example
                validator.validate('127.0.0.1', port, origins, setting(merged, 'HEADSCALE_MCP_SECURE_COOKIE'), '')
                self.assertEqual(origins, proxy if 'reverse proxy only, secure' in name or 'mixed list with secure' in name
                                 else local)


if __name__ == '__main__':
    unittest.main()
