"""Checks every committed release lock with the rules the installer applies to 2026.11.15-rc1.

Newer locks are not installed yet (woow-release.py still pins 2026.11.15-rc1), so these
tests keep them honest until the installer switches: same shape, immutable references,
provenance and brand material bound to the exact lock bytes, and no host details.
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


class ReleaseLocks(unittest.TestCase):
    def test_there_is_more_than_the_first_lock(self):
        self.assertIn('2026.12.27-rc1', locks())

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
        material = json.loads((MATERIALS / '2026.12.27-rc1-dual-brand.json').read_text())
        lock = locks()['2026.12.27-rc1']
        self.assertEqual(material['cockpit']['commit'], lock['sources']['Woow_cockpit'])

    def test_new_release_files_have_no_host_details(self):
        paths = [p for d in sorted(RELEASES.iterdir()) if d.is_dir() and d.name not in SCAN_EXEMPT
                 for p in sorted(d.rglob('*')) if p.is_file()]
        paths += sorted(MATERIALS.glob('*'))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(path=str(path.relative_to(DIST))):
                self.assertEqual(lib.host_detail_findings(path.read_text()), [])
                self.assertIsNone(re.search(r'(?<![\w.-])/root/', path.read_text()))


if __name__ == '__main__':
    unittest.main()
