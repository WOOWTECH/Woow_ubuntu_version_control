#!/usr/bin/env python3
"""refresh-cockpit-pin.py: move the update path to a newer Woow_cockpit release in one command.

    refresh-cockpit-pin.py [--release newest|<commit>] [--repo DIR] [--reviewed AREA]... [--dry-run | --check]

The owner block (owner-sudo-step.sh) installs one Woow_cockpit release, pinned by its full commit, tree and VERSION.
This tool compares that pinned release with a newer one (by default the newest release: the newest release branch
merged into main or release pull request merged into main, by merge or squash; a release branch that is not merged
yet is not a release) in a Woow_cockpit git repository and prints
what changed in the installed files. When only installed file content changed -- the same installer flags, no change
to the parallel entrance installer or to the service helper, and the same plan files on the reference machine -- it
rewrites the pins in owner-sudo-step.sh (and owner-sudo-step.sha256), in run.sh and in expected-cockpit-after.sha256.
Otherwise it refuses, says why and writes nothing.

A refusal for the helper, the parallel entrance installer or the installer code (with unchanged flags) ends once a
person has read that change and found that the owner block needs nothing else: run again with --reviewed helper,
--reviewed parallel-ingress or --reviewed installer. Changed installer flags, changed plan files and a helper that no
longer binds settings engine 2.0.8 always need hand edits of the owner block (and its review); the tool then only
checks and rewrites the pins.

--check answers one question for the instructions' check 0: may the owner block be handed out, or is a newer release
there or on its way? Exit 0 (OK) when the pinned release is the newest merged release and no newer release branch
waits; 3 (NEWER, or look first) when a newer release is merged, main names a newer VERSION than any release found, no
merged release is found at all, or the pinned release is not the one main has; 4 (WAIT) when the pinned release is
the newest merged one but a newer release/<version> branch exists that is not merged into main yet: wait until it is
merged (then refresh) or gone, and run --check again.

--repo DIR uses an existing clone as it is (fetch it first); without it the tool makes a temporary bare clone of the
REPO_URL the owner block names. Nothing from the repository is executed: the tool reads files with git and parses the
installers' argument definitions with ast. Exit codes: 0 done (or nothing to do), 1 usage or environment error,
3 refused (nothing written); --check also uses 4 (above).

The source-to-installed map below mirrors scripts/manage.py desired_files() of Woow_cockpit (brand woowtech, the
reference machine's options: preview, services and backup on, no demo catalog). Any change to the installer itself
is refused until reviewed, so this map cannot silently go stale.
"""
import argparse
import ast
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SHA = r'[0-9a-f]{40}'
VERSION_RE = re.compile(r'\d{4}\.\d{2}\.\d{2}\.\d+')
# Subjects on main's first-parent history that mark a merged release pull request: a merge commit of a release branch,
# or a squash-merged pull request titled 'Release <version> ...' (GitHub appends ' (#N)').
MERGE_SUBJECT = re.compile(r"Merge (?:pull request #(\d+) from \S+?/|branch '?)release/(\S+?)'?(?: into \S+)?")
SQUASH_SUBJECT = re.compile(r'Release (\d{4}\.\d{2}\.\d{2}\.\d+)\b.*')

APPS = 'usr/local/share/cockpit/woowtechapps'
SERVICES = 'usr/local/share/cockpit/woowtechservices'
HELPER_TARGET = 'usr/local/libexec/woowtech-cockpit-services'
HELPER_SOURCE = 'services/service-manager.py'
BACKUP_UI = 'usr/local/share/cockpit/woowtechbackup'
BACKUP_LIB = 'usr/local/lib/woowtech-cockpit-backup'
BACKUP_HELPER = 'usr/local/libexec/woowtech-cockpit-backup'
UNIT_DIR = 'usr/local/lib/systemd/system'
UNIT_NAMES = ('woowtech-cockpit-backup-schedule.service', 'woowtech-cockpit-backup-schedule.timer')
BRAND = 'etc/cockpit/branding'
PREVIEW = 'usr/local/share/cockpit/woowtechpreview'
PODMAN = 'usr/share/cockpit/podman'
STATE = 'var/lib/woowtech-cockpit/installed.json'
SERVICE_PAGE_FILES = ('manifest.json', 'index.html', 'service.css', 'service.js')
# The parallel entrance installer and what it reads besides the common layer (render.py: the Pi page package, the
# Pi gateway, the PWA renderer; manage.py: the Pi Web mode check).
PARALLEL_PREFIXES = ('parallel-ingress/', 'pi-web-integration/', 'pwa-gateway/')
PARALLEL_FILES = ('scripts/pi_web_mode.py',)
# The installer itself and its brand rendering inputs.
INSTALLER_FILES = ('scripts/manage.py', 'scripts/brand_profile.py')
INSTALLER_PREFIXES = ('brands/',)
INSTALLER_CLIS = ('scripts/manage.py', 'parallel-ingress/manage.py')
REVIEWABLE = ('helper', 'parallel-ingress', 'installer')


class Refused(Exception):
    """The refresh needs a person: nothing is written."""


class Failure(Exception):
    """Usage or environment error."""


def hidden_or_cache(rest):
    parts = rest.split('/')
    return any(p == '__pycache__' or p.startswith('.') for p in parts) or rest.endswith(('.pyc', '.pyo'))


def installed_target(path):
    """The installed path (relative to /) of a source file, or None when the installer does not install it."""
    if path == 'VERSION':
        return f'{BACKUP_LIB}/VERSION'
    if path == HELPER_SOURCE:
        return HELPER_TARGET
    head, _, rest = path.partition('/')
    if head == 'apps-catalog' and rest:
        return f'{APPS}/{rest}'
    if head == 'services' and rest in SERVICE_PAGE_FILES:
        return f'{SERVICES}/{rest}'
    if head == 'backup' and rest and not hidden_or_cache(rest):
        return f'{BACKUP_UI}/{rest}'
    if path == 'backup-engine/woowtech-cockpit-backup':
        return BACKUP_HELPER
    if path.startswith('backup-engine/woowbackup/') and not hidden_or_cache(path[len('backup-engine/woowbackup/'):]):
        return f'{BACKUP_LIB}/woowbackup/{path[len("backup-engine/woowbackup/"):]}'
    if path.startswith('backup-engine/systemd/') and path.rsplit('/', 1)[1] in UNIT_NAMES:
        return f'{UNIT_DIR}/{path.rsplit("/", 1)[1]}'
    if head == 'branding' and rest:
        return f'{BRAND}/{rest}'
    if head == 'preview' and rest and not rest.startswith(('screenshots/', 'layout-images/')):
        return f'{PREVIEW}/{rest}'
    if head == 'licenses' and rest:
        return f'{PREVIEW}/licenses/{rest}'
    if path == 'NOTICE.md':
        return f'{PREVIEW}/NOTICE.md'
    if path == 'native/podman/dist/index.js.gz':
        return f'{PODMAN}/index.js.gz'
    if path == 'native/podman/dist/index.js.LEGAL.txt':
        return f'{PODMAN}/index.js.LEGAL.txt'
    if path.startswith('native/podman/dist/licenses/'):
        return f'{PODMAN}/woowtech-licenses/{path[len("native/podman/dist/licenses/"):]}'
    return None


def source_of(target):
    """The source file of an installed target that is a plain copy (brand woowtech renders those byte for byte)."""
    if target == f'{BACKUP_LIB}/VERSION':
        return 'VERSION'
    if target == HELPER_TARGET:
        return HELPER_SOURCE
    if target == BACKUP_HELPER:
        return 'backup-engine/woowtech-cockpit-backup'
    for prefix, source in ((APPS + '/', 'apps-catalog/'), (BACKUP_UI + '/', 'backup/'),
                           (BACKUP_LIB + '/woowbackup/', 'backup-engine/woowbackup/'),
                           (UNIT_DIR + '/', 'backup-engine/systemd/'), (PREVIEW + '/licenses/', 'licenses/')):
        if target.startswith(prefix):
            return source + target[len(prefix):]
    if target.startswith(SERVICES + '/') and target[len(SERVICES) + 1:] in SERVICE_PAGE_FILES:
        return 'services/' + target[len(SERVICES) + 1:]
    if target == f'{PREVIEW}/NOTICE.md':
        return 'NOTICE.md'
    return None


def classify(path):
    """(area, installed target or None): helper, parallel-ingress, installer, installed or not-installed."""
    if path == HELPER_SOURCE:
        return 'helper', HELPER_TARGET
    if path.startswith(PARALLEL_PREFIXES) or path in PARALLEL_FILES:
        return 'parallel-ingress', None
    if path in INSTALLER_FILES or path.startswith(INSTALLER_PREFIXES):
        return 'installer', None
    target = installed_target(path)
    return ('installed', target) if target else ('not-installed', None)


def cli_signature(source):
    """The argument definitions of an installer (argparse calls), help texts left out; None when it does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in (
                'add_argument', 'add_parser', 'add_subparsers', 'add_mutually_exclusive_group', 'add_argument_group'):
            parts = [ast.unparse(a) for a in node.args]
            parts += sorted(f'{k.arg}={ast.unparse(k.value)}' for k in node.keywords
                            if k.arg not in ('help', 'description', 'epilog', 'metavar'))
            calls.append(f'{node.func.attr}({", ".join(parts)})')
    return sorted(calls)


def version_key(version):
    return tuple(int(x) for x in version.split('.'))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Repo:
    def __init__(self, path):
        self.path = str(path)

    def git(self, *args, check=True):
        result = subprocess.run(['git', '-C', self.path, *args], capture_output=True)
        if check and result.returncode != 0:
            raise Failure(f'git {" ".join(args)} failed: {result.stderr.decode(errors="replace").strip()}')
        return result

    def text(self, *args):
        return self.git(*args).stdout.decode().strip()

    def commit(self, rev):
        result = self.git('rev-parse', '--verify', '--quiet', f'{rev}^{{commit}}', check=False)
        if result.returncode != 0:
            raise Failure(f'{rev} is not a commit in {self.path} (fetch the repository first)')
        return result.stdout.decode().strip()

    def tree(self, commit):
        return self.text('rev-parse', '--verify', f'{commit}^{{tree}}')

    def blob(self, commit, path):
        """The file's bytes at that commit, or None when it does not exist there."""
        result = self.git('cat-file', 'blob', f'{commit}:{path}', check=False)
        return result.stdout if result.returncode == 0 else None

    def version(self, commit):
        data = self.blob(commit, 'VERSION')
        return data.decode(errors='replace').strip() if data is not None else ''

    def ref(self, *names):
        for name in names:
            result = self.git('rev-parse', '--verify', '--quiet', f'{name}^{{commit}}', check=False)
            if result.returncode == 0:
                return name, result.stdout.decode().strip()
        return None, None

    def is_ancestor(self, older, newer):
        return self.git('merge-base', '--is-ancestor', older, newer, check=False).returncode == 0

    def changes(self, old, new):
        out = self.git('diff', '--no-renames', '--name-status', '-z', old, new).stdout.decode()
        fields = [f for f in out.split('\0') if f]
        return [(fields[i], fields[i + 1]) for i in range(0, len(fields) - 1, 2)]


def find_releases(repo):
    """Releases the repository shows: {version: {'commit', 'how', 'branch'}} merged into main, plus notes."""
    main_name, main = repo.ref('refs/remotes/origin/main', 'refs/heads/main')
    if not main:
        raise Failure('no main branch in the repository (refs/remotes/origin/main or refs/heads/main)')
    branches = {}
    for prefix in ('refs/remotes/origin/release/', 'refs/heads/release/'):
        for line in repo.text('for-each-ref', '--format=%(refname) %(objectname)', prefix).splitlines():
            name, commit = line.split()
            version = name[len(prefix):]
            if VERSION_RE.fullmatch(version):
                branches.setdefault(version, commit)
    merged, notes = {}, []
    log = repo.text('log', '--first-parent', '--format=%H%x1f%s%x1e', main_name)
    for entry in log.split('\x1e'):
        if '\x1f' not in entry:
            continue
        commit, subject = entry.strip().split('\x1f', 1)
        version, how = None, None
        found = MERGE_SUBJECT.fullmatch(subject)
        if found and VERSION_RE.fullmatch(found.group(2)):
            version = found.group(2)
            how = f'merge of release/{version}' + (f' (pull request #{found.group(1)})' if found.group(1) else '')
        else:
            found = SQUASH_SUBJECT.fullmatch(subject)
            if found:
                version, how = found.group(1), f'squash-merged release pull request "{subject[:80]}"'
        if not version or version in merged:  # newest first: the first commit seen for a version is the latest one
            continue
        if repo.version(commit) != version:
            notes.append(f'{commit[:12]} on main ({how}) has VERSION {repo.version(commit) or "<none>"}, not {version}: skipped')
            continue
        merged[version] = {'commit': commit, 'how': how, 'branch': branches.get(version)}
    for version, commit in branches.items():
        if version not in merged and repo.is_ancestor(commit, main):
            merged[version] = {'commit': commit, 'how': f'release/{version} merged into main', 'branch': commit}
    unmerged = sorted((v for v in branches if v not in merged), key=version_key)
    return {'main': main, 'main_version': repo.version(main), 'merged': merged, 'unmerged': unmerged,
            'branches': branches, 'notes': notes}


def newest(found):
    return max(found['merged'], key=version_key) if found['merged'] else None


def check_newest(repo, found, pins):
    """--check: (exit code, message). 0 OK, 3 a newer release or something to look at first, 4 wait."""
    pinned = pins['version']
    top = newest(found)
    main_version = found['main_version']
    newer_main = bool(main_version and VERSION_RE.fullmatch(main_version)
                      and (top is None or version_key(main_version) > version_key(top)))
    if newer_main:
        return 3, (f'NEWER: main has VERSION {main_version} but no merged release of it was found: look first '
                   '(a release is a release branch merged into main or a merged release pull request)')
    if top is None:
        return 3, ('NO RELEASE FOUND: no release branch merged into main and no merged release pull request in this '
                   f'repository (main has VERSION {main_version or "<none>"}): look first (fetch the repository?)')
    if version_key(top) > version_key(pinned):
        return 3, (f'NEWER: {top} ({found["merged"][top]["commit"]}) is newer than the pinned {pinned}: refresh the '
                   'pin, the plan check and the expected hashes and run the update-path workflow before handing out '
                   'the owner block')
    if top != pinned:
        return 3, (f'NOT FOUND: the pinned release {pinned} is not among the releases merged into main (newest found: '
                   f'{top}): look first')
    tree = repo.tree(found['merged'][top]['commit'])
    if tree != pins['tree']:
        return 3, (f'DIFFERENT: the release {top} on main has tree {tree}, not the pinned tree {pins["tree"]}: look '
                   'first')
    waiting = [v for v in found['unmerged'] if version_key(v) > version_key(pinned)]
    if waiting:
        return 4, (f'WAIT: release/{waiting[-1]} is newer than the pinned {pinned} but not merged into main yet: do not '
                   'hand out the owner block now; run --check again once it is merged (then refresh the pin) or gone')
    return 0, f'OK: the pinned release {pinned} is the newest release'


def describe_releases(found, pinned_version):
    lines = []
    top = newest(found)
    merged = sorted(found['merged'], key=version_key)
    lines.append('releases merged into main: ' + (', '.join(merged[-4:]) if merged else 'none')
                 + (f' (newest {top}: {found["merged"][top]["how"]}, {found["merged"][top]["commit"][:12]})' if top else ''))
    lines.append(f'release branches: {len(found["branches"])}; main {found["main"][:12]} has VERSION {found["main_version"] or "<none>"}')
    for version in found['unmerged']:
        if version_key(version) > version_key(pinned_version):
            lines.append(f'note: release/{version} exists but is not merged into main yet (not a release until merged; '
                         '--check answers WAIT, exit 4)')
    lines.extend('note: ' + n for n in found['notes'])
    return lines


def read_pins(harness):
    block_path, run_path = harness / 'owner-sudo-step.sh', harness / 'run.sh'
    expected_path, sum_path = harness / 'expected-cockpit-after.sha256', harness / 'owner-sudo-step.sha256'
    for path in (block_path, run_path, expected_path, sum_path):
        if not path.is_file():
            raise Failure(f'{path} is missing')
    block, run = block_path.read_text(), run_path.read_text()

    def one(text, pattern, what):
        hits = re.findall(pattern, text, re.M)
        if len(hits) != 1:
            raise Refused(f'harness: {what} must be set exactly once (found {len(hits)})')
        return hits[0]

    pins = {
        'commit': one(block, rf'^PIN_COMMIT=({SHA})$', 'PIN_COMMIT in owner-sudo-step.sh'),
        'tree': one(block, rf'^PIN_TREE=({SHA})$', 'PIN_TREE in owner-sudo-step.sh'),
        'version': one(block, r'^PIN_VERSION=(\d{4}\.\d{2}\.\d{2}\.\d+)$', 'PIN_VERSION in owner-sudo-step.sh'),
        'repo_url': one(block, r'^REPO_URL=(\S+)$', 'REPO_URL in owner-sudo-step.sh'),
        'expected_changed': one(block, r"^EXPECTED_CHANGED='([^']*)'$", 'EXPECTED_CHANGED in owner-sudo-step.sh').split('\n'),
        'after': one(run, rf'^COCKPIT_AFTER=({SHA})(?:\s.*)?$', 'COCKPIT_AFTER in run.sh'),
        'after_tree': one(run, rf'^COCKPIT_AFTER_TREE=({SHA})(?:\s.*)?$', 'COCKPIT_AFTER_TREE in run.sh'),
        'after_version': one(run, r'^COCKPIT_AFTER_VERSION=(\S+?)(?:\s.*)?$', 'COCKPIT_AFTER_VERSION in run.sh'),
        'before': one(run, rf'^COCKPIT_BEFORE=({SHA})(?:\s.*)?$', 'COCKPIT_BEFORE in run.sh'),
        'hostlocal': one(run, rf'^COCKPIT_HOSTLOCAL=({SHA})(?:\s.*)?$', 'COCKPIT_HOSTLOCAL in run.sh'),
        'hostlocal_files': one(run, r"^COCKPIT_HOSTLOCAL_FILES='([^']*)'(?:\s.*)?$", 'COCKPIT_HOSTLOCAL_FILES in run.sh').split(),
    }
    if (pins['after'], pins['after_tree'], pins['after_version']) != (pins['commit'], pins['tree'], pins['version']):
        raise Refused('harness: run.sh (COCKPIT_AFTER, _TREE, _VERSION) and owner-sudo-step.sh (PIN_COMMIT, _TREE, '
                      '_VERSION) pin different releases; make them agree by hand first')
    expected = []
    for line in expected_path.read_text().splitlines():
        found = re.fullmatch(r'([0-9a-f]{64})  /(\S+)', line)
        if not found:
            raise Refused(f'harness: expected-cockpit-after.sha256 has a line this tool does not understand: {line!r}')
        expected.append((found.group(2), found.group(1)))
    planned = [t for t in pins['expected_changed'] if t != STATE]
    if sorted(t for t, _ in expected) != sorted(planned):
        raise Refused('harness: expected-cockpit-after.sha256 does not list the files of EXPECTED_CHANGED (without '
                      'installed.json); make them agree by hand first')
    block_sum = sum_path.read_text().split()
    if not block_sum or block_sum[0] != sha256(block.encode()):
        raise Refused('harness: owner-sudo-step.sha256 is not the sha256 of owner-sudo-step.sh')
    pins['expected'] = expected
    pins['paths'] = {'block': block_path, 'run': run_path, 'expected': expected_path, 'sum': sum_path}
    pins['texts'] = {'block': block, 'run': run}
    return pins


def resolve_release(repo, found, wanted, pins):
    """The release to pin: (commit, version, how)."""
    if wanted == 'newest':
        version = newest(found)
        if not version:
            raise Refused('no release merged into main was found')
        return found['merged'][version]['commit'], version, found['merged'][version]['how']
    commit = repo.commit(wanted)
    version = repo.version(commit)
    entry = found['merged'].get(version)
    if not VERSION_RE.fullmatch(version) or not entry:
        raise Refused(f'{commit[:12]} is not a release: VERSION there is {version or "<none>"} and no release of that '
                      'version was merged into main')
    if commit != entry['commit'] and repo.tree(commit) != repo.tree(entry['commit']):
        raise Refused(f'{commit[:12]} is not a release: it has VERSION {version} but not the tree of that release '
                      f'({entry["commit"][:12]}); a commit after a release keeps its VERSION but is not part of it')
    return commit, version, entry['how']


def short(data):
    if data is None:
        return 'absent'
    if len(data) <= 40 and b'\n' not in data.rstrip(b'\n'):
        return data.decode(errors='replace').strip()
    return 'sha256 ' + sha256(data)[:8]


def bound_engines(source):
    found = re.search(rb"^BOUND_REPLAY_ENGINES = (.*)$", source or b'', re.M)
    return found.group(1).decode(errors='replace') if found else None


def analyse(repo, pins, new, new_version, reviewed):
    """What changed from the pinned release to `new`: report lines and refusal reasons (empty when allowed)."""
    old = pins['commit']
    report, refusals = [], []
    if repo.tree(old) != pins['tree']:
        refusals.append(f'harness: the pinned commit {old[:12]} does not have the pinned tree {pins["tree"][:12]}')
    for target, digest in pins['expected']:
        source = source_of(target)
        data = repo.blob(old, source) if source else None
        if data is None or sha256(data) != digest:
            refusals.append(f'harness: expected-cockpit-after.sha256 has {digest[:8]} for /{target}, but the pinned '
                            f'release ships {short(data)} there; the file does not match the pin')
    changes = repo.changes(old, new)
    areas = {}
    for status, path in changes:
        area, target = classify(path)
        areas.setdefault(area, []).append((status, path, target))
    report.append(f'changed between {pins["version"]} and {new_version}: {len(changes)} file(s)')
    for area in ('installed', 'helper', 'parallel-ingress', 'installer'):
        for status, path, target in areas.get(area, []):
            line = f'  {area:16} {status} {path}'
            if target:
                line += f' -> /{target}: {short(repo.blob(old, path))} -> {short(repo.blob(new, path))}'
            report.append(line)
    quiet = areas.get('not-installed', [])
    if quiet:
        report.append(f'  not installed    {len(quiet)}: ' + ', '.join(f'{s} {p}' for s, p, _ in quiet[:12])
                      + (' ...' if len(quiet) > 12 else ''))

    # The installers' flags.
    flags_same = True
    for cli in INSTALLER_CLIS:
        a, b = repo.blob(old, cli), repo.blob(new, cli)
        if a == b:
            continue
        sig_a = cli_signature(a.decode(errors='replace')) if a is not None else None
        sig_b = cli_signature(b.decode(errors='replace')) if b is not None else None
        if sig_a is None or sig_b is None or sig_a != sig_b:
            flags_same = False
            added = sorted(set(sig_b or []) - set(sig_a or []))
            removed = sorted(set(sig_a or []) - set(sig_b or []))
            refusals.append(f'installer-flags: the arguments of {cli} changed (added: {added or "-"}; removed: '
                            f'{removed or "-"}); the owner block calls it with fixed arguments: adapt and review it by hand')
    report.append('installer flags: ' + ('the same' if flags_same else 'CHANGED'))

    # Areas a person must read.
    hints = {
        'helper': (f'{HELPER_SOURCE} changed: it is installed as /{HELPER_TARGET} (the settings backend of every '
                   'Cockpit page) and the Apporo entrance records its hash. Read git diff '
                   f'{old[:12]} {new[:12]} -- {HELPER_SOURCE}'),
        'parallel-ingress': ('the parallel entrance installer or what it renders changed ('
                             + ', '.join(sorted({p for _, p, _ in areas.get('parallel-ingress', [])})[:6])
                             + '); the owner block reinstalls the Apporo entrance with it: read the diff'),
        'installer': ('the installer code changed (' + ', '.join(sorted({p for _, p, _ in areas.get('installer', [])})[:6])
                      + '); its plan for the reference machine may differ from what this tool predicts: read the diff'),
    }
    for area in REVIEWABLE:
        if area not in areas:
            continue
        if area in reviewed:
            report.append(f'{area}: changed; reviewed by a person (--reviewed {area})')
        else:
            refusals.append(f'{area}: {hints[area]}; if the owner block needs nothing else, run again with '
                            f'--reviewed {area}')
    if 'helper' in areas:
        engines_old = bound_engines(repo.blob(old, HELPER_SOURCE))
        engines_new = bound_engines(repo.blob(new, HELPER_SOURCE))
        report.append(f'helper BOUND_REPLAY_ENGINES: {engines_old} -> {engines_new}')
        if not engines_new or "'2.0.8'" not in engines_new:
            refusals.append('replay-binding: the new helper no longer binds settings engine 2.0.8; the owner block '
                            "prints that check and the procedure's order (Cockpit before EMQX) depends on it")

    # Plan files on the reference machine: the files the release's plan changes there are the files whose new content
    # differs from what the machine has (release COCKPIT_BEFORE plus the hand-copied files from COCKPIT_HOSTLOCAL).
    planned = [t for t in pins['expected_changed'] if t != STATE]
    plan_problems = []
    for status, path, target in areas.get('installed', []) + areas.get('helper', []):
        if status != 'M':
            plan_problems.append(f'{path} was {"added" if status == "A" else "removed" if status == "D" else status}: '
                                 f'the plan adds or removes /{target}')
        elif target.startswith(UNIT_DIR + '/'):
            plan_problems.append(f'{path} changed: a systemd unit file, so the plan adds a daemon-reload')
        elif target not in planned:
            plan_problems.append(f'{path} changed: the plan would also change /{target}, which EXPECTED_CHANGED '
                                 'does not list')
    hostlocal = {f'apps-catalog/{name}' for name in pins['hostlocal_files']}
    for target in planned:
        source = source_of(target)
        if not source:
            plan_problems.append(f'/{target} in EXPECTED_CHANGED: this tool cannot tell its source file')
            continue
        on_machine = repo.blob(pins['hostlocal'] if source in hostlocal else pins['before'], source)
        if repo.blob(new, source) is None:
            plan_problems.append(f'{source} does not exist in {new_version}: the plan would not write /{target}')
        elif repo.blob(new, source) == on_machine:
            plan_problems.append(f'/{target}: {new_version} ships what the reference machine already has, so the plan '
                                 'would no longer list it')
    if plan_problems:
        refusals.append('plan-files: the plan on the reference machine would differ from EXPECTED_CHANGED: '
                        + '; '.join(plan_problems) + '. Edit EXPECTED_CHANGED (and the restart prediction) in the owner '
                        'block by hand after review, then run again')
        report.append('plan on the reference machine (predicted): DIFFERENT')
    else:
        report.append(f'plan on the reference machine (predicted): the same {len(pins["expected_changed"])} files as '
                      'EXPECTED_CHANGED')
    return report, refusals


def rewrite(pins, repo, new, new_tree, new_version):
    """The new texts of the four files; refuses when an old pin would stay behind outside the pin lines."""
    old = (pins['commit'], pins['tree'], pins['version'])
    block = pins['texts']['block']
    for key, value in (('PIN_COMMIT', new), ('PIN_TREE', new_tree), ('PIN_VERSION', new_version)):
        block = re.sub(rf'^{key}=\S+$', f'{key}={value}', block, count=1, flags=re.M)
    run = pins['texts']['run']
    for key, value in (('COCKPIT_AFTER', new), ('COCKPIT_AFTER_TREE', new_tree), ('COCKPIT_AFTER_VERSION', new_version)):
        run = re.sub(rf'^{key}=\S+', f'{key}={value}', run, count=1, flags=re.M)
    leftovers = []
    for name, text in (('owner-sudo-step.sh', block), ('run.sh', run)):
        for number, line in enumerate(text.split('\n'), 1):
            if any(value in line for value in old):
                leftovers.append(f'{name} line {number}')
    if leftovers:
        raise Refused('harness text: the old pin (commit, tree or version) is still named outside the pin lines in '
                      + ', '.join(leftovers) + '; make those lines version-neutral by hand, then run again')
    expected = ''.join(f'{sha256(repo.blob(new, source_of(target)))}  /{target}\n' for target, _ in pins['expected'])
    return {'block': block, 'run': run, 'expected': expected,
            'sum': f'{sha256(block.encode())}  owner-sudo-step.sh\n'}


def write_atomically(path, text):
    mode = path.stat().st_mode & 0o777
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.')
    try:
        with os.fdopen(fd, 'w') as out:
            out.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def other_mentions(harness, old_version):
    """Other harness texts that still name the old version (reported, not changed)."""
    notes = []
    candidates = [p for p in sorted(harness.iterdir()) if p.is_file() and p.suffix in ('.md', '.py', '.sh', '.txt', '.yml')]
    workflow = harness.parents[2] / '.github/workflows/update-path-e2e.yml' if len(harness.parents) > 2 else None
    if workflow and workflow.is_file():
        candidates.append(workflow)
    for path in candidates:
        if path.name in ('owner-sudo-step.sh', 'run.sh', Path(__file__).name):
            continue
        for number, line in enumerate(path.read_text(errors='replace').split('\n'), 1):
            if old_version in line:
                notes.append(f'note: {path.name} line {number} still names {old_version}')
    return notes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--release', default='newest', help='newest (default) or a release commit')
    parser.add_argument('--repo', type=Path, help='an existing Woow_cockpit clone (used as it is: fetch it first)')
    parser.add_argument('--harness', type=Path, default=HERE, help=argparse.SUPPRESS)
    parser.add_argument('--reviewed', action='append', default=[], choices=REVIEWABLE,
                        help='a person read this change and the owner block needs nothing else')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='report and show the rewrites, write nothing')
    mode.add_argument('--check', action='store_true',
                      help='only: is the pinned release the newest one? (exit 0 OK, 3 newer or look first, 4 wait)')
    args = parser.parse_args(argv)
    clone_dir = None
    try:
        pins = read_pins(args.harness)
        if args.repo:
            repo = Repo(args.repo)
        else:
            clone_dir = tempfile.mkdtemp(prefix='woow-cockpit-pin.')
            print(f'cloning {pins["repo_url"]} (bare, temporary)')
            result = subprocess.run(['git', 'clone', '--bare', '--quiet', pins['repo_url'], f'{clone_dir}/repo.git'],
                                    capture_output=True)
            if result.returncode != 0:
                raise Failure(f'git clone failed: {result.stderr.decode(errors="replace").strip()}')
            repo = Repo(f'{clone_dir}/repo.git')
        found = find_releases(repo)
        print(f'pinned:  {pins["version"]}  commit {pins["commit"]}  tree {pins["tree"]}')
        for line in describe_releases(found, pins['version']):
            print(line)
        if args.check:
            code, message = check_newest(repo, found, pins)
            print(message)
            return code
        new, new_version, how = resolve_release(repo, found, args.release, pins)
        new_tree = repo.tree(new)
        print(f'release: {new_version}  commit {new}  tree {new_tree}  ({how})')
        if new == pins['commit'] or (new_version == pins['version'] and new_tree == pins['tree']):
            print('nothing to do: this release is already pinned')
            return 0
        if version_key(new_version) <= version_key(pins['version']):
            raise Refused(f'{new_version} is not newer than the pinned {pins["version"]}')
        report, refusals = analyse(repo, pins, new, new_version, set(args.reviewed))
        for line in report:
            print(line)
        if refusals:
            raise Refused('\n'.join(refusals))
        texts = rewrite(pins, repo, new, new_tree, new_version)
        for note in other_mentions(args.harness, pins['version']):
            print(note)
        names = {'block': 'owner-sudo-step.sh', 'sum': 'owner-sudo-step.sha256', 'run': 'run.sh',
                 'expected': 'expected-cockpit-after.sha256'}
        verb = 'would rewrite' if args.dry_run else 'rewrote'
        for key in ('block', 'sum', 'run', 'expected'):
            if not args.dry_run:
                write_atomically(pins['paths'][key], texts[key])
            print(f'{verb} {names[key]}')
        print(f'owner block sha256: {sha256(pins["texts"]["block"].encode())} -> {texts["sum"].split()[0]}')
        for line in texts['expected'].splitlines():
            print(f'  expected after: {line}')
        if not args.dry_run:
            print('next: commit and push (the update-path workflow runs); hand out the new block only after it passed')
        return 0
    except Refused as refused:
        print('REFUSED (nothing written):')
        for line in str(refused).split('\n'):
            print(f'  - {line}')
        return 3
    except Failure as failure:
        print(f'error: {failure}', file=sys.stderr)
        return 1
    finally:
        if clone_dir:
            shutil.rmtree(clone_dir, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
