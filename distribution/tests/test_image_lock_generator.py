import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

DIST = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('golden_lock', DIST / 'image/lock-from-host.py')
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
lib = gen.lib
FIXTURE = DIST / 'tests/fixtures/lock-host-facts.json'
RC1 = json.loads((DIST / 'releases/2026.11.15-rc1/lock.json').read_text())
A, B, C, D, E, F = ('a' * 64, 'b' * 64, 'c' * 64, 'd' * 64, 'e' * 64, 'f' * 64)
# Fake values only. Private addresses, e-mails, home paths and token shapes are put together at run time,
# so this public file holds none of them as a literal (repository hygiene scans look for those).
FAKE_PRIVATE_ADDRESS = '.'.join(('10', '20', '30', '40'))
FAKE_GITHUB_TOKEN = 'gh' + 'p_' + 'Ab1' * 12


def without_local_denylist(test):
    """Run TEST with an empty WOOW_HOST_DENYLIST, whatever the machine running the tests has set."""
    patcher = mock.patch.dict(os.environ, {lib.HOST_DENYLIST_ENV: ''})
    patcher.start()
    test.addCleanup(patcher.stop)


class LockGeneratorTests(unittest.TestCase):
    def setUp(self):
        without_local_denylist(self)  # the fixture is synthetic: a local deny list must not change the results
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
        documentation_tag = 'registry.example:5000/private/ha:1'

        def run(tag, denylist=''):
            facts = json.loads(FIXTURE.read_text())
            facts['images'][A]['repo_tags'].append(tag)
            with tempfile.TemporaryDirectory() as tmp:
                source, out = Path(tmp) / 'facts.json', Path(tmp) / 'lock.json'
                source.write_text(json.dumps(facts))
                with mock.patch.dict(os.environ, {lib.HOST_DENYLIST_ENV: denylist}), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                    code = gen.main(['--release', 'x', '--output', str(out), '--facts-in', str(source)])
                return code, (out.read_text() if out.exists() else None), err.getvalue()

        code, lock, _ = run(documentation_tag)
        self.assertEqual(code, 0)  # a documentation name alone is not a host detail
        self.assertIn(documentation_tag, lock)
        cases = {'private address': (FAKE_PRIVATE_ADDRESS + ':5000/private/ha:1', '', 'private-ipv4'),
                 'token-shaped value': ('registry.example/private/ha:' + FAKE_GITHUB_TOKEN, '', 'github-token'),
                 'entry of the local deny list': (documentation_tag, 'other-name, REGISTRY.example', 'local-denylist-2')}
        for case, (tag, denylist, finding) in cases.items():
            code, lock, err = run(tag, denylist)
            self.assertEqual(code, 3, case)
            self.assertIsNone(lock, case)  # nothing written
            self.assertIn('REFUSED', err, case)
            self.assertIn(finding, err, case)
            self.assertNotIn(FAKE_GITHUB_TOKEN, err, case)
            self.assertNotIn('registry.example', err.lower(), case)  # never the deny-listed value itself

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


class HostDetailFindingsTests(unittest.TestCase):
    """imagelib.host_detail_findings: names of what must not leave the machine, never the values."""

    def setUp(self):
        without_local_denylist(self)

    def test_documentation_values_are_not_host_details(self):
        text = ('Image=registry.example:5000/woow/app:1 192.0.2.10 198.51.100.7 203.0.113.9 127.0.0.1 '
                'https://pi.example.test/x sha256:' + 'a' * 64 + ' rustdesk-1.5.1-x86_64.deb disk-variants ghp_short '
                'sk-short AKIA-not -----BEGIN PUBLIC KEY----- %h/.config/app\n')
        self.assertEqual(lib.host_detail_findings(text), [])

    def test_host_detail_patterns(self):
        cases = {'private-ipv4': FAKE_PRIVATE_ADDRESS + ':5000/private/ha:1',
                 'cgnat-ipv4': 'http://' + '.'.join(('100', '99', '0', '1')) + '/',
                 'email': 'builder' + '@' + 'example.com',
                 'home-path': 'WorkingDirectory=' + '/' + 'home' + '/builder/app'}
        for name, value in cases.items():
            self.assertEqual(lib.host_detail_findings('x ' + value + '\n'), [name], name)

    def test_tokens_and_private_keys_are_reported_by_name_only(self):
        cases = {'github-token': [FAKE_GITHUB_TOKEN, 'github' + '_pat_' + 'x1' * 30],
                 'openai-key': ['s' + 'k-' + 'Z' * 48, 's' + 'k-' + 'proj-' + 'Q7' * 24],
                 'aws-access-key': ['AK' + 'IA' + 'EXAMPLE0' * 2],
                 'private-key': ['-----BEGIN ' + kind + 'PRIVATE KEY-----' for kind in ('', 'RSA ', 'OPENSSH ')]}
        for name, values in cases.items():
            for value in values:
                found = lib.host_detail_findings('label: ' + value + '\n')
                self.assertEqual(found, [name], name)
                self.assertNotIn(value, json.dumps(found), name)

    def test_local_denylist_comes_from_the_environment_only(self):
        text = 'Image=registry.example/woow/app:1\nHostName=Fake-Box-01\n'
        self.assertEqual(lib.host_detail_findings(text), [])
        with mock.patch.dict(os.environ, {lib.HOST_DENYLIST_ENV: ' fake-box-01 , ,unused-name,REGISTRY.EXAMPLE '}):
            self.assertEqual(lib.host_denylist(), ['fake-box-01', 'unused-name', 'REGISTRY.EXAMPLE'])
            found = lib.host_detail_findings(text)
            self.assertEqual(found, ['local-denylist-1', 'local-denylist-3'])  # case-insensitive, by position
            self.assertFalse([f for f in found if 'fake' in f.lower() or 'registry' in f.lower()])
            self.assertEqual(lib.host_detail_findings(text, [('host-name', 'Fake-Box-01')]),
                             ['host-name', 'local-denylist-1', 'local-denylist-3'])
        with mock.patch.dict(os.environ, {lib.HOST_DENYLIST_ENV: ' , '}):
            self.assertEqual(lib.host_denylist(), [])
            self.assertEqual(lib.host_detail_findings(text), [])
        with mock.patch.dict(os.environ):
            os.environ.pop(lib.HOST_DENYLIST_ENV, None)
            self.assertEqual(lib.host_denylist(), [])
        self.assertEqual(lib.host_denylist({lib.HOST_DENYLIST_ENV: 'a,b'}), ['a', 'b'])
        self.assertEqual(lib.host_denylist({}), [])


if __name__ == '__main__':
    unittest.main()
