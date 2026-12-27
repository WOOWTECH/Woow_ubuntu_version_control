#!/usr/bin/env python3
"""Mutation check for the follow-up changes of the build-from-release-lock branch.

Each mutation undoes one change in a scratch copy of the repository; its targeted tests
must then fail ("killed"). The targeted tests must pass on the unchanged copy first. The
repository itself is never changed. Run from anywhere:

    python3 distribution/ci/build-lock/mutation-check.py [--log FILE]

Exit 0 when every mutation is killed; 1 otherwise (each survivor is listed).
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[3]
RELEASE = 'distribution/installer/woow-release.py'
BUILD = 'distribution/image/build.py'
VERIFY = 'distribution/image/verify.py'
BRANDS = 'distribution/installer/brand_profile.py'
STARTUP = 'distribution/installer/patch-native-startup.py'
T_LOCK = 'test_release_build_lock.'
T_BRAND = 'test_release_brand.BrandIntegration.'
T_BUILD = 'test_image_preflight_build.BuildTests.'
T_SEAL = 'test_image_seal.DynamicNativeCliTests.'

# (finding, what the mutation undoes, file, old text, new text, targeted tests)
MUTATIONS = [
    ('F1', 'CLI --version query without the native node PATH', RELEASE,
     'timeout=120, env=env)', 'timeout=120)',
     [T_LOCK + 'NativeClis.test_the_installed_cli_is_asked_for_its_version_with_the_native_node_first_on_path']),
    ('F3', 'upstream-default accepted for any plugin version', STARTUP,
     'version in REVIEWED_UPSTREAM_DEFAULT and ', '',
     [T_LOCK + 'NativeClis.test_startup_overlay_only_for_the_reviewed_plugin_and_accepts_the_upstream_default']),
    ('F4', 'image.json compared without the release provenance', VERIFY,
     'if release and pins != release:', 'if False:',
     [T_SEAL + 'test_a_missing_or_other_record_fails_when_the_release_pins_cli_versions']),
    ('F4', 'absolute user_repo accepted', VERIFY,
     'not repo.startswith(\'/\') and ', '',
     [T_SEAL + 'test_a_missing_or_other_record_fails_when_the_release_pins_cli_versions']),
    ('F4', 'user_repo with .. accepted', VERIFY,
     'and \'..\' not in repo.split(\'/\')', '',
     [T_SEAL + 'test_a_missing_or_other_record_fails_when_the_release_pins_cli_versions']),
    ('F4', 'any release name accepted', VERIFY,
     "re.fullmatch(r'[0-9A-Za-z][0-9A-Za-z._-]*', release)", "re.fullmatch(r'.+', release)",
     [T_SEAL + 'test_a_missing_or_other_record_fails_when_the_release_pins_cli_versions']),
    ('F5', 'a running VPN proxy only started, not restarted', RELEASE,
     "run(['systemctl', '--user', 'restart', PI_VPN_PROXY + '.service'])",
     "run(['systemctl', '--user', 'start', PI_VPN_PROXY + '.service'])",
     [T_BRAND + 'test_vpn_proxy_runs_on_the_locked_pwa_image_by_id']),
    ('F6', 'entrance mode looked up without a type check', RELEASE,
     'keys = PI_ENTRANCE_KEYS.get(mode) if isinstance(mode, str) else None', 'keys = PI_ENTRANCE_KEYS.get(mode)',
     [T_BRAND + 'test_pi_entrance_file_is_validated_and_never_required',
      T_BRAND + 'test_verify_reports_a_broken_entrance_file_instead_of_crashing']),
    ('F6', 'deployed mode looked up without a type check', RELEASE,
     'if state.is_symlink() or not isinstance(mode, str) or mode not in PI_ENTRANCE_KEYS:',
     'if state.is_symlink() or mode not in PI_ENTRANCE_KEYS:',
     [T_LOCK + 'PiEntrance.test_deployed_mode_is_read_from_the_cockpit_state_file']),
    ('F6', 'TypeError not caught by the entrance status', RELEASE,
     'except (SystemExit, ValueError, OSError, TypeError) as error:\n        return {\'passed\': False',
     'except (SystemExit, ValueError, OSError) as error:\n        return {\'passed\': False',
     [T_BRAND + 'test_verify_reports_a_broken_entrance_file_instead_of_crashing']),
    ('F6', 'malformed PWA receipt not caught', RELEASE,
     '    except (ValueError, AttributeError, OSError):\n        mode = None\n    if not isinstance(mode, str)',
     '    except OSError:\n        mode = None\n    if not isinstance(mode, str)',
     [T_BRAND + 'test_a_broken_pwa_receipt_stops_with_a_clear_message_unless_the_device_chose_a_mode']),
    ('F6', 'PWA receipt read although the device chose a mode', RELEASE,
     "    if entrance:\n        return entrance['mode']  # the device's choice wins over an installed PWA\n", '',
     [T_BRAND + 'test_a_broken_pwa_receipt_stops_with_a_clear_message_unless_the_device_chose_a_mode']),
    ('F6', 'verify reads a receipt that is no object', RELEASE,
     "mode = receipt.get('mode') if isinstance(receipt, dict) else None", "mode = receipt.get('mode')",
     [T_BRAND + 'test_presentation_checks_reject_pwa_entrance_unit_and_brand_drift']),
    ('F8', 'size true accepted', BUILD,
     "type(item.get('size')) is int", "isinstance(item.get('size'), int)",
     [T_BUILD + 'test_a_vendor_pin_needs_a_real_size_and_repository_files_in_the_apt_folders']),
    ('F8', 'any absolute apt repository path accepted', BUILD,
     "return str(pure.parent) in APT_REPOSITORY_DIRS and pure.name not in ('', '.', '..')",
     "return path.startswith('/')",
     [T_BUILD + 'test_a_vendor_pin_needs_a_real_size_and_repository_files_in_the_apt_folders']),
    ('F8', 'a .. file name accepted in an apt folder', BUILD,
     " and pure.name not in ('', '.', '..')", '',
     [T_BUILD + 'test_a_vendor_pin_needs_a_real_size_and_repository_files_in_the_apt_folders']),
    ('Node.js 20', 'no vendor step kind', BUILD,
     "VENDOR_SECTIONS = {'remote': 'remote_access', 'vendor': 'vendor_packages'}",
     "VENDOR_SECTIONS = {'remote': 'remote_access'}",
     [T_BUILD + 'test_nodejs_20_is_installed_from_its_vendor_pin_before_the_platform_step']),
    ('Node.js 20', 'vendor step reads remote_access', BUILD,
     "return VENDOR_SECTIONS.get(step.get('kind', 'remote'), 'remote_access')", "return 'remote_access'",
     [T_BUILD + 'test_nodejs_20_is_installed_from_its_vendor_pin_before_the_platform_step']),
    ('Node.js 20', 'Ubuntu nodejs and npm always installed', RELEASE,
     'if not (vendor_node and p in UBUNTU_NODE_PACKAGES)', 'if True',
     [T_LOCK + 'NodeJs20.test_platform_leaves_ubuntu_nodejs_and_npm_out_only_when_the_release_node_is_installed']),
    ('Node.js 20', 'Ubuntu nodejs and npm never installed', RELEASE,
     'if not (vendor_node and p in UBUNTU_NODE_PACKAGES)', 'if p not in UBUNTU_NODE_PACKAGES',
     [T_LOCK + 'NodeJs20.test_platform_leaves_ubuntu_nodejs_and_npm_out_only_when_the_release_node_is_installed']),
    ('Node.js 20', 'a removed package counted as installed', RELEASE,
     "status == 'installed' and version", 'version',
     [T_LOCK + 'NodeJs20.test_only_the_installed_release_package_counts']),
    ('Node.js 20', 'another nodejs version counted', RELEASE,
     "return bool(pin) and installed_version('nodejs') == pin['version']",
     "return bool(pin) and bool(installed_version('nodejs'))",
     [T_LOCK + 'NodeJs20.test_only_the_installed_release_package_counts']),
    ('Node.js 20', 'verify does not report the release Node.js', RELEASE,
     "    if VENDOR_NODEJS:\n        found = installed_version('nodejs')", "    if False:\n        found = None",
     [T_BRAND + 'test_runtime_failures_are_never_hidden_and_development_is_not_release_acceptance']),
    ('F12', 'old feature profile id refused', BRANDS,
     'not in (FEATURE_PROFILE, *FEATURE_PROFILE_ALIASES)', 'not in (FEATURE_PROFILE,)',
     ['test_brand_profile.BrandMaterialSafety.test_feature_profile_id_and_its_old_alias_select_the_current_profile']),
    ('F12', 'old feature profile id passed on unchanged', BRANDS,
     "    data['feature_profile'] = FEATURE_PROFILE\n", '',
     ['test_brand_profile.BrandMaterialSafety.test_feature_profile_id_and_its_old_alias_select_the_current_profile']),
    ('F12', 'distribution.yml without its concurrency group', '.github/workflows/distribution.yml',
     'concurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n  cancel-in-progress: true\n', '',
     ['test_ci_build_lock.Workflows.test_every_workflow_job_has_a_timeout_and_runs_cancel_older_runs']),
]


def tracked_files():
    listed = subprocess.run(['git', '-C', str(REPO), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                            capture_output=True, check=True).stdout.split(b'\0')
    return [name.decode() for name in listed if name]


def run_tests(copy, tests):
    return subprocess.run([sys.executable, '-m', 'unittest', '-q', *tests], cwd=copy / 'distribution/tests',
                          capture_output=True, text=True, timeout=900)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', type=Path, help='also write the report to this file')
    args = parser.parse_args(argv)
    lines, survivors = [], []
    with tempfile.TemporaryDirectory(prefix='mutation-check-') as tmp:
        copy = Path(tmp) / 'repo'
        for name in tracked_files():
            source = REPO / name
            if source.is_file() and not source.is_symlink():
                (copy / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, copy / name)
        targeted = sorted({t for *_, tests in MUTATIONS for t in tests})
        baseline = run_tests(copy, targeted)
        lines.append(f'baseline: {len(targeted)} targeted tests on the unchanged copy: '
                     + ('pass' if baseline.returncode == 0 else 'FAIL'))
        if baseline.returncode:
            lines.append(baseline.stderr[-4000:])
            survivors.append('baseline')
        else:
            for number, (finding, what, path, old, new, tests) in enumerate(MUTATIONS, 1):
                target = copy / path
                text = target.read_text()
                if text.count(old) != 1:
                    lines.append(f'M{number:02d} [{finding}] {what}: STALE (the text to undo occurs {text.count(old)} times)')
                    survivors.append(f'M{number:02d}')
                    continue
                target.write_text(text.replace(old, new))
                try:
                    result = run_tests(copy, tests)
                finally:
                    target.write_text(text)
                killed = result.returncode != 0
                last = (result.stderr.strip().splitlines() or [''])[-1]
                lines.append(f'M{number:02d} [{finding}] {what}: ' + (f'killed ({last})' if killed else 'SURVIVED'))
                if not killed:
                    survivors.append(f'M{number:02d}')
    lines.append(f'{len(MUTATIONS)} mutations, {len(MUTATIONS) - len(survivors)} killed'
                 + (', survivors: ' + ', '.join(survivors) if survivors else ''))
    report = '\n'.join(lines) + '\n'
    print(report, end='')
    if args.log:
        args.log.write_text(report)
    return 1 if survivors else 0


if __name__ == '__main__':
    sys.exit(main())
