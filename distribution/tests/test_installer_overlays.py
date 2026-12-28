"""The Nextcloud source overlay fits the source the release lock pins.

woow-release.py images (patch_first_boot) runs installer/patch-nextcloud-backup.py on the pinned
Woow_podman_nextcloud checkout: it applies overlays/nextcloud-rootless-backup.patch (the reviewed
rootless configuration backup of Nextcloud PR #8), accepts a checkout that already has it, and
refuses any other source. The VM end-to-end run of 2026.12.27-rc1 found the overlay still made for
the 2026.11.15-rc1 pin: every build and install stopped at release-images.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

DIST = Path(__file__).resolve().parents[1]
OVERLAY = DIST / 'overlays/nextcloud-rootless-backup.patch'
SCRIPT = DIST / 'installer/patch-nextcloud-backup.py'


def installer_release():
    return re.search(r"^RELEASE = '([^']+)'$", (DIST / 'installer/woow-release.py').read_text(), re.M)[1]


def pre_images(patch_text):
    """file -> the lines its hunks expect (context and removed lines): a source the overlay fits."""
    files, current = {}, None
    for line in patch_text.splitlines():
        if line.startswith('--- a/'):
            current = files.setdefault(line[len('--- a/'):], [])
        elif current is None or line.startswith(('+++ ', '@@', 'diff --git ', 'index ')):
            continue
        elif line.startswith((' ', '-')):
            current.append(line[1:])
        elif line == '':
            current.append('')
    return {name: '\n'.join(lines) + '\n' for name, lines in files.items()}


class NextcloudOverlay(unittest.TestCase):
    def setUp(self):
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def source(self, name, files):
        root = Path(self.tmp.name) / name
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        return root

    def patch(self, source):
        return subprocess.run(['python3', '-I', str(SCRIPT), str(source)], capture_output=True, text=True)

    @staticmethod
    def snapshot(source):
        return {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob('*')
                if p.is_file() and '.git' not in p.relative_to(source).parts}

    def test_the_overlay_is_made_for_the_nextcloud_source_the_lock_pins(self):
        lock = json.loads((DIST / 'releases' / installer_release() / 'lock.json').read_text())
        base = re.search(r'^Base: Woow_podman_nextcloud ([0-9a-f]{40})$', OVERLAY.read_text(), re.M)
        self.assertIsNotNone(base, 'the overlay names the Nextcloud commit it was made for')
        self.assertEqual(base[1], lock['sources']['Woow_podman_nextcloud'],
                         'the lock pins another Nextcloud commit: rebase the overlay onto it (the patch script '
                         'refuses a source the overlay does not fit, which stops release-images)')

    def test_applies_once_accepts_its_own_result_and_refuses_another_source(self):
        fitting = self.source('fits', pre_images(OVERLAY.read_text()))
        first = self.patch(fitting)
        self.assertEqual(first.returncode, 0, first.stderr)
        backup, app = (fitting / 'scripts/backup.sh').read_text(), (fitting / 'scripts/app.sh').read_text()
        # PR #8's behaviour: one helper archives the configuration inside the Podman user namespace
        # and stops the backup when it cannot read it, instead of a backup without config.tgz
        self.assertIn('app_backup_config "$html_dir" "$dest/config.tgz"', backup)
        self.assertNotIn('the backup has no config.tgz', backup)
        self.assertIn('ql_die "cannot access Nextcloud config in the Podman user namespace"', app)
        patched = self.snapshot(fitting)
        again = self.patch(fitting)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.snapshot(fitting), patched)

        files = pre_images(OVERLAY.read_text())
        files['scripts/backup.sh'] = files['scripts/backup.sh'].replace('app_dump_roles', 'app_dump_roles_v2')
        other = self.source('other', files)
        before = self.snapshot(other)
        refused = self.patch(other)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('no files changed', refused.stderr)
        self.assertEqual(self.snapshot(other), before)


if __name__ == '__main__':
    unittest.main()
