#!/usr/bin/env python3
"""Fetch the sources of the selected release lock that patch_first_boot edits, for the pinned-source tests.

woow-release.py images and apps run patch_first_boot on the pinned sources: the Nextcloud overlay
(installer/patch-nextcloud-backup.py) and edits of units and scripts in six more repositories. When the overlay
no longer fitted the Nextcloud commit of lock 2026.12.27-rc1, every build and every install stopped there (found by
the VM end-to-end run). distribution/tests/test_pinned_sources.py applies the overlay and runs patch_first_boot on
these checkouts; distribution.yml and the mutation check fetch them with this script and make those tests required
(WOOW_REQUIRE_PINNED_SOURCES=1).

    python3 -I distribution/ci/build-lock/fetch-pinned-sources.py DEST [REPOSITORY ...]

Without REPOSITORY: the sources patch_first_boot edits and the ones woow-release.py components installs from
(the MCP edge, the health-check watchdog and the Headscale package of the ngrok channel), and the MCP server
repository whose Headscale settings validator woow-release.py mcp must satisfy.

The lock is the one woow-release.py installs (its RELEASE). Each repository is public and fetched at the commit the
lock pins (git fetch --depth 1 of that commit from github.com/WOOWTECH, three tries) into DEST/<repository>; HEAD
must then be that commit. DEST must be new or empty. Nothing else is read or written.
"""
import argparse
import importlib.util
from pathlib import Path
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[3]
INSTALLER = REPO / 'distribution/installer/woow-release.py'
# The repositories patch_first_boot edits (a test compares this list with the function itself).
FIRST_BOOT_SOURCES = ('Woow_podman_nextcloud', 'Woow_podman_opendesign', 'Woow_podman_code_server_package',
                      'Woow_podman_omnigent_package', 'Woow_podman_odoo', 'Woow_podman_emqx', 'Woow_podman_hermes')
# The repositories whose pinned installers and templates woow-release.py components runs (test_pinned_sources renders
# and installs from them). Not Woow_cockpit (the Apporo tunnel unit is an overlay of this repository) and never
# woowtechbot (REFUSED).
COMPONENT_SOURCES = ('Woow_podman_mcp_edge', 'Woow_podman_hc_watchdog', 'Woow_podman_vpn_headscale_package')
# The repository whose installers woow-release.py mcp runs: test_pinned_sources checks the --origin it passes to the
# Headscale MCP admin against that installer's own settings validator.
MCP_SOURCES = ('Woow_podman__mcp_server',)
DEFAULT_SOURCES = FIRST_BOOT_SOURCES + COMPONENT_SOURCES + MCP_SOURCES
# Internal only: never fetched or built in public CI.
REFUSED = ('Woow_podman_woowtechbot',)
URL = 'https://github.com/WOOWTECH/{}.git'
TRIES = 3


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def selected_lock():
    """(release, lock) of the lock woow-release.py installs."""
    release = load('woow_release_pinned_sources', INSTALLER)
    return release.RELEASE, release.LOCK


def git(*args):
    return subprocess.run(['git', *(str(a) for a in args)], capture_output=True, text=True)


def fetch(dest, repo, commit):
    """Fetch repo at commit into dest/repo; None when HEAD is that commit, else what went wrong."""
    folder = dest / repo
    if git('init', '-q', folder).returncode:
        return 'git init failed'
    for attempt in range(1, TRIES + 1):
        result = git('-C', folder, 'fetch', '-q', '--depth', '1', URL.format(repo), commit)
        if result.returncode == 0:
            break
        if attempt < TRIES:
            time.sleep(10)
    else:
        return f'git fetch failed {TRIES} times: ' + (result.stderr.strip().splitlines() or [''])[-1]
    if git('-C', folder, 'checkout', '-q', '--detach', 'FETCH_HEAD').returncode:
        return 'git checkout of the fetched commit failed'
    head = git('-C', folder, 'rev-parse', 'HEAD').stdout.strip()
    return None if head == commit else f'HEAD is {head or "unknown"}, not the pinned commit'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('dest', type=Path, help='a new or empty folder; each repository goes to DEST/<repository>')
    parser.add_argument('repositories', nargs='*',
                        help='default: the repositories patch_first_boot edits and the component steps install from')
    args = parser.parse_args(argv)
    repositories = args.repositories or list(DEFAULT_SOURCES)
    release, lock = selected_lock()
    refused = [r for r in repositories if r in REFUSED or r not in lock['sources']]
    if refused:
        print(f'REFUSED: not a public source of lock {release} to fetch here: ' + ', '.join(refused), file=sys.stderr)
        return 2
    if args.dest.exists() and (not args.dest.is_dir() or any(args.dest.iterdir())):
        print(f'REFUSED: {args.dest} is not a new or empty folder', file=sys.stderr)
        return 2
    args.dest.mkdir(parents=True, exist_ok=True)
    problems = []
    for repo in repositories:
        commit = lock['sources'][repo]
        problem = fetch(args.dest, repo, commit)
        print(f'{repo} {commit} (lock {release}): ' + ('FAIL: ' + problem if problem else 'fetched'), flush=True)
        if problem:
            problems.append(repo)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
