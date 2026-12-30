"""Checks every committed release lock with the rules the installer applies to its own release.

woow-release.py installs 2026.12.30-rc1 (RELEASE); 2026.12.29-rc1, 2026.12.27-rc1 and 2026.11.15-rc1 stay
checked as earlier releases. Every lock gets the same rules: same shape, immutable
references, provenance and brand material bound to the exact lock bytes, the vendor
package pins, and no host details in the newer release files.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import unittest

DIST = Path(__file__).resolve().parents[1]
RELEASES = DIST / 'releases'
MATERIALS = DIST / 'brand-materials'
RC1 = json.loads((RELEASES / '2026.11.15-rc1/lock.json').read_text())
# Written before the host-detail scan existed; their evidence was reviewed by hand.
SCAN_EXEMPT = {'2026.11.15-rc1'}

spec = importlib.util.spec_from_file_location('imagelib_for_locks', DIST / 'image/imagelib.py')
lib = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lib)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def locks():
    return {d.name: json.loads((d / 'lock.json').read_text())
            for d in sorted(RELEASES.iterdir()) if (d / 'lock.json').is_file()}


def new_release_paths():
    paths = [p for d in sorted(RELEASES.iterdir()) if d.is_dir() and d.name not in SCAN_EXEMPT
             for p in sorted(d.rglob('*')) if p.is_file()]
    return paths + sorted(MATERIALS.glob('*'))


class ReleaseLocks(unittest.TestCase):
    def test_there_is_more_than_the_first_lock(self):
        self.assertIn('2026.12.27-rc1', locks())
        self.assertIn('2026.12.29-rc1', locks())
        self.assertIn('2026.12.30-rc1', locks())

    def test_the_new_lock_moves_only_the_three_updated_sources(self):
        # 2026.12.29-rc1 records the reference machine after its update of 2026-12-29: Cockpit add-ons 2026.12.28.1,
        # EMQX and Nextcloud moved; images, containers, packages and native assets are those of 2026.12.27-rc1.
        old, new = locks()['2026.12.27-rc1'], locks()['2026.12.29-rc1']
        moved = {repo for repo in new['sources'] if new['sources'][repo] != old['sources'].get(repo)}
        self.assertEqual(moved, {'Woow_cockpit', 'Woow_podman_emqx', 'Woow_podman_nextcloud'})
        self.assertEqual(list(new['sources']), list(old['sources']))
        self.assertEqual(new['sources']['Woow_cockpit'], '6c24bd78f4abce4fdd062e6e697bec2a6aac3e45')
        self.assertEqual(new['sources']['Woow_podman_emqx'], '6daacec498ca691c5e672c96cfc531ff158d27c0')
        self.assertEqual(new['sources']['Woow_podman_nextcloud'], '6fb1ed6f3edd8e6bbc292071972f47494881289b')
        for key in new:
            if key not in ('release', 'sources'):
                with self.subTest(key=key):
                    self.assertEqual(new[key], old[key])
        provenance = json.loads((RELEASES / '2026.12.29-rc1/provenance.json').read_text())
        self.assertEqual(provenance['backports'], [])
        self.assertEqual(provenance['pending_changes'], [])
        self.assertEqual(provenance['previous_release']['lock_sha256'], sha256(RELEASES / '2026.12.27-rc1/lock.json'))
        self.assertEqual((RELEASES / '2026.12.29-rc1/native-clis/claude/package-lock.json').read_bytes(),
                         (RELEASES / '2026.12.27-rc1/native-clis/claude/package-lock.json').read_bytes())
        self.assertEqual((RELEASES / '2026.12.29-rc1/native-clis/codex/package-lock.json').read_bytes(),
                         (RELEASES / '2026.12.27-rc1/native-clis/codex/package-lock.json').read_bytes())

    def test_the_lock_of_2026_12_30_moves_only_wave_1(self):
        # 2026.12.30-rc1 records the reference machine after wave 1 of 2026-12-30: Headscale, LiteLLM and n8n moved,
        # the litellm container runs the image the LiteLLM package built at its new commit, and the health-check
        # watchdog is now installed from the commit it was already locked at. Everything else is 2026.12.29-rc1.
        old, new = locks()['2026.12.29-rc1'], locks()['2026.12.30-rc1']
        moved = {repo for repo in new['sources'] if new['sources'][repo] != old['sources'].get(repo)}
        self.assertEqual(moved, {'Woow_podman_vpn_headscale_package', 'Woow_podman_litellm', 'Woow_podman_n8n'})
        self.assertEqual(list(new['sources']), list(old['sources']))
        self.assertEqual(new['sources']['Woow_podman_vpn_headscale_package'], 'de57cc5981714872ed82b4d3c2119d6b32bb9f74')
        self.assertEqual(new['sources']['Woow_podman_litellm'], '111dc60f6c5fc38e39710bc0bddec36935867c74')
        self.assertEqual(new['sources']['Woow_podman_n8n'], '5ebe1f07fdd72701e9c39d7e02d94695a013a77a')
        self.assertEqual(new['sources']['Woow_podman_hc_watchdog'], 'f232c9fe6d15df524cf4c3e938f4fe393cb36f33')
        litellm_old = '0ca4e364016e2951ec69e7837fab9610c29f121e79c9117593f964b8183e2ef0'
        litellm_new = 'a1421c9593f117faebb60452b0371dd943b8d87214edca062ddcf2a686cc9a0c'
        self.assertEqual(set(old['images']) - set(new['images']), {litellm_old})
        self.assertEqual(set(new['images']) - set(old['images']), {litellm_new})
        image = new['images'][litellm_new]
        self.assertTrue(image['private_material'])
        self.assertEqual(image['source_reference'], 'localhost/woow-litellm:1.104.0-0.3.22-r1')
        self.assertEqual(image['deployment_reference'], 'localhost/woow-release/litellm:a1421c9593f1')
        self.assertEqual(new['containers']['litellm'], {'image_id': litellm_new, 'image': image['deployment_reference']})
        self.assertEqual({k: v for k, v in new['containers'].items() if k != 'litellm'},
                         {k: v for k, v in old['containers'].items() if k != 'litellm'})
        self.assertEqual({k: v for k, v in new['images'].items() if k != litellm_new},
                         {k: v for k, v in old['images'].items() if k != litellm_old})
        for key in new:
            if key not in ('release', 'sources', 'images', 'containers'):
                with self.subTest(key=key):
                    self.assertEqual(new[key], old[key])
        provenance = json.loads((RELEASES / '2026.12.30-rc1/provenance.json').read_text())
        self.assertEqual(provenance['backports'], [])
        self.assertEqual(provenance['pending_changes'], [])
        self.assertEqual(provenance['previous_release']['release'], '2026.12.29-rc1')
        self.assertEqual(provenance['previous_release']['lock_sha256'], sha256(RELEASES / '2026.12.29-rc1/lock.json'))
        self.assertNotIn('packaged-from-reference', provenance['sources']['Woow_podman_hc_watchdog']['proof'])
        self.assertNotIn('Woow_podman_hc_watchdog', {gap['repo'] for gap in provenance['generator']['gaps']})
        for cli in ('claude', 'codex'):
            for name in ('package.json', 'package-lock.json'):
                self.assertEqual((RELEASES / f'2026.12.30-rc1/native-clis/{cli}/{name}').read_bytes(),
                                 (RELEASES / f'2026.12.29-rc1/native-clis/{cli}/{name}').read_bytes())

    def test_pinned_values_are_bare_full_commits(self):
        # Every commit value in the new provenances is a bare 40-character SHA; explanations go into their own field.
        for release in ('2026.12.29-rc1', '2026.12.30-rc1'):
            with self.subTest(release=release):
                self.check_pinned_values_are_bare_full_commits(release)

    def check_pinned_values_are_bare_full_commits(self, release):
        provenance = json.loads((RELEASES / release / 'provenance.json').read_text())

        def walk(value, path):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in ('commit', 'swap_to', 'main_commit', 'tree', 'locked', 'generator', 'source_commit',
                               'applies_to') and isinstance(item, str):
                        with self.subTest(path=path + '/' + key):
                            self.assertRegex(item, r'^[a-f0-9]{40}$')
                    walk(item, path + '/' + key)
            elif isinstance(value, list):
                for n, item in enumerate(value):
                    walk(item, f'{path}[{n}]')
        walk(provenance, '')

    def test_every_lock_has_the_rc1_shape(self):
        image_keys = set(next(iter(RC1['images'].values())))
        for name, lock in locks().items():
            with self.subTest(release=name):
                self.assertEqual(list(lock), list(RC1))
                self.assertEqual(lock['schema_version'], 1)
                self.assertEqual(lock['release'], name)
                for image in lock['images'].values():
                    self.assertEqual(set(image), image_keys)
                self.assertEqual(set(lock['native_assets']), {'piweb'})
                self.assertRegex(lock['native_assets']['piweb']['sha256'], r'^[a-f0-9]{64}$')

    def test_sources_and_images_are_immutable(self):
        for name, lock in locks().items():
            with self.subTest(release=name):
                for commit in lock['sources'].values():
                    self.assertRegex(commit, r'^[a-f0-9]{40}$')
                for ident, image in lock['images'].items():
                    self.assertRegex(ident, r'^[a-f0-9]{64}$')
                    self.assertEqual('sha256:' + ident, image['id'])
                    if not image['private_material']:
                        self.assertRegex(image['reference'], r'@sha256:[a-f0-9]{64}$')
                for container_name, container in lock['containers'].items():
                    self.assertNotRegex(container_name, r'immich|soak|test|rollback')
                    image = lock['images'][container['image_id']]
                    self.assertEqual(container['image'], image['deployment_reference'])
                used = {c['image_id'] for c in lock['containers'].values()}
                self.assertEqual(used, set(lock['images']))

    def test_woowtechbot_keeps_the_lock_internal_only(self):
        for name, lock in locks().items():
            if 'woowtechbot' in lock['containers']:
                with self.subTest(release=name):
                    self.assertIn('google-antigravity', lock['external_authorizations'])
                    self.assertIn('woowtechbot-internal-only', lock['external_authorizations'])

    def test_provenance_is_bound_to_the_lock(self):
        for name, lock in locks().items():
            path = RELEASES / name / 'provenance.json'
            if not path.exists():
                continue
            with self.subTest(release=name):
                provenance = json.loads(path.read_text())
                self.assertEqual(provenance['release'], name)
                self.assertEqual(provenance['lock_sha256'], sha256(RELEASES / name / 'lock.json'))
                self.assertEqual(set(provenance['sources']), set(lock['sources']))
                for repo, entry in provenance['sources'].items():
                    self.assertEqual(entry['commit'], lock['sources'][repo], repo)
                    self.assertTrue(entry['proof'] and set(entry['proof']) <= set(provenance['proof_methods']), repo)
                labels = {v.get('org.opencontainers.image.revision') for v in lock['mcp_provenance'].values()}
                self.assertEqual(labels, {build['commit'] for build in provenance['mcp_builds']})
                built = sorted(c for build in provenance['mcp_builds'] for c in build['containers'])
                self.assertEqual(built, sorted(lock['mcp_provenance']))

    def test_each_mcp_container_is_listed_under_the_build_of_its_revision(self):
        # The sets of revisions and containers can match while a container is listed under the
        # wrong build, so every container is checked against the commit of the build that lists it.
        for name, lock in locks().items():
            path = RELEASES / name / 'provenance.json'
            if not path.exists():
                continue
            provenance = json.loads(path.read_text())
            listed = [c for build in provenance['mcp_builds'] for c in build['containers']]
            with self.subTest(release=name):
                self.assertEqual(len(listed), len(set(listed)))  # one build per container
                self.assertEqual(set(listed), set(lock['mcp_provenance']))
            for build in provenance['mcp_builds']:
                for container in build['containers']:
                    with self.subTest(release=name, container=container):
                        self.assertEqual(lock['mcp_provenance'][container]['org.opencontainers.image.revision'],
                                         build['commit'])
            source = provenance['sources'].get('Woow_podman__mcp_server', {})
            builds = {build['commit']: sorted(build['containers']) for build in provenance['mcp_builds']}
            if 'second_build' in source:
                with self.subTest(release=name, source='Woow_podman__mcp_server'):
                    self.assertIn(source['commit'], builds)
                    self.assertEqual(sorted(source['second_build']['containers']),
                                     builds[source['second_build']['commit']])

    def test_brand_materials_are_bound_to_their_release(self):
        found = locks()
        for path in sorted(MATERIALS.glob('*.json')):
            with self.subTest(material=path.name):
                material = json.loads(path.read_text())
                self.assertEqual(material['schema_version'], 1)
                self.assertIn(material['base_release'], found)
                self.assertEqual(material['base_lock_sha256'],
                                 sha256(RELEASES / material['base_release'] / 'lock.json'))
                self.assertEqual(material['brands'], ['woowtech', 'apporo'])
                cockpit = material['cockpit']
                self.assertEqual(cockpit['repository'], 'https://github.com/WOOWTECH/Woow_cockpit.git')
                for key in ('commit', 'tree', 'main_commit'):
                    self.assertRegex(cockpit[key], r'^[a-f0-9]{40}$')

    def test_new_brand_material_installs_the_locked_cockpit(self):
        for release in ('2026.12.27-rc1', '2026.12.29-rc1', '2026.12.30-rc1'):
            with self.subTest(release=release):
                material = json.loads((MATERIALS / f'{release}-dual-brand.json').read_text())
                lock = locks()[release]
                self.assertEqual(material['cockpit']['commit'], lock['sources']['Woow_cockpit'])

    def test_pending_swaps_name_full_commits(self):
        for name in locks():
            path = RELEASES / name / 'provenance.json'
            if not path.exists():
                continue
            provenance = json.loads(path.read_text())
            pending = [p for entry in provenance['sources'].values() for p in entry.get('pending', [])]
            for change in pending + provenance.get('pending_changes', []):
                with self.subTest(release=name, change=change['change']):
                    if change['swap_to'] is not None:
                        self.assertRegex(change['swap_to'], r'^[a-f0-9]{40}$')
                    if 'requires' in change:  # a change that must be on the reference machine first
                        self.assertRegex(change['requires']['commit'], r'^[a-f0-9]{40}$')
                    self.assertTrue(change['status'])

    def test_host_local_changes_are_never_reapplied(self):
        # Decided 2026-12-27: the build never re-applies a hand edit of the reference machine. Each
        # one becomes a GitHub change or is dropped, so each records which of the two it is waiting for.
        statuses = ('pending: GitHub change or drop', 'resolved upstream by ', 'fixed upstream by ', 'dropped')
        for name in locks():
            path = RELEASES / name / 'provenance.json'
            if not path.exists():
                continue
            provenance = json.loads(path.read_text())
            edits = [e for entry in provenance['sources'].values() for e in entry.get('host_local_changes', [])]
            # every older component too: one without a status would pass unseen
            edits += [e for entry in provenance['sources'].values() for e in entry.get('older_components', [])]
            for edit in edits:
                with self.subTest(release=name, edit=edit['what']):
                    self.assertTrue(edit.get('status', '').startswith(statuses), edit.get('status'))

    def test_first_image_decisions_for_the_host_local_edits(self):
        # Decided 2026-12-27 for the first image: each edit is dropped, or fixed upstream and backported by the build.
        sources = json.loads((RELEASES / '2026.12.27-rc1/provenance.json').read_text())['sources']

        def status(repo, key, start):
            [entry] = [e for e in sources[repo][key] if e['what'].startswith(start)]
            return entry['status']

        code_server = sources['Woow_podman_code_server_package']['host_local_changes']
        self.assertEqual(len(code_server), 2)
        for entry in code_server:
            self.assertTrue(entry['status'].startswith('dropped: '), entry['what'])
        self.assertIn('WOOW_CONNECTOR_DATA_DIR', ' '.join(e['what'] for e in code_server))
        apps = status('Woow_cockpit', 'host_local_changes', 'apps page')
        self.assertTrue(apps.startswith('dropped for the first image'))
        self.assertIn('2026.12.27.1 (f6f74cd53efb)', apps)
        for start in ('Pi Web gateway system units', 'Pi Web gateway program'):
            self.assertTrue(status('Woow_cockpit', 'older_components', start).startswith('dropped: '), start)
        emqx = status('Woow_podman_emqx', 'host_local_changes', 'emqx.container')
        self.assertTrue(emqx.startswith('fixed upstream by Woow_podman_emqx #18 (a0f1eac0f295'))
        self.assertIn('backport', emqx)
        self.assertIn('25a2352d24a7', emqx)

    def test_remote_access_packages_are_pinned(self):
        for release in ('2026.12.27-rc1', '2026.12.29-rc1', '2026.12.30-rc1'):
            with self.subTest(release=release):
                self.check_remote_access_packages_are_pinned(release)

    def check_remote_access_packages_are_pinned(self, release):
        # Delivered devices are maintained through RustDesk or Tailscale (no SSH), so the
        # first image must install exactly the reference versions, from their vendors.
        lock = locks()[release]
        provenance = json.loads((RELEASES / release / 'provenance.json').read_text())
        packages = provenance['remote_access']['packages']
        self.assertEqual(set(packages), {'tailscale', 'rustdesk'})
        for name, entry in packages.items():
            with self.subTest(package=name):
                self.assertRegex(entry['version'], r'^\d+(\.\d+)+$')
                self.assertEqual(entry['architecture'], 'amd64')
                self.assertRegex(entry['sha256'], r'^[a-f0-9]{64}$')
                self.assertRegex(entry['url'], r'^https://[^\s]+\.deb$')
                self.assertGreater(entry['size'], 0)
                self.assertTrue(entry['proof'] and set(entry['proof']) <= set(provenance['proof_methods']))
                # platform_install would apt-get install them without their vendor sources.
                self.assertNotIn(name, lock['platform_packages'])

    def test_nodejs_20_is_pinned_from_its_vendor_signed_index(self):
        for release in ('2026.12.27-rc1', '2026.12.29-rc1', '2026.12.30-rc1'):
            with self.subTest(release=release):
                self.check_nodejs_20_is_pinned_from_its_vendor_signed_index(release)

    def check_nodejs_20_is_pinned_from_its_vendor_signed_index(self, release):
        # deploy.py of the pinned Cockpit needs Node.js 20 or later at /usr/bin/node for a cloudflare
        # Pi entrance; Ubuntu 24.04 ships 18. The image follows the reference machine's package.
        lock = locks()[release]
        provenance = json.loads((RELEASES / release / 'provenance.json').read_text())
        node = provenance['vendor_packages']['packages']['nodejs']
        self.assertEqual(set(provenance['vendor_packages']['packages']), {'nodejs'})
        self.assertEqual((node['version'], node['architecture'], node['node_version']),
                         ('20.20.2-1nodesource1', 'amd64', 'v20.20.2'))
        index = node['apt_index']
        self.assertEqual(index['repository'], 'https://deb.nodesource.com/node_20.x')
        self.assertEqual((index['suite'], index['component']), ('nodistro', 'main'))
        self.assertEqual(node['url'], index['repository'] + '/pool/main/n/nodejs/nodejs_20.20.2-1nodesource1_amd64.deb')
        self.assertEqual(index['in_release']['url'], index['repository'] + '/dists/nodistro/InRelease')
        self.assertEqual(index['packages_index']['path'], 'main/binary-amd64/Packages')
        self.assertRegex(index['signing_key']['fingerprint'], r'^[0-9A-F]{40}$')
        self.assertIn(index['signing_key']['fingerprint'], node['source'])
        self.assertTrue(index['signing_key']['url'].startswith('https://deb.nodesource.com/'))
        for item in (node, index['signing_key'], index['in_release'], index['packages_index']):
            self.assertRegex(item['sha256'], r'^[a-f0-9]{64}$')
        for item in (node, index['signing_key'], index['packages_index']):
            self.assertIs(type(item['size']), int)
            self.assertGreater(item['size'], 0)
        self.assertIn('vendor-signed-index', node['proof'])
        self.assertTrue(set(node['proof']) <= set(provenance['proof_methods']))
        # the release platform step would install Ubuntu's nodejs 18 instead
        self.assertNotIn('nodejs', lock['platform_packages'])
        # the Node.js 20 gap is closed, so it is no phase-2 blocker any more
        self.assertFalse([item for item in provenance['phase_2_blockers'] if 'Node.js 20' in item])

    def test_netavark_and_aardvark_dns_are_platform_packages_from_the_ubuntu_signed_index(self):
        for release in ('2026.12.27-rc1', '2026.12.29-rc1', '2026.12.30-rc1'):
            with self.subTest(release=release):
                self.check_netavark_and_aardvark_dns_are_platform_packages_from_the_ubuntu_signed_index(release)

    def check_netavark_and_aardvark_dns_are_platform_packages_from_the_ubuntu_signed_index(self, release):
        # Container networking of every Podman package (added 2026-12-28): the versions the reference
        # machine runs, from the Ubuntu archive, with the size and sha256 of its signed Packages index.
        lock = locks()[release]
        provenance = json.loads((RELEASES / release / 'provenance.json').read_text())
        section = provenance['platform_packages']
        self.assertEqual(set(section['packages']), {'netavark', 'aardvark-dns'})
        self.assertEqual({k: lock['platform_packages'][k] for k in section['packages']},
                         {'netavark': '1.4.0-4', 'aardvark-dns': '1.4.0-5'})
        self.assertEqual(lock['platform_packages']['podman'], '4.9.3+ds1-1ubuntu0.2')
        self.assertEqual(list(lock['platform_packages']), sorted(lock['platform_packages']))
        index = section['apt_index']
        self.assertEqual((index['repository'], index['suite'], index['component']),
                         ('https://archive.ubuntu.com/ubuntu', 'noble', 'universe'))
        self.assertEqual(index['in_release']['url'], index['repository'] + '/dists/noble/InRelease')
        self.assertEqual(index['packages_index']['path'], 'universe/binary-amd64/Packages.xz')
        self.assertEqual(index['signing_key']['fingerprint'], 'F6ECB3762474EDA9D21B7022871920D1991BC93C')
        for item in (index['in_release'], index['packages_index']):
            self.assertRegex(item['sha256'], r'^[a-f0-9]{64}$')
        for name, entry in section['packages'].items():
            with self.subTest(package=name):
                self.assertEqual(entry['version'], lock['platform_packages'][name])
                self.assertEqual(entry['architecture'], 'amd64')
                first = name[0]
                self.assertEqual(entry['url'], f'{index["repository"]}/pool/universe/{first}/{name}/'
                                               f'{name}_{entry["version"]}_amd64.deb')
                self.assertRegex(entry['sha256'], r'^[a-f0-9]{64}$')
                self.assertIs(type(entry['size']), int)
                self.assertGreater(entry['size'], 0)
                self.assertIn(index['signing_key']['fingerprint'], entry['source'])
                self.assertIn('vendor-signed-index', entry['proof'])
                self.assertTrue(set(entry['proof']) <= set(provenance['proof_methods']))

    def test_new_release_files_record_no_environment_values(self):
        # Host env and config files are recorded by variable NAME only.
        for path in new_release_paths():
            with self.subTest(path=str(path.relative_to(DIST))):
                self.assertIsNone(re.search(r'Environment="?[A-Za-z_][A-Za-z0-9_]*=', path.read_text()))

    def test_new_release_files_have_no_host_details(self):
        paths = new_release_paths()
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(path=str(path.relative_to(DIST))):
                self.assertEqual(lib.host_detail_findings(path.read_text()), [])
                self.assertIsNone(re.search(r'(?<![\w.-])/root/', path.read_text()))


if __name__ == '__main__':
    unittest.main()
