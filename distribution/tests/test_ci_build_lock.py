"""The CI helpers of the build-from-release-lock branch and the workflows it changes."""
import hashlib
import importlib.util
import io
import json
import lzma
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock
import contextlib

DIST = Path(__file__).resolve().parents[1]
REPO = DIST.parent
HELPERS = DIST / 'ci/build-lock'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


index = load('check_vendor_index', HELPERS / 'check-vendor-index.py')
mutations = load('mutation_check', HELPERS / 'mutation-check.py')
platform_apt = load('run_platform_apt', HELPERS / 'run-platform-apt.py')
lib = load('imagelib_for_ci', DIST / 'image/imagelib.py')
DEB = b'not really a package'
PIN = {'package': 'nodejs', 'version': '20.20.2-1nodesource1', 'architecture': 'amd64',
       'url': 'https://deb.example.com/node_20.x/pool/main/n/nodejs/nodejs_20.20.2-1nodesource1_amd64.deb',
       'size': len(DEB), 'sha256': hashlib.sha256(DEB).hexdigest(),
       'apt_index': {'repository': 'https://deb.example.com/node_20.x', 'suite': 'nodistro', 'component': 'main',
                     'in_release': {'sha256': '0' * 64},
                     'packages_index': {'path': 'main/binary-amd64/Packages', 'size': 0, 'sha256': '0' * 64}}}


def packages_text(entries):
    return '\n\n'.join('\n'.join(f'{k}: {v}' for k, v in e.items()) for e in entries) + '\n'


def entry(**changes):
    base = {'Package': 'nodejs', 'Version': PIN['version'], 'Architecture': 'amd64',
            'Depends': 'libc6 (>= 2.28),\n python3', 'Filename': 'pool/main/n/nodejs/nodejs_20.20.2-1nodesource1_amd64.deb',
            'Size': str(PIN['size']), 'SHA256': PIN['sha256']}
    base.update(changes)
    return base


class VendorIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.packages = Path(self.tmp.name) / 'Packages'

    def release_for(self, data, path='main/binary-amd64/Packages'):
        digest = hashlib.sha256(data).hexdigest()
        return ('Origin: . nodistro\nSuite: nodistro\nMD5Sum:\n 0123 %d %s\nSHA256:\n %s %d Contents-amd64\n'
                ' %s %d %s\nSHA512:\n abcd %d %s\n') % (len(data), path, '1' * 64, 5, digest, len(data), path,
                                                        len(data), path)

    def check(self, entries, release=None):
        data = packages_text(entries).encode()
        self.packages.write_bytes(data)
        return index.check(PIN, self.release_for(data) if release is None else release, self.packages)

    def test_the_sha256_section_is_read_and_nothing_else(self):
        found = index.release_sha256(self.release_for(b'abc'))
        self.assertEqual(found['main/binary-amd64/Packages'], (hashlib.sha256(b'abc').hexdigest(), 3))
        self.assertEqual(set(found), {'Contents-amd64', 'main/binary-amd64/Packages'})

    def test_the_pinned_entry_of_the_signed_index_passes(self):
        others = [entry(Version='20.20.1-1nodesource1', SHA256='f' * 64), entry(Architecture='arm64', Size='1')]
        problems, notes = self.check([*others, entry()])
        self.assertEqual(problems, [])
        self.assertIn('Packages index: changed since it was recorded (entry checked)', notes)
        self.assertEqual(index.find_entry(self.packages.read_text(), 'nodejs', PIN['version'], 'amd64')['Depends'],
                         'libc6 (>= 2.28),\n python3')

    def test_any_difference_from_the_pin_or_the_signed_listing_fails(self):
        cases = {'other sha256': [entry(SHA256='e' * 64)], 'other size': [entry(Size='7')],
                 'other file': [entry(Filename='pool/main/n/nodejs/other.deb')], 'no entry': [entry(Version='18')],
                 'two entries': [entry(), entry()]}
        for case, entries in cases.items():
            with self.subTest(case=case):
                self.assertNotEqual(self.check(entries)[0], [])
        data = packages_text([entry()]).encode()
        for case, release in {'index not listed': self.release_for(data, path='main/binary-arm64/Packages'),
                              'index changed after signing': self.release_for(data + b'\n')}.items():
            with self.subTest(case=case):
                self.assertNotEqual(self.check([entry()], release=release)[0], [])

    def test_main_reads_the_pin_from_provenance_and_exits_non_zero_on_a_problem(self):
        provenance = Path(self.tmp.name) / 'provenance.json'
        provenance.write_text(json.dumps({'vendor_packages': {'packages': {'nodejs': PIN}}}))
        data = packages_text([entry()]).encode()
        self.packages.write_bytes(data)
        release = Path(self.tmp.name) / 'Release'
        release.write_text(self.release_for(data))
        argv = ['--provenance', str(provenance), '--package', 'nodejs', '--release-text', str(release),
                '--packages', str(self.packages)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(index.main(argv), 0)
        self.assertIn('as provenance.json records', out.getvalue())
        self.packages.write_bytes(packages_text([entry(SHA256='e' * 64)]).encode())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(index.main(argv), 1)
        self.assertIn('FAIL: ', out.getvalue())

    def test_the_recorded_nodejs_pin_has_what_the_workflow_reads(self):
        provenance = json.loads((DIST / 'releases/2026.12.27-rc1/provenance.json').read_text())
        pin = provenance['vendor_packages']['packages']['nodejs']
        for key in ('repository', 'suite', 'signing_key', 'in_release', 'packages_index'):
            self.assertIn(key, pin['apt_index'])
        self.assertEqual(pin['url'].rsplit('/', 1)[-1], 'nodejs_20.20.2-1nodesource1_amd64.deb')


class PlatformIndex(unittest.TestCase):
    """netavark and aardvark-dns: provenance.json platform_packages against the Ubuntu archive's signed index."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.provenance = json.loads((DIST / 'releases/2026.12.27-rc1/provenance.json').read_text())

    def test_the_section_index_is_used_for_each_package_and_an_xz_index_is_read_decompressed(self):
        pin = index.pin_of(self.provenance, 'platform_packages', 'netavark')
        self.assertEqual(pin['apt_index'], self.provenance['platform_packages']['apt_index'])
        self.assertEqual(pin['package'], 'netavark')
        entry = {'Package': 'netavark', 'Version': pin['version'], 'Architecture': 'amd64',
                 'Filename': pin['url'].removeprefix(pin['apt_index']['repository'] + '/'),
                 'Size': str(pin['size']), 'SHA256': pin['sha256']}
        other = dict(entry, Package='aardvark-dns', Version='1.4.0-5')
        data = lzma.compress(packages_text([other, entry]).encode())
        packages = Path(self.tmp.name) / 'Packages.xz'
        packages.write_bytes(data)
        path = pin['apt_index']['packages_index']['path']
        release = 'SHA256:\n %s %d %s\n' % (hashlib.sha256(data).hexdigest(), len(data), path)
        problems, _ = index.check(pin, release, packages)
        self.assertEqual(problems, [])
        packages.write_bytes(lzma.compress(packages_text([other, dict(entry, SHA256='e' * 64)]).encode()))
        release = 'SHA256:\n %s %d %s\n' % (hashlib.sha256(packages.read_bytes()).hexdigest(),
                                             packages.stat().st_size, path)
        self.assertNotEqual(index.check(pin, release, packages)[0], [])

    def test_main_takes_the_platform_section(self):
        provenance = Path(self.tmp.name) / 'provenance.json'
        provenance.write_text(json.dumps(self.provenance))
        pin = index.pin_of(self.provenance, 'platform_packages', 'aardvark-dns')
        entry = {'Package': 'aardvark-dns', 'Version': pin['version'], 'Architecture': 'amd64',
                 'Filename': pin['url'].removeprefix(pin['apt_index']['repository'] + '/'),
                 'Size': str(pin['size']), 'SHA256': pin['sha256']}
        packages = Path(self.tmp.name) / 'Packages.xz'
        packages.write_bytes(lzma.compress(packages_text([entry]).encode()))
        release = Path(self.tmp.name) / 'Release'
        release.write_text('SHA256:\n %s %d %s\n' % (hashlib.sha256(packages.read_bytes()).hexdigest(),
                                                      packages.stat().st_size, pin['apt_index']['packages_index']['path']))
        argv = ['--provenance', str(provenance), '--section', 'platform_packages', '--package', 'aardvark-dns',
                '--release-text', str(release), '--packages', str(packages)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(index.main(argv), 0)
        self.assertIn('aardvark-dns 1.4.0-5 amd64: the signed index lists size 880932', out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyError):
            index.main([*argv[:4], '--package', 'nodejs', *argv[6:]])  # not a platform package

    def test_the_platform_step_runner_refuses_outside_ci_and_records_one_install_run(self):
        with mock.patch.dict(platform_apt.os.environ, {'GITHUB_ACTIONS': ''}), \
                mock.patch.object(platform_apt.subprocess, 'run', side_effect=AssertionError('nothing runs')), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(platform_apt.main(['--i-am-a-throwaway-ci-runner']), 2)
        with mock.patch.object(platform_apt.release, 'vendor_nodejs_installed', return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            commands = platform_apt.recorded_commands()
        lock = platform_apt.release.LOCK['platform_packages']
        [install] = [c for c in commands if c[:3] == ['sudo', 'apt-get', 'install']]
        self.assertTrue({k + '=' + v for k, v in lock.items()} <= set(install))
        self.assertIn(['sudo', 'apt-mark', 'hold', *lock], commands)
        self.assertIn(['sudo', 'apt-get', 'update'], commands)
        # what it skips changes this machine beyond apt: drop-ins, linger, the user socket, swap
        skipped = [c for c in commands if not any(c[:len(p)] == p for p in platform_apt.APT)]
        self.assertTrue(skipped)
        self.assertFalse([c for c in skipped if 'apt-get' in c or 'apt-mark' in c])


class PlatformOnTheReleaseNode(unittest.TestCase):
    """run-platform-apt.py --vendor-nodejs: the platform step on top of the release Node.js (image builds)."""

    def test_the_install_names_no_ubuntu_node_on_top_of_the_release_node_and_it_must_stay(self):
        self.assertEqual(platform_apt.ubuntu_node_in(['sudo', 'apt-get', 'install', '-y', 'git', 'podman=4.9.3']), [])
        self.assertEqual(platform_apt.ubuntu_node_in(['sudo', 'apt-get', 'install', '-y', 'nodejs', 'git', 'npm=9.2.0']),
                         ['nodejs', 'npm=9.2.0'])
        with mock.patch.object(platform_apt.release, 'vendor_nodejs_installed', return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            [install] = [c for c in platform_apt.recorded_commands() if c[:3] == ['sudo', 'apt-get', 'install']]
        self.assertEqual(platform_apt.ubuntu_node_in(install), [])
        with mock.patch.object(platform_apt.release, 'vendor_nodejs_installed', return_value=False), \
                contextlib.redirect_stdout(io.StringIO()):
            [install] = [c for c in platform_apt.recorded_commands() if c[:3] == ['sudo', 'apt-get', 'install']]
        self.assertEqual(platform_apt.ubuntu_node_in(install), ['nodejs', 'npm'])  # the direct-apply variant
        release_node = platform_apt.release.VENDOR_NODEJS['version']
        cases = {
            'kept': ({'nodejs': release_node}, []),
            'replaced by Ubuntu nodejs and npm': ({'nodejs': '18.19.1+dfsg-6ubuntu5', 'npm': '9.2.0~ds1-2'}, 2),
            'removed': ({}, 1),
            'Ubuntu npm next to it': ({'nodejs': release_node, 'npm': '9.2.0~ds1-2'}, 1),
        }
        for name, (installed, expected) in cases.items():
            with self.subTest(name), mock.patch.object(platform_apt.release, 'installed_version', side_effect=installed.get):
                problems = platform_apt.vendor_node_kept()
                self.assertEqual(problems if expected == [] else len(problems), expected)

    def test_without_the_release_node_the_image_build_variant_runs_nothing(self):
        with mock.patch.dict(platform_apt.os.environ, {'GITHUB_ACTIONS': 'true'}), \
                mock.patch.object(platform_apt.release, 'vendor_nodejs_installed', return_value=False), \
                mock.patch.object(platform_apt.subprocess, 'run', side_effect=AssertionError('nothing runs')), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(platform_apt.main(['--i-am-a-throwaway-ci-runner', '--vendor-nodejs']), 1)
        self.assertIn('the release Node.js is not installed', err.getvalue())


class Mutations(unittest.TestCase):
    def test_every_mutation_names_a_file_and_tests_that_exist(self):
        for finding, what, path, old, new, tests in mutations.MUTATIONS:
            with self.subTest(what=what):
                self.assertTrue((REPO / path).is_file(), path)
                self.assertNotEqual(old, new)
                self.assertTrue(tests)
                for test in tests:
                    module, *_ = test.split('.')
                    self.assertTrue((DIST / 'tests' / (module + '.py')).is_file(), test)


class Workflows(unittest.TestCase):
    OWN = ('distribution.yml', 'build-lock-vendor-pins.yml')

    def text(self, name):
        return (REPO / '.github/workflows' / name).read_text()

    def jobs(self, text):
        body = text.split('\njobs:\n', 1)[1]
        return re.findall(r'^  ([A-Za-z0-9_-]+):\n((?:    .*\n|\n)*)', body, re.M)

    def test_every_workflow_job_has_a_timeout_and_runs_cancel_older_runs(self):
        for name in self.OWN:
            text = self.text(name)
            with self.subTest(workflow=name):
                self.assertIn('\nconcurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n'
                              '  cancel-in-progress: true\n', text)
                self.assertIn('\npermissions:\n  contents: read\n', text)
                jobs = self.jobs(text)
                self.assertTrue(jobs)
                for job, body in jobs:
                    minutes = re.search(r'^    timeout-minutes: (\d+)$', body, re.M)
                    self.assertTrue(minutes and 0 < int(minutes[1]) <= 330, job)

    def test_distribution_yml_keeps_its_triggers(self):
        head = self.text('distribution.yml').split('\npermissions:', 1)[0]
        self.assertEqual(head, "name: Reproducible Ubuntu distribution\non:\n  push:\n"
                               "    paths: ['README.md', 'distribution/**', '.github/workflows/distribution.yml']\n"
                               "  pull_request:\n"
                               "    paths: ['README.md', 'distribution/**', '.github/workflows/distribution.yml']")

    def test_the_vendor_pin_workflow_runs_only_for_its_branch_and_keeps_nothing(self):
        text = self.text('build-lock-vendor-pins.yml')
        trigger = text.split('\non:\n', 1)[1].split('\npermissions:', 1)[0]
        self.assertEqual(trigger, '  push:\n    branches: [feat/build-from-release-lock-20261227]\n  workflow_dispatch:')
        for word in ('secrets.', 'upload-artifact', 'pull_request', 'printenv', 'set -x'):
            self.assertNotIn(word, text)

    def test_the_platform_job_checks_the_signed_index_then_runs_the_platform_step(self):
        jobs = dict(self.jobs(self.text('build-lock-vendor-pins.yml')))
        body = jobs['platform-packages']
        self.assertIn('--section platform_packages', body)
        self.assertIn('test "$signer" = "$fingerprint"', body)
        self.assertIn('run-platform-apt.py --i-am-a-throwaway-ci-runner', body)
        self.assertLess(body.index('check-vendor-index.py'), body.index('run-platform-apt.py'))

    def test_the_nodejs_job_runs_the_platform_step_on_top_of_the_release_node(self):
        body = dict(self.jobs(self.text('build-lock-vendor-pins.yml')))['nodejs-20']
        self.assertIn('run-platform-apt.py --i-am-a-throwaway-ci-runner --vendor-nodejs', body)
        self.assertLess(body.index('run-vendor-step.py vendor-nodejs'), body.index('run-platform-apt.py'))
        self.assertNotIn('apt-get install -s -y $packages', body)  # no simulation stands in for the real run

    def test_gpgv_messages_stay_out_of_the_log(self):
        # gpgv names the signing key's user ID; only the VALIDSIG fingerprint is printed
        lines = [line for line in self.text('build-lock-vendor-pins.yml').splitlines() if line.strip().startswith('gpgv ')]
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIn('2> "$dir/gpgv.log"', line)

    def test_the_new_ci_files_carry_no_host_details(self):
        # the logs of this public repository's workflows are public
        paths = [REPO / '.github/workflows/build-lock-vendor-pins.yml', *sorted(HELPERS.glob('*.py'))]
        for path in paths:
            with self.subTest(path=path.name):
                self.assertEqual(lib.host_detail_findings(path.read_text()), [])


if __name__ == '__main__':
    unittest.main()
