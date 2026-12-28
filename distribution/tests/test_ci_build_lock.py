"""The CI helpers of the build-from-release-lock branch and the workflows it changes."""
import hashlib
import importlib.util
import inspect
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
apply_vendor = load('run_apply_vendor', HELPERS / 'run-apply-vendor.py')
pinned_sources = load('fetch_pinned_sources', HELPERS / 'fetch-pinned-sources.py')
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


class ApplyVendorUpdate(unittest.TestCase):
    """run-apply-vendor.py: apply's vendor step on a runner made to look like a device made from the image."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pin = apply_vendor.release.VENDOR_NODEJS

    def nodejs(self, version, architecture='amd64', **changes):
        base = {'Package': 'nodejs', 'Version': version, 'Architecture': architecture,
                'Filename': f'pool/main/n/nodejs/nodejs_{version}_{architecture}.deb', 'Size': '123', 'SHA256': 'a' * 64}
        base.update(changes)
        return base

    def test_the_earlier_build_is_the_newest_older_one_of_the_same_major_version(self):
        entries = [self.nodejs('20.20.2-1nodesource1'), self.nodejs('20.9.0-1nodesource1'),
                   self.nodejs('20.20.1-1nodesource1', 'arm64'), self.nodejs('20.19.5-1nodesource1'),
                   self.nodejs('18.20.8-1nodesource1'), self.nodejs('22.21.0-1nodesource1'),
                   self.nodejs('20.20.1-1nodesource1', Package='nodejs-doc')]
        chosen = apply_vendor.earlier_entry(packages_text(entries), self.pin)
        self.assertEqual(chosen['Version'], '20.19.5-1nodesource1')  # 20.19.5 > 20.9.0: numbers, not text
        pin = apply_vendor.earlier_pin(chosen, self.pin)
        self.assertEqual(pin['url'], self.pin['apt_index']['repository'] + '/pool/main/n/nodejs/nodejs_20.19.5-1nodesource1_amd64.deb')
        self.assertEqual((pin['size'], pin['sha256'], pin['version']), (123, 'a' * 64, '20.19.5-1nodesource1'))
        self.assertIsNone(apply_vendor.release.vendor_pin_problem('nodejs', pin))  # what apply's vendor step accepts
        with self.assertRaises(ValueError):
            apply_vendor.earlier_entry(packages_text([self.nodejs('20.20.2-1nodesource1'), self.nodejs('18.20.8-1nodesource1')]), self.pin)
        for filename in ('pool/../../x.deb', 'dists/x.deb', 'pool/main/n/nodejs/x.tar', '/pool/x.deb'):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                apply_vendor.earlier_pin(self.nodejs('20.19.5-1nodesource1', Filename=filename), self.pin)
        self.assertIsNone(apply_vendor.upstream('18.19.1+dfsg-6ubuntu5'))

    def test_the_index_must_be_the_one_the_signed_release_lists(self):
        packages = Path(self.tmp.name) / 'Packages'
        packages.write_bytes(b'Package: nodejs\n')
        path = self.pin['apt_index']['packages_index']['path']
        listed = 'SHA256:\n %s %d %s\n' % (hashlib.sha256(b'Package: nodejs\n').hexdigest(), 16, path)
        self.assertIsNone(apply_vendor.listed_problem(listed, packages, self.pin))
        for release in (listed.replace(path, 'main/binary-arm64/Packages'), listed.replace(' 16 ', ' 17 '), 'SHA256:\n'):
            with self.subTest(release=release):
                self.assertIsNotNone(apply_vendor.listed_problem(release, packages, self.pin))

    def test_the_image_record_is_written_by_build_py_s_own_commands(self):
        real_run = apply_vendor.subprocess.run

        def only_git(args, **kwargs):  # build.py reads the checkout's commit; nothing else may run
            self.assertEqual(args[:3], ['git', '-C', str(REPO)])
            return real_run(args, **kwargs)
        with mock.patch.dict(apply_vendor.os.environ, {'USER': 'service'}), \
                mock.patch.object(apply_vendor.subprocess, 'run', side_effect=only_git):
            commands = apply_vendor.image_record_commands(home=self.tmp.name)
        self.assertEqual([args for args, _ in commands], [['sudo', 'mkdir', '-p', '-m', '0755', '/etc/woow-image'],
                                                          ['sudo', 'tee', '/etc/woow-image/image.json'],
                                                          ['sudo', 'chmod', '0644', '/etc/woow-image/image.json']])
        record = json.loads(commands[1][1])
        self.assertEqual(record['release'], apply_vendor.release.RELEASE)
        self.assertEqual(record['service_user'], 'service')
        self.assertEqual(record['native_clis'], {name: pin['version'] for name, pin in apply_vendor.release.NATIVE_CLIS.items()})
        self.assertEqual(str(apply_vendor.release.IMAGE_BUILD_FILES[1]), apply_vendor.IMAGE_RECORD)

    def test_refuse_needs_nothing_changed_and_no_file_left(self):
        def refuse(*args, **kwargs):
            raise SystemExit('nodejs 20.20.2-1nodesource1: ... Nothing was changed.')
        home = Path(self.tmp.name)
        cases = [(refuse, False, 0), (lambda *a, **k: None, False, 1),  # it did not stop
                 (mock.Mock(side_effect=SystemExit('nodejs: something else')), False, 1), (refuse, True, 1)]
        for behaviour, leave_file, expected in cases:
            with self.subTest(behaviour=behaviour, leave_file=leave_file), \
                    mock.patch.object(apply_vendor.Path, 'home', return_value=home), \
                    mock.patch.object(apply_vendor.release, 'vendor_install', side_effect=behaviour) as step, \
                    mock.patch.object(apply_vendor.release, 'installed_version', return_value='20.19.5-1nodesource1'), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                stage = home / apply_vendor.release.VENDOR_DOWNLOADS
                stage.mkdir(parents=True, exist_ok=True)
                if leave_file:
                    (stage / 'nodejs.deb.partial').write_bytes(b'x')
                self.assertEqual(apply_vendor.cmd_refuse(None), expected)
                pins = [c.args[0]['nodejs'] for c in step.call_args_list]
                self.assertEqual(len(pins), 2)
                self.assertNotEqual(pins[0]['sha256'], self.pin['sha256'])
                self.assertNotEqual(pins[1]['url'], self.pin['url'])
                for leftover in stage.iterdir():
                    leftover.unlink()

    def test_check_needs_the_pin_no_npm_the_node_and_a_passing_required_vendor_check(self):
        good = {'nodejs': self.pin['version'], 'npm': None}
        status = {'nodejs': {'version': self.pin['version'], 'release': self.pin['version'], 'matches': True, 'required': True}}
        again = 'Preflight passed\nnodejs %s (provenance.json vendor_packages) is the installed one.\n' % self.pin['version']
        cases = [({}, status, again, 0), ({'nodejs': '20.19.5-1nodesource1'}, status, again, 1),
                 ({'npm': '9.2.0~ds1-2'}, status, again, 1),
                 ({}, {'nodejs': dict(status['nodejs'], required=False)}, again, 1),
                 ({}, {'nodejs': dict(status['nodejs'], matches=False)}, again, 1), ({}, {}, again, 1),
                 ({}, status, again + 'nodejs: installing the release package\n', 1)]
        for changes, vendor, second, expected in cases:
            installed = dict(good, **changes)

            def command(args, **kwargs):
                if args[0] == '/usr/bin/node':
                    return apply_vendor.subprocess.CompletedProcess(args, 0, self.pin['node_version'] + '\n', '')
                self.assertEqual(args[1:], ['-I', str(apply_vendor.INSTALLER), 'vendor'])
                return apply_vendor.subprocess.CompletedProcess(args, 0, second, '')
            with self.subTest(changes=changes, vendor=vendor, second=second), \
                    mock.patch.object(apply_vendor.release, 'installed_version', side_effect=installed.get), \
                    mock.patch.object(apply_vendor.release, 'image_build_file', return_value=Path(apply_vendor.IMAGE_RECORD)), \
                    mock.patch.object(apply_vendor.release, 'vendor_status', return_value=vendor), \
                    mock.patch.object(apply_vendor.subprocess, 'run', side_effect=command), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(apply_vendor.cmd_check(None), expected)

    def test_it_runs_only_inside_github_actions(self):
        with mock.patch.dict(apply_vendor.os.environ, {'GITHUB_ACTIONS': ''}), \
                mock.patch.object(apply_vendor.subprocess, 'run', side_effect=AssertionError('nothing runs')), \
                contextlib.redirect_stderr(io.StringIO()):
            for action in ('earlier', 'image-device', 'refuse', 'check'):
                self.assertEqual(apply_vendor.main([action, '--i-am-a-throwaway-ci-runner', '--release-text', 'R',
                                                    '--packages', 'P']), 2)


class PinnedSourcesFetch(unittest.TestCase):
    """fetch-pinned-sources.py: the checkouts the pinned-source tests run on (distribution.yml, mutation check)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / 'pinned'
        self.release = pinned_sources.load('woow_release_for_pinned_sources', DIST / 'installer/woow-release.py')

    def main(self, argv, heads=None, fetches=None):
        """main() with git recorded; heads: what rev-parse reports by repository (the pin by default); fetches:
        exit codes of the successive git fetch runs (0 when used up). Returns (exit code, commands, output)."""
        heads, fetches, commands = heads or {}, iter(fetches or []), []

        def git(args, **kwargs):
            args = [str(a) for a in args]
            commands.append(args)
            self.assertEqual(kwargs, {'capture_output': True, 'text': True})
            if args[-2:] == ['rev-parse', 'HEAD']:
                repo = Path(args[2]).name
                return pinned_sources.subprocess.CompletedProcess(args, 0, heads.get(repo, self.release.LOCK['sources'][repo]) + '\n', '')
            code = next(fetches, 0) if 'fetch' in args else 0
            return pinned_sources.subprocess.CompletedProcess(args, code, '', 'fatal: remote error' if code else '')
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(pinned_sources.subprocess, 'run', side_effect=git), \
                mock.patch.object(pinned_sources.time, 'sleep'), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pinned_sources.main(argv)
        return code, commands, out.getvalue() + err.getvalue()

    def test_the_default_repositories_are_the_ones_patch_first_boot_edits(self):
        edited = set(re.findall(r"'(Woow_[A-Za-z0-9_]+)", inspect.getsource(self.release.patch_first_boot)))
        self.assertEqual(set(pinned_sources.FIRST_BOOT_SOURCES), edited)
        self.assertLessEqual(set(pinned_sources.FIRST_BOOT_SOURCES), set(self.release.LOCK['sources']))
        self.assertEqual(pinned_sources.REFUSED, ('Woow_podman_woowtechbot',))  # internal only, never in public CI
        # and the sources the component steps install from: every component repository but the Cockpit (the Apporo
        # tunnel unit is an overlay here) and woowtechbot (refused)
        components = {spec['repo'] for spec in self.release.COMPONENTS.values()}
        self.assertEqual(set(pinned_sources.COMPONENT_SOURCES), components - {'Woow_cockpit', 'Woow_podman_woowtechbot'})
        # and the MCP server repository woow-release.py mcp installs from (its Headscale settings validator)
        self.assertEqual(pinned_sources.MCP_SOURCES, (self.release.MCP_REPO,))
        self.assertEqual(pinned_sources.DEFAULT_SOURCES,
                         pinned_sources.FIRST_BOOT_SOURCES + pinned_sources.COMPONENT_SOURCES + pinned_sources.MCP_SOURCES)
        self.assertFalse(set(pinned_sources.DEFAULT_SOURCES) & set(pinned_sources.REFUSED))

    def test_each_repository_is_fetched_at_the_commit_the_selected_lock_pins(self):
        code, commands, out = self.main([str(self.dest)])
        self.assertEqual(code, 0, out)
        self.assertEqual(len(commands), 4 * len(pinned_sources.DEFAULT_SOURCES))
        for number, repo in enumerate(pinned_sources.DEFAULT_SOURCES):
            folder, commit = str(self.dest / repo), self.release.LOCK['sources'][repo]
            self.assertEqual(commands[4 * number:4 * number + 4], [
                ['git', 'init', '-q', folder],
                ['git', '-C', folder, 'fetch', '-q', '--depth', '1', f'https://github.com/WOOWTECH/{repo}.git', commit],
                ['git', '-C', folder, 'checkout', '-q', '--detach', 'FETCH_HEAD'],
                ['git', '-C', folder, 'rev-parse', 'HEAD']])
            self.assertIn(f'{repo} {commit} (lock {self.release.RELEASE}): fetched', out)
        # a fetch that fails twice is tried a third time; three failures, or another HEAD, fail the run
        code, commands, out = self.main([str(Path(self.tmp.name) / 'again'), 'Woow_podman_nextcloud'], fetches=[1, 1, 0])
        self.assertEqual((code, sum('fetch' in c for c in commands)), (0, 3))
        code, commands, out = self.main([str(Path(self.tmp.name) / 'third'), 'Woow_podman_nextcloud'], fetches=[1, 1, 1])
        self.assertEqual((code, sum('fetch' in c for c in commands)), (1, 3))
        self.assertIn('FAIL: git fetch failed 3 times: fatal: remote error', out)
        code, commands, out = self.main([str(Path(self.tmp.name) / 'other'), 'Woow_podman_nextcloud'],
                                        heads={'Woow_podman_nextcloud': '0' * 40})
        self.assertEqual(code, 1)
        self.assertIn('FAIL: HEAD is ' + '0' * 40 + ', not the pinned commit', out)

    def test_an_internal_or_unknown_repository_or_a_used_folder_fetches_nothing(self):
        for argv in ([str(self.dest), 'Woow_podman_woowtechbot'], [str(self.dest), 'Woow_podman_nextcloud', 'Woow_unknown']):
            with self.subTest(argv=argv[1:]):
                code, commands, out = self.main(argv)
                self.assertEqual((code, commands), (2, []))
                self.assertIn('REFUSED: not a public source of lock', out)
        self.dest.mkdir()
        (self.dest / 'left').write_text('x')
        code, commands, out = self.main([str(self.dest)])
        self.assertEqual((code, commands), (2, []))
        self.assertIn('is not a new or empty folder', out)


class Mutations(unittest.TestCase):
    def test_the_targeted_tests_never_reuse_bytecode_of_another_mutation(self):
        # a .pyc stays valid while the source keeps its size and modification second: two mutations of one file with
        # the same size change, written within one second, would share the first one's bytecode
        with mock.patch.object(mutations.subprocess, 'run') as run:
            mutations.run_tests(Path('/copy'), ['test_x.T.test_y'])
        args, kwargs = run.call_args
        self.assertEqual(args[0][:4], [mutations.sys.executable, '-B', '-m', 'unittest'])
        self.assertEqual(args[0][-1], 'test_x.T.test_y')
        self.assertEqual(kwargs['cwd'], Path('/copy/distribution/tests'))
        self.assertEqual(kwargs['env']['PYTHONDONTWRITEBYTECODE'], '1')  # also for the Python programs a test starts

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
        # The public-hygiene change (PR #17) adds 'scripts/**' to both path lists; either form keeps the triggers,
        # so main stays green whichever of the two lands first.
        head = self.text('distribution.yml').split('\npermissions:', 1)[0]
        forms = []
        for scripts in ("", "'scripts/**', "):
            paths = f"    paths: ['README.md', 'distribution/**', {scripts}'.github/workflows/distribution.yml']"
            forms.append(f"name: Reproducible Ubuntu distribution\non:\n  push:\n{paths}\n  pull_request:\n{paths}")
        self.assertIn(head, forms)

    def test_the_vendor_pin_workflow_runs_on_main_for_its_inputs_and_keeps_nothing(self):
        # pushes to main that change the release lock, the installer, build.py, the build-lock helpers or the
        # workflow itself, and by hand; never on pull requests
        text = self.text('build-lock-vendor-pins.yml')
        trigger = text.split('\non:\n', 1)[1].split('\npermissions:', 1)[0]
        paths = ("['distribution/releases/2026.12.27-rc1/**', 'distribution/installer/**', "
                 "'distribution/image/build.py', 'distribution/ci/build-lock/**', "
                 "'.github/workflows/build-lock-vendor-pins.yml']")
        self.assertEqual(trigger, f'  push:\n    branches: [main]\n    paths: {paths}\n  workflow_dispatch:')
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

    def test_the_apply_job_updates_an_image_device_from_an_earlier_build(self):
        body = dict(self.jobs(self.text('build-lock-vendor-pins.yml')))['apply-vendor-update']
        order = ['check-vendor-index.py', 'run-apply-vendor.py earlier', 'run-apply-vendor.py image-device',
                 'run-apply-vendor.py refuse', 'woow-release.py vendor', 'run-platform-apt.py --i-am-a-throwaway-ci-runner --vendor-nodejs',
                 'run-apply-vendor.py check']
        self.assertEqual([body.index(step) for step in order], sorted(body.index(step) for step in order))
        self.assertIn('test "$signer" = "$fingerprint"', body)

    def test_the_apply_job_runs_the_vendor_step_without_package_lists_and_finds_them_refreshed(self):
        body = dict(self.jobs(self.text('build-lock-vendor-pins.yml')))['apply-vendor-update']
        step = body[body.index('sudo find /var/lib/apt/lists'):body.index('run-platform-apt.py')]
        vendor = step.index('python3 -I distribution/installer/woow-release.py vendor')
        self.assertLess(step.index('! -name lock -delete'), vendor)
        self.assertLess(vendor, step.index("-name '*_Packages*'"))
        self.assertIn('test "$count" -gt 0', step)
        # the step runs again only after its apt-get update failed, which installs nothing
        refusal = 'apt-get update could not refresh the package lists'
        self.assertIn(f"grep -q '{refusal}'", step)
        self.assertIn(refusal, (DIST / 'installer/woow-release.py').read_text())

    def test_the_vendor_pin_workflow_pins_its_actions_by_commit(self):
        text = self.text('build-lock-vendor-pins.yml')
        uses = re.findall(r'^ +(?:- )?uses: (\S+)(.*)$', text, re.M)
        self.assertEqual(len(uses), len(self.jobs(text)))  # one checkout in each job
        for action, comment in uses:
            self.assertRegex(action, r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}$')
        self.assertEqual(set(uses), {('actions/checkout@11d5960a326750d5838078e36cf38b85af677262', '  # v4.4.0')})

    def test_the_validate_job_fetches_the_pinned_sources_and_requires_their_tests(self):
        body = dict(self.jobs(self.text('distribution.yml')))['validate']
        fetch = body.index('python3 -I distribution/ci/build-lock/fetch-pinned-sources.py "$RUNNER_TEMP/pinned-sources"')
        self.assertLess(fetch, body.index('python3 -m unittest discover -s distribution/tests'))
        self.assertIn('echo "WOOW_PINNED_SOURCES=$RUNNER_TEMP/pinned-sources" >> "$GITHUB_ENV"', body)
        self.assertIn('echo "WOOW_REQUIRE_PINNED_SOURCES=1" >> "$GITHUB_ENV"', body)
        # the mutation check too: only the pinned-source tests meet the overlay mutations
        check = dict(self.jobs(self.text('build-lock-vendor-pins.yml')))['mutation-check']
        self.assertLess(check.index('fetch-pinned-sources.py "$RUNNER_TEMP/pinned-sources"'), check.index('mutation-check.py'))
        self.assertIn('echo "WOOW_REQUIRE_PINNED_SOURCES=1" >> "$GITHUB_ENV"', check)

    def test_gpgv_messages_stay_out_of_the_log(self):
        # gpgv names the signing key's user ID; only the VALIDSIG fingerprint is printed
        lines = [line for line in self.text('build-lock-vendor-pins.yml').splitlines() if line.strip().startswith('gpgv ')]
        self.assertEqual(len(lines), 3)  # nodejs-20, apply-vendor-update, platform-packages
        for line in lines:
            self.assertIn('2> "$dir/gpgv.log"', line)

    def test_the_new_ci_files_carry_no_host_details(self):
        # the logs of this public repository's workflows are public
        paths = [REPO / '.github/workflows/build-lock-vendor-pins.yml', REPO / '.github/workflows/distribution.yml',
                 *sorted(HELPERS.glob('*.py'))]
        for path in paths:
            with self.subTest(path=path.name):
                self.assertEqual(lib.host_detail_findings(path.read_text()), [])


if __name__ == '__main__':
    unittest.main()
