#!/usr/bin/env python3
"""Build the WOOW golden image on a fresh Ubuntu 24.04 Desktop build machine (before sealing).

Application installs reuse distribution/installer/woow-release.py actions. Each
step is logged to a private file and recorded as done with a digest of its
commands, so a rerun skips finished steps and resumes at the first unfinished
one. --dry-run prints the plan and the preflight verdict and changes nothing.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import subprocess
import sys
import tempfile

_here = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, _here / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lib = _load('imagelib', 'imagelib.py')
preflight = _load('golden_preflight', 'preflight.py')

PLAN = lib.IMAGE_DIR / 'build-plan.json'
RELEASE_INSTALLER = lib.DISTRIBUTION / 'installer/woow-release.py'
TOOLS_DIR = '/usr/local/lib/woow-image'
USER_REPO = '.local/share/woow-image/repo'
SUDOERS_BUILD = '/etc/sudoers.d/woow-image-build'
# sudo skips files whose name contains a dot: the checked rule is installed here, then renamed into place.
SUDOERS_BUILD_STAGED = '/etc/sudoers.d/.woow-image-build.partial'
# Vendor packages, by build-plan step kind: the provenance.json section that pins each one (never
# platform_packages). remote: the remote-access packages; vendor: other vendor packages (Node.js 20).
VENDOR_SECTIONS = {'remote': 'remote_access', 'vendor': 'vendor_packages'}
# The only folders an apt repository file of a vendor package is installed into (directly, no subfolder).
APT_REPOSITORY_DIRS = ('/etc/apt/sources.list.d', '/usr/share/keyrings')
UNITS = ('woow-first-boot-identity.service', 'woow-first-boot.service',
         'woow-first-login-check.service', 'woow-first-login-check.timer')
# Steps that may run before this machine carries the build marker.
UNMARKED_STEPS = ('preflight', 'mark-build-machine')
CANARY_NAME = 'woow-image-canary'
CANARY_ROOT_FILE = '/var/tmp/woow-image-canary'
FETCH = lib.IMAGE_DIR / 'fetch-verified.py'
# Vendor packages are staged here; seal empties ~/.cache, and each step removes its file after installing it.
DOWNLOADS = '.cache/woow-image/downloads'
# CI ONLY: reduced builds for a throwaway virtual machine on a CI runner
# (distribution/ci/vm-e2e). --ci-scope is refused unless --ci-throwaway-vm is
# also given, and a scoped build is never release eligible. A scope keeps every
# step of the kinds it names (builtin and apt always), the release actions it
# names and no component; first boot then re-runs only the release actions the
# scoped image contains.
CI_SCOPES = {
    'stage1': {
        'summary': 'platform packages, remote access (Tailscale, RustDesk), native Pi Agent and Cockpit; '
                   'no application containers',
        'kinds': ('builtin', 'apt', 'remote'),
        'release_actions': ('platform', 'sources', 'native', 'cockpit'),
        'first_boot_release_actions': ('native', 'cockpit'),
    },
    'stage2': {
        'summary': 'stage1 plus the application packages whose images are all public (EMQX, n8n, code-server), '
                   'pulled by the digest the lock records; no private image, no MCP, office, local links or components',
        'kinds': ('builtin', 'apt', 'remote'),
        'release_actions': ('platform', 'sources', 'images', 'apps', 'native', 'cockpit'),
        'first_boot_release_actions': ('apps', 'native', 'cockpit'),
        # woow-release.py --apps: images and apps of these packages only (their images import as public pulls)
        'apps': ('emqx', 'n8n', 'woow-code-server'),
    },
}
# woow-release.py actions that take --apps
CI_SCOPE_APP_ACTIONS = ('images', 'apps')
# The service account's user manager (user@<uid>.service, started by linger at boot) has to start
# while the account's initial password must still be changed at the first desktop login (first-boot.py:
# chage -d 0, login option A). Ubuntu's systemd-user PAM service (Debian's /usr/lib/pam.d/systemd-user)
# includes common-account, where pam_unix answers 'new password required', and systemd then refuses to
# start the user manager: after any reboot before that first login no account service runs (found by
# the VM end-to-end run: user@1000.service failed on the device's second boot). Upstream systemd ships
# systemd-user with 'pam_unix.so no_pass_expiry' for this reason. build.py writes a local
# /etc/pam.d/systemd-user, which PAM reads instead of the vendor file: Debian's file with two lines in
# front of the common-account include that give the service account alone pam_unix no_pass_expiry; an
# expired account is still refused and every other account keeps Debian's checks. The service keeps its
# name: pam_systemd knows the user manager by the PAM service name systemd-user, and under another name
# it registers a login session for the manager itself, whose start then times out (VM end-to-end run,
# iteration 5).
USER_MANAGER_PAM_VENDOR = '/usr/lib/pam.d/systemd-user'
USER_MANAGER_PAM = '/etc/pam.d/systemd-user'
USER_MANAGER_PAM_HEAD = '# Written by build.py (install-first-boot) from ' + USER_MANAGER_PAM_VENDOR + '.\n'
CI_SCOPE_REFUSAL = ('--ci-scope is for throwaway CI virtual machines only (distribution/ci/vm-e2e); '
                    'it is refused unless --ci-throwaway-vm is also given. A scoped build is never shippable.')


def load_release():
    """The release installer's own lock; importing it has no side effects."""
    module = _load('woow_release', '../installer/woow-release.py')
    return module.RELEASE, module.LOCK, lib.DISTRIBUTION / 'releases' / module.RELEASE / 'lock.json'


def load_provenance(lock_path):
    """The release's provenance.json next to its lock ({} when the release has none)."""
    path = Path(lock_path).parent / 'provenance.json'
    return lib.load_json(path) if path.is_file() else {}


def apt_repository_path(path):
    """True for a file directly in one of APT_REPOSITORY_DIRS: no other folder, no subfolder, no '..'."""
    if not isinstance(path, str):
        return False
    pure = PurePosixPath(path)
    return str(pure.parent) in APT_REPOSITORY_DIRS and pure.name not in ('', '.', '..')


def git(*args):
    return subprocess.run(['git', '-C', str(lib.REPO), *args], capture_output=True, text=True)


def repo_identity():
    head = git('rev-parse', 'HEAD')
    dirty = git('status', '--porcelain', '--untracked-files=normal')
    return (head.stdout.strip() if head.returncode == 0 else None,
            bool(dirty.stdout.strip()) if dirty.returncode == 0 else True)


def ci_scope_problem(scope, throwaway_vm):
    """Why the CI-only options cannot be used as given, or None."""
    if scope is None and not throwaway_vm:
        return None
    if scope is None:
        return '--ci-throwaway-vm only accompanies --ci-scope.'
    if scope not in CI_SCOPES:
        return f'unknown CI scope {scope!r}.'
    if not throwaway_vm:
        return CI_SCOPE_REFUSAL
    return None


def scoped_first_boot_plan(plan, scope):
    """The first-boot plan of a CI-scoped image: only the user steps whose release action it contains."""
    keep = CI_SCOPES[scope]['first_boot_release_actions']
    apps = CI_SCOPES[scope].get('apps')
    steps = []
    for step in plan['user_steps']:
        if step.get('builtin') or step.get('release_action') in keep:
            if apps and step.get('release_action') in CI_SCOPE_APP_ACTIONS:
                step = dict(step, args=['--apps', *apps])
            steps.append(step)
    return dict(plan, user_steps=steps, ci_scope=scope)


def user_manager_pam(vendor_text, account):
    """/etc/pam.d/systemd-user: Debian's systemd-user, where pam_unix no_pass_expiry alone decides the
    account check of the service account (see USER_MANAGER_PAM); every other account keeps common-account."""
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', account or ''):
        raise lib.Refusal(f'unexpected service account name {account!r}; {USER_MANAGER_PAM} was not written.')
    lines = vendor_text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.split('#', 1)[0].split() == ['@include', 'common-account']]
    if len(hits) != 1:
        raise lib.Refusal(f'{USER_MANAGER_PAM_VENDOR} should include common-account exactly once (found '
                          f'{len(hits)}); {USER_MANAGER_PAM} was not written.')
    lines.insert(hits[0], (
        f'# {account}: the initial password must be changed at the first desktop login (chage -d 0). The user\n'
        '# manager is no login and starts anyway; an expired account is still refused. Others: common-account.\n'
        f'account [success=ignore default=1] pam_succeed_if.so quiet user = {account}\n'
        'account [success=done default=die] pam_unix.so no_pass_expiry\n'))
    return USER_MANAGER_PAM_HEAD + ''.join(lines)


def user_manager_pam_files(account):
    """The text for the local systemd-user PAM file. A local file that build.py did not write is
    refused: PAM reads it instead of the vendor file, and its rules are not build.py's to replace."""
    vendor, local = USER_MANAGER_PAM_VENDOR, USER_MANAGER_PAM
    if Path(local).exists() and not Path(local).read_text(errors='replace').startswith(USER_MANAGER_PAM_HEAD):
        raise lib.Refusal(f'{local} exists and was not written by build.py; it replaces {vendor} for every '
                          'user manager. Move it away (review its rules first) and rerun.')
    if not Path(vendor).is_file():
        raise lib.Refusal(f'{vendor} is missing (systemd-user PAM service of Ubuntu 24.04); {local} was not written.')
    return user_manager_pam(Path(vendor).read_text(), account)


def marker_matches(root='/'):
    """True when this machine carries the build marker bound to its own machine-id."""
    marker = lib.under(root, lib.BUILD_MARKER)
    try:
        data = lib.load_json(marker) if marker.is_file() and not marker.is_symlink() else {}
    except (ValueError, OSError):
        return False
    current = lib.machine_id_sha256(root)
    return bool(current) and data.get('machine_id_sha256') == current


class Build:
    def __init__(self, args, runner=None, home=None, plan=None, release=None, identity=None, gather=None, marked=None,
                 provenance=None):
        self.args = args
        self.home = Path(home or Path.home())
        self.state = self.home / lib.USER_STATE / 'build'
        self.plan = plan or lib.load_json(PLAN)
        self.release, self.lock, self.lock_path = release or load_release()
        self.lock_sha256 = lib.sha256_file(self.lock_path) if Path(self.lock_path).is_file() else None
        self.provenance = load_provenance(self.lock_path) if provenance is None else provenance
        self.commit, self.dirty = identity or repo_identity()
        self.runner = runner or lib.Runner(dry_run=args.dry_run)
        self.user = os.environ.get('USER') or self.home.name
        self.gather = gather or (lambda: preflight.gather(home=self.home))
        self.marked = marked or marker_matches
        self.ci_scope = getattr(args, 'ci_scope', None)
        self.ci_throwaway_vm = bool(getattr(args, 'ci_throwaway_vm', False))

    def preflight_report(self):
        return preflight.evaluate(self.gather(), self.args.min_free_gib)

    def require_preflight(self):
        """Every run, whatever --only says: a fresh machine, or the marked build machine resuming."""
        report = self.preflight_report()
        if not report['passed']:
            raise lib.Refusal('Preflight refused: ' + '; '.join(report['reasons']))
        return report

    # -- plan -------------------------------------------------------------
    def release_command(self, step):
        command = ['python3', RELEASE_INSTALLER, step['action']]
        if step.get('materials'):
            command += ['--materials', self.args.materials]
        if step.get('address') and self.args.address:
            command += ['--address', self.args.address]
        if step['action'] == 'cockpit' and self.args.brand:
            command += ['--brand', self.args.brand]
        apps = CI_SCOPES[self.ci_scope].get('apps') if self.ci_scope is not None else None
        if apps and step['action'] in CI_SCOPE_APP_ACTIONS:
            command += ['--apps', *apps]
        return [command]

    def remote_package(self, step):
        return self.provenance.get(self.vendor_section(step), {}).get('packages', {}).get(step.get('package'))

    @staticmethod
    def vendor_section(step):
        """The provenance.json section that pins this step's vendor package (remote_access by default)."""
        return VENDOR_SECTIONS.get(step.get('kind', 'remote'), 'remote_access')

    def remote_problem(self, step):
        entry = self.remote_package(step)
        if not entry:
            return f'provenance.json of release {self.release} has no {self.vendor_section(step)} entry for {step.get("package")}'
        repository = entry.get('apt_repository', {}).get('files', [])
        for item in [entry, *repository]:
            # type(...) is int: a JSON true is a Python bool, which isinstance(..., int) would accept as size 1
            if not (str(item.get('url', '')).startswith('https://') and
                    re.fullmatch('[0-9a-f]{64}', str(item.get('sha256', ''))) and
                    type(item.get('size')) is int and item['size'] > 0):
                return f'{step.get("package")}: every file needs an https URL, a SHA-256 and a size in provenance.json'
        if not all(apt_repository_path(item.get('path')) for item in repository):
            return (f'{step.get("package")}: every apt repository file needs its install path, a file directly in '
                    + ' or '.join(APT_REPOSITORY_DIRS))
        return None

    def fetch(self, item, staged):
        """Download to a private file; exits non-zero (and keeps nothing) unless size and SHA-256 match."""
        return ['python3', FETCH, '--url', item['url'], '--sha256', item['sha256'], '--size', str(item['size']),
                '--output', staged]

    def remote_commands(self, step):
        """Vendor packages from provenance.json (never platform_packages): remote_access for the
        remote-access packages (kind remote), vendor_packages for the others (kind vendor, Node.js 20).

        Every file is checked against its recorded size and SHA-256 before it is
        installed: apt-get only ever sees a vendor package whose digest equals the
        reference machine's. Nothing here logs in: Tailscale joins no tailnet and
        RustDesk gets its ID and password on each device at first boot.
        """
        entry = self.remote_package(step)
        stage = self.home / DOWNLOADS
        commands = []
        repository = entry.get('apt_repository', {})
        for item in repository.get('files', []):
            staged = stage / Path(item['url']).name
            commands += [self.fetch(item, staged), ['sudo', 'install', '-D', '-m', '0644', staged, item['path']],
                         ['rm', '-f', staged]]
        if repository:
            commands.append(['sudo', 'apt-get', 'update'])
        staged = stage / Path(entry['url']).name
        commands += [self.fetch(entry, staged), ['sudo', 'apt-get', 'install', '-y', staged], ['rm', '-f', staged]]
        return commands

    def commands(self, step):
        if step['kind'] in VENDOR_SECTIONS:
            return self.remote_commands(step) if not self.blocked(step) else []
        if step['kind'] == 'release':
            return self.release_command(step)
        if step['kind'] == 'apt':
            commands = []
            if step.get('packages'):
                commands += [['sudo', 'apt-get', 'update'], ['sudo', 'apt-get', 'install', '-y', *step['packages']]]
            if step.get('purge'):
                # apt-get purge leaves a package that is not installed alone (exit 0) and also removes
                # the configuration files a removed (not purged) package left behind.
                commands.append(['sudo', 'apt-get', 'purge', '-y', *step['purge']])
            return commands
        return []

    def in_scope(self, step):
        """False for a step outside the CI scope (CI-only reduced builds); every step is in a normal build."""
        if self.ci_scope is None:
            return True
        scope = CI_SCOPES[self.ci_scope]
        if step['kind'] in scope['kinds']:
            return True
        return step['kind'] == 'release' and step.get('action') in scope['release_actions']

    def blocked(self, step):
        if step.get('status') == 'pending-new-lock':
            return 'pending-new-lock: ' + step.get('repo', step['id']) + ' has no pinned installer in release ' + self.release
        if step['kind'] in VENDOR_SECTIONS:
            problem = self.remote_problem(step)
            if problem:
                return 'not pinned: ' + problem
        if step['kind'] == 'component' and step.get('repo') not in self.lock.get('sources', {}):
            return 'repository not pinned in the release lock: ' + step.get('repo', '?')
        return None

    def digest(self, step):
        payload = {'step': step, 'commands': [[str(a) for a in c] for c in self.commands(step)],
                   'commit': self.commit, 'lock_sha256': self.lock_sha256}
        if self.ci_scope is not None:
            payload['ci_scope'] = self.ci_scope
        return lib.sha256_bytes(json.dumps(payload, sort_keys=True).encode())

    def marker(self, step):
        return self.state / 'steps' / (step['id'] + '.json')

    def done(self, step):
        path = self.marker(step)
        if not path.is_file():
            return False
        try:
            return lib.load_json(path).get('digest') == self.digest(step)
        except (ValueError, OSError):
            return False

    def view(self):
        rows = []
        for number, step in enumerate(self.plan['steps'], 1):
            row = {'n': number, 'id': step['id'], 'kind': step['kind'], 'summary': step.get('summary'),
                   'commands': [' '.join(str(a) for a in c) for c in self.commands(step)],
                   'blocked': self.blocked(step), 'done': self.done(step)}
            if self.ci_scope is not None:
                row['in_ci_scope'] = self.in_scope(step)
            rows.append(row)
        view = {'schema_version': lib.SCHEMA, 'release': self.release, 'lock_sha256': self.lock_sha256,
                'repo_commit': self.commit, 'repo_dirty': self.dirty, 'steps': rows,
                'release_eligible': not any(r['blocked'] for r in rows) and not self.dirty and self.ci_scope is None}
        if self.ci_scope is not None:
            view['ci_scope'] = {'name': self.ci_scope, 'summary': CI_SCOPES[self.ci_scope]['summary'],
                                'note': 'CI only (throwaway virtual machine); never release eligible'}
        return view

    # -- execution ----------------------------------------------------------
    def sudo_write(self, path, text, mode='0644'):
        # mkdir -p leaves an existing folder alone (install -d would change the mode of /var/tmp, for example)
        self.runner.run(['sudo', 'mkdir', '-p', '-m', '0755', str(Path(path).parent)])
        self.runner.run(['sudo', 'tee', path], input=text, capture=True)
        self.runner.run(['sudo', 'chmod', mode, path])

    def builtin(self, step):
        if step['id'] == 'preflight':
            self.require_preflight()
        elif step['id'] == 'mark-build-machine':
            # Marking arms seal.py on this machine, so it never happens without a passing preflight.
            self.require_preflight()
            record = {'schema_version': lib.SCHEMA, 'purpose': 'golden-image build machine',
                      'marked_utc': lib.utc_now(), 'machine_id_sha256': lib.machine_id_sha256('/'),
                      'service_user': self.user, 'repo_commit': self.commit, 'release': self.release,
                      'temporary_sudo': bool(self.args.temporary_sudo)}
            if not record['machine_id_sha256']:
                raise lib.Refusal('This machine has no machine-id; it cannot be marked.')
            self.sudo_write('/' + lib.BUILD_MARKER, json.dumps(record, indent=2) + '\n')
            if self.args.temporary_sudo:
                # Lets long unattended steps call sudo; seal always removes it.
                self.install_temporary_sudo()
        elif step['id'] == 'plant-canary':
            self.plant_canary()
        elif step['id'] == 'install-first-boot':
            self.install_first_boot()
        elif step['id'] == 'build-record':
            record = {'schema_version': lib.SCHEMA, 'release': self.release, 'lock_sha256': self.lock_sha256,
                      'repo_commit': self.commit, 'completed_utc': lib.utc_now(),
                      'steps': {s['id']: ('done' if self.done(s) else
                                          ('outside-ci-scope' if not self.in_scope(s) else (self.blocked(s) or 'not-run')))
                                for s in self.plan['steps'] if s['id'] != 'build-record'},
                      'release_eligible': self.view()['release_eligible']}
            if self.ci_scope is not None:
                record['ci_scope'] = self.ci_scope
            lib.write_json(self.state / 'record.json', record, mode=0o644)
            self.sudo_write('/' + lib.SYSTEM_STATE + '/build-record.json', json.dumps(record, indent=2) + '\n')
        else:
            raise lib.Refusal('Unknown builtin step: ' + step['id'])

    def install_temporary_sudo(self):
        """visudo checks the rule in a private temporary file first; only then is it installed with mode 0440.

        No unchecked file is ever in /etc/sudoers.d: the checked file is installed
        under a name sudo skips and renamed into place (one atomic step).
        """
        with tempfile.TemporaryDirectory(prefix='woow-image-sudoers-') as folder:
            candidate = Path(folder) / Path(SUDOERS_BUILD).name
            candidate.write_text(f'{self.user} ALL=(ALL) NOPASSWD: ALL\n')
            candidate.chmod(0o600)
            self.runner.run(['sudo', 'visudo', '-cf', candidate])
            self.runner.run(['sudo', 'install', '-m', '0440', '-o', 'root', '-g', 'root', candidate, SUDOERS_BUILD_STAGED])
            self.runner.run(['sudo', 'mv', '-f', SUDOERS_BUILD_STAGED, SUDOERS_BUILD])

    def plant_canary(self):
        """Put one random marker where build secrets live; seal.py must remove every copy.

        capture.py refuses an image whose stream still contains the marker, and
        verify.py searches the kept files for it. The record stores the marker
        reversed, so the record itself never contains it.
        """
        run = self.runner.run
        needle = lib.CANARY_PREFIX + secrets.token_hex(16)
        # 1. a Podman secret (database and admin passwords live there)
        if run(['podman', 'secret', 'exists', CANARY_NAME], check=False, capture=True).returncode == 0 and not self.runner.dry_run:
            run(['podman', 'secret', 'rm', CANARY_NAME], capture=True)
        run(['podman', 'secret', 'create', CANARY_NAME, '-'], input=needle, capture=True)
        # 2. an application env file
        env_file = self.home / '.config' / CANARY_NAME / 'canary.env'
        if not self.runner.dry_run:
            env_file.parent.mkdir(parents=True, exist_ok=True)
            env_file.write_text('WOOW_IMAGE_CANARY=' + needle + '\n')
            env_file.chmod(0o600)
        # 3. the system journal and syslog (message on stdin, never in a command line)
        run(['logger', '-t', CANARY_NAME], input=needle + '\n', capture=True)
        # 4. a container's environment in Podman's database
        listed = run(['podman', 'images', '--no-trunc', '--quiet'], check=False, capture=True)
        image = next(iter((listed.stdout or '').split()), '').removeprefix('sha256:')
        if not image and not self.runner.dry_run:
            raise lib.Refusal('No container image is loaded yet; the canary step runs after release-images.')
        run(['podman', 'rm', '--force', '--ignore', CANARY_NAME], check=False, capture=True)
        run(['podman', 'create', '--pull=never', '--name', CANARY_NAME, '--env', 'WOOW_IMAGE_CANARY=' + needle,
             image or '<first-image>', 'true'], capture=True)
        run(['podman', 'rm', '--volumes', CANARY_NAME], capture=True)
        # 5. a root-owned file
        self.sudo_write(CANARY_ROOT_FILE, needle + '\n', mode='0600')
        record = {'schema_version': lib.SCHEMA, 'needle_reversed': needle[::-1], 'planted_utc': lib.utc_now(),
                  'locations': ['podman-secret:' + CANARY_NAME, '~/.config/' + CANARY_NAME + '/canary.env',
                                'journal:' + CANARY_NAME, 'podman-database:container-environment', 'build-log',
                                CANARY_ROOT_FILE]}
        self.sudo_write('/' + lib.CANARY_RECORD, json.dumps(record, indent=2) + '\n')

    def install_first_boot(self):
        run = self.runner.run
        run(['sudo', 'install', '-d', '-m', '0755', TOOLS_DIR, TOOLS_DIR + '/systemd'])
        plan_path = lib.IMAGE_DIR / 'first-boot-plan.json'
        plan_text = None
        if self.ci_scope is not None:
            # CI only: first boot re-runs only the release actions this scoped image contains.
            plan_text = json.dumps(scoped_first_boot_plan(lib.load_json(plan_path), self.ci_scope), indent=2) + '\n'
        for path in sorted(lib.IMAGE_DIR.iterdir()):
            if path == plan_path and plan_text is not None:
                self.sudo_write(TOOLS_DIR + '/' + path.name, plan_text)
            elif path.suffix in ('.py', '.json') and path.is_file():
                run(['sudo', 'install', '-m', '0755' if path.suffix == '.py' else '0644', path, TOOLS_DIR + '/' + path.name])
        for unit in UNITS:
            run(['sudo', 'install', '-m', '0644', lib.IMAGE_DIR / 'systemd' / unit, TOOLS_DIR + '/systemd/' + unit])
            run(['sudo', 'install', '-m', '0644', lib.IMAGE_DIR / 'systemd' / unit, '/etc/systemd/system/' + unit])
        # The service account's user manager starts while the initial password still has to be changed.
        self.sudo_write(USER_MANAGER_PAM, user_manager_pam_files(self.user))
        # Installed, never enabled here: a reboot during the build must not run first boot.
        run(['sudo', 'systemctl', 'daemon-reload'])
        dest = self.home / USER_REPO
        if not dest.exists():
            run(['git', 'clone', '--no-hardlinks', '--quiet', lib.REPO, dest])
            run(['git', '-C', dest, 'checkout', '--quiet', '--detach', self.commit])
        if not self.args.dry_run:
            head = subprocess.run(['git', '-C', str(dest), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
            if head != self.commit:
                raise lib.Refusal('The service-account repository copy is not at the build commit; remove it and resume.')
        image = {'schema_version': lib.SCHEMA, 'release': self.release, 'lock_sha256': self.lock_sha256,
                 'repo_commit': self.commit, 'service_user': self.user, 'uid': os.getuid(),
                 'tools_dir': TOOLS_DIR, 'user_repo': USER_REPO,
                 'first_boot_plan_sha256': (lib.sha256_file(plan_path) if plan_text is None
                                            else lib.sha256_bytes(plan_text.encode())),
                 # verify.py dynamic checks the installed Claude Code and Codex against these.
                 'native_clis': self.native_clis()}
        if self.ci_scope is not None:
            image['ci_scope'] = self.ci_scope
        self.sudo_write('/etc/woow-image/image.json', json.dumps(image, indent=2) + '\n')

    def native_clis(self):
        packages = self.provenance.get('native', {}).get('cli_pins', {}).get('packages', {})
        return {name: pin['version'] for name, pin in sorted(packages.items())}

    def execute(self, step, number):
        logs = self.state / 'logs'
        logs.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state, 0o700)
        log_path = logs / f'{number:02d}-{step["id"]}.log'
        with open(log_path, 'a') as log:
            os.chmod(log_path, 0o600)
            log.write(f'== {lib.utc_now()} {step["id"]}\n')
            log.flush()
            self.runner.log = log
            try:
                if step['kind'] == 'builtin':
                    self.builtin(step)
                for command in self.commands(step):
                    self.runner.run(command, timeout=self.args.step_timeout)
            finally:
                self.runner.log = None
        lib.write_json(self.marker(step), {'step': step['id'], 'digest': self.digest(step), 'completed_utc': lib.utc_now()})

    def run(self):
        problem = ci_scope_problem(self.ci_scope, self.ci_throwaway_vm)
        if problem:
            raise lib.Refusal(problem)
        if os.getuid() == 0:
            raise lib.Refusal('Run the build as the image service account, not root.')
        if self.dirty and not self.args.allow_dirty:
            raise lib.Refusal('The repository checkout has uncommitted changes; a golden image must come from a commit.')
        blocked = [s['id'] + ' (' + self.blocked(s) + ')' for s in self.plan['steps'] if self.in_scope(s) and self.blocked(s)]
        if blocked and not self.args.allow_pending:
            raise lib.Refusal('Release build blocked until the new lock pins these steps: ' + '; '.join(blocked) +
                              '. Use --allow-pending only for a lab build that is never shipped.')
        self.require_preflight()
        for number, step in enumerate(self.plan['steps'], 1):
            if self.args.only and step['id'] not in self.args.only:
                continue
            if not self.in_scope(step):
                print(f'[ci-scope] {step["id"]}: outside the CI scope {self.ci_scope}', flush=True)
                continue
            if self.blocked(step):
                print(f'[skip] {step["id"]}: {self.blocked(step)}', flush=True)
                continue
            if step['id'] not in UNMARKED_STEPS and not self.marked():
                raise lib.Refusal(f'Step {step["id"]} needs the build marker of this machine (/{lib.BUILD_MARKER}); run '
                                  'the mark-build-machine step first (add --force mark-build-machine if it is recorded '
                                  'as done). Marking requires a passing preflight on a fresh machine.')
            if self.done(step) and step['id'] not in (self.args.force or []):
                print(f'[done] {step["id"]}', flush=True)
                continue
            print(f'[run]  {step["id"]}', flush=True)
            try:
                self.execute(step, number)
            except subprocess.CalledProcessError as error:
                raise lib.Refusal(f'Step {step["id"]} failed (exit {error.returncode}); see its private log under {self.state / "logs"}. Fix the cause and rerun.')
            except subprocess.TimeoutExpired:
                raise lib.Refusal(f'Step {step["id"]} timed out; see its private log and rerun.')
        print('Build steps finished. Next: run seal.py on this machine, power off, capture from a live USB.', flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--materials', type=Path, default=Path('/mnt/materials/images'),
                        help='Authorized image materials directory (same as woow-release.py --materials)')
    parser.add_argument('--address', help='LAN IPv4 of the build machine; detected when omitted')
    parser.add_argument('--brand', choices=['woowtech', 'apporo'], help='Cockpit brand for the build')
    parser.add_argument('--dry-run', action='store_true', help='Print the plan and preflight verdict; change nothing')
    parser.add_argument('--plan-only', action='store_true', help='Print the plan without probing this machine (CI)')
    parser.add_argument('--only', action='append', help='Run only this step id (repeatable)')
    parser.add_argument('--force', action='append', help='Rerun this step even if recorded as done (repeatable)')
    parser.add_argument('--allow-pending', action='store_true', help='Lab build: skip pending-new-lock steps (never ship it)')
    parser.add_argument('--allow-dirty', action='store_true', help='Lab build from an uncommitted checkout (never ship it)')
    parser.add_argument('--temporary-sudo', action='store_true', help='Install a NOPASSWD sudo drop-in for unattended steps; seal removes it')
    parser.add_argument('--min-free-gib', type=int, default=preflight.MIN_FREE_GIB)
    parser.add_argument('--step-timeout', type=int, default=4 * 3600)
    parser.add_argument('--ci-scope', choices=sorted(CI_SCOPES),
                        help='CI ONLY: reduced build on a throwaway CI virtual machine (refused without '
                             '--ci-throwaway-vm; never shippable). stage1: ' + CI_SCOPES['stage1']['summary'])
    parser.add_argument('--ci-throwaway-vm', action='store_true',
                        help='CI ONLY: confirms that this build runs on a throwaway CI virtual machine; '
                             'required by --ci-scope and refused without it')
    args = parser.parse_args(argv)
    problem = ci_scope_problem(args.ci_scope, args.ci_throwaway_vm)
    if problem:
        print('REFUSED: ' + problem, file=sys.stderr)
        return 2
    build = Build(args)
    if args.plan_only:
        print(json.dumps(build.view(), indent=2))
        return 0
    if args.dry_run:
        report = preflight.evaluate(preflight.gather(), args.min_free_gib)
        print(json.dumps({'plan': build.view(), 'preflight': report, 'changes_made': False}, indent=2))
        return 0 if report['passed'] else 2
    try:
        build.run()
    except lib.Refusal as error:
        print('REFUSED: ' + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
