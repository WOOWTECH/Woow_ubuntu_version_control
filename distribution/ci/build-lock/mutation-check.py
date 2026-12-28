#!/usr/bin/env python3
"""Mutation check for the follow-up, polish, apply-vendor and overlay changes of the build-from-release-lock
branch.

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
PLATFORM_APT = 'distribution/ci/build-lock/run-platform-apt.py'
T_LOCK = 'test_release_build_lock.'
T_BRAND = 'test_release_brand.BrandIntegration.'
T_BUILD = 'test_image_preflight_build.BuildTests.'
T_SEAL = 'test_image_seal.DynamicNativeCliTests.'
T_CI = 'test_ci_build_lock.PlatformOnTheReleaseNode.'
T_APPLY = T_LOCK + 'ApplyVendorStep.'
T_CI_APPLY = 'test_ci_build_lock.ApplyVendorUpdate.'
APPLY_VENDOR = 'distribution/ci/build-lock/run-apply-vendor.py'
T_OVERLAY = 'test_installer_overlays.'
T_PINNED = 'test_pinned_sources.PinnedSources.'
OVERLAY_PATCH = 'distribution/overlays/nextcloud-rootless-backup.patch'
VENDOR_PINS_YML = '.github/workflows/build-lock-vendor-pins.yml'
DISTRIBUTION_YML = '.github/workflows/distribution.yml'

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
    ('F5', 'a running VPN proxy only started after its unit or nginx file changed', RELEASE,
     "'restart' if changed else 'start'", "'start'",
     [T_BRAND + 'test_vpn_proxy_is_restarted_only_when_its_unit_or_nginx_file_changed',
      T_BRAND + 'test_vpn_proxy_runs_on_the_locked_pwa_image_by_id']),
    ('F5', 'VPN proxy restarted although nothing changed', RELEASE,
     "'restart' if changed else 'start'", "'restart'",
     [T_BRAND + 'test_vpn_proxy_is_restarted_only_when_its_unit_or_nginx_file_changed']),
    ('F5', 'vpn-nginx.conf not compared', RELEASE,
     'for path in paths)', 'for path in paths[:1])',
     [T_BRAND + 'test_vpn_proxy_is_restarted_only_when_its_unit_or_nginx_file_changed']),
    ('F5', 'proxy files not hashed before deploy.py', RELEASE,
     "proxy_before = pi_vpn_proxy_files() if entrance['mode'] == 'vpn' else None", 'proxy_before = None',
     [T_BRAND + 'test_cockpit_installs_the_device_entrance_with_deploy_py']),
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
     "    result['vendor_packages'] = vendor_status(image_build)", "    result['vendor_packages'] = {}",
     [T_BRAND + 'test_runtime_failures_are_never_hidden_and_development_is_not_release_acceptance']),
    ('Node.js 20', 'verify never requires the release Node.js on an image build', RELEASE,
     "'required': image_build is not None}", "'required': False}",
     [T_BRAND + 'test_verify_requires_the_release_node_on_an_image_build_only']),
    ('Node.js 20', 'verify requires the release Node.js after a direct apply', RELEASE,
     "'required': image_build is not None}", "'required': True}",
     [T_BRAND + 'test_verify_requires_the_release_node_on_an_image_build_only',
      T_BRAND + 'test_runtime_failures_are_never_hidden_and_development_is_not_release_acceptance']),
    ('Node.js 20', 'a required vendor package does not decide verify', RELEASE,
     "    result['passed'] = result['passed'] and all(p['matches'] for p in result['vendor_packages'].values() if p['required'])\n",
     '',
     [T_BRAND + 'test_verify_requires_the_release_node_on_an_image_build_only']),
    ('Node.js 20', 'a device made from the image is no image build', RELEASE,
     ", Path('/etc/woow-image/image.json'))", ',)',
     [T_BRAND + 'test_the_image_build_files_are_the_marker_and_the_record_of_the_build']),
    ('platform', 'the locked versions left out of the platform apt run', RELEASE,
     "return [p for p in platform_apt_packages(vendor_node) if p not in pins] + [k + '=' + v for k, v in pins.items()]",
     'return platform_apt_packages(vendor_node)',
     [T_LOCK + 'PlatformPackages.test_the_platform_step_installs_every_lock_pin_in_one_apt_run_and_holds_it']),
    ('platform', 'a locked package also listed without its version', RELEASE,
     ' if p not in pins] + [', '] + [',
     [T_LOCK + 'PlatformPackages.test_the_platform_step_installs_every_lock_pin_in_one_apt_run_and_holds_it',
      T_LOCK + 'PlatformPackages.test_a_locked_package_is_never_also_listed_unpinned']),
    ('CI image build', 'Ubuntu nodejs or npm in the platform install not seen on top of the release Node.js',
     PLATFORM_APT, "if a.split('=', 1)[0] in release.UBUNTU_NODE_PACKAGES]", 'if False]',
     [T_CI + 'test_the_install_names_no_ubuntu_node_on_top_of_the_release_node_and_it_must_stay']),
    ('CI image build', 'a replaced release Node.js not reported after the platform install', PLATFORM_APT,
     '    if not release.vendor_nodejs_installed():\n        problems.append',
     '    if False:\n        problems.append',
     [T_CI + 'test_the_install_names_no_ubuntu_node_on_top_of_the_release_node_and_it_must_stay']),
    ('apply vendor', 'apply has no vendor step', RELEASE,
     "APPLY_STEPS = ['vendor', 'platform',", "APPLY_STEPS = ['platform',",
     [T_APPLY + 'test_apply_runs_the_vendor_step_before_the_platform_step']),
    ('apply vendor', 'the vendor action runs nothing', RELEASE,
     "            if step == 'vendor': vendor_install()\n", "            if step == 'vendor': pass\n",
     [T_APPLY + 'test_apply_runs_the_vendor_step_before_the_platform_step']),
    ('apply vendor', 'an image build keeps an older vendor package', RELEASE,
     "        return 'install' if older else 'refuse'", "        return 'report'",
     [T_APPLY + 'test_what_apply_does_with_each_installed_version',
      T_APPLY + 'test_an_image_device_gets_the_release_package_the_build_way']),
    ('apply vendor', 'a newer version on an image build is downgraded', RELEASE,
     "        return 'install' if older else 'refuse'", "        return 'install'",
     [T_APPLY + 'test_what_apply_does_with_each_installed_version',
      T_APPLY + 'test_a_bad_pin_or_a_newer_version_on_an_image_build_changes_nothing']),
    ('apply vendor', "the vendor's own older package is not updated after a direct apply", RELEASE,
     "    if tag and vendor_tag(installed) == tag and older:", "    if False:",
     [T_APPLY + 'test_what_apply_does_with_each_installed_version',
      T_APPLY + 'test_an_image_device_gets_the_release_package_the_build_way']),
    ('apply vendor', 'a direct apply install gets the vendor package', RELEASE,
     "    if tag and vendor_tag(installed) == tag and older:", "    if True:",
     [T_APPLY + 'test_what_apply_does_with_each_installed_version',
      T_APPLY + 'test_a_direct_apply_install_is_report_only_and_the_release_package_is_never_fetched_twice']),
    ('apply vendor', "the vendor's newer package is downgraded after a direct apply", RELEASE,
     " == tag and older:", " == tag:",
     [T_APPLY + 'test_what_apply_does_with_each_installed_version',
      T_APPLY + 'test_a_direct_apply_install_is_report_only_and_the_release_package_is_never_fetched_twice']),
    ('apply vendor', 'a revision without letters counts as the vendor', RELEASE,
     "    if tag and vendor_tag", "    if vendor_tag",
     [T_APPLY + 'test_what_apply_does_with_each_installed_version']),
    ('apply vendor', 'the installed release package is fetched again', RELEASE,
     "    if installed == pin['version']:\n        return 'current'\n", '',
     [T_APPLY + 'test_what_apply_does_with_each_installed_version',
      T_APPLY + 'test_a_direct_apply_install_is_report_only_and_the_release_package_is_never_fetched_twice']),
    ('apply vendor', 'versions compared as text', RELEASE,
     "    return subprocess.run(['dpkg', '--compare-versions', version, 'lt', than]).returncode == 0",
     '    return version < than',
     [T_APPLY + 'test_versions_are_compared_by_dpkg']),
    ('apply vendor', 'installed without the size and SHA-256 check', RELEASE,
     "    return [['python3', FETCH_VERIFIED, '--url', pin['url'], '--sha256', pin['sha256'], '--size', str(pin['size']),\n"
     "             '--output', staged],\n",
     '    return [[\'true\'],\n',
     [T_APPLY + 'test_the_commands_are_the_build_step_vendor_nodejs']),
    ('apply vendor', 'a failed download or check does not stop apply', RELEASE,
     "        if run(fetch, check=False).returncode:\n", "        if run(fetch, check=False).returncode and False:\n",
     [T_APPLY + 'test_a_failed_download_or_check_changes_nothing']),
    ('apply vendor', 'a verified file is left behind when a later download fails', RELEASE,
     "                run(remove, check=False)  # the files already verified; the failed one was not kept\n",
     '                pass\n',
     [T_APPLY + 'test_a_failed_download_or_check_changes_nothing']),
    ('apply vendor', 'another version after apt-get accepted', RELEASE,
     "        if not done or installed_version(name) != pin['version']:", '        if not done:',
     [T_APPLY + 'test_an_apt_failure_or_another_version_after_it_stops_apply']),
    ('apply vendor', 'the staged file is kept after apt-get', RELEASE,
     "        done = run(install, check=False).returncode == 0\n        run(remove, check=False)\n",
     "        done = run(install, check=False).returncode == 0\n",
     [T_APPLY + 'test_an_apt_failure_or_another_version_after_it_stops_apply',
      T_APPLY + 'test_an_image_device_gets_the_release_package_the_build_way']),
    ('apply vendor', 'size true accepted', RELEASE,
     "type(pin.get('size')) is int", "isinstance(pin.get('size'), int)",
     [T_APPLY + 'test_a_bad_pin_or_a_newer_version_on_an_image_build_changes_nothing']),
    ('apply vendor', 'a pin with its own apt repository accepted', RELEASE,
     "    if pin.get('apt_repository'):\n", '    if False:\n',
     [T_APPLY + 'test_a_bad_pin_or_a_newer_version_on_an_image_build_changes_nothing']),
    ('apply vendor', 'a plain http URL accepted', RELEASE,
     "str(pin.get('url', '')).startswith('https://')", "str(pin.get('url', '')).startswith('http')",
     [T_APPLY + 'test_a_bad_pin_or_a_newer_version_on_an_image_build_changes_nothing']),
    ('CI apply vendor', 'the pin itself or a newer build taken as the earlier one', APPLY_VENDOR,
     "and upstream(entry['Version']) < target]", ']',
     [T_CI_APPLY + 'test_the_earlier_build_is_the_newest_older_one_of_the_same_major_version']),
    ('CI apply vendor', 'another major version taken as the earlier build', APPLY_VENDOR,
     "               and upstream(entry.get('Version')) and upstream(entry['Version'])[0] == target[0]\n",
     "               and upstream(entry.get('Version'))\n",
     [T_CI_APPLY + 'test_the_earlier_build_is_the_newest_older_one_of_the_same_major_version']),
    ('CI apply vendor', 'versions ordered as text', APPLY_VENDOR,
     "return max(entries, key=lambda entry: upstream(entry['Version']))", "return max(entries, key=lambda entry: entry['Version'])",
     [T_CI_APPLY + 'test_the_earlier_build_is_the_newest_older_one_of_the_same_major_version']),
    ('CI apply vendor', 'an index the signed Release text does not list accepted', APPLY_VENDOR,
     'return None if listed == actual else', 'return None if True else',
     [T_CI_APPLY + 'test_the_index_must_be_the_one_the_signed_release_lists']),
    ('CI apply vendor', 'refuse accepts a wrong message or a file left behind', APPLY_VENDOR,
     "if not message or not message.endswith('Nothing was changed.') or after != before or left:", 'if not message:',
     [T_CI_APPLY + 'test_refuse_needs_nothing_changed_and_no_file_left']),
    ('CI apply vendor', 'check accepts Ubuntu npm', APPLY_VENDOR,
     '    if npm:\n        problems.append', '    if False:\n        problems.append',
     [T_CI_APPLY + 'test_check_needs_the_pin_no_npm_the_node_and_a_passing_required_vendor_check']),
    ('CI apply vendor', 'check accepts a vendor check that is not required', APPLY_VENDOR,
     "all(entry['required'] and entry['matches'] for entry in status.values())",
     "all(entry['matches'] for entry in status.values())",
     [T_CI_APPLY + 'test_check_needs_the_pin_no_npm_the_node_and_a_passing_required_vendor_check']),
    ('CI apply vendor', 'check accepts a second vendor step that installs again', APPLY_VENDOR,
     "if again.returncode or 'is the installed one' not in again.stdout or 'installing' in again.stdout:",
     'if again.returncode:',
     [T_CI_APPLY + 'test_check_needs_the_pin_no_npm_the_node_and_a_passing_required_vendor_check']),
    ('apply vendor 2', 'the package lists are not refreshed before the vendor install', RELEASE,
     "    if todo and run(APT_UPDATE, check=False).returncode:\n", "    if False:\n",
     [T_APPLY + 'test_the_package_lists_are_refreshed_after_the_downloads_and_before_the_first_install',
      T_APPLY + 'test_an_image_device_gets_the_release_package_the_build_way']),
    ('apply vendor 2', 'a failed refresh of the package lists does not stop apply', RELEASE,
     "    if todo and run(APT_UPDATE, check=False).returncode:\n",
     "    if todo and run(APT_UPDATE, check=False).returncode and False:\n",
     [T_APPLY + 'test_the_package_lists_are_refreshed_after_the_downloads_and_before_the_first_install']),
    ('apply vendor 2', 'the verified files are kept after a failed refresh', RELEASE,
     "        for _name, _pin, (_fetch, _install, remove) in todo:\n            run(remove, check=False)\n",
     "        for _name, _pin, (_fetch, _install, remove) in todo:\n            pass\n",
     [T_APPLY + 'test_the_package_lists_are_refreshed_after_the_downloads_and_before_the_first_install']),
    ('apply vendor 2', 'every pin is checked before what apply does is decided', RELEASE,
     "        if action == 'install' and problem:\n", "        if problem:\n",
     [T_APPLY + 'test_a_pin_apply_does_not_install_never_stops_apply']),
    ('apply vendor 2', 'a pin apply cannot install stops a direct apply', RELEASE,
     "            if image_build is not None:\n                raise SystemExit(problem + '. Nothing was changed.')\n",
     "            raise SystemExit(problem + '. Nothing was changed.')\n",
     [T_APPLY + 'test_a_pin_apply_does_not_install_never_stops_apply']),
    ('apply vendor 2', 'a bad pin on an image build is installed anyway', RELEASE,
     "        if action == 'install' and problem:\n", "        if False:\n",
     [T_APPLY + 'test_a_bad_pin_or_a_newer_version_on_an_image_build_changes_nothing']),
    ('rule 5', 'actions/checkout by its moving tag', VENDOR_PINS_YML,
     '  mutation-check:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 30\n    steps:\n'
     '      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262  # v4.4.0\n',
     '  mutation-check:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 30\n    steps:\n      - uses: actions/checkout@v4\n',
     ['test_ci_build_lock.Workflows.test_the_vendor_pin_workflow_pins_its_actions_by_commit']),
    ('overlay', 'the overlay no longer fits the pinned Nextcloud source (its own lines still agree)', OVERLAY_PATCH,
     '\n app_dump_roles "$dest/roles.sql"\n', '\n app_dump_roles "$dest/roles.sql" # drift\n',
     [T_PINNED + 'test_the_overlay_applies_to_the_nextcloud_commit_the_selected_lock_pins',
      T_PINNED + 'test_patch_first_boot_completes_on_the_pinned_sources_and_a_second_run_changes_nothing']),
    ('overlay', 'the overlay names another Nextcloud commit than the lock', OVERLAY_PATCH,
     'Base: Woow_podman_nextcloud 19a76095e00f80167453856295c0b26b4f38beae',
     'Base: Woow_podman_nextcloud 91dafb83d953ad53ce37be3533fde884c64f7440',
     [T_OVERLAY + 'NextcloudOverlay.test_the_overlay_is_made_for_the_nextcloud_source_the_lock_pins']),
    ('overlay', 'patch_first_boot leaves the Nextcloud overlay out', RELEASE,
     "    run(['python3', ROOT / 'installer/patch-nextcloud-backup.py', SOURCES / 'Woow_podman_nextcloud'])\n", '',
     [T_PINNED + 'test_patch_first_boot_completes_on_the_pinned_sources_and_a_second_run_changes_nothing']),
    ('overlay', 'distribution.yml does not require the pinned-source tests', DISTRIBUTION_YML,
     '          echo "WOOW_REQUIRE_PINNED_SOURCES=1" >> "$GITHUB_ENV"\n', '',
     ['test_ci_build_lock.Workflows.test_the_validate_job_fetches_the_pinned_sources_and_requires_their_tests']),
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
