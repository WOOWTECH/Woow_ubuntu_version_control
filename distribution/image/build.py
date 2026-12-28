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
# step of the kinds it names (builtin and apt always; vendor and remote: the
# vendor packages of provenance.json, Node.js 20, Tailscale and RustDesk), the
# release actions and the build components it names (components: never one
# whose image is private only, never woowtechbot); first boot then re-runs only
# the release actions the scoped image contains.
CI_SCOPES = {
    'stage1': {
        'summary': 'platform packages, Node.js 20 (vendor), remote access (Tailscale, RustDesk), native Pi Agent '
                   'and Cockpit; no application containers',
        'kinds': ('builtin', 'apt', 'vendor', 'remote'),
        'release_actions': ('platform', 'sources', 'native', 'cockpit'),
        'first_boot_release_actions': ('native', 'cockpit'),
    },
    'stage2': {
        'summary': 'stage1 plus the application packages whose images are all public (EMQX, n8n, code-server), '
                   'pulled by the digest the lock records, and the build components that need no private image '
                   '(mcp-edge, hc-watchdog, headscale-ngrok and the Apporo ingress, both account-gated; the Apporo '
                   'tunnel image is private and left out); no private image, no MCP, office, local links or woowtechbot',
        'kinds': ('builtin', 'apt', 'vendor', 'remote'),
        'release_actions': ('platform', 'sources', 'images', 'apps', 'native', 'cockpit'),
        'first_boot_release_actions': ('apps', 'native', 'cockpit', 'components'),
        # woow-release.py --apps: images and apps of these packages only (their images import as public pulls)
        'apps': ('emqx', 'n8n', 'woow-code-server'),
        # woow-release.py --components (images and components) with --public-images-only: build-plan steps
        # component-<name> of these components run; private image material is never loaded
        'components': ('mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress'),
    },
}
# woow-release.py actions that take --apps
CI_SCOPE_APP_ACTIONS = ('images', 'apps')
# woow-release.py actions that take --components and --public-images-only in a CI scope with components
CI_SCOPE_COMPONENT_ACTIONS = ('images', 'components')
# The woow-release.py record of the components step (internal-only components installed), under the account home.
COMPONENTS_RECORD = '.local/state/woow-release/{release}/components.json'
# The service account's user manager has to start while the initial password of login option A must
# still be changed: build.py writes a local /etc/pam.d/systemd-user (the reasons, the rules and when
# first-boot.py removes the file again are explained in imagelib.py, PAM_SYSTEMD_USER; the VM end-to-end
# run found the problem, iteration 5 showed the service must keep the name systemd-user).
USER_MANAGER_PAM_VENDOR = '/' + lib.PAM_SYSTEMD_USER_VENDOR
USER_MANAGER_PAM = '/' + lib.PAM_SYSTEMD_USER
USER_MANAGER_PAM_HEAD = lib.USER_MANAGER_PAM_HEAD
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


def ci_scope_args(scope, action):
    """Extra woow-release.py options of a CI scope for one action: --apps and --components (with
    --public-images-only) of the packages and components the scope installs."""
    spec = CI_SCOPES[scope]
    args = []
    if spec.get('apps') and action in CI_SCOPE_APP_ACTIONS:
        args += ['--apps', *spec['apps']]
    if spec.get('components') and action in CI_SCOPE_COMPONENT_ACTIONS:
        args += ['--components', *spec['components'], '--public-images-only']
    return args


def scoped_first_boot_plan(plan, scope):
    """The first-boot plan of a CI-scoped image: only the user steps whose release action it contains."""
    keep = CI_SCOPES[scope]['first_boot_release_actions']
    steps = []
    for step in plan['user_steps']:
        if step.get('builtin') or step.get('release_action') in keep:
            args = ci_scope_args(scope, step.get('release_action'))
            if args:
                step = dict(step, args=args)
            steps.append(step)
    return dict(plan, user_steps=steps, ci_scope=scope)


def release_components():
    """woow-release.py's build components (COMPONENTS); importing it has no side effects."""
    return _load('woow_release_components', '../installer/woow-release.py').COMPONENTS


# the renderer is shared with verify.py (drift check) and first-boot.py (removal after the password change)
user_manager_pam = lib.user_manager_pam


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
                 provenance=None, components=None):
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
        self.components = release_components() if components is None else components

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
        if self.ci_scope is not None:
            command += ci_scope_args(self.ci_scope, step['action'])
        return [command]

    def component_command(self, step):
        """woow-release.py components for this one component (CI scopes: public images only)."""
        command = ['python3', RELEASE_INSTALLER, 'components', '--components', step['component']]
        if self.ci_scope is not None and CI_SCOPES[self.ci_scope].get('components'):
            command.append('--public-images-only')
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
        if step['kind'] == 'component':
            return self.component_command(step) if not self.blocked(step) else []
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
        if step['kind'] == 'component':
            return step.get('component') in scope.get('components', ())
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
        if step['kind'] == 'component' and step.get('component') not in self.components:
            return 'not a component of woow-release.py components: ' + str(step.get('component'))
        if step['kind'] == 'component':
            spec = self.components[step['component']]
            unpinned = [name for name in (*spec['containers'], *spec.get('per_device', ()))
                        if name not in self.lock.get('containers', {})]
            if spec['repo'] != step.get('repo') or unpinned:
                return (f"component {step['component']}: the plan names {step.get('repo')}, woow-release.py "
                        f"{spec['repo']}; containers not in the release lock: {unpinned or 'none'}")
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
            record.update(self.internal_only())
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
                 'native_clis': self.native_clis(),
                 # internal_only, internal_only_components: seal.py copies them into the seal record; capture.py
                 # capture and flash print the mark
                 **self.internal_only()}
        if self.ci_scope is not None:
            image['ci_scope'] = self.ci_scope
        self.sudo_write('/etc/woow-image/image.json', json.dumps(image, indent=2) + '\n')

    def components_installed(self):
        """woow-release.py's record of the components step ({} before it ran; nothing in a dry run)."""
        path = self.home / COMPONENTS_RECORD.format(release=self.release)
        try:
            data = lib.load_json(path) if path.is_file() and not path.is_symlink() else {}
        except (ValueError, OSError):
            data = {}
        return data if isinstance(data, dict) else {}

    def internal_only(self):
        """The INTERNAL-ONLY mark: the components installed whose image is internal-only (woowtechbot, Google
        Antigravity terms; provenance.json internal_only), and why."""
        installed = self.components_installed()
        names = sorted(name for name, state in installed.items() if isinstance(state, dict) and
                       state.get('internal_only') and self.components.get(name, {}).get('internal_only'))
        reason = (self.provenance.get('internal_only', {}).get('detail') or
                  'contains an internal-only component') if names else None
        return {'internal_only': bool(names), 'internal_only_components': names, 'internal_only_reason': reason}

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
        mark = self.internal_only()
        if mark['internal_only']:
            print('INTERNAL-ONLY image: contains ' + ', '.join(mark['internal_only_components']) + '. ' +
                  mark['internal_only_reason'], flush=True)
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
