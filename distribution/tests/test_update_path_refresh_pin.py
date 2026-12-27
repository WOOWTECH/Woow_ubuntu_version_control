"""refresh-cockpit-pin.py of the update path: one command moves the pins to a newer Woow_cockpit release, or refuses.

Every test builds a small made-up Woow_cockpit history in a temporary git repository (release branches merged into
main like the real ones) and a made-up harness (owner block, run.sh, expected hashes), then runs the tool on them.
"""
import contextlib
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / 'ci/update-path/refresh-cockpit-pin.py'
spec = importlib.util.spec_from_file_location('update_path_refresh_pin', TOOL)
pin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pin)

MANAGE = '''import argparse


def main():
    parser = argparse.ArgumentParser(description='installer')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'install', 'verify'):
        s = sub.add_parser(name, help='%s the packages' % name)
        s.add_argument('--brand', choices=('woowtech', 'apporo'), default=None, help='brand profile')
        s.add_argument('--service-owner', action='append', help='rootless service owner')
'''
PARALLEL = '''import argparse
parser = argparse.ArgumentParser()
parser.add_argument('action', choices=['plan', 'install', 'verify', 'rollback'])
parser.add_argument('--config')
parser.add_argument('--pi-web-mode', choices=['cloudflare', 'vpn'], action='append')
'''
HELPER_OLD = "BOUND_REPLAY_ENGINES = ('2.0.3', '2.0.4', '2.0.5')\n"
HELPER = "# helper\nBOUND_REPLAY_ENGINES = ('2.0.3', '2.0.4', '2.0.5', '2.0.6', '2.0.7', '2.0.8')\n"
APPS = 'usr/local/share/cockpit/woowtechapps'
PLANNED = ['usr/local/lib/woowtech-cockpit-backup/VERSION', 'usr/local/libexec/woowtech-cockpit-services',
           f'{APPS}/README.md', f'{APPS}/app-settings.js', f'{APPS}/omnigent-settings.js']
EXPECTED_CHANGED = '\n'.join(PLANNED + ['var/lib/woowtech-cockpit/installed.json'])
SOURCES = {'usr/local/lib/woowtech-cockpit-backup/VERSION': 'VERSION',
           'usr/local/libexec/woowtech-cockpit-services': 'services/service-manager.py',
           f'{APPS}/README.md': 'apps-catalog/README.md', f'{APPS}/app-settings.js': 'apps-catalog/app-settings.js',
           f'{APPS}/omnigent-settings.js': 'apps-catalog/omnigent-settings.js'}
ENV = {**os.environ, 'GIT_AUTHOR_NAME': 'fixture', 'GIT_AUTHOR_EMAIL': 'fixture', 'GIT_COMMITTER_NAME': 'fixture',
       'GIT_COMMITTER_EMAIL': 'fixture', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
       'GIT_AUTHOR_DATE': '2026-12-27T12:00:00Z', 'GIT_COMMITTER_DATE': '2026-12-27T12:00:00Z'}


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'commit.gpgsign=false', '-c', 'init.defaultBranch=main',
                           *args], check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def write(repo, files):
    for path, content in files.items():
        target = Path(repo) / path
        if content is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


def commit(repo, message, files):
    write(repo, files)
    git(repo, 'add', '-A')
    git(repo, 'commit', '--quiet', '-m', message)
    return git(repo, 'rev-parse', 'HEAD')


def release(repo, version, files, pr, squash=False, merge=True):
    """A release/<version> branch from main with these changes, merged into main like a release pull request."""
    git(repo, 'checkout', '--quiet', '-b', f'release/{version}', 'main')
    files = {'VERSION': version + '\n', **files}
    commit(repo, f'Release {version}: made up', files)
    git(repo, 'checkout', '--quiet', 'main')
    if not merge:
        return None
    if squash:
        write(repo, files)
        git(repo, 'add', '-A')
        git(repo, 'commit', '--quiet', '-m', f'Release {version}: made up (#{pr})')
        git(repo, 'branch', '--quiet', '-D', f'release/{version}')
    else:
        git(repo, 'merge', '--quiet', '--no-ff', f'release/{version}', '-m',
            f'Merge pull request #{pr} from WOOWTECH/release/{version}', '-m', f'Release {version}')
    return git(repo, 'rev-parse', 'HEAD')


def build_base(root):
    """main: an old release, 2026.12.12.2 (what the reference machine runs), the hand-copied apps page files, then
    release 2026.12.27.2 (the pinned one)."""
    repo = Path(root) / 'cockpit'
    repo.mkdir()
    git(repo, 'init', '--quiet')
    commit(repo, 'start', {'VERSION': '2026.12.09.1\n', 'docs/notes.md': 'notes\n'})
    before = release(repo, '2026.12.12.2', {
        'apps-catalog/README.md': 'readme 1\n', 'apps-catalog/app-settings.js': 'settings 1\n',
        'apps-catalog/apps.css': 'css 1\n', 'apps-catalog/omnigent-settings.js': 'omnigent 1\n',
        'services/service-manager.py': HELPER_OLD, 'services/index.html': 'index\n', 'scripts/manage.py': MANAGE,
        'parallel-ingress/manage.py': PARALLEL, 'pi-web-integration/gateway.mjs': 'gateway\n',
        'backup-engine/systemd/woowtech-cockpit-backup-schedule.timer': 'timer 1\n'}, pr=39)
    hostlocal = commit(repo, 'apps page files (copied to the reference machine by hand)',
                       {'apps-catalog/app-settings.js': 'settings 2\n', 'apps-catalog/apps.css': 'css 2\n'})
    pinned = release(repo, '2026.12.27.2', {
        'apps-catalog/README.md': 'readme 2\n', 'apps-catalog/app-settings.js': 'settings 3\n',
        'apps-catalog/omnigent-settings.js': 'omnigent 2\n', 'services/service-manager.py': HELPER}, pr=57)
    return repo, {'before': before, 'hostlocal': hostlocal, 'pinned': pinned, 'pinned_tree': git(repo, 'rev-parse', 'HEAD^{tree}')}


def build_harness(root, repo, commits, block_extra=''):
    harness = Path(root) / 'harness'
    harness.mkdir()
    block = (f'# made-up owner block\nset -uo pipefail\n{block_extra}PIN_COMMIT={commits["pinned"]}\n'
             f'PIN_TREE={commits["pinned_tree"]}\nPIN_VERSION=2026.12.27.2\n'
             'REPO_URL=https://github.com/WOOWTECH/Woow_cockpit.git\n'
             f"EXPECTED_CHANGED='{EXPECTED_CHANGED}'\n"
             'echo "installing $PIN_VERSION ($PIN_COMMIT)"\n')
    (harness / 'owner-sudo-step.sh').write_text(block)
    (harness / 'owner-sudo-step.sha256').write_text(f'{hashlib.sha256(block.encode()).hexdigest()}  owner-sudo-step.sh\n')
    (harness / 'run.sh').write_text(
        '#!/usr/bin/env bash\n'
        f'COCKPIT_BEFORE={commits["before"]}   # release 2026.12.12.2\n'
        f'COCKPIT_HOSTLOCAL={commits["hostlocal"]} # hand-copied\n'
        "COCKPIT_HOSTLOCAL_FILES='app-settings.js apps.css' # those files\n"
        '# The release the owner block installs.\n'
        f'COCKPIT_AFTER={commits["pinned"]}\nCOCKPIT_AFTER_TREE={commits["pinned_tree"]}\n'
        'COCKPIT_AFTER_VERSION=2026.12.27.2\necho "checks for $COCKPIT_AFTER_VERSION"\n')
    lines = []
    for target in PLANNED:
        data = subprocess.run(['git', '-C', str(repo), 'cat-file', 'blob', f'{commits["pinned"]}:{SOURCES[target]}'],
                              check=True, capture_output=True).stdout
        lines.append(f'{hashlib.sha256(data).hexdigest()}  /{target}\n')
    (harness / 'expected-cockpit-after.sha256').write_text(''.join(lines))
    return harness


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = tempfile.mkdtemp(prefix='refresh-pin-template.')
        cls.template_repo, cls.commits = build_base(cls.template)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.template, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='refresh-pin.')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = Path(self.tmp) / 'cockpit'
        shutil.copytree(self.template_repo, self.repo)
        self.harness = build_harness(self.tmp, self.repo, self.commits)

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.harness.iterdir()}

    def run_tool(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pin.main(['--repo', str(self.repo), '--harness', str(self.harness), *args])
        return code, out.getvalue() + err.getvalue()

    def blob_sha(self, rev, path):
        data = subprocess.run(['git', '-C', str(self.repo), 'cat-file', 'blob', f'{rev}:{path}'], check=True,
                              capture_output=True).stdout
        return hashlib.sha256(data).hexdigest()

    def assert_refused(self, args, *phrases):
        before = self.snapshot()
        code, out = self.run_tool(*args)
        self.assertEqual(code, 3, out)
        self.assertIn('REFUSED (nothing written)', out)
        for phrase in phrases:
            self.assertIn(phrase, out)
        self.assertEqual(self.snapshot(), before, 'a refusal must not write anything')
        return out

    def assert_rewritten(self, new, version, out):
        block = (self.harness / 'owner-sudo-step.sh').read_text()
        run = (self.harness / 'run.sh').read_text()
        tree = git(self.repo, 'rev-parse', f'{new}^{{tree}}')
        self.assertIn(f'\nPIN_COMMIT={new}\n', block)
        self.assertIn(f'\nPIN_TREE={tree}\n', block)
        self.assertIn(f'\nPIN_VERSION={version}\n', block)
        self.assertIn(f'\nCOCKPIT_AFTER={new}\n', run)
        self.assertIn(f'\nCOCKPIT_AFTER_TREE={tree}\n', run)
        self.assertIn(f'\nCOCKPIT_AFTER_VERSION={version}\n', run)
        for old in (self.commits['pinned'], self.commits['pinned_tree'], '2026.12.27.2'):
            self.assertNotIn(old, block)
            self.assertNotIn(old, run)
        self.assertEqual((self.harness / 'owner-sudo-step.sha256').read_text(),
                         f'{hashlib.sha256(block.encode()).hexdigest()}  owner-sudo-step.sh\n')
        expected = (self.harness / 'expected-cockpit-after.sha256').read_text().splitlines()
        self.assertEqual(expected, [f'{self.blob_sha(new, SOURCES[t])}  /{t}' for t in PLANNED])
        self.assertIn('rewrote owner-sudo-step.sh', out)


class ContentOnly(Base):
    def test_a_release_that_only_changes_installed_file_content_moves_every_pin(self):
        new = release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n',
                                                   'docs/notes.md': 'notes 2\n', 'tests/test_x.py': 'x\n'}, pr=60)
        code, out = self.run_tool()
        self.assertEqual(code, 0, out)
        self.assert_rewritten(new, '2026.12.28.1', out)
        self.assertIn('installed        M apps-catalog/omnigent-settings.js -> /' + APPS + '/omnigent-settings.js', out)
        self.assertIn('not installed    2', out)
        self.assertIn('installer flags: the same', out)
        self.assertIn('plan on the reference machine (predicted): the same 6 files', out)
        # Run again: the release is now the pinned one.
        code, out = self.run_tool()
        self.assertEqual(code, 0, out)
        self.assertIn('nothing to do', out)

    def test_dry_run_reports_and_writes_nothing(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        before = self.snapshot()
        code, out = self.run_tool('--dry-run')
        self.assertEqual(code, 0, out)
        self.assertIn('would rewrite owner-sudo-step.sh', out)
        self.assertEqual(self.snapshot(), before)

    def test_a_squash_merged_release_pull_request_is_found(self):
        new = release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60,
                      squash=True)
        code, out = self.run_tool()
        self.assertEqual(code, 0, out)
        self.assertIn('squash-merged release pull request', out)
        self.assert_rewritten(new, '2026.12.28.1', out)

    def test_an_explicit_release_commit_and_the_release_branch_head(self):
        new = release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        head = git(self.repo, 'rev-parse', 'release/2026.12.28.1')
        code, out = self.run_tool('--release', head, '--dry-run')  # the branch head: same tree as main's merge
        self.assertEqual(code, 0, out)
        code, out = self.run_tool('--release', new)
        self.assertEqual(code, 0, out)
        self.assert_rewritten(new, '2026.12.28.1', out)


class Refusals(Base):
    def test_a_helper_change_waits_for_a_review(self):
        changed = HELPER + '# answers over-size values with the field refusal\n'
        new = release(self.repo, '2026.12.28.1', {'services/service-manager.py': changed}, pr=60)
        out = self.assert_refused([], 'helper: services/service-manager.py changed', '--reviewed helper')
        self.assertIn("helper BOUND_REPLAY_ENGINES: ('2.0.3', '2.0.4', '2.0.5', '2.0.6', '2.0.7', '2.0.8') -> ", out)
        code, out = self.run_tool('--reviewed', 'helper')
        self.assertEqual(code, 0, out)
        self.assertIn('helper: changed; reviewed by a person (--reviewed helper)', out)
        self.assert_rewritten(new, '2026.12.28.1', out)

    def test_a_helper_without_engine_2_0_8_is_refused_even_when_reviewed(self):
        release(self.repo, '2026.12.28.1', {'services/service-manager.py': HELPER_OLD}, pr=60)
        self.assert_refused(['--reviewed', 'helper'], 'replay-binding')

    def test_parallel_entrance_sources_wait_for_a_review(self):
        new = release(self.repo, '2026.12.28.1', {'pi-web-integration/gateway.mjs': 'gateway 2\n',
                                                   'parallel-ingress/render.py': 'render\n'}, pr=60)
        self.assert_refused([], 'parallel-ingress:', 'pi-web-integration/gateway.mjs', '--reviewed parallel-ingress')
        code, out = self.run_tool('--reviewed', 'parallel-ingress')
        self.assertEqual(code, 0, out)
        self.assert_rewritten(new, '2026.12.28.1', out)

    def test_new_installer_flags_are_refused_even_when_reviewed(self):
        flags = MANAGE + "        s.add_argument('--no-preview', action='store_true')\n"
        release(self.repo, '2026.12.28.1', {'scripts/manage.py': flags}, pr=60)
        out = self.assert_refused(['--reviewed', 'installer'], 'installer-flags: the arguments of scripts/manage.py')
        self.assertIn('--no-preview', out)
        self.assertIn('installer flags: CHANGED', out)

    def test_a_changed_parallel_installer_choice_counts_as_new_flags(self):
        release(self.repo, '2026.12.28.1', {'parallel-ingress/manage.py': PARALLEL.replace("'vpn'", "'vpn', 'lan'")},
                pr=60)
        self.assert_refused(['--reviewed', 'parallel-ingress'], 'installer-flags: the arguments of parallel-ingress/manage.py')

    def test_installer_code_with_the_same_flags_waits_for_a_review(self):
        new = release(self.repo, '2026.12.28.1', {'scripts/manage.py': MANAGE.replace('brand profile', 'the brand')
                                                   + '# a comment\n'}, pr=60)
        out = self.assert_refused([], 'installer: the installer code changed (scripts/manage.py)')
        self.assertIn('installer flags: the same', out)
        code, out = self.run_tool('--reviewed', 'installer')
        self.assertEqual(code, 0, out)
        self.assert_rewritten(new, '2026.12.28.1', out)

    def test_a_new_installed_file_changes_the_plan(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/new-page.js': 'new\n'}, pr=60)
        self.assert_refused([], 'plan-files:', 'apps-catalog/new-page.js was added')

    def test_a_removed_installed_file_changes_the_plan(self):
        release(self.repo, '2026.12.28.1', {'services/index.html': None}, pr=60)
        self.assert_refused([], 'plan-files:', 'services/index.html was removed')

    def test_a_changed_file_that_the_plan_does_not_list(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/apps.css': 'css 3\n'}, pr=60)
        self.assert_refused([], 'plan-files:', f'the plan would also change /{APPS}/apps.css')

    def test_a_planned_file_back_at_what_the_reference_machine_has(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/README.md': 'readme 1\n'}, pr=60)
        self.assert_refused([], 'plan-files:', 'would no longer list it')

    def test_the_hand_copied_file_counts_as_what_the_machine_has(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/app-settings.js': 'settings 2\n'}, pr=60)
        self.assert_refused([], 'plan-files:', f'/{APPS}/app-settings.js: 2026.12.28.1 ships what the reference machine')

    def test_a_unit_file_change_adds_a_daemon_reload(self):
        release(self.repo, '2026.12.28.1', {'backup-engine/systemd/woowtech-cockpit-backup-schedule.timer': 't2\n'}, pr=60)
        self.assert_refused([], 'plan-files:', 'daemon-reload')

    def test_a_commit_after_a_release_is_not_a_release(self):
        later = commit(self.repo, 'Omnigent settings: a fix after the release', {'apps-catalog/omnigent-settings.js': 'x\n'})
        self.assert_refused(['--release', later], 'is not a release')
        code, out = self.run_tool()  # newest: still the pinned release
        self.assertEqual(code, 0, out)
        self.assertIn('nothing to do', out)

    def test_an_older_release_is_refused(self):
        self.assert_refused(['--release', self.commits['before']], 'is not newer than the pinned 2026.12.27.2')

    def test_a_harness_whose_pins_disagree_is_refused(self):
        run = self.harness / 'run.sh'
        run.write_text(run.read_text().replace('COCKPIT_AFTER_VERSION=2026.12.27.2', 'COCKPIT_AFTER_VERSION=2026.12.27.1'))
        release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        self.assert_refused([], 'pin different releases')

    def test_expected_hashes_that_do_not_match_the_pin_are_refused(self):
        expected = self.harness / 'expected-cockpit-after.sha256'
        expected.write_text(expected.read_text().replace(expected.read_text()[:8], '00000000', 1))
        release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        self.assert_refused([], 'the file does not match the pin')

    def test_the_old_pin_named_outside_the_pin_lines_is_refused(self):
        shutil.rmtree(self.harness)
        self.harness = build_harness(self.tmp, self.repo, self.commits,
                                     block_extra='# installs release 2026.12.27.2\n')
        release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        self.assert_refused([], 'still named outside the pin lines in owner-sudo-step.sh line 3')


class Check(Base):
    def test_the_pinned_release_is_the_newest(self):
        code, out = self.run_tool('--check')
        self.assertEqual(code, 0, out)
        self.assertIn('OK: the pinned release 2026.12.27.2 is the newest release', out)

    def test_a_newer_merged_release(self):
        new = release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        code, out = self.run_tool('--check')
        self.assertEqual(code, 3, out)
        self.assertIn(f'NEWER: 2026.12.28.1 ({new})', out)

    def test_an_unmerged_newer_release_branch_means_wait(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60, merge=False)
        code, out = self.run_tool('--check')
        self.assertEqual(code, 4, out)
        self.assertIn('note: release/2026.12.28.1 exists but is not merged into main yet', out)
        self.assertIn('WAIT: release/2026.12.28.1 is newer than the pinned 2026.12.27.2 but not merged', out)
        self.assertNotIn('OK:', out)

    def test_an_older_unmerged_release_branch_does_not_matter(self):
        release(self.repo, '2026.12.20.1', {'docs/notes.md': 'abandoned\n'}, pr=50, merge=False)
        code, out = self.run_tool('--check')
        self.assertEqual(code, 0, out)
        self.assertIn('OK: the pinned release 2026.12.27.2 is the newest release', out)

    def test_a_newer_merged_release_comes_before_a_waiting_branch(self):
        release(self.repo, '2026.12.28.1', {'apps-catalog/omnigent-settings.js': 'omnigent 3\n'}, pr=60)
        release(self.repo, '2026.12.29.1', {'apps-catalog/omnigent-settings.js': 'omnigent 4\n'}, pr=61, merge=False)
        code, out = self.run_tool('--check')
        self.assertEqual(code, 3, out)
        self.assertIn('NEWER: 2026.12.28.1', out)

    def test_main_naming_a_newer_version_without_a_release(self):
        commit(self.repo, 'bump the version without a release pull request', {'VERSION': '2026.12.28.1\n'})
        code, out = self.run_tool('--check')
        self.assertEqual(code, 3, out)
        self.assertIn('main has VERSION 2026.12.28.1 but no merged release of it was found', out)

    def test_no_release_at_all_is_a_clear_answer(self):
        # A repository without any merged release and with a VERSION that is not a release version: exit 3 with a
        # message, not a traceback.
        empty = Path(self.tmp) / 'no-releases'
        empty.mkdir()
        git(empty, 'init', '--quiet')
        commit(empty, 'start', {'VERSION': 'development\n'})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pin.main(['--repo', str(empty), '--harness', str(self.harness), '--check'])
        text = out.getvalue() + err.getvalue()
        self.assertEqual(code, 3, text)
        self.assertIn('NO RELEASE FOUND', text)
        self.assertIn('main has VERSION development', text)


class Parts(unittest.TestCase):
    def test_cli_signature_ignores_help_texts_but_not_choices(self):
        base = pin.cli_signature(MANAGE)
        self.assertEqual(base, pin.cli_signature(MANAGE.replace("help='brand profile'", "help='the brand'")))
        self.assertNotEqual(base, pin.cli_signature(MANAGE.replace("('woowtech', 'apporo')", "('woowtech',)")))
        self.assertIsNone(pin.cli_signature('def broken(:\n'))

    def test_classify(self):
        self.assertEqual(pin.classify('services/service-manager.py'),
                         ('helper', 'usr/local/libexec/woowtech-cockpit-services'))
        self.assertEqual(pin.classify('apps-catalog/omnigent-settings.js'), ('installed', f'{APPS}/omnigent-settings.js'))
        self.assertEqual(pin.classify('VERSION'), ('installed', 'usr/local/lib/woowtech-cockpit-backup/VERSION'))
        self.assertEqual(pin.classify('pwa-gateway/render.py')[0], 'parallel-ingress')
        self.assertEqual(pin.classify('scripts/pi_web_mode.py')[0], 'parallel-ingress')
        self.assertEqual(pin.classify('brands/apporo/brand.json')[0], 'installer')
        self.assertEqual(pin.classify('backup-engine/woowbackup/__pycache__/x.pyc'), ('not-installed', None))
        self.assertEqual(pin.classify('docs/current-state.md'), ('not-installed', None))
        self.assertEqual(pin.classify('README.md'), ('not-installed', None))
        for target in PLANNED:
            self.assertEqual(pin.source_of(target), SOURCES[target])
            self.assertEqual(pin.installed_target(SOURCES[target]), target)


if __name__ == '__main__':
    unittest.main()
