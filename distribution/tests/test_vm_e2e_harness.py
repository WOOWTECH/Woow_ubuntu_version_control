"""Unit tests of the golden-image VM end-to-end harness (distribution/ci/vm-e2e).

The harness itself only runs on a throwaway GitHub runner; these tests check its
logic offline: the checklist evaluation, the public-image loader's refusals, the
fact collectors on fake trees, and the workflow's public-CI rules.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / 'distribution/ci/vm-e2e'
WORKFLOW = ROOT / '.github/workflows/golden-image-vm-e2e.yml'
# The VM workflow runs on main, for changes of the image tools, the installer and release locks the image build
# and verify run, the harness or the workflow (and by hand)
BRANCH = 'main'
PATHS = ("['distribution/image/**', 'distribution/installer/**', 'distribution/releases/**', "
         "'distribution/ci/vm-e2e/**', '.github/workflows/golden-image-vm-e2e.yml']")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


evaluate = load('vme2e_evaluate', HARNESS / 'evaluate.py')
facts = load('vme2e_facts', HARNESS / 'guest/woow-ci-facts.py')
loader = load('vme2e_loader', HARNESS / 'guest/load-public-images.py')
needle_counter = load('vme2e_count_needle', HARNESS / 'count-needle.py')

KEY_BLOB = 'AAAAC3NzaC1lZDI1NTE5AAAAIFakeThrowawayKeyBlobForTestsOnly0000000000'


def check(name, status='pass', detail=''):
    return {'name': name, 'status': status, 'detail': detail}


def wrapped(output, code=0, stderr=''):
    return {'exit_code': code, 'output': output, 'stderr_tail': stderr, 'unparsed_tail': None}


def env_facts(machine, **extra):
    """env_value_facts of a machine: the Pi Web password differs per machine, the port is a setting."""
    def entry(sha, secret=False, random=False):
        return {'sha256': sha, 'secret_name': secret, 'random_looking': random, 'path_like': False}
    files = {'.config/woow-release/piweb.env': {'example_found': False, 'values': {
        'PIWEB_PASSWORD': entry('p-' + machine, True, True), 'PIWEB_PORT': entry('port')}}}
    for name, values in extra.items():
        files[name] = {'example_found': True, 'values': {k: entry(*v) for k, v in values.items()}}
    return files


# device.sh: the CI-only stand-ins carry the names of gated units no scope installs (stage 2 installs headscale-ngrok
# and apporo-cockpit-tunnel for real)
STAND_INS = {'woow-pi-vpn-proxy.service': 'user', 'cockpit-apporo-pi-public.service': 'system'}
# the gated units stage 2 installs for real: loaded from the Quadlet generator, gated, never started in CI
STAGE2_GATED = ('headscale-ngrok.service', 'apporo-cockpit-tunnel.service')
PLAN_GATES = (('headscale-ngrok', 'user', 'headscale-ngrok.service'), ('apporo-tunnel', 'user', 'apporo-cockpit-tunnel.service'),
              ('piweb-public', 'system', 'woowtech-piweb-gateway-public.service'),
              ('piweb-vpn', 'user', 'woow-pi-vpn-proxy.service'), ('apporo-pi-public', 'system', 'cockpit-apporo-pi-public.service'))


def gate_rows(boot, stage=1):
    """gate_tests output: the two CI stand-ins loaded (functional on boot 1), the other gated units not installed,
    except the ones stage 2 installs for real (loaded, gated, not started)."""
    rows = []
    for ident, scope, unit in PLAN_GATES:
        row = {'id': ident, 'scope': scope, 'unit': unit, 'dropins': ['10-woow-account-gate.conf'],
               'gate_condition_names_marker': True, 'load_state': 'not-found', 'active_state': 'inactive',
               'stand_in': False, 'fragment_path': None, 'drop_in_paths': [], 'marker_present': False}
        if stage == 2 and unit in STAGE2_GATED:
            # as in run 52215080695: systemd skips apporo-cockpit-tunnel by its condition at boot; it never tries
            # headscale-ngrok (its Network=headscale.network has no network unit without Headscale)
            row.update(load_state='loaded', fragment_path=f'/run/user/1000/systemd/generator/{unit}',
                       drop_in_paths=[f'/home/woow/.config/systemd/user/{unit}.d/10-woow-account-gate.conf'],
                       at_boot={'condition': 'no', 'active': 'inactive',
                                'condition_checked': unit == 'apporo-cockpit-tunnel.service',
                                'unit_file_state': 'generated'})
        if unit in STAND_INS:
            folder = ('/home/woow/.config/systemd/user/' if scope == 'user' else '/etc/systemd/system/') + unit + '.d/'
            row.update(load_state='loaded', stand_in=True,
                       fragment_path=f'/usr/local/lib/systemd/{scope}/{unit}',
                       drop_in_paths=[f'/usr/lib/systemd/{scope}/service.d/10-timeout-abort.conf',
                                      folder + '10-woow-account-gate.conf'],
                       at_boot={'condition': 'no', 'active': 'inactive', 'condition_checked': True,
                                'unit_file_state': 'enabled'})
            if boot == 1:
                def start(condition, active):
                    return {'start_exit': 0, 'condition': condition, 'condition_checked_anew': True, 'active': active,
                            'sub': 'exited' if active == 'active' else 'dead'}
                row.update(without_marker=dict(start('no', 'inactive'), unmet=[
                               'Condition: start condition unmet at Mon 2026-12-28 10:00:00 UTC; 1s ago',
                               f"ConditionPathExists=/x/{ident}.ready was not met"]),
                           marker_made=True, with_marker=start('yes', 'active'),
                           marker_removed_again=start('no', 'inactive'))
        rows.append(row)
    return {'gates': rows}


OUTSIDE = {1: ['ha', 'emqx', 'n8n', 'nextcloud', 'odoo', 'litellm'], 2: ['ha', 'nextcloud', 'odoo', 'litellm']}


def dynamic_checks(stage=1):
    """verify.py dynamic on a correct device of each stage: what the CI scope does not install is named
    (outside_ci_scope), not failed; exit 0."""
    secrets = (dict(check('podman-secrets-created', 'pass', '0 secrets; CI scope stage1 installs no application, so '
                                                            'first boot creates no service secret'),
                    outside_ci_scope=['every application']) if stage == 1 else
               check('podman-secrets-created', 'pass', '2 secrets'))
    checks = [check('ci-scoped-image', 'warn', f'flashed from an image built with build.py --ci-scope stage{stage} ...'),
              check('root-fills-disk'), check('no-image-pulled'), check('seal-state-booted'), check('ssh-masked'),
              check('no-ssh-listener'), check('machine-id-new'), check('no-build-address'), secrets,
              dict(check('http-entry-points', 'pass', f'not asked, outside CI scope stage{stage}: ' + ', '.join(OUTSIDE[stage])),
                   outside_ci_scope=list(OUTSIDE[stage]))]
    checks += [check('upgrade-timers-active'), check('upgrade-hold-loaded')]
    left_out = (['mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress'] if stage == 1 else []) + \
        ['woowtechbot (internal-only image)']
    checks.append(dict(check('build-components', 'pass', f'not installed by CI scope stage{stage}: ' + ', '.join(left_out)),
                       outside_ci_scope=left_out))
    if stage == 2:  # the build components of stage 2 (verify.py component checks)
        checks += [check('component-hc-watchdog', 'pass', 'podman-hc-watchdog.timer active, podman-hc-watchdog.path active'),
                   dict(check('component-mcp-edge-tokens', 'pass', 'the edge is installed; this CI scope has no MCP product'),
                        outside_ci_scope=['MCP products (private images)']),
                   dict(check('component-account-gated', 'pass', 'headscale-ngrok.service inactive (condition no): waits '
                              'for ...; apporo-cockpit-tunnel.service inactive (condition no): waits for ...'),
                        outside_ci_scope=['apporo-cockpit-tunnel image (private material)'])]
    return checks


def nodejs_facts(version='20.20.2-1nodesource1', node='v20.20.2'):
    """nodejs_facts of a machine with the release's Node.js: no Ubuntu nodejs, npm or libnode."""
    return {'packages': {'nodejs': {'status': 'installed', 'version': version}, 'npm': None, 'libnode109': None},
            'node_version': node, 'nodesource_apt': []}


def pam_results(stage=1):
    """boot 2: pam_scope_tests and password_change_tests of a correct device."""
    scope = {'local_file_before': True, 'service_account': 'PAM_SUCCESS', 'service_account_last_change': '0',
             'vendor_only_service_account': 'PAM_NEW_AUTHTOK_REQD', 'other_account_created': True,
             'other_account_last_change': '0', 'other_account_systemd_user': 'PAM_NEW_AUTHTOK_REQD',
             'exception_password_expired': 'PAM_SUCCESS', 'exception_account_expired': 'PAM_ACCT_EXPIRED',
             'cleaned_up': True}
    change = {'before': {'local_file': True, 'banner_source': True, 'banner_marker': True, 'last_change': '0',
                         'handover_initial_password_present': True},
              'chpasswd': {'exit_code': 0, 'stderr': '', 'last_change': '20815'},
              'login_check': {'start_exit': 0, 'Result': 'success', 'ConditionResult': 'yes', 'ActiveState': 'inactive',
                              'ExecMainStatus': '0', 'timer_unit_file_state': 'disabled'},
              'after': {'local_file': False, 'vendor_file': True, 'service_account': 'PAM_SUCCESS',
                        'banner_source': False, 'banner_marker': False, 'compiled_database_shows_old_password': False,
                        'handover_initial_password_present': False, 'handover_must_change': False},
              'verify_after': {'exit_code': 0, 'output': {'passed': True, 'checks': dynamic_checks(stage) + [
                  check('service-account-manager-pam', 'pass',
                        'no /etc/pam.d/systemd-user: PAM reads /usr/lib/pam.d/systemd-user')]}}}
    return scope, change


CAPTURE_LAYOUT = [{'kind': 'raw', 'start': 0, 'length': 1024, 'what': 'protective MBR and primary GPT header'},
                  {'kind': 'raw', 'start': 1024, 'length': 16384, 'what': 'primary GPT entries'},
                  {'kind': 'raw', 'start': 1048576, 'length': 4194304, 'what': 'partition 14 BIOS boot partition'},
                  {'kind': 'raw', 'start': 5242880, 'length': 111149056, 'what': 'partition 15 EFI system partition (FAT)'},
                  {'kind': 'zero', 'start': 116391936, 'length': 958398464, 'what': 'unused space'},
                  {'kind': 'ext', 'start': 1074790400, 'length': 192198721024, 'what': 'partition 1 ext4'},
                  {'kind': 'raw', 'start': 193273511424, 'length': 16384, 'what': 'backup GPT entries'},
                  {'kind': 'raw', 'start': 193273527808, 'length': 512, 'what': 'backup GPT header'}]


def upgrade_hold():
    """F17 facts of boot 1 (woow-ci-facts.py force-upgrade and upgrade_hold_facts): the forced upgrade run waited as
    a job while first boot ran, first boot ran once, and the upgrade began after first boot had finished."""
    first = {'ActiveState': 'active', 'Result': 'success', 'InvocationID': 'inv1', 'NRestarts': '0',
             'InactiveExitTimestampMonotonic': '30000000', 'ActiveEnterTimestampMonotonic': '140000000'}
    return {'forced': {'first_boot_at_start': dict(first, ActiveState='activating', ActiveEnterTimestampMonotonic='0'),
                       'monotonic_usec': 31000000, 'start_exit': 0, 'start_error': '',
                       'jobs_after_start': ['181 apt-daily-upgrade.service start waiting', '182 apt-daily.service start waiting'],
                       'upgrade_after_start': {'apt-daily.service': 'inactive', 'apt-daily-upgrade.service': 'inactive'},
                       'first_boot_after_start': {'ActiveState': 'activating', 'InvocationID': 'inv1'}},
            'jobs_left': [], 'first_boot': first, 'first_boot_jobs': {'starting': 1, 'stopping': 0},
            'upgrade': {'apt-daily.service': {'Result': 'success', 'InactiveExitTimestampMonotonic': '140100000',
                                              'ExecMainExitTimestampMonotonic': '150000000'},
                        'apt-daily-upgrade.service': {'Result': 'success', 'InactiveExitTimestampMonotonic': '150100000',
                                                      'ExecMainExitTimestampMonotonic': '260000000',
                                                      'After': ['woow-first-boot-identity.service', 'woow-first-boot.service']}},
            'timers': {'apt-daily.timer': {'ActiveState': 'active', 'UnitFileState': 'enabled'},
                       'apt-daily-upgrade.timer': {'ActiveState': 'active', 'UnitFileState': 'enabled'}},
            'unattended_upgrades_log': {'lines': 12, 'upgrade_lines': ['2026-12-28 Packages that will be upgraded: libc6']}}


def good_results(folder, release='2026.11.15-rc1', preview_shared=True):
    """A complete, passing stage-1 result set (as the harness writes it)."""
    folder = Path(folder)
    (folder / 'device/boot1').mkdir(parents=True)
    (folder / 'device/boot2').mkdir(parents=True)

    def put(name, data):
        (folder / name).write_text(json.dumps(data))

    pre_names = ['desktop', 'sudo', 'normal-user', 'uefi', 'root-ext4-partition', 'one-ext-partition',
                 'fat-only-efi-partition', 'no-other-partitions', 'no-swap-partition', 'no-woow-services',
                 'no-containers', 'no-images', 'profile-ports-free']
    put('preflight.json', wrapped({'passed': True, 'checks': [{'name': n, 'ok': True, 'detail': ''} for n in pre_names]}))
    put('build-dry-run.json', wrapped({'plan': {'repo_commit': 'c0ffee', 'repo_dirty': False}, 'preflight': {'passed': True}}))
    put('build-checks.json', {'ci_scope_without_flag': {'exit_code': 2, 'refused': True}})
    put('build-record.json', {'release': release, 'ci_scope': 'stage1', 'release_eligible': False,
                              'steps': {'preflight': 'done', 'vendor-nodejs': 'done', 'release-native': 'done',
                                        'release-apps': 'outside-ci-scope'}})
    put('build-checks-vm.json', {
        'B5_containers': [['woow-cockpit-pwa', 'Up 3 minutes']], 'B6_first_boot_enabled': 'disabled', 'B6_image_json': True,
        'B7_logs': {'01.log': '0o600'}, 'B7_logs_private': True,
        'B8_canary': {'recorded': True, 'locations': ['podman-secret:woow-image-canary', '~/.config/woow-image-canary/canary.env',
                                                      'journal:woow-image-canary', 'podman-database:container-environment',
                                                      'build-log', '/var/tmp/woow-image-canary']},
        'B9_popularity_contest': 'no such package', 'B9_step_done': True,
        'C1_sessions': [], 'C1_desktop_session_of_service_account': False,
        'F11_first_boot_on_build_machine': {'exit_code': 1, 'refused': True, 'unchanged': True,
                                            'message': 'first boot step failed: etc/woow-image/build-machine.json exists: '
                                                       'this is the build machine, not a flashed device. Nothing was changed.'}})
    preview_build = {'lib/node_modules/@agegr/pi-web/.next/prerender-manifest.json': {'previewModeId_sha256': 'aaa'}}
    preview_device = {'lib/node_modules/@agegr/pi-web/.next/prerender-manifest.json':
                      {'previewModeId_sha256': 'aaa' if preview_shared else 'bbb'}}
    put('build-facts.json', {'machine_id_sha256': 'm-build', 'ssh_host_keys_sha256': ['k-build'], 'hostname': 'woow-build',
                             'secret_files_sha256': {'.config/woow-release/piweb.env': 's-build'},
                             'env_values': env_facts('build'), 'piweb_preview': preview_build,
                             'nodejs': nodejs_facts()})
    put('seal-dry-run.json', wrapped({'actions': {'ssh-access': []}}))
    put('seal.json', wrapped({'mode': 'build-machine', 'warnings': [], 'ssh': 'off: ssh.service and ssh.socket are masked'}))
    put('sealed-tree.json', {'throwaway_key_in_ssh_dirs': False, 'ssh_dir_files': [], 'throwaway_key_elsewhere': [],
                             'shadow': {'woow': {'has_hash': False, 'locked': True}}, 'sudoers_d': ['README'],
                             'sudoers_nopasswd_files': [], 'accounts': [{'name': 'woow', 'uid': 1000, 'shell': '/bin/bash'}],
                             'cloud_init': {'disabled_file': True, 'var_lib_cloud_entries': 0}, 'build_marker': False,
                             'nm_system_connections': 0, 'ssh_units': {'ssh.service': '/dev/null', 'ssh.socket': '/dev/null'}})
    static_checks = [check('seal-record'), check('ssh-masked'), check('ssh-package-kept'), check('ssh-host-keys-absent'),
                     check('package-absent:popularity-contest'), check('no-password-hashes'), check('swap-cleared'),
                     check('removed:agent-logins'), check('service-account-manager-pam'),
                     check('ci-scoped-image', 'warn', 'built with build.py --ci-scope stage1 ...'),
                     check('snapd-device-identity', 'warn', 'names only'), check('upgrade-hold'),
                     check('needrestart-first-boot'), check('upgrade-timers-enabled')]
    if release == '2026.11.15-rc1':
        static_checks.append(check('piweb-preview-key-rotation', 'fail', 'no preparePreviewSecrets'))
    put('verify-static.json', wrapped({'passed': release != '2026.11.15-rc1', 'checks': static_checks},
                                      code=1 if release == '2026.11.15-rc1' else 0))
    put('negative-d2.json', wrapped(None, 2, 'REFUSED: /dev/loop3 or its partitions are in use (/x).'))
    put('capture-dry-run.json', wrapped({'layout': CAPTURE_LAYOUT, 'canary_check': True, 'seal_state': 'sealed',
                                         'started_since_seal': False, 'size_bytes': 193273528320, 'ci_scope': 'stage1'}))
    put('capture.json', wrapped({'raw_sha256': 'r'}))
    put('image-manifest.json', {'release': release, 'canary_checked': True, 'canary_found': False, 'seal_state': 'sealed',
                                'started_since_seal_checked': True, 'internal_only': True, 'compressed_sha256': 'img',
                                'raw_bytes': 10, 'ci_scope': 'stage1'})
    put('capture-verify.json', wrapped({'passed': True, 'problems': [], 'seal_state': 'sealed'}))
    put('harness.json', {'independent_canary_hits': 0, 'image_unchanged': True, 'image_sha256_after_capture': 'img',
                         'image_sha256_at_end': 'img', 'device_disk_bytes': 20, 'image_raw_bytes': 10,
                         'boot1_seconds': 129, 'boot2_seconds': 88,
                         'ci_hook': {'added_to': 'CI copy of the flashed disk only', 'gate_stand_ins': STAND_INS}})
    put('negative-e1.json', {'exit_code': 2, 'stderr_tail': 'REFUSED: --confirm-erase must repeat the exact --device path.',
                             'nothing_written': {'allocated_blocks': 0, 'first_64_mib_zero': True}})
    put('negative-flash-ci-scope.json', {
        'exit_code': 2, 'stderr_tail': 'REFUSED: This image comes from a build made with build.py --ci-scope stage1 for a '
                                       'throwaway CI virtual machine (distribution/ci/vm-e2e): it is never shippable ...',
        'nothing_written': {'allocated_blocks': 0, 'first_64_mib_zero': True}})
    put('flash.json', wrapped({'raw_sha256_matches': True, 'readback_checked': True}))
    put('negative-f14-dry.json', wrapped(None, 2, 'REFUSED: the disk has started since it was sealed'))
    put('negative-f14-real.json', dict(wrapped(None, 2, 'REFUSED: the disk has started since it was sealed'),
                                       output_written=False))
    dynamic = dynamic_checks(1)
    device_facts = {'sudoers_d': ['README'], 'sudoers_nopasswd_files': [], 'ssh_units': {'ssh.service': 'masked', 'ssh.socket': 'masked'},
                    'tcp_listen_ports': [9090, 30141], 'ssh_host_key_files': [], 'ssh_host_keys_sha256': [],
                    'machine_id_sha256': 'm-device', 'hostname': 'woow-a1b2c3',
                    'secret_files_sha256': {'.config/woow-release/piweb.env': 's-device'}, 'podman_secret_names': [],
                    'env_values': env_facts('device'),
                    'agent_logins_present': ['.codex'], 'agent_dir_files': {'.codex': ['config.toml']},
                    'agent_login_files': [], 'tunnel_dirs_non_empty': [], 'user_folders_non_empty': [],
                    'bash_history_bytes': 0, 'netplan': ['01-network-manager-all.yaml'], 'nm_connections': ['Wired:x'],
                    'passwd_status': ['P', '01/01/1970'], 'swap': ['/var/lib/woow-release/swapfile file'],
                    'pi_version': json.loads((ROOT / 'distribution/releases' / release / 'lock.json').read_text())
                    ['native_pi_version'], 'piweb_preview': preview_device,
                    'containers': [{'name': 'woow-cockpit-pwa', 'state': 'running', 'status': 'Up 2 minutes'}],
                    'nodejs': nodejs_facts()}
    boot1 = {'first_boot': {'status': {'first_boot_done': True, 'user_done': True, 'seal_state': 'booted'},
                            'system_step_records': {'grow-root': {'grown': True, 'unused_mib_before': 20480, 'problems': []}}},
             'units': {'gdm.service': 'active', 'woowtech-piweb-gateway-vpn.service': 'inactive',
                       'woowtech-piweb-gateway-public.service': 'inactive'},
             'facts': device_facts,
             'handover': {'mode': '0o600', 'owner': 'root', 'must_change_at_first_login': True, 'shadow_last_change': '0',
                          'initial_password_matches_shadow': True, 'sha256': 'h1'},
             'login_screen': {'banner_enabled': True, 'compiled_database': True},
             'disk': {'sgdisk_verify': {'problems_found': False}},
             'http': {'cockpit': 200, 'pi-web': 200, 'cockpit-pwa': 200},
             'negative': {'A9_build_refuses': {'exit_code': 2, 'refused': True, 'no_marker': True, 'no_sudo_rule': True},
                          'C4_seal_refuses': {'exit_code': 2, 'refused': True, 'unchanged': True, 'message': 'REFUSED'}},
             'gates': gate_rows(1), 'upgrade_hold': upgrade_hold(),
             'canary': {'searched': True, 'files_searched': 1000, 'files_with_canary': []}}
    put('device/boot1/device.json', boot1)
    put('device/boot1/verify-dynamic.json', {'exit_code': 0, 'output': {'passed': True, 'checks': dynamic}})
    boot2 = {'http': {'cockpit': 200, 'pi-web': 200, 'cockpit-pwa': 200}, 'user_units': {},
             'first_boot': {'woow-first-boot.service': {'ActiveState': 'inactive', 'UnitFileState': 'disabled'},
                            'woow-first-boot-identity.service': {'ActiveState': 'inactive', 'UnitFileState': 'disabled'}},
             'handover': {'sha256': 'h1'}, 'gates': gate_rows(2),
             'facts': {'containers': [{'name': 'woow-cockpit-pwa', 'state': 'running', 'status': 'Up 1 minute'}]}}
    boot2['pam_scope'], boot2['password_change'] = pam_results()
    put('device/boot2/device.json', boot2)
    put('device/boot2/verify-dynamic.json', {'exit_code': 0, 'output': {'passed': True, 'checks': dynamic}})
    (folder / 'ssh-probes-boot1.tsv').write_text('10\t255\tConnection closed by remote host\n'
                                                 '70\t255\tConnection closed by remote host\n')
    for boot in ('boot1', 'boot2'):
        (folder / f'device/{boot}/journal-first-boot.txt').write_text(
            '[   76.136302] woow-a1b2c3 systemd[1015]: Starting pi-web.service - Woow Pi Agent (pi-web)...\n'
            '[   76.148053] woow-a1b2c3 systemd[1015]: Started pi-web.service - Woow Pi Agent (pi-web).\n')
    return folder


STAGE2_CONTAINERS = ('woow-emqx', 'woow-emqx-entrance', 'n8n', 'n8n-worker', 'n8n-webhook', 'n8n-runners',
                     'n8n-worker-runners', 'n8n-postgres', 'n8n-valkey', 'code-server')


def stage2_results(folder):
    """A complete, passing stage-2 result set: stage 1 plus EMQX, n8n and code-server."""
    folder = good_results(folder, release='2026.12.27-rc1', preview_shared=False)

    def edit(name, change):
        path = folder / name
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def running(names, status='Up 5 minutes (healthy)'):
        return [{'name': n, 'state': 'running', 'status': status} for n in ('woow-cockpit-pwa', *names)]

    components = ('mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress')
    edit('build-record.json', lambda d: d.update(ci_scope='stage2', steps=dict(
        d['steps'], **{'component-' + c: 'done' for c in components}, **{'component-woowtechbot': 'outside-ci-scope'})))
    edit('image-manifest.json', lambda d: d.update(ci_scope='stage2'))
    edit('build-checks-vm.json', lambda d: d.update(B5_containers=[[n, 'Up 4 minutes (healthy)'] for n in
                                                                   (*STAGE2_CONTAINERS, 'woow-mcp-edge')]))
    edit('verify-static.json', lambda d: d['output']['checks'].extend(
        [check('component-mcp-edge'), check('component-hc-watchdog'), check('component-account-gated'),
         check('component-woowtechbot', 'pass', 'not in this image'), check('mcp-path-token-record')]))
    n8n_env = {'.config/n8n/n8n.env': {'HOST_BIND': ('bind',), 'EXECUTIONS_MODE': ('queue',)}}
    edit('build-facts.json', lambda d: d.update(podman_secret_sha256={'n8n-encryption-key': 'build-1', 'woow-emqx-dashboard-password': 'build-2'},
                                                env_values=env_facts('build', **n8n_env),
                                                secret_files_sha256={'.config/woow-release/piweb.env': 's-build',
                                                                     '.config/n8n/n8n.env': 'n8n-env'}))

    def device1(d):
        d['facts'].update(env_values=env_facts('device', **n8n_env),
                          secret_files_sha256={'.config/woow-release/piweb.env': 's-device', '.config/n8n/n8n.env': 'n8n-env'},
                          podman_secret_names=['n8n-encryption-key', 'woow-emqx-dashboard-password'],
                          podman_secret_sha256={'n8n-encryption-key': 'dev-1', 'woow-emqx-dashboard-password': 'dev-2'},
                          containers=running((*STAGE2_CONTAINERS, 'woow-mcp-edge')))
        d['gates'] = gate_rows(1, stage=2)
        d['smoke'] = {'apps': ['emqx', 'n8n', 'woow-code-server'], 'exit_code': 0,
                      'results': {'emqx': {'exit_code': 0}, 'n8n': {'exit_code': 0}, 'woow-code-server': {'exit_code': 0}},
                      'checks': {'emqx': 'PASS A1 emqx.service is active\nPASS A4 dashboard login',
                                 'n8n': 'ok n8n.service is active', 'woow-code-server': 'PASS  GET /healthz -> 200'}}
    edit('device/boot1/device.json', device1)
    def device2(d):
        d['facts'].update(containers=running((*STAGE2_CONTAINERS, 'woow-mcp-edge')))
        d['gates'] = gate_rows(2, stage=2)
        d['pam_scope'], d['password_change'] = pam_results(2)
    edit('device/boot2/device.json', device2)
    for boot in ('boot1', 'boot2'):
        (folder / f'device/{boot}/verify-dynamic.json').write_text(
            json.dumps({'exit_code': 0, 'output': {'passed': True, 'checks': dynamic_checks(2)}}))
    return folder


class Stage2Test(unittest.TestCase):
    def rows(self, folder):
        checklist = evaluate.evaluate(folder, commit='c0ffee', stage=2)
        return checklist, {r['id']: r for r in checklist.rows}

    def test_complete_stage2_run_covers_the_public_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            checklist, rows = self.rows(folder)
            self.assertEqual(checklist.failing(), [])
            for ident in ('H3', 'H4', 'H13'):
                self.assertEqual(rows[ident]['result'], 'partial', rows[ident]['detail'])
            self.assertIn('need a browser', rows['H4']['detail'])
            self.assertIn('all 7 containers up and healthy on both boots', rows['H4']['detail'])
            self.assertIn('still needs a person', rows['H4']['detail'])
            self.assertIn('the 1 container up and healthy on both boots', rows['H13']['detail'])
            self.assertNotIn('all 1 containers', rows['H13']['detail'])
            self.assertEqual(rows['G5']['result'], 'partial')
            self.assertEqual(rows['F7']['result'], 'partial')  # the entry points of private-image apps are not asked
            self.assertIn('outside its CI scope): http-entry-points (ha, nextcloud, odoo, litellm)', rows['F7']['detail'])
            for ident in ('VM-VERIFY-AFTER-CHANGE', 'I3'):
                self.assertEqual(rows[ident]['result'], 'partial', rows[ident]['detail'])
            self.assertEqual(rows['B10']['result'], 'pass', rows['B10']['detail'])
            self.assertEqual(rows['I1']['result'], 'pass')
            for ident in ('H2', 'H9', 'H10', 'H17'):
                self.assertEqual(rows[ident]['result'], 'not-covered')
                self.assertRegex(rows[ident]['detail'], 'private image|internal-only')

    def test_a_failing_smoke_test_or_container_fails_the_package(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            path = Path(folder) / 'device/boot1/device.json'
            data = json.loads(path.read_text())
            data['smoke']['results']['n8n'] = {'exit_code': 1}
            data['smoke']['checks']['n8n'] = 'ok n8n.service is active\nFAIL GET /healthz'
            path.write_text(json.dumps(data))
            boot2 = Path(folder) / 'device/boot2/device.json'
            data2 = json.loads(boot2.read_text())
            for item in data2['facts']['containers']:
                if item['name'] == 'code-server':
                    item['status'] = 'Up 1 minute (unhealthy)'
            boot2.write_text(json.dumps(data2))
            _, rows = self.rows(folder)
            self.assertEqual(rows['H4']['result'], 'fail')
            self.assertIn('FAIL GET /healthz', rows['H4']['detail'])
            self.assertEqual(rows['H13']['result'], 'fail')
            self.assertIn('containers not up and healthy: boot 2: code-server (1 of 1 container down on at least one boot)',
                          rows['H13']['detail'])
            self.assertEqual(rows['I1']['result'], 'fail')
            self.assertEqual(rows['H3']['result'], 'partial')

    def test_a_missing_n8n_container_on_the_reboot_fails_h4_and_i1(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            boot2 = Path(folder) / 'device/boot2/device.json'
            data2 = json.loads(boot2.read_text())
            data2['facts']['containers'] = [c for c in data2['facts']['containers'] if c['name'] != 'n8n-worker']
            boot2.write_text(json.dumps(data2))
            _, rows = self.rows(folder)
            self.assertEqual(rows['H4']['result'], 'fail')
            self.assertIn('containers not up and healthy: boot 2: n8n-worker (1 of 7 containers down on at least one boot)',
                          rows['H4']['detail'])
            self.assertNotIn('all 7 containers', rows['H4']['detail'])
            self.assertEqual(rows['I1']['result'], 'fail')
            self.assertRegex(rows['I1']['detail'], r'containers not up and healthy: n8n-worker \(1 of \d+ containers down\)')
            self.assertEqual(rows['H13']['result'], 'partial')

    def test_a_container_down_on_both_boots_is_counted_once(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            for boot in ('boot1', 'boot2'):
                path = Path(folder) / f'device/{boot}/device.json'
                data = json.loads(path.read_text())
                data['facts']['containers'] = [c for c in data['facts']['containers'] if c['name'] != 'n8n-worker']
                path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['H4']['result'], 'fail')
            self.assertIn('containers not up and healthy: boot 1: n8n-worker; boot 2: n8n-worker '
                          '(1 of 7 containers down on at least one boot)', rows['H4']['detail'])

    def test_containers_summary_counts_distinct_names_and_minds_the_singular(self):
        names = [f'c{i}' for i in range(7)]
        self.assertEqual(evaluate.containers_summary({'boot 1': [], 'boot 2': []}, 7, ' on both boots'),
                         'all 7 containers up and healthy on both boots')
        self.assertEqual(evaluate.containers_summary([], 1, ' on both boots'),
                         'the 1 container up and healthy on both boots')
        self.assertEqual(evaluate.containers_summary({'boot 1': names, 'boot 2': names}, 7),
                         'containers not up and healthy: boot 1: ' + ', '.join(names) + '; boot 2: '
                         + ', '.join(names) + ' (7 of 7 containers down on at least one boot)')
        self.assertEqual(evaluate.containers_summary({'boot 1': ['a'], 'boot 2': ['b']}, 7),
                         'containers not up and healthy: boot 1: a; boot 2: b (2 of 7 containers down on at least one boot)')
        self.assertEqual(evaluate.containers_summary(['a'], 1), 'containers not up and healthy: a (1 of 1 container down)')
        self.assertEqual(evaluate.containers_summary(['a', 'b'], 8),
                         'containers not up and healthy: a, b (2 of 8 containers down)')

    def test_an_entry_point_of_a_stage2_package_is_not_excused(self):
        def entry_points(data):
            return next(c for c in data['output']['checks'] if c['name'] == 'http-entry-points')

        def n8n_down(data):
            data['exit_code'], data['output']['passed'] = 1, False
            entry_points(data).update(status='fail', detail='n8n=URLError; not asked, outside CI scope '
                                                            'stage2: ha, nextcloud, odoo, litellm')

        def emqx_left_out(data):  # verify.py leaving out an application of the stage is no excuse either
            entry_points(data)['outside_ci_scope'] = ['ha', 'emqx', 'nextcloud', 'odoo', 'litellm']

        for change in (n8n_down, emqx_left_out):
            with self.subTest(change.__name__), tempfile.TemporaryDirectory() as folder:
                stage2_results(folder)
                path = Path(folder) / 'device/boot1/verify-dynamic.json'
                data = json.loads(path.read_text())
                change(data)
                path.write_text(json.dumps(data))
                _, rows = self.rows(folder)
                self.assertEqual(rows['F7']['result'], 'fail', rows['F7']['detail'])

    def test_env_settings_the_same_on_every_device_are_reported_not_failed(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            _, rows = self.rows(folder)
            self.assertEqual(rows['G5']['result'], 'partial', rows['G5']['detail'])
            self.assertIn('.config/n8n/n8n.env: EXECUTIONS_MODE', rows['G5']['detail'])
            self.assertIn('whole file the same as the build VM: 1 (.config/n8n/n8n.env)', rows['G5']['detail'])

    def test_a_secret_like_env_value_of_the_build_fails_g5(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            path = Path(folder) / 'device/boot1/device.json'
            data = json.loads(path.read_text())
            data['facts']['env_values']['.config/woow-release/piweb.env']['values']['PIWEB_PASSWORD']['sha256'] = 'p-build'
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['G5']['result'], 'fail')
            self.assertIn('secret-like env values of the build VM: .config/woow-release/piweb.env: PIWEB_PASSWORD',
                          rows['G5']['detail'])

    def test_env_values_and_secret_likeness(self):
        text = ('# comment\nexport A=1\nB="two words"\nC=\nD=Zq8mN2pL5vR7tY1wX3\nnot a line\n'
                "E='/run/secrets/x'\n")
        self.assertEqual(facts.env_values(text), {'A': '1', 'B': 'two words', 'C': '', 'D': 'Zq8mN2pL5vR7tY1wX3',
                                                  'E': '/run/secrets/x'})
        self.assertTrue(facts.random_looking('Zq8mN2pL5vR7tY1wX3'))
        self.assertFalse(facts.random_looking('0.0.0.0'))
        self.assertFalse(facts.random_looking('queue-webhook-processor'))
        self.assertFalse(facts.random_looking('696695300a3c18a324c07ecb41f220e8c470302148b0378770cf5c70e6458ea0'))
        with tempfile.TemporaryDirectory() as home:
            home = Path(home)
            (home / '.config/n8n').mkdir(parents=True)
            (home / '.config/n8n/n8n.env').write_text('HOST_BIND=0.0.0.0\nN8N_PORT=5678\nDB_PASSWORD=Zq8mN2pL5vR7tY1wX3\n')
            example = home / '.local/state/woow-release/r1/sources/Woow_podman_n8n/config/n8n.env.example'
            example.parent.mkdir(parents=True)
            example.write_text('HOST_BIND=127.0.0.1\nN8N_PORT=5678\nDB_PASSWORD=\n')
            got = facts.env_value_facts(home)['.config/n8n/n8n.env']
            self.assertTrue(got['example_found'])
            self.assertEqual(sorted(got['values']), ['DB_PASSWORD', 'HOST_BIND'])  # N8N_PORT is the example's
            self.assertTrue(got['values']['DB_PASSWORD']['secret_name'] and got['values']['DB_PASSWORD']['random_looking'])
            self.assertNotIn('Zq8mN2pL5vR7tY1wX3', json.dumps(got))  # hashes only

    def test_a_secret_copied_from_the_build_fails_g5(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            path = Path(folder) / 'device/boot1/device.json'
            data = json.loads(path.read_text())
            data['facts']['podman_secret_sha256']['n8n-encryption-key'] = 'build-1'
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['G5']['result'], 'fail')

    def test_coverage_claims_match_the_lock(self):
        lock = json.loads((ROOT / 'distribution/releases/2026.12.30-rc1/lock.json').read_text())  # images as in 2026.12.29-rc1 except litellm

        def image(container):
            return lock['images'][lock['containers'][container]['image_id']]

        for ident, containers in evaluate.H_PRIVATE_CONTAINERS.items():
            for container in containers:
                self.assertTrue(image(container)['private_material'], f'{ident}: {container}')
        for app, (_, _, containers, _) in evaluate.STAGE_PACKAGES[2].items():
            for container in containers:
                self.assertFalse(image(container)['private_material'], container)
                self.assertIn('@sha256:', image(container)['reference'], container)

    def test_entry_points_are_read_once_they_answer_within_a_bound(self):
        clock = [0.0]
        answers = {'http://127.0.0.1:9090/ping': [200], 'http://127.0.0.1:30141/': ['URLError', 'URLError', 200],
                   'http://127.0.0.1:29091/': [200]}

        def status(url):
            queue = answers[url]
            return queue.pop(0) if len(queue) > 1 else queue[0]

        with mock.patch.object(facts, 'http_status', side_effect=status), \
                mock.patch.object(facts.time, 'monotonic', side_effect=lambda: clock[0]), \
                mock.patch.object(facts.time, 'sleep', side_effect=lambda s: clock.__setitem__(0, clock[0] + s)):
            self.assertEqual(facts.wait_http(600), {'cockpit': 0, 'pi-web': 10, 'cockpit-pwa': 0})
            answers['http://127.0.0.1:30141/'] = ['URLError']
            clock[0] = 0.0
            self.assertEqual(facts.wait_http(60), {'cockpit': 0, 'pi-web': None, 'cockpit-pwa': 0})
            self.assertGreaterEqual(clock[0], 60)

    def test_smoke_check_lines_of_all_three_packages(self):
        text = ('PASS A1 emqx.service is active\n'
                'WARN B2 ngrok is off\n'
                '== podman deployment at http://127.0.0.1:8443\n'
                '  PASS  GET /healthz -> 200\n'
                '  FAIL  POST /login with the password from the podman secret -> 302\n'
                'smoke: waiting for n8n.service\n'
                'smoke: ok   n8n.service is active\n'
                'smoke: WARNING: FAIL /healthz/readiness\n'
                '== 5 passed, 1 failed\n')
        self.assertEqual(facts.smoke_check_lines(text), [
            'PASS A1 emqx.service is active', 'WARN B2 ngrok is off', 'PASS GET /healthz -> 200',
            'FAIL POST /login with the password from the podman secret -> 302', 'ok n8n.service is active',
            'FAIL /healthz/readiness'])

    def test_nodejs_facts_read_dpkg_node_and_apt_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            lists, keyrings = folder / 'sources.list.d', folder / 'keyrings'
            lists.mkdir()
            keyrings.mkdir()
            (lists / 'ubuntu.sources').write_text('Types: deb\nURIs: http://archive.ubuntu.com/ubuntu\n')
            (folder / 'sources.list').write_text('# empty\n')
            node = folder / 'node'
            node.write_text('')
            answers = {'nodejs': (0, 'installed 20.20.2-1nodesource1', ''), 'npm': (0, 'not-installed ', ''),
                       'libnode109': (1, '', 'dpkg-query: no packages found matching libnode109')}

            def fake_run(args, timeout=120, user=None, input=None):
                args = [str(a) for a in args]
                if args[0] == 'dpkg-query':
                    return answers[args[-1]]
                if args == [str(node), '--version']:
                    return 0, 'v20.20.2\n', ''
                raise AssertionError(args)

            with mock.patch.object(facts, 'run', fake_run), mock.patch.object(facts, 'NODE_BINARY', node), \
                    mock.patch.object(facts, 'APT_SOURCES_LIST', folder / 'sources.list'), \
                    mock.patch.object(facts, 'APT_SOURCE_PLACES', (lists, keyrings)):
                got = facts.nodejs_facts()
                self.assertEqual(got, {'packages': {'nodejs': {'status': 'installed', 'version': '20.20.2-1nodesource1'},
                                                    'npm': {'status': 'not-installed', 'version': None},
                                                    'libnode109': None},
                                       'node_version': 'v20.20.2', 'nodesource_apt': []})
                (keyrings / 'nodesource.gpg').write_bytes(b'key')
                (lists / 'node.list').write_text('deb [signed-by=/x] https://deb.nodesource.com/node_20.x nodistro main\n')
                node.unlink()
                got = facts.nodejs_facts()
                self.assertEqual(got['nodesource_apt'], [str(lists / 'node.list'), str(keyrings / 'nodesource.gpg')])
                self.assertIsNone(got['node_version'])

    def test_scoped_apps_reads_the_first_boot_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            plan = Path(folder) / 'plan.json'
            plan.write_text(json.dumps({'user_steps': [{'id': 'device-record', 'builtin': 'device-record'},
                                                       {'id': 'apps', 'release_action': 'apps',
                                                        'args': ['--apps', 'emqx', 'n8n']}]}))
            self.assertEqual(facts.scoped_apps(plan), ['emqx', 'n8n'])
            plan.write_text(json.dumps({'user_steps': [{'id': 'native', 'release_action': 'native'}]}))
            self.assertEqual(facts.scoped_apps(plan), [])
            self.assertEqual(facts.scoped_apps(Path(folder) / 'missing.json'), [])


class EvaluateTest(unittest.TestCase):
    def rows(self, folder, **kwargs):
        checklist = evaluate.evaluate(folder, commit='c0ffee', stage=1, **kwargs)
        return checklist, {r['id']: r for r in checklist.rows}

    def test_complete_stage1_run_has_only_the_known_lock_gaps_failing(self):
        with tempfile.TemporaryDirectory() as folder:
            checklist, rows = self.rows(good_results(folder))
            self.assertEqual(checklist.failing(), [])
            # the known gaps stay failures in every report
            self.assertEqual(rows['D1']['result'], 'fail')
            self.assertIn('known_lock_gap', rows['D1'])
            self.assertEqual(rows['VM-PREVIEW']['result'], 'fail')
            self.assertIn('Pi Web 0.10.0', rows['VM-PREVIEW']['known_lock_gap'])
            for ident in ('A2', 'A3', 'A5', 'A7', 'A8', 'A9', 'B2', 'B8', 'C3', 'C4', 'D2', 'D3b', 'D4', 'D4b', 'E1', 'E2', 'E3', 'F2', 'F3',
                          'F11', 'F13', 'F14', 'F15', 'G1', 'G2', 'G3', 'I2', 'VM-ACCESS-SEALED', 'VM-ACCESS-DEVICE',
                          'VM-CI-SCOPE', 'VM-IMAGE-UNCHANGED'):
                self.assertEqual(rows[ident]['result'], 'pass', ident + ': ' + rows[ident]['detail'])
            # application checks of stage 1 are named as not checked, never as passed
            self.assertEqual(rows['F7']['result'], 'partial')
            self.assertIn('not checked on this stage 1 device (outside its CI scope): ', rows['F7']['detail'])
            self.assertIn('http-entry-points (ha, emqx, n8n, nextcloud, odoo, litellm)', rows['F7']['detail'])
            self.assertIn('podman-secrets-created (every application)', rows['F7']['detail'])
            self.assertEqual(rows['VM-VERIFY-AFTER-CHANGE']['result'], 'partial')
            self.assertEqual(rows['B10']['result'], 'not-covered')  # release 2026.11.15-rc1 pins no Node.js
            self.assertEqual(rows['H2']['result'], 'not-covered')
            self.assertEqual(rows['A1']['result'], 'not-covered')
            for ident in ('F12', 'VM-PAM-SCOPE', 'VM-PAM-RESTORED', 'VM-CI-SCOPE-MARKED', 'VM-BOOTS-FINISH',
                          'VM-START-LIMIT', 'D3'):
                self.assertEqual(rows[ident]['result'], 'pass', ident + ': ' + rows[ident]['detail'])
            self.assertEqual(rows['F5']['result'], 'partial')  # changed with chpasswd, not at the login screen
            self.assertEqual(rows['D6']['result'], 'partial')  # a warning: accepted for an internal image only

    def test_the_gap_is_not_excused_for_a_lock_that_should_have_closed_it(self):
        with tempfile.TemporaryDirectory() as folder:
            checklist, rows = self.rows(good_results(folder, release='2026.12.27-rc1', preview_shared=True))
            self.assertEqual(rows['VM-PREVIEW']['result'], 'fail')
            self.assertNotIn('known_lock_gap', rows['VM-PREVIEW'])
            self.assertIn('VM-PREVIEW', [r['id'] for r in checklist.failing()])

    def test_new_preview_keys_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            _, rows = self.rows(good_results(folder, preview_shared=False))
            self.assertEqual(rows['VM-PREVIEW']['result'], 'pass')

    def test_cockpit_or_pi_web_down_is_a_failure_not_a_stage1_excuse(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            path = Path(folder) / 'device/boot1/verify-dynamic.json'
            data = json.loads(path.read_text())
            data['exit_code'], data['output']['passed'] = 1, False
            for item in data['output']['checks']:
                if item['name'] == 'http-entry-points':
                    item.update(status='fail', detail='cockpit=URLError; not asked, outside CI scope stage1: ha, emqx, '
                                                      'n8n, nextcloud, odoo, litellm')
            path.write_text(json.dumps(data))
            checklist, rows = self.rows(folder)
            self.assertEqual(rows['F7']['result'], 'fail')
            self.assertIn('F7', [r['id'] for r in checklist.failing()])

    def test_a_non_zero_verify_exit_fails_its_row(self):
        """verify.py dynamic exits 1 when a check failed; the rows fail on that exit, on every boot and after the
        password change, and a report that leaves out other checks than its stage does fails too."""
        def exit_one(data):
            data['exit_code'] = 1

        def failed_check(data):
            data['exit_code'], data['output']['passed'] = 1, False
            data['output']['checks'].append(check('containers-healthy', 'fail', 'woow-cockpit-pwa'))

        def less_left_out(data):
            data['output']['checks'] = [c for c in data['output']['checks'] if c['name'] != 'podman-secrets-created']
            data['output']['checks'].append(check('podman-secrets-created', 'pass', '0 secrets'))

        for change in (exit_one, failed_check, less_left_out):
            for ident, name, where in (('F7', 'device/boot1/verify-dynamic.json', None),
                                       ('I3', 'device/boot2/verify-dynamic.json', None),
                                       ('VM-VERIFY-AFTER-CHANGE', 'device/boot2/device.json', 'verify_after')):
                with self.subTest(change=change.__name__, row=ident), tempfile.TemporaryDirectory() as folder:
                    good_results(folder)
                    path = Path(folder) / name
                    data = json.loads(path.read_text())
                    change(data['password_change'][where] if where else data)
                    path.write_text(json.dumps(data))
                    checklist, rows = self.rows(folder)
                    self.assertEqual(rows[ident]['result'], 'fail', rows[ident]['detail'])
                    self.assertIn(ident, [r['id'] for r in checklist.failing()])

    def test_nodejs_from_the_release_pin_on_the_build_vm_and_the_device(self):
        def device(change):
            return 'device/boot1/device.json', lambda d: change(d['facts']['nodejs'])

        cases = {
            'Ubuntu nodejs on the device': device(lambda n: n['packages'].update(
                nodejs={'status': 'installed', 'version': '18.19.1+dfsg-6ubuntu5'})),
            'Ubuntu npm on the device': device(lambda n: n['packages'].update(
                npm={'status': 'installed', 'version': '9.2.0~ds1-2'})),
            'libnode of Ubuntu nodejs left': device(lambda n: n['packages'].update(
                libnode109={'status': 'config-files', 'version': '18.19.1+dfsg-6ubuntu5'})),
            'another node binary': device(lambda n: n.update(node_version='v18.19.1')),
            'a NodeSource apt source': device(lambda n: n.update(nodesource_apt=['/etc/apt/sources.list.d/nodesource.list'])),
            'Ubuntu nodejs on the build VM': ('build-facts.json', lambda d: d['nodejs']['packages'].update(
                nodejs={'status': 'installed', 'version': '18.19.1+dfsg-6ubuntu5'})),
            'step not run': ('build-record.json', lambda d: d['steps'].update({'vendor-nodejs': 'outside-ci-scope'})),
            'no device facts': ('device/boot1/device.json', lambda d: d['facts'].pop('nodejs')),
        }
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder, release='2026.12.27-rc1', preview_shared=False)
            _, rows = self.rows(folder)
            self.assertEqual(rows['B10']['result'], 'pass', rows['B10']['detail'])
            self.assertIn('pin 20.20.2-1nodesource1, node v20.20.2', rows['B10']['detail'])
        for name, (where, change) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                good_results(folder, release='2026.12.27-rc1', preview_shared=False)
                path = Path(folder) / where
                data = json.loads(path.read_text())
                change(data)
                path.write_text(json.dumps(data))
                checklist, rows = self.rows(folder)
                self.assertIn(rows['B10']['result'], ('fail', 'not-run'), rows['B10']['detail'])
                self.assertIn('B10', [r['id'] for r in checklist.failing()])

    def test_build_access_left_in_the_sealed_tree_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            path = Path(folder) / 'sealed-tree.json'
            data = json.loads(path.read_text())
            data['throwaway_key_in_ssh_dirs'] = True
            data['ssh_dir_files'] = [{'path': '/home/woow/.ssh/authorized_keys', 'key_blob_sha256': ['x']}]
            data['sudoers_nopasswd_files'] = ['woow-image-build']
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['VM-ACCESS-SEALED']['result'], 'fail')
            self.assertIn('throwaway key still authorized', rows['VM-ACCESS-SEALED']['detail'])

    def test_a_successful_ssh_probe_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            (Path(folder) / 'ssh-probes-boot1.tsv').write_text('10\t255\tConnection refused\n70\t0\t\n')
            _, rows = self.rows(folder)
            self.assertEqual(rows['VM-ACCESS-DEVICE']['result'], 'fail')

    def test_canary_search_that_did_not_finish_fails_d4b(self):
        for hits, result in ((0, 'pass'), (2, 'fail'), ('error', 'fail'), (True, 'fail')):
            with tempfile.TemporaryDirectory() as folder:
                good_results(folder)
                path = Path(folder) / 'harness.json'
                data = json.loads(path.read_text())
                data['independent_canary_hits'] = hits
                path.write_text(json.dumps(data))
                _, rows = self.rows(folder)
                self.assertEqual(rows['D4b']['result'], result, hits)

    def test_canary_needs_the_six_checklist_locations(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            _, rows = self.rows(folder)
            self.assertEqual(rows['B8']['result'], 'pass')
            self.assertIn('the six of the checklist: all present', rows['B8']['detail'])
            self.assertNotIn('also', rows['B8']['detail'])
            path = Path(folder) / 'build-checks-vm.json'
            data = json.loads(path.read_text())
            locations = data['B8_canary']['locations']
            for gone, name in (('journal:woow-image-canary', 'journal'), ('build-log', 'build log')):
                data['B8_canary']['locations'] = [loc for loc in locations if loc != gone]
                path.write_text(json.dumps(data))
                _, rows = self.rows(folder)
                self.assertEqual(rows['B8']['result'], 'fail', gone)
                self.assertIn('missing ' + name, rows['B8']['detail'])

    def test_agent_folders_made_on_the_device_pass_but_a_login_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            _, rows = self.rows(folder)
            self.assertEqual(rows['G7']['result'], 'pass')  # ~/.codex/config.toml written by the native Pi Agent
            path = Path(folder) / 'device/boot1/device.json'
            data = json.loads(path.read_text())
            data['facts']['agent_login_files'] = ['.codex/auth.json']
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['G7']['result'], 'fail')
            data['facts']['agent_login_files'] = []
            path.write_text(json.dumps(data))
            static = Path(folder) / 'verify-static.json'
            report = json.loads(static.read_text())
            for item in report['output']['checks']:
                if item['name'] == 'removed:agent-logins':
                    item['status'] = 'fail'
            static.write_text(json.dumps(report))
            _, rows = self.rows(folder)
            self.assertEqual(rows['G7']['result'], 'fail')  # the image itself still held a login folder

    def test_missing_device_results_are_not_run_and_fail_the_job(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            (Path(folder) / 'device/boot1/device.json').unlink()
            checklist, rows = self.rows(folder)
            self.assertEqual(rows['F2']['result'], 'not-run')
            self.assertIn('F2', [r['id'] for r in checklist.failing()])

    def test_first_boot_running_again_fails_i2(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            path = Path(folder) / 'device/boot2/device.json'
            data = json.loads(path.read_text())
            data['handover']['sha256'] = 'h2'
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['I2']['result'], 'fail')

    def test_remote_access_per_device(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder, release='2026.12.27-rc1', preview_shared=False)
            build_path = Path(folder) / 'build-facts.json'
            build_facts = json.loads(build_path.read_text())
            build_facts['rustdesk'] = {'installed': True, 'id_sha256': 'id-build'}
            build_path.write_text(json.dumps(build_facts))
            device_path = Path(folder) / 'device/boot1/device.json'
            device = json.loads(device_path.read_text())
            device['facts']['rustdesk'] = {'installed': True, 'id_sha256': 'id-device'}
            device['facts']['tailscale'] = {'installed': True, 'backend_state': 'NeedsLogin'}
            device['handover'].update(rustdesk_id_present=True, rustdesk_password_present=True)
            device_path.write_text(json.dumps(device))
            dynamic_path = Path(folder) / 'device/boot1/verify-dynamic.json'
            dynamic = json.loads(dynamic_path.read_text())
            dynamic['output']['checks'] += [check('rustdesk-id-new'), check('tailscale-not-joined')]
            dynamic_path.write_text(json.dumps(dynamic))
            checklist, rows = self.rows(folder)
            self.assertEqual(rows['G4']['result'], 'partial')
            self.assertEqual(rows['G6']['result'], 'pass')
            self.assertEqual(rows['H22']['result'], 'pass')
            self.assertEqual(rows['H21']['result'], 'not-covered')
            self.assertEqual(checklist.failing(), [])
            # a cloned RustDesk ID or a joined tailnet fails
            device['facts']['rustdesk']['id_sha256'] = 'id-build'
            device['facts']['tailscale']['backend_state'] = 'Running'
            device_path.write_text(json.dumps(device))
            _, rows = self.rows(folder)
            self.assertEqual(rows['G4']['result'], 'fail')
            self.assertEqual(rows['G6']['result'], 'fail')

    def test_main_writes_reports_and_exit_code(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            quiet = contextlib.redirect_stdout(io.StringIO())
            with quiet, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(evaluate.main([folder, '--commit', 'c0ffee']), 0)
            data = json.loads((Path(folder) / 'checklist.json').read_text())
            self.assertIn('D1', data['known_lock_gaps'])
            self.assertIn('| D1 |', (Path(folder) / 'checklist.md').read_text())
            (Path(folder) / 'flash.json').write_text(json.dumps(wrapped(None, 2, 'REFUSED: x')))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(evaluate.main([folder, '--commit', 'c0ffee']), 1)


class ComponentRowsTest(unittest.TestCase):
    """B11-B15, H15 and H20: the build components stage 2 installs, checked by verify.py on both boots."""

    def rows(self, folder, stage=2):
        checklist = evaluate.evaluate(folder, commit='c0ffee', stage=stage)
        return checklist, {r['id']: r for r in checklist.rows}

    def test_stage2_rows_of_the_components(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            checklist, rows = self.rows(folder)
            self.assertEqual(checklist.failing(), [])
            expected = {'B11': 'partial', 'B12': 'pass', 'B13': 'partial', 'B14': 'partial', 'B15': 'not-covered',
                        'H15': 'partial', 'H20': 'pass'}
            self.assertEqual({k: rows[k]['result'] for k in expected}, expected)
            self.assertIn('the token URLs pass to the MCP products', rows['B11']['detail'])
            self.assertIn('the tunnel image is private material', rows['B14']['detail'])
            self.assertIn('internal-only image', rows['B15']['detail'])
            self.assertIn('apporo-cockpit-tunnel is installed account-gated (B14)', rows['H16']['detail'])
            self.assertIn('account-gated units installed in stage 2: apporo-cockpit-tunnel.service, '
                          'headscale-ngrok.service', rows['F12']['detail'])
            self.assertEqual(rows['F7']['result'], 'partial')
            # B13: what the boots did with the unit, and where this run proves the same gate
            self.assertIn('headscale-ngrok.service boot 1: not attempted (systemd never evaluated its condition), boot 2: '
                          'not attempted', rows['B13']['detail'])
            self.assertIn('this run does not exercise its gate (verify.py checks that the loaded unit carries it); the '
                          'same account gate is proven on apporo-cockpit-tunnel.service (skipped by its condition at boot) '
                          'and the F12 stand-ins cockpit-apporo-pi-public.service, woow-pi-vpn-proxy.service',
                          rows['B13']['detail'])
            self.assertIn('apporo-cockpit-tunnel.service boot 1: skipped by its account gate, boot 2: skipped by its '
                          'account gate', rows['B14']['detail'])
            self.assertNotIn('does not exercise', rows['B14']['detail'])
            self.assertIn('woow-mcp-edge up and healthy on both boots', rows['H15']['detail'])
            self.assertIn('component-mcp-edge-tokens: boot 1 pass, boot 2 pass', rows['H15']['detail'])

    def test_h15_says_where_the_edge_was_down(self):
        with tempfile.TemporaryDirectory() as folder:
            stage2_results(folder)
            path = Path(folder) / 'device/boot2/device.json'
            data = json.loads(path.read_text())
            data['facts']['containers'] = [c for c in data['facts']['containers'] if c['name'] != 'woow-mcp-edge']
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['H15']['result'], 'fail')
            self.assertIn('woow-mcp-edge not up and healthy on boot 2', rows['H15']['detail'])
            self.assertNotIn('healthy on both boots', rows['H15']['detail'])

    def test_a_component_problem_fails_its_row(self):
        def failed(name, boot):
            def change(data):
                data['exit_code'], data['output']['passed'] = 1, False
                next(c for c in data['output']['checks'] if c['name'] == name).update(status='fail')
            return f'device/boot{boot}/verify-dynamic.json', change
        cases = {
            'B12': failed('component-hc-watchdog', 2),
            'B13': failed('component-account-gated', 1),
            'B11': ('device/boot2/device.json', lambda d: d['facts'].update(containers=[
                c for c in d['facts']['containers'] if c['name'] != 'woow-mcp-edge'])),
        }
        for ident, (name, change) in cases.items():
            with self.subTest(ident), tempfile.TemporaryDirectory() as folder:
                stage2_results(folder)
                path = Path(folder) / name
                data = json.loads(path.read_text())
                change(data)
                path.write_text(json.dumps(data))
                checklist, rows = self.rows(folder)
                self.assertEqual(rows[ident]['result'], 'fail', rows[ident]['detail'])
                self.assertIn(ident, [r['id'] for r in checklist.failing()])
        with tempfile.TemporaryDirectory() as folder:  # a component step the build did not finish
            stage2_results(folder)
            path = Path(folder) / 'build-record.json'
            data = json.loads(path.read_text())
            data['steps']['component-mcp-edge'] = 'not-run'
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['B11']['result'], 'fail')
            self.assertEqual(rows['B2']['result'], 'fail')
        with tempfile.TemporaryDirectory() as folder:  # verify.py leaving out a component the stage installs: no excuse
            stage2_results(folder)
            path = Path(folder) / 'device/boot2/verify-dynamic.json'
            data = json.loads(path.read_text())
            next(c for c in data['output']['checks'] if c['name'] == 'build-components')['outside_ci_scope'] = [
                'hc-watchdog', 'woowtechbot (internal-only image)']
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['I3']['result'], 'fail', rows['I3']['detail'])
        with tempfile.TemporaryDirectory() as folder:  # verify.py leaving out what the stage installs: no excuse
            stage2_results(folder)
            path = Path(folder) / 'device/boot1/verify-dynamic.json'
            data = json.loads(path.read_text())
            next(c for c in data['output']['checks'] if c['name'] == 'component-account-gated')['outside_ci_scope'] = [
                'apporo-cockpit-tunnel image (private material)', 'headscale-ngrok image']
            path.write_text(json.dumps(data))
            _, rows = self.rows(folder)
            self.assertEqual(rows['F7']['result'], 'fail', rows['F7']['detail'])

    def test_stage1_installs_no_component(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder, release='2026.12.27-rc1', preview_shared=False)
            checklist, rows = self.rows(folder, stage=1)
            self.assertEqual(checklist.failing(), [])
            for ident in ('B11', 'B12', 'B13', 'B14', 'B15', 'H15', 'H20'):
                self.assertEqual(rows[ident]['result'], 'not-covered', ident)
            self.assertIn('stage 2 installs mcp-edge, hc-watchdog, headscale-ngrok, apporo-ingress', rows['B11']['detail'])
            self.assertIn('account-gated units installed in stage 1: none', rows['F12']['detail'])
            self.assertEqual(evaluate.STAGE_COMPONENTS[2], ('mcp-edge', 'hc-watchdog', 'headscale-ngrok', 'apporo-ingress'))


class AcceptanceFindingsTest(unittest.TestCase):
    """The checks the non-author acceptance of 2026-12-27 asked for: functional account gates (F12), the
    systemd-user PAM exception and its removal, the CI-scope marking, and evaluator rows that can fail."""

    def rows(self, folder, stage=1):
        checklist = evaluate.evaluate(folder, commit='c0ffee', stage=stage)
        return checklist, {r['id']: r for r in checklist.rows}

    def edit(self, folder, name, change):
        path = Path(folder) / name
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def gate(self, data, unit):
        return next(g for g in data['gates']['gates'] if g['unit'] == unit)

    def test_f12_fails_when_a_stand_in_is_not_gated_as_the_checklist_says(self):
        user, system = 'woow-pi-vpn-proxy.service', 'cockpit-apporo-pi-public.service'
        mutations = {
            'started with the marker but not active': (1, user, lambda g: g['with_marker'].update(active='inactive')),
            'active without the marker': (1, system, lambda g: g['without_marker'].update(active='active', condition='yes')),
            'condition not checked anew': (1, user, lambda g: g['without_marker'].update(condition_checked_anew=False)),
            'started at boot': (1, system, lambda g: g['at_boot'].update(condition='yes', active='active')),
            'not enabled': (1, user, lambda g: g['at_boot'].update(unit_file_state='disabled', condition_checked=False)),
            'another drop-in of its own': (1, user, lambda g: g['drop_in_paths'].append(
                '/home/woow/.config/systemd/user/woow-pi-vpn-proxy.service.d/99-override.conf')),
            'first-boot gate left': (1, system, lambda g: g['drop_in_paths'].append(
                '/etc/systemd/system/cockpit-apporo-pi-public.service.d/05-woow-first-boot-gate.conf')),
            'status does not name the marker': (1, user, lambda g: g['without_marker'].update(unmet=['Condition: x'])),
            'marker kept after the test': (1, user, lambda g: g['marker_removed_again'].update(condition='yes', active='active')),
            'not skipped at boot 2': (2, system, lambda g: g['at_boot'].update(condition='yes', active='active')),
            'system stand-in missing': (1, system, lambda g: g.update(load_state='not-found', stand_in=False,
                                                                    fragment_path=None)),
        }
        for name, (boot, unit, change) in mutations.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                good_results(folder, release='2026.12.27-rc1', preview_shared=False)
                self.edit(folder, f'device/boot{boot}/device.json', lambda d: change(self.gate(d, unit)))
                checklist, rows = self.rows(folder)
                self.assertEqual(rows['F12']['result'], 'fail', rows['F12']['detail'])
                self.assertIn('F12', [r['id'] for r in checklist.failing()])

    def test_f12_without_stand_ins_fails(self):
        for change in (lambda d: d['ci_hook'].pop('gate_stand_ins'), lambda d: d.pop('ci_hook')):
            with tempfile.TemporaryDirectory() as folder:
                good_results(folder, release='2026.12.27-rc1', preview_shared=False)
                self.edit(folder, 'harness.json', change)
                checklist, rows = self.rows(folder)
                self.assertEqual(rows['F12']['result'], 'fail', rows['F12']['detail'])
                self.assertIn('names no CI stand-in', rows['F12']['detail'])
                self.assertIn('F12', [r['id'] for r in checklist.failing()])

    def test_pam_exception_scope_and_removal_can_fail(self):
        cases = {
            'another account passes': ('pam_scope', lambda d: d.update(other_account_systemd_user='PAM_SUCCESS'), 'VM-PAM-SCOPE'),
            'an expired account passes': ('pam_scope', lambda d: d.update(exception_account_expired='PAM_SUCCESS'), 'VM-PAM-SCOPE'),
            'vendor file alone passes': ('pam_scope', lambda d: d.update(vendor_only_service_account='PAM_SUCCESS'), 'VM-PAM-SCOPE'),
            'service account refused': ('pam_scope', lambda d: d.update(service_account='PAM_NEW_AUTHTOK_REQD'), 'VM-PAM-SCOPE'),
            'throwaway account left': ('pam_scope', lambda d: d.update(cleaned_up=False), 'VM-PAM-SCOPE'),
            'local file kept': ('password_change', lambda d: d['after'].update(local_file=True), 'VM-PAM-RESTORED'),
            'vendor file refuses afterwards': ('password_change', lambda d: d['after'].update(service_account='PAM_AUTH_ERR'),
                                               'VM-PAM-RESTORED'),
            'verify does not pass': ('password_change', lambda d: next(
                c for c in d['verify_after']['output']['checks'] if c['name'] == 'service-account-manager-pam'
            ).update(status='fail'), 'VM-PAM-RESTORED'),
            'verify exits 1 after the change': ('password_change', lambda d: d['verify_after'].update(exit_code=1),
                                                'VM-VERIFY-AFTER-CHANGE'),
            'timer left on': ('password_change', lambda d: d['login_check'].update(timer_unit_file_state='enabled'),
                              'VM-PAM-RESTORED'),
            'banner kept': ('password_change', lambda d: d['after'].update(banner_source=True), 'F5'),
            'old password still on the login screen': ('password_change', lambda d: d['after'].update(
                compiled_database_shows_old_password=True), 'F5'),
            'password not changed': ('password_change', lambda d: d['chpasswd'].update(last_change='0'), 'F5'),
            'login screen database not read': ('password_change', lambda d: d['after'].update(
                compiled_database_shows_old_password=None), 'F5'),
            'no initial password before': ('password_change', lambda d: d['before'].update(
                handover_initial_password_present=False), 'F5'),
        }
        for name, (key, change, ident) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                good_results(folder)
                self.edit(folder, 'device/boot2/device.json', lambda d: change(d[key]))
                checklist, rows = self.rows(folder)
                self.assertEqual(rows[ident]['result'], 'fail', rows[ident]['detail'])
                self.assertIn(ident, [r['id'] for r in checklist.failing()])
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            self.edit(folder, 'device/boot2/device.json', lambda d: (d.pop('pam_scope'), d.pop('password_change')))
            _, rows = self.rows(folder)
            for ident in ('VM-PAM-SCOPE', 'VM-PAM-RESTORED', 'F5', 'VM-VERIFY-AFTER-CHANGE'):
                self.assertEqual(rows[ident]['result'], 'not-run', ident)

    def test_capture_plan_needs_the_whole_layout(self):
        def layout(change):
            return lambda d: d['output'].update(layout=change([dict(e) for e in CAPTURE_LAYOUT]))

        cases = {
            'backup GPT header missing': layout(lambda rows: rows[:-1]),
            'EFI system partition as zeros': layout(lambda rows: [dict(r, kind='zero') if 'EFI' in r['what'] else r
                                                                  for r in rows]),
            'BIOS boot partition missing': layout(lambda rows: [r for r in rows if 'BIOS' not in r['what']]),
            'a second ext file system': layout(lambda rows: rows + [{'kind': 'ext', 'start': 193273528320, 'length': 1,
                                                                     'what': 'partition 2 ext4'}]),
            'unused space copied': layout(lambda rows: [dict(r, kind='raw') if r['kind'] == 'zero' else r for r in rows]),
            'overlap': layout(lambda rows: [dict(r, start=0) if r['kind'] == 'ext' else r for r in rows]),
            'no canary check': lambda d: d['output'].update(canary_check=False),
            'started since seal': lambda d: d['output'].update(started_since_seal=True),
        }
        for name, change in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                good_results(folder)
                self.edit(folder, 'capture-dry-run.json', change)
                _, rows = self.rows(folder)
                self.assertEqual(rows['D3']['result'], 'fail', rows['D3']['detail'])

    def test_a_boot_that_hit_its_time_limit_fails(self):
        for change in (lambda d: d.update(boot2_timed_out=True), lambda d: d.pop('boot1_seconds')):
            with tempfile.TemporaryDirectory() as folder:
                good_results(folder)
                self.edit(folder, 'harness.json', change)
                checklist, rows = self.rows(folder)
                self.assertEqual(rows['VM-BOOTS-FINISH']['result'], 'fail')
                self.assertIn('VM-BOOTS-FINISH', [r['id'] for r in checklist.failing()])

    def test_failed_starts_in_the_first_boot_journal_are_a_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            good_results(folder)
            (Path(folder) / 'device/boot1/journal-first-boot.txt').write_text(
                "[   62.004896] woow-be5a7f systemd[1015]: pi-web.service: Failed to load environment files: No such file\n"
                "[   62.005154] woow-be5a7f systemd[1015]: pi-web.service: Failed with result 'resources'.\n"
                '[   62.005347] woow-be5a7f systemd[1015]: Failed to start pi-web.service - Woow Pi Agent (pi-web).\n'
                '[   68.399262] woow-be5a7f systemd[1015]: pi-web.service: Start request repeated too quickly.\n'
                '[   90.991314] woow-be5a7f systemctl[3436]: Failed to start woowtech-piweb-gateway.service: Unit '
                'woowtech-piweb-gateway.service not found.\n'
                '[   28.396590] woow-2de0a8 systemd[1008]: 02e355ae0a5e06ac64c2da1aadb1778d70371ec1f81043b153a7c8a0f56b1170'
                ".service: Failed with result 'exit-code'.\n"
                '[  138.086471] woow-2de0a8 code-server[6093]: Failed login attempt {}\n')
            checklist, rows = self.rows(folder)
            row = rows['VM-START-LIMIT']
            self.assertEqual(row['result'], 'warn')
            self.assertIn('boot 1: pi-web.service: Start request repeated too quickly', row['detail'])
            self.assertIn('boot 1: pi-web.service: Failed to start', row['detail'])
            self.assertIn('boot 1: woowtech-piweb-gateway.service: Failed to start (not installed)', row['detail'])
            self.assertIn('boot 1: Podman healthcheck of container 02e355ae0a5e: Failed with result', row['detail'])
            self.assertNotIn('login', row['detail'])
            self.assertNotIn('VM-START-LIMIT', [r['id'] for r in checklist.failing()])
            self.assertIn('| VM-START-LIMIT |', evaluate.markdown(checklist))
            (Path(folder) / 'device/boot2/journal-first-boot.txt').unlink()
            _, rows = self.rows(folder)
            self.assertEqual(rows['VM-START-LIMIT']['result'], 'not-run')

    def test_missing_or_unclear_states_are_failures(self):
        def remote(state, checks=('rustdesk-id-new', 'tailscale-not-joined')):
            def change(folder):
                self.edit(folder, 'build-facts.json', lambda d: d.update(rustdesk={'installed': True, 'id_sha256': 'b'}))
                self.edit(folder, 'device/boot1/device.json', lambda d: (
                    d['facts'].update(rustdesk={'installed': True, 'id_sha256': 'd'},
                                      tailscale={'installed': True, 'backend_state': state}),
                    d['handover'].update(rustdesk_id_present=True, rustdesk_password_present=True)))
                self.edit(folder, 'device/boot1/verify-dynamic.json',
                          lambda d: d['output']['checks'].extend(check(n) for n in checks))
            return change

        cases = {'tailscale state unknown': (remote(None), ('G6', 'H22')),
                 'tailscale stopped, not logged out': (remote('Stopped'), ('G6', 'H22')),
                 'no rustdesk-id-new check': (remote('NeedsLogin', ('tailscale-not-joined',)), ('G4',)),
                 'no tailscale-not-joined check': (remote('NeedsLogin', ('rustdesk-id-new',)), ('G6',)),
                 'first boot unit state unknown': (lambda folder: self.edit(
                     folder, 'device/boot2/device.json',
                     lambda d: d['first_boot']['woow-first-boot.service'].update(UnitFileState='')), ('I2',))}
        for name, (change, idents) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                good_results(folder, release='2026.12.27-rc1', preview_shared=False)
                change(folder)
                _, rows = self.rows(folder)
                for ident in idents:
                    self.assertEqual(rows[ident]['result'], 'fail', f"{ident}: {rows[ident]['detail']}")

    def test_the_ci_scope_marking_and_the_refusal_reasons_are_checked(self):
        cases = {
            'flash wrote the scoped image': ('negative-flash-ci-scope.json',
                                             lambda d: d.update(exit_code=0, stderr_tail=''), 'VM-CI-SCOPE-MARKED'),
            'manifest without the scope': ('image-manifest.json', lambda d: d.update(ci_scope=None), 'VM-CI-SCOPE-MARKED'),
            'static verification silent about it': ('verify-static.json', lambda d: d['output'].update(
                checks=[c for c in d['output']['checks'] if c['name'] != 'ci-scoped-image']), 'VM-CI-SCOPE-MARKED'),
            'E1 refused for another reason': ('negative-e1.json', lambda d: d.update(
                stderr_tail='REFUSED: This image comes from a build made with build.py --ci-scope stage1'), 'E1'),
            'F11 refusal without the build machine': ('build-checks-vm.json', lambda d: d[
                'F11_first_boot_on_build_machine'].update(message='first boot step failed: no golden-image seal record'),
                'F11'),
        }
        for name, (path, change, ident) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                good_results(folder)
                self.edit(folder, path, change)
                _, rows = self.rows(folder)
                self.assertEqual(rows[ident]['result'], 'fail', rows[ident]['detail'])

    def test_a_credential_inside_a_url_value_is_secret_like(self):
        self.assertTrue(facts.url_credential('postgres://n8n:Zq8mN2pL5vR7tY1wX3@db:5432/n8n'))
        self.assertTrue(facts.url_credential('https://hooks.example.com/x?token=abc'))
        self.assertTrue(facts.url_credential('https://example.com/cb?sig=Zq8mN2pL5vR7tY1wX3'))
        self.assertFalse(facts.url_credential('http://127.0.0.1:5678/'))
        self.assertFalse(facts.url_credential('https://example.com/x?mode=queue&page=2'))
        self.assertFalse(facts.url_credential('redis://valkey:6379/0'))
        self.assertFalse(facts.url_credential('/run/secrets/x'))
        entry = {'sha256': 's', 'secret_name': False, 'random_looking': False, 'path_like': True}
        device = {'.config/n8n/n8n.env': {'values': {'DB_URL': dict(entry, url_credential=True),
                                                     'EDITOR_URL': dict(entry, url_credential=False)}}}
        copied, settings = evaluate.env_comparison(device, device)
        self.assertEqual((copied, settings), (['.config/n8n/n8n.env: DB_URL'], ['.config/n8n/n8n.env: EDITOR_URL']))


class UpgradeHoldTest(unittest.TestCase):
    """F17: an unattended-upgrades run started while first boot runs waits for it and runs afterwards; first boot is
    neither restarted nor interrupted. The CI check unit survives a restart on the same boot."""

    def f17(self, change=None, static_status='pass', dynamic_status='pass'):
        boot1 = {'upgrade_hold': upgrade_hold()}
        if change:
            change(boot1['upgrade_hold'])
        static = {'checks': [check(n, static_status) for n in evaluate.F17_STATIC]}
        dyn1 = {'checks': [check(n, dynamic_status) for n in evaluate.F17_DYNAMIC]}
        c = evaluate.Checklist('2026.12.27-rc1', 2)
        evaluate.f17_row(c, boot1, static, dyn1)
        return c.rows[0]

    def test_a_held_upgrade_after_an_uninterrupted_first_boot_passes(self):
        row = self.f17()
        self.assertEqual((row['id'], row['result']), ('F17', 'pass'), row['detail'])
        self.assertIn('held as 181 apt-daily-upgrade.service start waiting', row['detail'])
        with tempfile.TemporaryDirectory() as folder:
            rows = {r['id']: r for r in evaluate.evaluate(good_results(folder), commit='c0ffee', stage=1).rows}
        self.assertEqual(rows['F17']['result'], 'pass', rows['F17']['detail'])

    def test_each_way_the_hold_can_fail_fails_f17(self):
        def forced(**values):
            return lambda h: h['forced'].update(values)
        cases = {
            'first boot restarted (another invocation)': (lambda h: h['first_boot'].update(InvocationID='inv2'),
                                                          'another invocation'),
            'first boot started twice': (lambda h: h['first_boot_jobs'].update(starting=2), '2 starts'),
            'first boot stopped': (lambda h: h['first_boot_jobs'].update(stopping=1), '1 stops'),
            'first boot failed': (lambda h: h['first_boot'].update(Result='exit-code'), 'first boot active/exit-code'),
            'upgrade ran during first boot': (lambda h: h['upgrade']['apt-daily-upgrade.service'].update(
                InactiveExitTimestampMonotonic='100000000'), 'the upgrade run began at 100000000'),
            'upgrade running right after the start': (lambda h: h['forced']['upgrade_after_start'].update(
                {'apt-daily-upgrade.service': 'activating'}), 'was activating right after the start'),
            'no waiting job': (forced(jobs_after_start=[]), 'not held as a waiting job'),
            'first boot not running when forced': (lambda h: h['forced']['first_boot_at_start'].update(ActiveState='active'),
                                                   'first boot was active when'),
            'the start failed': (forced(start_exit=1), 'exit 1'),
            'upgrade never finished': (lambda h: h.update(jobs_left=['181 apt-daily-upgrade.service start running']),
                                       'did not finish before the checks'),
            'no forced run': (lambda h: h.update(forced=None), 'did not start an upgrade run'),
        }
        for name, (change, words) in cases.items():
            with self.subTest(name):
                row = self.f17(change)
                self.assertEqual(row['result'], 'fail', row['detail'])
                self.assertIn(words, row['detail'])
        for status in ('fail', None):
            self.assertEqual(self.f17(static_status=status)['result'], 'fail')
            self.assertEqual(self.f17(dynamic_status=status)['result'], 'fail')
        c = evaluate.Checklist('2026.12.27-rc1', 2)
        evaluate.f17_row(c, {'first_boot': {}}, None, None)
        self.assertEqual(c.rows[0]['result'], 'not-run')

    def test_force_upgrade_waits_for_first_boot_then_starts_the_upgrade_without_blocking(self):
        calls, states = [], iter(['inactive', 'inactive', 'activating'])

        def run(args, timeout=120, user=None, input=None):
            args = [str(a) for a in args]
            calls.append(args)
            if args[:2] == ['systemctl', 'show'] and args[-1] == 'woow-first-boot.service':
                if args[2:-1] == ['--property=ActiveState']:
                    return 0, 'ActiveState=' + next(states, 'activating') + '\n', ''
                return 0, 'ActiveState=activating\nInvocationID=inv1\n', ''
            if args[:2] == ['systemctl', 'list-jobs']:
                return 0, '181 apt-daily-upgrade.service start waiting\n182 apt-daily.service    start waiting\n9 x.service start running\n', ''
            return 0, 'ActiveState=inactive\n', ''
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(facts, 'run', side_effect=run), \
                mock.patch.object(facts.time, 'sleep'):
            record = Path(tmp) / 'run/force.json'
            self.assertEqual(facts.force_upgrade(record), 0)
            out = json.loads(record.read_text())
        self.assertIn(['systemctl', 'start', '--no-block', 'apt-daily-upgrade.service'], calls)
        start = calls.index(['systemctl', 'start', '--no-block', 'apt-daily-upgrade.service'])
        polls = [c for c in calls[:start] if c == ['systemctl', 'show', '--property=ActiveState', 'woow-first-boot.service']]
        self.assertEqual(len(polls), 3)  # started only once first boot was running
        self.assertEqual(out['jobs_after_start'], ['181 apt-daily-upgrade.service start waiting',
                                                   '182 apt-daily.service start waiting'])
        self.assertEqual(out['first_boot_at_start']['InvocationID'], 'inv1')

    def test_job_messages_are_counted_by_their_catalog_ids(self):
        lines = [json.dumps({'MESSAGE_ID': facts.JOB_STARTING}), json.dumps({'MESSAGE_ID': facts.JOB_STOPPING}),
                 json.dumps({'MESSAGE_ID': facts.JOB_STARTING}), json.dumps({'MESSAGE': 'other'}), 'not json']
        with mock.patch.object(facts, 'run', return_value=(0, '\n'.join(lines), '')) as run:
            self.assertEqual(facts.job_message_counts('woow-first-boot.service'), {'starting': 2, 'stopping': 1})
        self.assertIn('UNIT=woow-first-boot.service', run.call_args[0][0])
        self.assertIn('_PID=1', run.call_args[0][0])

    def test_the_ci_units_force_the_upgrade_in_boot_1_and_check_after_it(self):
        force = (HARNESS / 'guest/woow-ci-force-upgrade.service').read_text()
        self.assertIn('ConditionPathExists=!/var/lib/woow-image/first-boot.done\n', force)  # boot 1 only
        self.assertIn('woow-ci-facts.py force-upgrade\n', force)
        self.assertNotIn('Before=', force)
        after = ' '.join(re.findall(r'(?m)^After=(.+)$', (HARNESS / 'guest/woow-ci-device-check.service').read_text())).split()
        for unit in ('woow-first-boot.service', 'woow-ci-force-upgrade.service', 'apt-daily.service', 'apt-daily-upgrade.service'):
            self.assertIn(unit, after)
        device = (HARNESS / 'device.sh').read_text()
        self.assertIn('"$ci_root/etc/systemd/system/multi-user.target.wants/woow-ci-force-upgrade.service"', device)
        self.assertIn('"$HARNESS_DIR/guest/woow-ci-force-upgrade.service" "$ci_root/etc/systemd/system/woow-ci-force-upgrade.service"',
                      device)

    def test_a_check_started_again_on_the_same_boot_keeps_its_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(facts, 'RESULTS_MOUNT', Path(tmp)):
            self.assertEqual(facts.results_folder('boot-a')[::2], (1, False))
            self.assertEqual(facts.results_folder('boot-a'), (1, Path(tmp) / 'boot1', True))  # needrestart, same boot
            self.assertEqual(facts.results_folder('boot-b')[::2], (2, False))
            self.assertEqual(facts.results_folder('boot-b'), (2, Path(tmp) / 'boot2', True))
            self.assertEqual(facts.results_folder('boot-c')[0], 3)
            self.assertEqual((Path(tmp) / 'boot1/boot_id').read_text(), 'boot-a\n')

    def test_the_device_hook_does_not_mount_the_results_disk_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            mount = Path(tmp) / 'mnt'
            (mount / 'boot1').mkdir(parents=True)
            (mount / 'boot1/boot_id').write_text('same-boot\n')
            (mount / 'boot1/progress.txt').write_text('0s started\n400s done\n')
            device = Path(tmp) / 'dev'
            device.write_text('')
            commands = []

            def fake_run(args, **kwargs):
                commands.append([str(a) for a in args])
                return subprocess.CompletedProcess(args, 0, '', '')
            with mock.patch.object(facts, 'RESULTS_MOUNT', mount), mock.patch.object(facts, 'RESULTS_DEVICE', device), \
                    mock.patch.object(facts.os.path, 'ismount', return_value=True), \
                    mock.patch.object(facts.subprocess, 'run', side_effect=fake_run), \
                    mock.patch.object(facts, 'read', side_effect=lambda p, d='': 'same-boot\n' if str(p).endswith('boot_id')
                                      else Path(p).read_text() if Path(p).exists() else d), \
                    mock.patch.object(facts.os, 'sync'):
                self.assertEqual(facts.device_hook(), 0)
            self.assertNotIn('mount', [c[0] for c in commands])
            self.assertEqual(commands, [['umount', str(mount)], ['systemctl', 'poweroff', '--no-block']])
            self.assertIn('started again after the checks were done', (mount / 'boot1/progress.txt').read_text())
            self.assertFalse((mount / 'boot2').exists())


class GuestGateAndPamTest(unittest.TestCase):
    """The device-side steps of F12 and of the login option A checks, against a simulated systemd."""

    def test_unit_props_reads_systemctl_show(self):
        with mock.patch.object(facts, 'run', return_value=(0, 'LoadState=loaded\nDropInPaths=/a /b\nX=y=z\nbroken\n', '')):
            self.assertEqual(facts.unit_props('u.service'), {'LoadState': 'loaded', 'DropInPaths': '/a /b', 'X': 'y=z'})

    def test_gate_functional_starts_without_with_and_again_without_the_marker(self):
        for scope_user in (None, 'woow'):
            with self.subTest(scope_user=scope_user):
                self.gate_functional(scope_user)

    def gate_functional(self, scope_user):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'accounts/apporo-pi-public.ready'
            state = {'active': 'inactive', 'condition': 'no', 'stamp': 100}
            calls = []

            def fake_run(args, timeout=120, user=None, input=None):
                args = [str(a) for a in args]
                calls.append(args)
                self.assertEqual(user, scope_user)  # the user unit and its marker: as the service account
                self.assertEqual('--user' in args, scope_user is not None and args[0] == 'systemctl')
                if args[0] == 'mkdir':
                    Path(args[-1]).mkdir(parents=True, exist_ok=True)
                elif args[0] == 'touch':
                    Path(args[-1]).touch()
                elif 'start' in args:
                    state['stamp'] += 1
                    state['condition'] = 'yes' if marker.exists() else 'no'
                    state['active'] = 'active' if marker.exists() else state['active']
                elif 'stop' in args:
                    state['active'] = 'inactive'
                elif 'show' in args:
                    return 0, (f"ConditionResult={state['condition']}\nConditionTimestampMonotonic={state['stamp']}\n"
                               f"ActiveState={state['active']}\nSubState=x\n"), ''
                elif 'status' in args:
                    return 3, ('Condition: start condition unmet\n'
                               f'  \u2514\u2500 ConditionPathExists={marker} was not met\n'), ''
                return 0, '', ''

            with mock.patch.object(facts, 'run', fake_run):
                out = facts.gate_functional({'unit': 'cockpit-apporo-pi-public.service'}, scope_user, marker)
            self.assertEqual(any(c[0] == 'touch' for c in calls), scope_user is not None)
            self.assertEqual((out['without_marker']['condition'], out['without_marker']['active']), ('no', 'inactive'))
            self.assertTrue(out['without_marker']['condition_checked_anew'])
            self.assertIn(f'ConditionPathExists={marker} was not met', out['without_marker']['unmet'])
            self.assertEqual((out['with_marker']['condition'], out['with_marker']['active']), ('yes', 'active'))
            self.assertEqual((out['marker_removed_again']['condition'], out['marker_removed_again']['active']),
                             ('no', 'inactive'))
            self.assertTrue(out['marker_made'])
            self.assertFalse(marker.exists())  # removed again
            self.assertEqual(calls[-1][-2:], ['stop', 'cockpit-apporo-pi-public.service'])

    def test_pam_scope_tests_clean_up_after_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'vendor').write_text('@include common-account\n')
            ran = []
            passwd = folder / 'passwd'
            passwd.write_text('woow:x:1000:1000::/home/woow:/bin/bash\n')

            def fake_run(args, timeout=120, user=None, input=None):
                ran.append([str(a) for a in args])
                if args[0] == 'useradd':
                    passwd.write_text(passwd.read_text() + 'woowci-pam:x:998:998::/:/usr/sbin/nologin\n')
                if args[0] == 'userdel':
                    passwd.write_text('woow:x:1000:1000::/home/woow:/bin/bash\n')
                return 0, '', ''

            real_read = facts.read
            scrub = facts.Scrubber.__new__(facts.Scrubber)
            scrub.values = set()
            with mock.patch.object(facts, 'run', fake_run), \
                    mock.patch.object(facts, 'PAM_VENDOR', folder / 'vendor'), \
                    mock.patch.object(facts, 'CI_PAM_VENDOR', folder / 'woow-ci-vendor-systemd-user'), \
                    mock.patch.object(facts, 'CI_PAM_EXCEPTION', folder / 'woow-ci-account-exception'), \
                    mock.patch.object(facts, 'pam_account', side_effect=lambda service, user: f'{service}/{user}'), \
                    mock.patch.object(facts, 'load_imagelib', side_effect=OSError('no tools')), \
                    mock.patch.object(facts, 'read', side_effect=lambda path, default='': passwd.read_text()
                                      if str(path) == '/etc/passwd' else real_read(path, default)):
                out = facts.pam_scope_tests('woow', scrub)
            self.assertIn('OSError', out['error'])
            self.assertTrue(out['cleaned_up'])
            self.assertEqual(out['vendor_only_service_account'], 'woow-ci-vendor-systemd-user/woow')
            self.assertEqual(ran[-1], ['userdel', 'woowci-pam'])
            self.assertFalse((folder / 'woow-ci-vendor-systemd-user').exists())
            self.assertEqual(len(scrub.values), 1)  # the throwaway password is masked in every text
            chpasswd = next(r for r in ran if r[0] == 'chpasswd')
            self.assertEqual(chpasswd, ['chpasswd'])  # the password goes on stdin only

    def test_password_change_hides_the_initial_password_and_restores_the_vendor_pam_file(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            paths = {'PAM_LOCAL': folder / 'pam.d/systemd-user', 'PAM_VENDOR': folder / 'lib-pam.d/systemd-user',
                     'GDM_BANNER': folder / 'gdm.d/01-woow-initial-login', 'GDM_DATABASE': folder / 'db/gdm',
                     'BANNER_MARKER': folder / 'handover/initial-password-shown',
                     'HANDOVER': folder / 'handover/device-handover.json'}
            for path in paths.values():
                path.parent.mkdir(parents=True, exist_ok=True)
            initial = 'Initial-Pw-4kZ8qL2m'
            paths['PAM_LOCAL'].write_text('local\n')
            paths['PAM_VENDOR'].write_text('vendor\n')
            paths['GDM_BANNER'].write_text('banner\n')
            paths['GDM_DATABASE'].write_bytes(b'GVariant ' + initial.encode())
            paths['BANNER_MARKER'].write_text('x\n')
            paths['HANDOVER'].write_text(json.dumps({'initial_password': initial, 'must_change_at_first_login': True}))
            shadow = {'woow': '0'}
            ran = []

            def fake_run(args, timeout=120, user=None, input=None):
                args = [str(a) for a in args]
                ran.append((args, input))
                if args[0] == 'chpasswd':
                    shadow['woow'] = '20815'
                elif args[:2] == ['systemctl', 'start']:  # what first-boot.py login-check does
                    paths['PAM_LOCAL'].unlink()
                    paths['GDM_BANNER'].unlink()
                    paths['BANNER_MARKER'].unlink()
                    paths['GDM_DATABASE'].write_bytes(b'GVariant')
                    paths['HANDOVER'].write_text(json.dumps({'initial_password': None, 'must_change_at_first_login': False}))
                elif args[:2] == ['systemctl', 'show']:
                    return 0, 'Result=success\nConditionResult=yes\nActiveState=inactive\nExecMainStatus=0\n', ''
                elif 'verify.py' in ' '.join(args):
                    return 1, json.dumps({'checks': [{'name': 'service-account-manager-pam', 'status': 'pass',
                                                      'detail': 'no local file'},
                                                     {'name': 'other', 'status': 'fail',
                                                      'detail': 'saw ' + initial}]}), ''
                return 0, '', ''

            scrub = facts.Scrubber.__new__(facts.Scrubber)
            scrub.values = {initial}
            with mock.patch.multiple(facts, **paths), mock.patch.object(facts, 'run', fake_run), \
                    mock.patch.object(facts, 'systemctl_value', return_value='disabled'), \
                    mock.patch.object(facts, 'shadow_last_change', side_effect=lambda user: shadow[user]), \
                    mock.patch.object(facts, 'pam_account', side_effect=lambda service, user:
                                      'PAM_NEW_AUTHTOK_REQD' if shadow[user] == '0' else 'PAM_SUCCESS'):
                out = facts.password_change_tests('woow', scrub)
            self.assertEqual(out['before'], {'local_file': True, 'banner_source': True, 'banner_marker': True,
                                             'last_change': '0', 'handover_initial_password_present': True})
            self.assertEqual(out['chpasswd']['last_change'], '20815')
            self.assertEqual(out['after'], {'local_file': False, 'vendor_file': True, 'service_account': 'PAM_SUCCESS',
                                            'banner_source': False, 'banner_marker': False,
                                            'compiled_database_shows_old_password': False,
                                            'handover_initial_password_present': False, 'handover_must_change': False})
            self.assertEqual(out['login_check']['Result'], 'success')
            # the whole report and its exit code (the evaluation fails on exit 1), every detail masked
            self.assertEqual(out['verify_after']['exit_code'], 1)
            self.assertEqual([c['name'] for c in out['verify_after']['output']['checks']],
                             ['service-account-manager-pam', 'other'])
            self.assertNotIn(initial, json.dumps(out['verify_after']))
            chpasswd = next((args, stdin) for args, stdin in ran if args[0] == 'chpasswd')
            self.assertEqual(chpasswd[0], ['chpasswd'])
            new_password = chpasswd[1].strip().split(':', 1)[1]
            self.assertIn(new_password, scrub.values)  # masked in every text the hook writes
            self.assertNotIn(new_password, json.dumps(out))

    def test_pam_results_are_named(self):
        self.assertEqual((facts.PAM_RESULTS[0], facts.PAM_RESULTS[12], facts.PAM_RESULTS[13]),
                         ('PAM_SUCCESS', 'PAM_NEW_AUTHTOK_REQD', 'PAM_ACCT_EXPIRED'))
        self.assertEqual(facts.PAM_SILENT, 0x8000)


class CountNeedleTest(unittest.TestCase):
    NEEDLE = b'WOOW-SEAL-CANARY-0123456789abcdef'

    def test_counts_across_chunk_boundaries_exactly_once(self):
        data = b'\0' * 1000 + self.NEEDLE + b'\0' * 7 + self.NEEDLE + self.NEEDLE + b'tail'
        for chunk in (1, 2, 3, 5, len(self.NEEDLE) - 1, len(self.NEEDLE), len(self.NEEDLE) + 1, 64, 4096):
            self.assertEqual(needle_counter.count(io.BytesIO(data), self.NEEDLE, chunk=chunk), 3, chunk)

    def test_long_zero_run_without_newline_and_no_match(self):
        class Zeros:
            """A stream of zero bytes with no newline, read in the counter's chunks only."""
            def __init__(self, size):
                self.left, self.largest = size, 0

            def read(self, n):
                self.largest = max(self.largest, n)
                n = min(n, self.left)
                self.left -= n
                return b'\0' * n

        stream = Zeros(64 * 1024 * 1024 + 17)
        self.assertEqual(needle_counter.count(stream, self.NEEDLE, chunk=1024 * 1024), 0)
        self.assertEqual(stream.largest, 1024 * 1024)

    def test_main_reads_the_needle_from_the_environment_only(self):
        out = io.StringIO()
        code = needle_counter.main({'NEEDLE': self.NEEDLE.decode()}, io.BytesIO(b'x' + self.NEEDLE), out)
        self.assertEqual((code, out.getvalue()), (0, '1\n'))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(needle_counter.main({}, io.BytesIO(self.NEEDLE), io.StringIO()), 2)
            self.assertEqual(needle_counter.main({'NEEDLE': ''}, io.BytesIO(self.NEEDLE), io.StringIO()), 2)


class LoaderTest(unittest.TestCase):
    def test_public_pwa_image_of_the_lock_is_accepted_by_digest(self):
        release = loader.load_release(ROOT)
        rows = loader.plan(release.LOCK, ['woow-cockpit-pwa'])
        self.assertEqual(len(rows), 1)
        name, ident, record = rows[0]
        self.assertIn('@sha256:', record['reference'])
        self.assertFalse(record.get('private_material'))

    def test_private_material_and_undigested_images_are_refused(self):
        lock = {'containers': {'a': {'image_id': 'i1'}, 'b': {'image_id': 'i2'}},
                'images': {'i1': {'private_material': True, 'reference': 'x@sha256:1'},
                           'i2': {'private_material': False, 'reference': 'docker.io/library/x:latest'}}}
        with self.assertRaisesRegex(SystemExit, 'private image material'):
            loader.plan(lock, ['a'])
        with self.assertRaisesRegex(SystemExit, 'no digest'):
            loader.plan(lock, ['b'])
        with self.assertRaisesRegex(SystemExit, 'not a container'):
            loader.plan(lock, ['c'])


class FactsTest(unittest.TestCase):
    def tree(self, folder):
        root = Path(folder)
        (root / 'etc/sudoers.d').mkdir(parents=True)
        (root / 'etc/sudoers.d/README').write_text('# comment\n')
        (root / 'etc/passwd').write_text('root:x:0:0::/root:/bin/bash\nwoow:x:1000:1000::/home/woow:/bin/bash\n'
                                         'nobody:x:65534:65534::/nonexistent:/usr/sbin/nologin\n')
        (root / 'etc/shadow').write_text('root:*:20000:0:99999:7:::\nwoow:!:20000:0:99999:7:::\n')
        (root / 'etc/ssh').mkdir()
        (root / 'etc/cloud').mkdir()
        (root / 'etc/cloud/cloud-init.disabled').write_text('')
        (root / 'var/lib/cloud').mkdir(parents=True)
        (root / 'etc/systemd/system/multi-user.target.wants').mkdir(parents=True)
        (root / 'etc/systemd/system/ssh.service').symlink_to('/dev/null')
        (root / 'etc/systemd/system/ssh.socket').symlink_to('/dev/null')
        (root / 'etc/systemd/system/multi-user.target.wants/woow-first-boot.service').symlink_to('/x')
        (root / 'etc/netplan').mkdir()
        (root / 'etc/netplan/01-network-manager-all.yaml').write_text('network: {}\n')
        (root / 'etc/machine-id').write_text('')
        (root / 'home/woow/.ssh').mkdir(parents=True)
        (root / 'root').mkdir()
        key = root / 'key.pub'
        key.write_text('ssh-ed25519 ' + KEY_BLOB + ' vme2e-throwaway-build-key\n')
        return root, key

    def test_clean_sealed_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            root, key = self.tree(folder)
            out = facts.sealed_tree(root, 'woow', key)
            self.assertFalse(out['throwaway_key_in_ssh_dirs'])
            self.assertEqual(out['throwaway_key_elsewhere'], [])
            self.assertEqual(out['shadow']['woow']['has_hash'], False)
            self.assertEqual(out['ssh_units'], {'ssh.service': '/dev/null', 'ssh.socket': '/dev/null'})
            self.assertEqual(out['machine_id'], 'empty')
            self.assertEqual([a['name'] for a in out['accounts']], ['woow'])
            self.assertEqual(out['first_boot_units_enabled'], ['multi-user.target.wants/woow-first-boot.service'])

    def test_leftover_build_access_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            root, key = self.tree(folder)
            (root / 'home/woow/.ssh/authorized_keys').write_text('ssh-ed25519 ' + KEY_BLOB + ' c\n')
            (root / 'var/lib/cloud/instance').write_text('ssh-ed25519 ' + KEY_BLOB + '\n')
            (root / 'etc/shadow').write_text('woow:$6$salt$hash:20000:0:99999:7:::\n')
            (root / 'etc/sudoers.d/woow-image-build').write_text('woow ALL=(ALL) NOPASSWD: ALL\n')
            out = facts.sealed_tree(root, 'woow', key)
            self.assertTrue(out['throwaway_key_in_ssh_dirs'])
            self.assertIn('/var/lib/cloud/instance', out['throwaway_key_elsewhere'])
            self.assertIn('/home/woow/.ssh/authorized_keys', out['throwaway_key_elsewhere'])
            self.assertTrue(out['shadow']['woow']['has_hash'])
            self.assertNotIn('$6$', json.dumps(out))
            self.assertEqual(out['sudoers_nopasswd_files'], ['woow-image-build'])
            self.assertEqual(out['cloud_init']['var_lib_cloud_entries'], 1)

    def test_preview_hashes_never_carry_values(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / '.local/share/pi-agent/piweb/lib/node_modules/@agegr/pi-web/.next'
            base.mkdir(parents=True)
            secret = 'previewsecretvalue0123456789'
            (base / 'prerender-manifest.json').write_text(json.dumps({'preview': {'previewModeId': secret}}))
            out = facts.preview_hashes(folder)
            self.assertNotIn(secret, json.dumps(out))
            entry = out['lib/node_modules/@agegr/pi-web/.next/prerender-manifest.json']
            self.assertEqual(entry['previewModeId_sha256'], hashlib.sha256(secret.encode()).hexdigest())

    def test_offline_scrubber_masks_device_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            handover = root / 'var/lib/woow-image/handover'
            handover.mkdir(parents=True)
            (handover / 'device-handover.json').write_text(json.dumps({'initial_password': 'Init-Pass-1234',
                                                                       'rustdesk_password': 'Rd-Pass-5678', 'hostname': 'woow-a'}))
            home = root / 'home/woow'
            (home / '.config/woow-release').mkdir(parents=True)
            (home / '.config/woow-release/piweb.env').write_text('PI_WEB_PASSWORD=pw-0123456789abcdef\n')
            scrub = facts.Scrubber('woow', root=root, home=home, live=False)
            text = scrub('a Init-Pass-1234 b Rd-Pass-5678 c pw-0123456789abcdef d woow-a')
            self.assertEqual(text, 'a *** b *** c *** d woow-a')

    def test_agent_files_lists_names_and_flags_login_material_only(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / '.codex').mkdir()
            (home / '.codex/config.toml').write_text('[mcp_servers]\n')
            names, logins = facts.agent_files(home, ['.codex'])
            self.assertEqual((names, logins), ({'.codex': ['config.toml']}, []))
            (home / '.codex/auth.json').write_text('{"tokens": "not read"}')
            (home / '.claude.json').write_text(json.dumps({'oauthAccount': {'emailAddress': 'not read'}, 'theme': 'dark'}))
            names, logins = facts.agent_files(home, ['.claude.json', '.codex'])
            self.assertEqual(logins, ['.claude.json:oauthAccount', '.codex/auth.json'])
            self.assertEqual(names['.codex'], ['auth.json', 'config.toml'])
            self.assertNotIn('not read', json.dumps([names, logins]))

    def test_failed_user_manager_ends_the_wait_at_once(self):
        calls = []

        def fake_run(args, timeout=120, user=None, input=None):
            calls.append(args)
            return 0, 'degraded\n', ''

        with mock.patch.object(facts, 'run', fake_run), \
                mock.patch.object(facts, 'systemctl_value', lambda unit, prop, user=None: 'failed'), \
                mock.patch.object(facts.pwd, 'getpwnam', lambda name: types.SimpleNamespace(pw_uid=1000)), \
                mock.patch.object(facts.time, 'sleep', lambda seconds: None):
            settled = facts.wait_settled('woow', facts.time.monotonic() + 600)
        self.assertEqual(settled, {'system': 'degraded', 'user_manager': 'user@1000.service failed'})
        self.assertEqual(calls, [['systemctl', 'is-system-running', '--wait']])  # no wait on the user bus or Podman

    def test_listening_ports_and_key_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            net = Path(folder) / 'proc/net'
            net.mkdir(parents=True)
            (net / 'tcp').write_text('  sl  local_address rem_address   st\n'
                                     '   0: 00000000:0016 00000000:0000 0A 0\n'
                                     '   1: 0100007F:2382 00000000:0000 0A 0\n'
                                     '   2: 0100007F:9999 0100007F:0016 01 0\n')
            self.assertEqual(facts.listening_ports(folder), [22, 9090])
        self.assertEqual(facts.key_blob_hash('ssh-ed25519 ' + KEY_BLOB + ' c'), hashlib.sha256(KEY_BLOB.encode()).hexdigest())
        self.assertIsNone(facts.key_blob_hash('# nothing'))


class WorkflowRulesTest(unittest.TestCase):
    """Public CI rules: own branch only, time limits, cancel-in-progress, no secrets, short retention."""

    def setUp(self):
        self.text = WORKFLOW.read_text()

    def test_triggers_only_on_this_branch(self):
        self.assertRegex(self.text, r'on:\n  push:\n    branches: \[' + re.escape(BRANCH) + r'\]\n    paths: ' +
                         re.escape(PATHS) + r'\n  workflow_dispatch:\n')
        self.assertNotIn('pull_request', self.text)

    def test_manual_scope_defaults_to_everything_and_only_skips_the_vm_stages(self):
        dispatch = re.search(r'\n  workflow_dispatch:\n((?:    .*\n)+)', self.text)[1]
        self.assertIn('        type: choice\n        options: [all, checks]\n        default: all\n', dispatch)
        gates = re.findall(r'^    if: (.+)$', self.text, re.M)
        self.assertEqual(gates, ["inputs.scope != 'checks'"])
        vm_job = re.search(r'^  vm-e2e:\n(.*?)^    steps:', self.text, re.M | re.S)[1]
        self.assertIn("    if: inputs.scope != 'checks'\n", vm_job)

    def test_every_job_has_a_time_limit_and_concurrency_cancels(self):
        jobs = re.findall(r'^  ([a-z0-9-]+):\n    (?:needs: [a-z0-9-]+\n    )?runs-on:', self.text, re.M)
        limits = re.findall(r'^    timeout-minutes: (\d+)$', self.text, re.M)
        self.assertEqual(len(jobs), len(limits))
        self.assertTrue(all(int(v) <= 330 for v in limits))
        self.assertIn('cancel-in-progress: true', self.text)
        self.assertIn('group: golden-image-vm-e2e-${{ github.ref }}', self.text)

    def test_no_secrets_and_short_retention(self):
        self.assertNotIn('secrets.', self.text)
        self.assertIn('permissions:\n  contents: read', self.text)
        retention = re.findall(r'retention-days: (\d+)', self.text)
        self.assertTrue(retention and all(int(v) <= 7 for v in retention))
        self.assertNotRegex(self.text, r'(?i)woowtechbot|antigravity')

    def test_cloud_image_is_pinned_to_a_dated_release_folder(self):
        url = re.search(r'CLOUD_IMAGE_URL: (\S+)', self.text)[1]
        self.assertRegex(url, r'^https://cloud-images\.ubuntu\.com/releases/noble/release-\d{8}/')
        self.assertRegex(re.search(r'CLOUD_IMAGE_SHA256: (\S+)', self.text)[1], r'^[0-9a-f]{64}$')

    def test_shell_scripts_parse(self):
        for script in sorted(HARNESS.glob('*.sh')) + sorted(HARNESS.glob('guest/*.sh')):
            result = subprocess.run(['bash', '-n', str(script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, f'{script.name}: {result.stderr}')

    def test_no_documentation_range_violations_in_the_harness(self):
        # Only documentation ranges (and loopback) appear as addresses in the harness.
        for path in sorted(HARNESS.rglob('*')):
            if path.is_file() and path.suffix in ('.sh', '.py', '.service') and '__pycache__' not in path.parts:
                for address in re.findall(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', path.read_text()):
                    self.assertTrue(address.startswith(('192.0.2.', '198.51.100.', '203.0.113.', '127.0.0.')),
                                    f'{path.name}: {address}')


if __name__ == '__main__':
    unittest.main()
