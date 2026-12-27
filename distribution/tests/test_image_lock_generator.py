import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

DIST = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('golden_lock', DIST / 'image/lock-from-host.py')
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
FIXTURE = DIST / 'tests/fixtures/lock-host-facts.json'
RC1 = json.loads((DIST / 'releases/2026.11.15-rc1/lock.json').read_text())
A, B, C, D, E, F = ('a' * 64, 'b' * 64, 'c' * 64, 'd' * 64, 'e' * 64, 'f' * 64)


class LockGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.facts = json.loads(FIXTURE.read_text())
        self.previous = {'external_authorizations': ['model-providers'], 'sources': {'Woow_podman_homeassistant': '9' * 40},
                         'containers': {'homeassistant': {'image_id': A}, 'homeassistant-mcp': {'image_id': A}},
                         'images': {A: {'deployment_reference': 'localhost/woow-release/homeassistant-mcp:' + A[:12]}}}
        self.lock, self.report = gen.build_lock(self.facts, '2026.12.27-candidate', self.previous)

    def gaps(self, kind):
        return [g for g in self.report['gaps'] if g['kind'] == kind]

    def test_lock_has_exactly_the_rc1_keys(self):
        self.assertEqual(list(self.lock), list(RC1))
        self.assertEqual(self.lock['schema_version'], 1)
        self.assertEqual(set(self.lock['images'][A]), set(next(iter(RC1['images'].values()))))

    def test_excluded_and_mapped_containers(self):
        self.assertEqual(self.report['containers_excluded'], ['portable-odoo'])
        self.assertNotIn('portable-odoo', self.lock['containers'])
        repos = self.report['container_repos']
        self.assertEqual(repos['homeassistant'], {'repo': 'Woow_podman_homeassistant', 'how': 'quadlet-documentation'})
        self.assertEqual(repos['n8n-postgres']['how'], 'label:io.woowtech.app')
        self.assertEqual(repos['emqx-mcp-admin'], {'repo': 'Woow_podman__mcp_server', 'how': 'name-pattern'})
        self.assertEqual([g['container'] for g in self.gaps('container-without-source')], ['mystery'])

    def test_image_references_follow_the_release_rules(self):
        images = self.lock['images']
        ha = images[A]
        self.assertTrue(ha['private_material'])
        # deployment name kept from the earlier lock when that container still uses the image
        self.assertEqual(ha['deployment_reference'], 'localhost/woow-release/homeassistant-mcp:' + A[:12])
        self.assertEqual(ha['reference'], ha['deployment_reference'])
        postgres = images[B]
        self.assertFalse(postgres['private_material'])
        self.assertEqual(postgres['reference'], 'docker.io/library/postgres@sha256:' + '4' * 64)
        self.assertEqual(postgres['archive_format'], 'docker-archive')
        self.assertEqual(ha['archive_format'], 'oci-archive')
        self.assertEqual(images[D]['source_reference'], 'sha256:' + D)
        self.assertTrue(images[D]['private_material'])
        # a public image without a registry digest becomes private material and a gap
        self.assertTrue(images[F]['private_material'])
        self.assertEqual(len(self.gaps('public-image-without-digest')), 1)
        self.assertEqual(self.lock['containers']['homeassistant'], {'image_id': A, 'image': ha['deployment_reference']})

    def test_source_commits_use_the_strongest_evidence(self):
        sources = self.lock['sources']
        self.assertEqual(sources['Woow_podman_n8n'], '0c8ac412d0aa' + '0' * 28)  # package-dir beats an old pinned checkout
        self.assertEqual(sources['Woow_native_os_pi_agent'], 'c' * 40)  # peeled release tag of the installed version
        self.assertEqual(sources['Woow_cockpit'], 'd' * 40)  # release branch, noted as movable
        self.assertEqual(sources['Woow_podman_hermes'], '1234abc' + '0' * 33)  # short image revision expanded
        self.assertNotIn('Woow_podman_homeassistant', sources)  # only a feature-branch working checkout
        unknown = {g['repo']: g for g in self.gaps('source-commit-unknown')}
        self.assertIn('Woow_podman_homeassistant', unknown)
        hints = [c['evidence'] for c in unknown['Woow_podman_homeassistant']['candidates']]
        self.assertEqual(hints, ['working-checkout', 'previous-lock-same-images'])
        self.assertEqual(self.gaps('mcp-admin-revisions-differ')[0]['revisions'], ['0' * 40, '8' * 40])
        self.assertTrue(any('release/2026.12.12.2' in note for note in self.report['notes']))

    def test_mcp_provenance_native_assets_and_packages(self):
        self.assertEqual(self.lock['mcp_provenance']['emqx-mcp-admin'],
                         {'io.woowtech.canonical-source': '7' * 40, 'io.woowtech.release-build': 'local-build-1',
                          'org.opencontainers.image.revision': '8' * 40})
        self.assertEqual(self.lock['native_pi_version'], '1.4.0')
        self.assertTrue(self.lock['native_assets']['piweb']['url'].endswith('/v0.2.23/piweb-0.10.0-linux-x64.tar.gz'))
        self.assertIsNone(self.lock['native_assets']['piweb']['sha256'])
        self.assertEqual(len(self.gaps('piweb-sha256-unknown')), 1)
        self.assertNotIn('cockpit-ws', self.lock['platform_packages'])
        self.assertEqual(self.gaps('platform-package-missing')[0]['package'], 'cockpit-ws')

    def test_main_writes_a_lock_and_report_from_saved_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, report = Path(tmp) / 'lock.json', Path(tmp) / 'gaps.json'
            with contextlib.redirect_stdout(io.StringIO()):
                code = gen.main(['--release', 'x', '--output', str(out), '--report', str(report),
                                 '--facts-in', str(FIXTURE), '--piweb-sha256', '5' * 64])
            self.assertEqual(code, 0)
            lock = json.loads(out.read_text())
            self.assertEqual(lock['native_assets']['piweb']['sha256'], '5' * 64)
            self.assertEqual(json.loads(report.read_text())['host_detail_check'], 'passed')

    def test_main_refuses_a_lock_with_host_details(self):
        facts = json.loads(FIXTURE.read_text())
        facts['images'][A]['repo_tags'].append('10.20.30.40:5000/private/ha:1')
        with tempfile.TemporaryDirectory() as tmp:
            source, out = Path(tmp) / 'facts.json', Path(tmp) / 'lock.json'
            source.write_text(json.dumps(facts))
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = gen.main(['--release', 'x', '--output', str(out), '--facts-in', str(source)])
            self.assertEqual(code, 3)
            self.assertFalse(out.exists())
            self.assertIn('private-ipv4', err.getvalue())

    def test_helpers(self):
        self.assertEqual(gen.repo_from_url('https://github.com/WOOWTECH/Woow_podman_emqx.git'), 'Woow_podman_emqx')
        self.assertEqual(gen.repo_from_url('git@github.com:WOOWTECH/Woow_cockpit'), 'Woow_cockpit')
        self.assertIsNone(gen.repo_from_url('https://github.com/n8n-io/n8n'))
        self.assertEqual(gen.split_reference('docker.io/library/redis:8-alpine'), ('docker.io', 'docker.io/library/redis'))
        self.assertEqual(gen.split_reference('ghcr.io/x/y@sha256:' + '1' * 64), ('ghcr.io', 'ghcr.io/x/y'))
        self.assertEqual(gen.split_reference('registry.example.invalid:5000/a/b:1'),
                         ('registry.example.invalid:5000', 'registry.example.invalid:5000/a/b'))
        self.assertEqual(gen.split_reference('sha256:' + '1' * 64), (None, None))
        self.assertTrue(gen.EXCLUDE.search('lab1227-x') and gen.EXCLUDE.search('n8n-soak'))
        self.assertFalse(gen.EXCLUDE.search('n8n-postgres'))

    def test_host_reader_uses_read_only_commands(self):
        class Recorder:
            def __init__(self):
                self.calls = []

            def run(self, args, **kw):
                self.calls.append([str(a) for a in args])
                import subprocess
                return subprocess.CompletedProcess(args, 0, '[]', '')

        with tempfile.TemporaryDirectory() as home:
            recorder = Recorder()
            reader = gen.HostReader(home=home, runner=recorder)
            facts = reader.collect(['cockpit'])
            self.assertEqual(facts['containers'], [])
            allowed = {('podman', 'ps'), ('dpkg-query', '-W')}
            self.assertTrue(all(tuple(c[:2]) in allowed for c in recorder.calls), recorder.calls)


if __name__ == '__main__':
    unittest.main()
