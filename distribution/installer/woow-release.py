#!/usr/bin/env python3
"""Install a new WOOW appliance. This is not a backup restore or an upgrade tool."""
import argparse
import fcntl
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RELEASE = '2026.12.30-rc1'
# Every committed release lock; plan --release renders another one, nothing else installs it.
RELEASES = sorted(path.parent.name for path in (ROOT / 'releases').glob('*/lock.json'))
LOCK = json.loads((ROOT / 'releases' / RELEASE / 'lock.json').read_text())
# The trusted checksum index of the authorized private image archives. It is
# written when those archives are exported; until then import_images refuses
# to load private images (it never trusts an index found next to the archives).
_materials_index = ROOT / 'releases' / RELEASE / 'materials.json'
MATERIALS = json.loads(_materials_index.read_text())['images'] if _materials_index.is_file() else None
_provenance_file = ROOT / 'releases' / RELEASE / 'provenance.json'
PROVENANCE = json.loads(_provenance_file.read_text()) if _provenance_file.is_file() else {}
# Claude Code and Codex at the release's versions, installed over the native
# installer's own pins (see install_native_clis). Empty: keep the installer's pins.
NATIVE_CLIS = PROVENANCE.get('native', {}).get('cli_pins', {}).get('packages', {})
# The release's vendor packages (provenance.json vendor_packages), by Debian package name.
VENDOR_PACKAGES = PROVENANCE.get('vendor_packages', {}).get('packages', {})
# The release's Node.js (provenance.json vendor_packages): the golden-image build installs it from its
# vendor (build-plan step vendor-nodejs) before the platform step, and so does apply (step vendor) where
# verify requires it or the vendor's package is already installed (vendor_action). It provides node and npm
# and conflicts with Ubuntu's npm, so platform_install leaves Ubuntu's nodejs and npm out once it is installed.
VENDOR_NODEJS = VENDOR_PACKAGES.get('nodejs')
UBUNTU_NODE_PACKAGES = ('nodejs', 'npm')
# apply's vendor step uses the build's own download check, and stages each file where build.py does
# (build.DOWNLOADS, under the account's home); the staged file is removed after its install.
FETCH_VERIFIED = ROOT / 'image/fetch-verified.py'
VENDOR_DOWNLOADS = '.cache/woow-image/downloads'
# apply's vendor step refreshes the package lists before its first install, as the build does before its vendor
# step (desktop-extras): apt-get resolves a .deb's dependencies from them, and a device's lists are as old as its
# image (vendor step) or its last apt run.
APT_UPDATE = ['sudo', 'apt-get', 'update']
# An image build: the golden-image build marks its machine (build.py mark-build-machine, imagelib.BUILD_MARKER)
# and writes the image record (build.py install-first-boot), which a device made from the image keeps. There
# verify requires the vendor packages the build installs, and apply's vendor step installs the release's pin;
# after a direct apply verify only reports them, and apply updates one only where the vendor's own package is
# already installed (vendor_action).
IMAGE_BUILD_FILES = (Path('/etc/woow-image/build-machine.json'), Path('/etc/woow-image/image.json'))
PLATFORM_APT_PACKAGES = ('podman', 'uidmap', 'slirp4netns', 'fuse-overlayfs', 'dbus-user-session', 'git', 'curl', 'jq',
                         'openssl', 'zstd', 'age', 'rsync', 'python3', 'python3-venv', 'nodejs', 'npm', 'build-essential',
                         'tmux', 'xz-utils', 'unzip', 'iproute2')
# The steps of apply, in order. vendor comes first: the platform step leaves Ubuntu's nodejs and npm out only
# when the release's Node.js is the installed one. components (the build components, COMPONENTS) come after the
# applications and before verify.
APPLY_STEPS = ['vendor', 'platform', 'sources', 'images', 'apps', 'office', 'native', 'cockpit', 'mcp', 'local-links',
               'backup-catalog', 'components', 'verify']
STATE = Path.home() / '.local/state/woow-release' / RELEASE
SOURCES = STATE / 'sources'
QDIR = Path.home() / '.config/containers/systemd'
_brand_spec = importlib.util.spec_from_file_location('brand_profile', ROOT / 'installer/brand_profile.py')
brands = importlib.util.module_from_spec(_brand_spec)
_brand_spec.loader.exec_module(brands)
APPS = {
    'homeassistant': ('Woow_podman_homeassistant', ['--with-matter', '--with-mcp', '--no-smoke']),
    'emqx': ('Woow_podman_emqx', ['--accept-defaults', '--without-ngrok', '--no-smoke']),
    'litellm': ('Woow_podman_litellm', ['--no-pull', '--yes']),
    'n8n': ('Woow_podman_n8n', ['--no-smoke']),
    'nextcloud': ('Woow_podman_nextcloud', ['--no-smoke']),
    'odoo18': ('Woow_podman_odoo', ['--accept-defaults', '--no-smoke']),
    'hermes': ('Woow_podman_hermes', ['--accept-defaults', '--no-build', '--no-llm', '--no-smoke']),
    'open-design': ('Woow_podman_opendesign', ['--accept-defaults', '--no-build', '--no-smoke']),
    'omnigent': ('Woow_podman_omnigent_package', ['--no-build', '--yes']),
    'headscale': ('Woow_podman_vpn_headscale_package', ['--accept-defaults', '--no-build', '--no-smoke']),
    'woow-code-server': ('Woow_podman_code_server_package', ['--no-build', '--without-tailscale', '--yes']),
    'woow-cf-tunnel': ('Woow_cloudflare_tunnel_webgui', ['--image', LOCK['images'][LOCK['containers']['woow-cf-tunnel']['image_id']]['tags'][0]]),
}
MCP_REPO = 'Woow_podman__mcp_server'
# Product -> MCP admin port on 127.0.0.1. The MCP edge (build component mcp-edge) passes /<product>/private_<token>/mcp
# to these ports by its own fixed map (config/nginx.conf, map $mcp_product $mcp_port), so they must be the same:
# test_pinned_sources.py compares them with the edge the lock pins.
MCP_PRODUCTS = [('headscale', 18500), ('emqx', 18501), ('hermes', 18502), ('n8n', 18503), ('odoo', 18504),
                ('litellm', 18505), ('nextcloud', 18506), ('opendesign', 18507), ('k8s', 18508)]
# Pi entrance in Cockpit: the pinned Cockpit installs exactly one, with pi-web-integration/deploy.py,
# in mode cloudflare (public gateway unit) or vpn (the woow-pi-vpn-proxy container behind the device's
# private HTTPS origin). Each device chooses its own in this file; without it no entrance is installed.
# seal.py removes ~/.config/woow-release, so the file never travels in an image.
PI_ENTRANCE = Path.home() / '.config/woow-release/pi-entrance.json'
PI_ENTRANCE_KEYS = {'cloudflare': {'mode', 'cockpit_origin'},
                    'vpn': {'mode', 'cockpit_origin', 'vpn_origin', 'tailnet_label'}}
PI_MODE_STATE = Path('/etc/woowtech-cockpit/pi-web-mode.json')  # what deploy.py --apply installed
PI_PUBLIC_UNIT = 'woowtech-piweb-gateway-public.service'
PI_VPN_PROXY = 'woow-pi-vpn-proxy'
PI_VPN_PROXY_SOURCE = Path('/usr/local/share/woowtech-cockpit/pi-web/woow-pi-vpn-proxy.container')
PI_VPN_NGINX = Path('/etc/woowtech-cockpit/pi-web/vpn-nginx.conf')  # deploy.py renders it (0644); the proxy mounts it
# Retired upstream (Cockpit 2026.12.09.1): deploy.py refuses to apply while either is active.
LEGACY_PI_UNITS = ('woowtech-piweb-gateway.service', 'woowtech-piweb-gateway-vpn.service')
PWA_DIR = Path.home() / '.local/share/woowtech-cockpit-pwa'
# Backport recorded in provenance.json (backports): the cleanup line of Woow_podman_emqx a0f1eac
# (PR #18, in main since a28604d21cd9), byte for byte, on the unit of the locked 937ab4b. A reboot
# can leave the broker's namespace joiners behind and every later start of the broker then exits 125.
EMQX_CLEANUP = 'ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance woow-emqx-ngrok'
# The golden-image tools' shared names (account gates, markers) and first-boot plan: the components step writes the
# same account gate as seal.py, so a gated unit never starts without its .ready marker, on an image or after apply.
_imagelib_spec = importlib.util.spec_from_file_location('woow_imagelib', ROOT / 'image/imagelib.py')
imagelib = importlib.util.module_from_spec(_imagelib_spec)
_imagelib_spec.loader.exec_module(imagelib)
FIRST_BOOT_PLAN = json.loads((ROOT / 'image/first-boot-plan.json').read_text())
# Build components: lock containers and packages that release-apps does not install (golden-image build-plan steps
# component-*, apply step components). Each is installed from its locked commit (sources) and its locked image
# (images: loaded by content ID; patch_images pins its Quadlet to Pull=never), with the package's own installer
# where it has one. Nothing per device goes into an image: path tokens, accounts and tunnel credentials are made or
# supplied on each device.
#   containers   lock containers it installs; gated: account-gated units (first-boot-plan.json account_gated):
#                installed with their account gate first and never started here; a device starts one once it has
#                its own account and the gate's .ready marker
#   per_device   lock containers each device installs itself later (the Apporo PWA needs the device's own public
#                origin and Pi entrance: distribution/installer/parallel-ingress.py)
#   internal_only, optional: the image is private material that is installed only when the authorized materials
#                include it; an image or device that has it is INTERNAL-ONLY (provenance.json internal_only)
# First boot runs every component again (first-boot-plan.json step components; each step is idempotent): mcp-edge
# renders the nginx.conf and settings seal.py removed, woowtechbot gets new settings and a new data volume.
COMPONENTS = {
    'mcp-edge': {'repo': 'Woow_podman_mcp_edge', 'containers': ('woow-mcp-edge',),
                 'summary': 'public MCP edge (token URLs only); the path tokens are each MCP product\'s own, '
                            'issued on the device'},
    'hc-watchdog': {'repo': 'Woow_podman_hc_watchdog', 'containers': (),
                    'units': ('podman-hc-watchdog.timer', 'podman-hc-watchdog.path'),
                    'summary': 'Podman health-check watchdog: timer and path unit enabled'},
    'headscale-ngrok': {'repo': 'Woow_podman_vpn_headscale_package', 'containers': ('headscale-ngrok',),
                        'gated': ('headscale-ngrok.service',),
                        'summary': 'Headscale ngrok channel, account-gated until the device has its own ngrok '
                                   'account'},
    'apporo-ingress': {'repo': 'Woow_cockpit', 'containers': ('apporo-cockpit-tunnel',),
                       'gated': ('apporo-cockpit-tunnel.service',), 'per_device': ('apporo-cockpit-pwa',),
                       'summary': 'Apporo ingress: the tunnel connector, account-gated; the Apporo PWA per device'},
    'woowtechbot': {'repo': 'Woow_podman_woowtechbot', 'containers': ('woowtechbot',), 'internal_only': True,
                    'optional': True,
                    'summary': 'woowtechbot and its Cockpit page when the materials include its image; '
                               'INTERNAL-ONLY (Google Antigravity terms)'},
}
# The record of what the components step installed, in STATE (kept in an image: first boot and verify read it).
COMPONENTS_RECORD = 'components.json'
# Account gates of the user units, by unit: the same entries seal.py and first-boot.py use.
ACCOUNT_GATES = {gate['unit']: gate for gate in FIRST_BOOT_PLAN['account_gated'] if gate['scope'] == 'user'}
# The account gate markers of the service account (seal.py and verify.py read the same folder).
ACCOUNT_MARKERS = Path.home() / imagelib.ACCOUNT_MARKERS
USER_UNITS = Path.home() / '.config/systemd/user'
# Apporo tunnel connector: no upstream template (the reference machine's unit was made by hand), so the reviewed
# unit is this overlay; its token is a file of the device's own Apporo tunnel identity (seal.py empties the folder).
APPORO_TUNNEL_UNIT = ROOT / 'overlays/apporo-cockpit-tunnel.container'
APPORO_TUNNEL_DIR = Path.home() / '.config/apporo-cockpit-tunnel'
# The Headscale package renders its optional ngrok unit only when ngrok is enabled and the device's token exists;
# this script renders the same template with the package's own renderer and settings, for the account gate.
HEADSCALE_NGROK_RENDER = ROOT / 'installer/render-headscale-ngrok.sh'
# woowtechbot's installer needs the base image only to build its image: from the materials the locked image is
# already there (overlay of install.sh), and the image check it keeps is the installer's own receipt format.
WTB_PULL_BASE = '# ---- 5. images, then the settings check -------------------------------------------------------\nwtb_pull_base\n'
WTB_PULL_BASE_OVERLAY = ('# ---- 5. images, then the settings check -------------------------------------------------------\n'
                         '# woow-release.py (golden image): the locked image comes from the authorized materials, so the\n'
                         '# base image is needed only when the image must be built.\n'
                         'podman image exists "$WTB_IMAGE" || wtb_pull_base\n')
WTB_RECEIPT_HEADER = 'wtb-antigravity-image-v1'

def run(args, **kw):
    kw.setdefault('umask', 0o022)  # Upstream templates must remain readable in unprivileged containers.
    kw.setdefault('check', True)
    return subprocess.run([str(x) for x in args], **kw)

def output(args):
    return subprocess.check_output([str(x) for x in args], text=True).strip()

def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
    tmp.chmod(0o600)
    tmp.replace(path)

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def device_address(requested=None):
    """Choose an actual interface address for Cockpit's Pi Web ingress."""
    if requested:
        candidate = requested
    elif (STATE / 'device.json').exists():
        candidate = json.loads((STATE / 'device.json').read_text())['address']
    else:
        route = json.loads(output(['ip', '-j', '-4', 'route', 'get', '1.1.1.1']))
        candidate = route[0].get('prefsrc', '')
    try:
        address = ipaddress.IPv4Address(candidate)
    except ipaddress.AddressValueError:
        raise SystemExit('Use --address with this device\'s LAN IPv4 address.')
    if address.is_loopback or address.is_unspecified or address.is_multicast:
        raise SystemExit('--address must be a reachable interface IPv4 address.')
    return str(address)

def preflight():
    osinfo = dict(line.split('=', 1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if osinfo.get('ID', '').strip('"') != 'ubuntu' or osinfo.get('VERSION_ID', '').strip('"') != '24.04':
        raise SystemExit('This profile requires Ubuntu 24.04.')
    if platform.machine() != 'x86_64' or os.getuid() == 0:
        raise SystemExit('Run as a normal x86_64 Ubuntu user with sudo, not root.')
    if not (STATE / 'device.json').exists():
        if shutil.disk_usage(Path.home()).free < 85 * 1024**3:
            raise SystemExit('A new full install requires at least 85 GiB free (including first-use UID mapping copies).')
        if QDIR.exists() and list(QDIR.glob('*.container')):
            raise SystemExit('Existing Quadlets found. Use a fresh user/host/VM; this installer does not adopt or replace them.')
        if shutil.which('podman') and output(['podman', 'ps', '-aq']):
            raise SystemExit('Existing containers found. Use a fresh user/host/VM.')
        if (Path.home() / '.local/share/pi-agent').exists():
            raise SystemExit('Existing native Pi installation found. Use a fresh host.')
        occupied = []
        for port in [9090, 8123, 1883, 18083, 15678, 15679, 18080, 18081, 4000, 8000, 7456, 18443, 18000, 30141]:
            with socket.socket() as s:
                if s.connect_ex(('127.0.0.1', port)) == 0:
                    occupied.append(port)
        if occupied:
            raise SystemExit(f'Existing services use profile ports: {occupied}. No changes made.')
    print('Preflight passed: Ubuntu 24.04 x86_64, fresh or managed installation.', flush=True)

def platform_install():
    run(['sudo', 'install', '-D', '-m', '0644', ROOT / 'overlays/needrestart-woow-release.conf', '/etc/needrestart/conf.d/woow-release.conf'])
    run(['sudo', 'install', '-D', '-m', '0644', ROOT / 'overlays/user-manager.conf', f'/etc/systemd/system/user@{os.getuid()}.service.d/woow-release.conf'])
    run(['sudo', 'systemctl', 'daemon-reload'])
    run(['sudo', 'apt-get', 'update'])
    vendor_node = vendor_nodejs_installed()
    if VENDOR_NODEJS and not vendor_node:
        print(f'The release Node.js (nodejs {VENDOR_NODEJS["version"]}, golden-image build step vendor-nodejs) is not '
              'installed: installing Ubuntu nodejs and npm instead, so this device cannot get a cloudflare Pi entrance.',
              flush=True)
    run(['sudo', 'apt-get', 'install', '-y', *platform_apt_install(vendor_node)])
    run(['sudo', 'apt-mark', 'hold', *LOCK['platform_packages']])
    run(['sudo', 'loginctl', 'enable-linger', output(['id', '-un'])])
    run(['systemctl', '--user', 'start', 'podman.socket'])
    run(['systemctl', '--user', 'enable', 'podman.socket'])
    run(['sudo', 'bash', ROOT / 'installer/ensure-swap.sh'])
    (STATE / 'packages.txt').write_text(output(['dpkg-query', '-W', '-f=${Package}\t${Version}\n']) + '\n')

def platform_apt_packages(vendor_node):
    """The platform step's Ubuntu packages: without Ubuntu's nodejs and npm when the release's Node.js is installed.
    It provides both; with Ubuntu's npm in the same apt-get run, apt does not replace it but refuses the whole run
    with unmet dependencies ('Unable to correct problems, you have held broken packages', build-lock-vendor-pins.yml)."""
    return [p for p in PLATFORM_APT_PACKAGES if not (vendor_node and p in UBUNTU_NODE_PACKAGES)]

def platform_apt_install(vendor_node, lock=None):
    """apt-get install arguments of the platform step: the Ubuntu packages, and every platform package of the lock at
    its exact version, in one run. podman pulls netavark and aardvark-dns (container networking) as dependencies;
    pinned in the same run, apt never installs another candidate of them first, which a later pinned run could not
    replace (apt-get -y refuses a downgrade)."""
    pins = (LOCK if lock is None else lock)['platform_packages']
    return [p for p in platform_apt_packages(vendor_node) if p not in pins] + [k + '=' + v for k, v in pins.items()]

def installed_version(package):
    """The version of an installed Debian package, or None (also for a removed package that left its configuration)."""
    query = subprocess.run(['dpkg-query', '-W', '-f=${db:Status-Status} ${Version}', package], capture_output=True, text=True)
    status, _, version = query.stdout.strip().partition(' ')
    return version if query.returncode == 0 and status == 'installed' and version else None

def vendor_nodejs_installed(pin=None):
    """True when the nodejs package of the release (provenance.json vendor_packages) is the installed one."""
    pin = VENDOR_NODEJS if pin is None else pin
    return bool(pin) and installed_version('nodejs') == pin['version']

def platform_status(lock=None):
    """Each locked platform package's installed version and whether it is the locked one; True when all are held."""
    lock = LOCK if lock is None else lock
    packages = {}
    for package, expected in lock['platform_packages'].items():
        query = subprocess.run(['dpkg-query', '-W', '-f=${Version}', package], capture_output=True, text=True)
        packages[package] = {'version': query.stdout.strip(), 'matches': query.returncode == 0 and query.stdout.strip() == expected}
    holds = subprocess.run(['apt-mark', 'showhold'], capture_output=True, text=True)
    return packages, holds.returncode == 0 and set(lock['platform_packages']).issubset(holds.stdout.splitlines())

def image_build_file(files=None):
    """The file that makes this machine an image build (IMAGE_BUILD_FILES), or None after a direct apply."""
    return next((path for path in (IMAGE_BUILD_FILES if files is None else files)
                 if path.exists() or path.is_symlink()), None)

def vendor_tag(version):
    """The letters of a Debian revision, which name whose build a package is: '20.20.2-1nodesource1' gives
    'nodesource', Ubuntu's '18.19.1+dfsg-6ubuntu5' gives 'ubuntu'; '' for no version or no revision."""
    revision = version.rpartition('-')[2] if isinstance(version, str) and '-' in version else ''
    return re.sub('[^a-z]', '', revision.lower())

def version_older(version, than):
    """True when dpkg orders version before than."""
    return subprocess.run(['dpkg', '--compare-versions', version, 'lt', than]).returncode == 0

def vendor_action(pin, installed, image_build, older):
    """What apply does with one vendor package (older: nothing or an older version than the pin is installed).

    'current': the release's version is the installed one. 'install': on an image build (verify requires the pin
    there) and where the vendor's own package is installed (the same vendor_tag), when the installed version is
    older. 'refuse': an image build with a newer version (verify requires the pin, apply never downgrades).
    'report': otherwise; a direct apply install keeps what it has (Ubuntu's nodejs 18, nothing, or a newer
    vendor package) and verify only reports the pin."""
    if installed == pin['version']:
        return 'current'
    if image_build is not None:
        return 'install' if older else 'refuse'
    tag = vendor_tag(pin['version'])
    if tag and vendor_tag(installed) == tag and older:
        return 'install'
    return 'report'

def vendor_pin_problem(name, pin):
    """Why apply cannot install this vendor pin the way the build does (a pinned .deb, checked by size and
    SHA-256), or None. A vendor package with its own apt repository is installed by the build only."""
    if not (isinstance(pin, dict) and isinstance(pin.get('version'), str) and pin['version']
            and str(pin.get('url', '')).startswith('https://') and str(pin['url']).endswith('.deb')
            and re.fullmatch('[0-9a-f]{64}', str(pin.get('sha256', ''))) and type(pin.get('size')) is int
            and pin['size'] > 0):
        return f'{name}: provenance.json vendor_packages needs its version, an https .deb URL, a SHA-256 and a size'
    if pin.get('apt_repository'):
        return f'{name}: a vendor package with its own apt repository is installed by the golden-image build only'
    return None

def vendor_commands(pin, stage):
    """The commands of build.py's vendor step for a package without an apt repository (Build.remote_commands):
    fetch-verified.py keeps the pinned .deb only when its size and SHA-256 are the ones provenance.json records
    from the vendor's signed index, apt-get installs that file, the staged file is removed."""
    staged = Path(stage) / Path(pin['url']).name
    return [['python3', FETCH_VERIFIED, '--url', pin['url'], '--sha256', pin['sha256'], '--size', str(pin['size']),
             '--output', staged],
            ['sudo', 'apt-get', 'install', '-y', staged],
            ['rm', '-f', staged]]

def vendor_install(packages=None, home=None):
    """apply step vendor: the release's vendor packages (provenance.json vendor_packages), before the platform step.

    Installed the way the golden-image build step vendor-nodejs installs them (vendor_commands) on an image build
    and where the vendor's package is installed at an older version (vendor_action); a direct apply install is left
    as it is (report only, as in verify). What apply does is decided for each package first; only a package it
    installs needs a pin it can install (vendor_pin_problem). On an image build, where verify requires the pin, a
    bad pin stops apply, and so does a newer version; after a direct apply such a package is only reported. Every
    download is verified before the package lists are refreshed (APT_UPDATE) and before the first apt-get install:
    a bad pin on an image build, a newer version there, a failed download, a size or SHA-256 that differs or a
    failed refresh stops apply with no package changed.
    """
    packages = VENDOR_PACKAGES if packages is None else packages
    stage = (Path.home() if home is None else Path(home)) / VENDOR_DOWNLOADS
    image_build = image_build_file()
    decided = []
    for name, pin in sorted(packages.items()):
        version = pin.get('version') if isinstance(pin, dict) else None
        installed = installed_version(name)
        problem = vendor_pin_problem(name, pin)  # it matters only where apply installs the package
        if isinstance(version, str) and version:
            older = installed is None or (installed != version and version_older(installed, version))
            action = vendor_action(pin, installed, image_build, older)
        else:  # without the pin's version nothing can be compared; verify requires the pin on an image build only
            action = 'install' if image_build is not None else 'report'
        if action == 'refuse':
            raise SystemExit(f'{name} {installed} is newer than the release package {pin["version"]}: verify requires '
                             f'the release version on an image build ({image_build}) and apply never downgrades a '
                             'package. Nothing was changed.')
        if action == 'install' and problem:
            if image_build is not None:
                raise SystemExit(problem + '. Nothing was changed.')
            action = 'report'  # a direct apply install never requires a vendor package: it keeps what it has
        decided.append((name, pin, installed, action, problem))
    todo = []
    for name, pin, installed, action, problem in decided:
        if action == 'current':
            print(f'{name} {pin["version"]} (provenance.json vendor_packages) is the installed one.', flush=True)
        elif action == 'report' and problem:
            print(f'{problem}: apply does not install it, so this direct apply install keeps what it has (found '
                  f'{installed or "none"}) and verify only reports it.', flush=True)
        elif action == 'report':
            print(f'{name}: the release package {pin["version"]} is not installed (found {installed or "none"}); '
                  'a direct apply install keeps what it has and verify only reports it.', flush=True)
        else:
            why = f'image build {image_build}' if image_build is not None else "the vendor's package is installed"
            print(f'{name}: installing the release package {pin["version"]} from its vendor (found '
                  f'{installed or "none"}; {why}).', flush=True)
            todo.append((name, pin, vendor_commands(pin, stage)))
    for number, (name, pin, (fetch, _install, _remove)) in enumerate(todo):
        if run(fetch, check=False).returncode:
            for _name, _pin, (_fetch, _install, remove) in todo[:number]:
                run(remove, check=False)  # the files already verified; the failed one was not kept
            raise SystemExit(f'{name} {pin["version"]}: the vendor package could not be downloaded, or its size or '
                             'SHA-256 differs from provenance.json (fetch-verified.py, above). Nothing was changed.')
    if todo and run(APT_UPDATE, check=False).returncode:
        for _name, _pin, (_fetch, _install, remove) in todo:
            run(remove, check=False)
        raise SystemExit('apt-get update could not refresh the package lists (see its messages above), so the verified '
                         'vendor packages were not installed and their downloaded files were removed. No package was '
                         'changed.')
    for number, (name, pin, (_fetch, install, remove)) in enumerate(todo):
        done = run(install, check=False).returncode == 0
        run(remove, check=False)
        if not done or installed_version(name) != pin['version']:
            for _name, _pin, (_fetch, _install, left) in todo[number + 1:]:
                run(left, check=False)
            raise SystemExit(f'{name}: apt-get did not install the verified release package {pin["version"]} '
                             "(see apt's messages above).")

def vendor_status(image_build, packages=None):
    """verify's vendor_packages entries: each release vendor package's installed version, whether it is the
    release's, and whether verify requires it (on an image build; after a direct apply it is only reported)."""
    packages = VENDOR_PACKAGES if packages is None else packages
    status = {}
    for name, pin in sorted(packages.items()):
        found = installed_version(name)
        status[name] = {'version': found, 'release': pin['version'], 'matches': found == pin['version'],
                        'required': image_build is not None}
    return status

def mcp_checkouts(lock=None):
    """Each MCP product's checkout: the commit its locked admin image was built from.

    The unsigned install gate requires the checkout HEAD to equal the image's
    org.opencontainers.image.revision label. Products built from the locked
    source commit share SOURCES/Woow_podman__mcp_server; a product built from
    another commit gets its own checkout, SOURCES/Woow_podman__mcp_server-<commit12>.
    A product without a recorded label uses the shared checkout (its gate still
    compares the label). A lock without the MCP repository has no MCP products.
    """
    lock = LOCK if lock is None else lock
    shared = lock['sources'].get(MCP_REPO)
    if shared is None:
        return {}
    checkouts = {}
    for product, _port in MCP_PRODUCTS:
        labels = lock.get('mcp_provenance', {}).get(product + '-mcp-admin', {})
        commit = labels.get('org.opencontainers.image.revision', shared)
        if not re.fullmatch('[0-9a-f]{40}', commit):
            raise SystemExit(f'{product}-mcp-admin: the image revision is not a full commit ID.')
        checkouts[product] = (commit, SOURCES / (MCP_REPO if commit == shared else f'{MCP_REPO}-{commit[:12]}'))
    return checkouts

def source_trees(lock=None):
    """(repository, commit, checkout) for every locked source and every extra MCP build checkout."""
    lock = LOCK if lock is None else lock
    trees = [(repo, commit, SOURCES / repo) for repo, commit in lock['sources'].items()]
    for commit, dest in sorted(set(mcp_checkouts(lock).values())):
        if dest.name != MCP_REPO:
            trees.append((MCP_REPO, commit, dest))
    return trees

def fetch_sources(materials):
    SOURCES.mkdir(parents=True, exist_ok=True)
    for repo, commit, dest in source_trees():
        if dest.exists():
            if output(['git', '-C', dest, 'rev-parse', 'HEAD']) != commit:
                raise SystemExit(f'Source mismatch: {dest.name}')
            continue
        cached = materials.parent / 'sources' / dest.name
        if (cached / '.git').exists() and output(['git', '-C', cached, 'rev-parse', 'HEAD']) == commit:
            run(['git', 'clone', '--no-hardlinks', cached, dest])
            run(['git', '-C', dest, 'remote', 'set-url', 'origin', f'https://github.com/WOOWTECH/{repo}.git'])
        else:
            run(['git', 'init', dest])
            run(['git', '-C', dest, 'remote', 'add', 'origin', f'https://github.com/WOOWTECH/{repo}.git'])
            run(['git', '-C', dest, 'fetch', '--depth=1', 'origin', commit])
            run(['git', '-C', dest, 'checkout', '--detach', 'FETCH_HEAD'])
        if output(['git', '-C', dest, 'rev-parse', 'HEAD']) != commit:
            raise SystemExit(f'Commit verification failed: {dest.name}')

def source_modes():
    # Git checkout under a restrictive caller umask can turn public 0644
    # configuration templates into 0600. Restore only Git-tracked file modes;
    # generated device credentials outside these source trees remain private.
    for _repo, _commit, dest in source_trees():
        for entry in output(['git', '-C', dest, 'ls-files', '-s']).splitlines():
            metadata, name = entry.split('\t', 1)
            mode = metadata.split()[0]
            path = dest / name
            if mode in ('100644', '100755') and path.is_file() and not path.is_symlink():
                path.chmod(0o644 if mode == '100644' else 0o755)

def image_exists(ref):
    return subprocess.run(['podman', 'image', 'exists', ref]).returncode == 0

def component_images(selected, lock=None):
    """Locked image IDs of the selected components' containers and of their per-device containers."""
    lock = LOCK if lock is None else lock
    return {lock['containers'][name]['image_id'] for component in selected
            for name in (*COMPONENTS[component]['containers'], *COMPONENTS[component].get('per_device', ()))}


def optional_images(lock=None):
    """Image IDs that are loaded only when the authorized materials include them (internal-only components)."""
    lock = LOCK if lock is None else lock
    containers = lock.get('containers', {})
    return {containers[name]['image_id'] for spec in COMPONENTS.values() if spec.get('optional')
            for name in spec['containers'] if name in containers}


def import_images(materials, selected=None, components=None, public_only=False):
    """Load the locked images from the authorized materials (private) or by digest (public); check each content ID.

    selected (--apps) and components (--components) narrow it to their images; neither: every locked image. The
    image of an optional internal-only component (woowtechbot) is loaded only when the materials include it, and is
    left out otherwise (the components step then skips it). public_only (--public-images-only, CI scopes): no
    private image is loaded at all. Returns what was left out and why."""
    wanted = set(LOCK['images'])
    if selected or components:
        wanted = set()
        for app in selected or ():
            for path in (SOURCES / APPS[app][0] / 'quadlet').rglob('*.container'):
                match = re.search(r'^ContainerName=(.+)$', path.read_text(), re.M)
                if match and match[1] in LOCK['containers']:
                    wanted.add(LOCK['containers'][match[1]]['image_id'])
        wanted |= component_images(components or ())
    left_out = {}
    if public_only:
        left_out = {ident: 'private image material: --public-images-only loads public images only'
                    for ident in sorted(wanted) if LOCK['images'][ident]['private_material']}
        wanted -= set(left_out)
    optional = optional_images()
    if MATERIALS is None:
        # No checksum index in Git for this release: a private image can only
        # come from an archive nobody can verify, so nothing is loaded at all.
        missing = sorted(ident for ident in wanted if LOCK['images'][ident]['private_material'] and not image_exists(ident)
                         and ident not in optional)
        if missing:
            raise SystemExit(f'Release {RELEASE} has no materials.json yet: {len(missing)} private images need authorized '
                             'archives whose checksums are not committed. Nothing was imported.')
        manifest = {'release': RELEASE, 'images': {}}
    else:
        manifest = json.loads((materials / 'materials.json').read_text())
    if manifest['release'] != RELEASE:
        raise SystemExit('Wrong materials release.')
    for ident, rec in LOCK['images'].items():
        if ident not in wanted:
            continue
        if not image_exists(ident):
            if ident in optional and ident not in manifest['images']:
                left_out[ident] = 'internal-only image: the authorized materials do not include it'
                continue
            if rec['private_material'] or ident in manifest['images']:
                entry = manifest['images'][ident]
                archive = materials / entry['file']
                if archive.name != entry['file'] or entry != MATERIALS.get(ident) or digest(archive) != entry['sha256']:
                    raise SystemExit(f'Archive checksum/path failure: {ident}')
                # zstd output goes directly to Podman: no untrusted filesystem extraction.
                unzip = subprocess.Popen(['zstd', '-dc', archive], stdout=subprocess.PIPE)
                loaded = subprocess.run(['podman', 'load'], stdin=unzip.stdout)
                unzip.stdout.close()
                if unzip.wait() or loaded.returncode:
                    raise SystemExit(f'Image import failed: {ident}')
            else:
                run(['podman', 'pull', '--arch=amd64', rec['reference']])
        actual = output(['podman', 'image', 'inspect', '--format', '{{.Id}}', ident]).removeprefix('sha256:')
        if actual != ident:
            raise SystemExit(f'Image content identity mismatch: {ident}')
        run(['podman', 'tag', ident, rec['deployment_reference']])
        for tag in rec['tags']:
            if '@' not in tag:
                run(['podman', 'tag', ident, tag])
    # The upstream code-server installer verifies its local build tag before rendering.
    code_version = (SOURCES / 'Woow_podman_code_server_package/VERSION').read_text().strip()
    if image_exists(LOCK['containers']['code-server']['image_id']):
        run(['podman', 'tag', LOCK['containers']['code-server']['image_id'], f'localhost/woow-code-server:{code_version}'])
    for ident, why in sorted(left_out.items()):
        print(f'image {ident[:12]} not loaded: {why}', flush=True)
    return left_out

def patch_images():
    records = {}
    for repo in LOCK['sources']:
        if repo == 'Woow_podman__mcp_server':
            # Its own provenance gate validates a clean checkout and renders
            # the reviewed image ID directly; no image-template overlay needed.
            continue
        for path in (SOURCES / repo).rglob('*.container'):
            if '.git' in path.parts:
                continue
            text = path.read_text()
            match = re.search(r'^ContainerName=(.+)$', text, re.M)
            if not match or match[1] not in LOCK['containers']:
                continue
            name = match[1]
            # Odoo still needs its image placeholders for the installer's account probe.
            if name not in ('odoo18-web', 'odoo18-db'):
                text = re.sub(r'^Image=.*$', 'Image=' + LOCK['containers'][name]['image'], text, flags=re.M)
            text = re.sub(r'^Pull=.*\n?', '', text, flags=re.M)
            text = re.sub(r'^(Image=.*)$', r'\1\nPull=never', text, flags=re.M)
            if name == 'litellm':
                # The upstream installer actively invokes health checks. A retry
                # count is therefore not a wall-clock startup budget: 40 attempts
                # can kill Prisma before its first migration finishes. Keep the
                # 900-second installer deadline and normal liveness restarts.
                text = re.sub(r'^HealthStartupRetries=.*$', 'HealthStartupRetries=0', text, flags=re.M)
            path.write_text(text)
            records[str(path.relative_to(SOURCES))] = digest(path)
    save_json(STATE / 'source-overlays.json', records)

def patch_first_boot():
    run(['python3', ROOT / 'installer/patch-nextcloud-backup.py', SOURCES / 'Woow_podman_nextcloud'])
    # keep-id performs a full first-use image ownership copy on Podman 4.9.
    # On N100 storage it can outlast the upstream five-minute start timeout.
    for repo in ('Woow_podman_opendesign', 'Woow_podman_code_server_package', 'Woow_podman_omnigent_package'):
        for unit in (SOURCES / repo / 'quadlet').glob('*.container'):
            text = unit.read_text()
            if 'UserNS=keep-id' in text:
                unit.write_text(re.sub(r'^TimeoutStartSec=(180|300)$', 'TimeoutStartSec=900', text, flags=re.M))
    # A reboot can leave stopped namespace joiners in Podman's database. The
    # owner's --replace then refuses to remove it while those dependents exist.
    # BindsTo/After already stop these exact application units before the owner;
    # remove their old containers before replacing the owner, never their volumes.
    owner = SOURCES / 'Woow_podman_opendesign/quadlet/open-design.container'
    cleanup = 'ExecStartPre=/usr/bin/podman rm --ignore --force open-design-nginx open-design-terminal open-design-mcp\n'
    text = owner.read_text()
    if cleanup not in text:
        owner.write_text(text.replace('[Service]\n', '[Service]\n' + cleanup, 1))
    # Odoo separately probes this constant even after the Quadlet is pinned.
    common = SOURCES / 'Woow_podman_odoo/scripts/common.sh'
    common.write_text(re.sub(r'^REPO_GATEWAY_IMAGE=.*$', 'REPO_GATEWAY_IMAGE=' + LOCK['containers']['odoo18-gateway']['image'], common.read_text(), flags=re.M))
    helpers = SOURCES / 'Woow_podman_odoo/scripts/odoo-helpers.sh'
    text = helpers.read_text()
    old = '  [[ $initialized == t ]] || odoo_tenant_init_base "$db"'
    new = '  if [[ $initialized != t ]]; then\n    odoo_tenant_init_base "$db"\n    ODOO_TENANT_FRESH=1\n  fi'
    if old in text:
        helpers.write_text(text.replace(old, new, 1))
    # HA discovery uses a shared namespace outside the regular woow/# topics.
    # Grant only this named local integration account; keep default deny and
    # isolation from other users' application topics.
    acl = SOURCES / 'Woow_podman_emqx/config/acl.conf'
    rule = '{allow, {username, "woow"}, all, ["homeassistant/#"]}.\n'
    if rule not in acl.read_text():
        acl.write_text(rule + acl.read_text())
    # Starting a second Erlang VM for every `emqx ctl status` probe exceeded
    # its 10s budget during a full cold boot, even after printing "is started".
    # Use the same local node-status endpoint as the existing entrance probe.
    # Functional MQTT authorization/read/write is checked separately.
    broker = SOURCES / 'Woow_podman_emqx/quadlet/emqx.container'
    text = broker.read_text()
    text = text.replace('HealthCmd=emqx ctl status', 'HealthCmd=curl -fsS --max-time 8 -o /dev/null http://127.0.0.1:18093/status')
    broker.write_text(backport_emqx_cleanup(text))
    # All application stacks share an N100. The Hermes gateway took >300s
    # during cold boot; provisioning must wait for it instead of failing once.
    provision = SOURCES / 'Woow_podman_hermes/systemd/hermes-provision.service'
    text = provision.read_text().replace('woow-provision --wait 300', 'woow-provision --wait 900')
    text = text.replace('TimeoutStartSec=420', 'TimeoutStartSec=1020')
    provision.write_text(text)
    # A running Nextcloud container may still be copying cron.php and creating
    # its database. Skip the timer until installation finishes, rather than
    # failing the entire initial install because the file is not there yet.
    cron = SOURCES / 'Woow_podman_nextcloud/systemd/nextcloud-cron.service'
    text = cron.read_text()
    condition = 'ExecCondition=/usr/bin/podman exec -u www-data nextcloud-app php -r "@include \'/var/www/html/config/config.php\'; exit((get_defined_vars()[\'CONFIG\'][\'installed\'] ?? false) ? 0 : 1);"\n'
    if condition not in text:
        text = text.replace('ExecStart=', condition + 'ExecStart=', 1)
        cron.write_text(text)

def backport_emqx_cleanup(text):
    """The EMQX unit with the upstream cleanup line added right after [Service], as a0f1eac places it.

    Nothing else changes. A unit that already has the line (an EMQX commit from
    a28604d21cd9 on) is returned unchanged, so the backport ends with the swap.
    """
    if EMQX_CLEANUP in text.splitlines():
        return text
    if text.count('\n[Service]\n') != 1:
        raise SystemExit('EMQX unit has no single [Service] section; the recorded backport was not applied.')
    return text.replace('\n[Service]\n', '\n[Service]\n' + EMQX_CLEANUP + '\n', 1)

def set_config(app, overrides):
    repo = APPS[app][0]
    example = SOURCES / repo / 'config' / f'{app}.env.example'
    dest = Path.home() / '.config' / app / f'{app}.env'
    if dest.exists():
        return  # Device-local changes are never overwritten on resume.
    text = example.read_text()
    for k, v in overrides.items():
        if re.search('^' + re.escape(k) + '=', text, re.M):
            text = re.sub('^' + re.escape(k) + '=.*$', k + '=' + str(v), text, flags=re.M)
        else:
            text += f'\n{k}={v}\n'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.parent.chmod(0o755)
    dest.write_text(text)
    dest.chmod(0o600)

def configure(address):
    if not re.fullmatch(r'[A-Za-z0-9.-]+', address):
        raise SystemExit('Use a hostname or IPv4 address, without a scheme/path/port.')
    def imported_digest(name):
        return output(['podman', 'image', 'inspect', '--format', '{{.Digest}}', LOCK['containers'][name]['image_id']])
    overrides = {
        'homeassistant': {'HA_TZ': 'Asia/Taipei', 'HA_PRIVILEGED': 'false', 'HA_MCP': 'true', 'HA_MATTER': 'true'},
        'emqx': {'WOOW_EMQX_BIND': '0.0.0.0'},
        # The source's Paseo bridge requires its own approved HTTPS origin.
        # Never reuse the source device's domain or invent a trusted origin.
        'open-design': {'WOOW_OD_PASEO': 'off'},
        'n8n': {'HOST_BIND': '0.0.0.0', 'N8N_SECURE_COOKIE': 'false', 'EXECUTIONS_MODE': 'queue', 'N8N_QUEUE_WEBHOOK_PROCESSOR': 'true'},
        'nextcloud': {'HOST_PORT': 18082, 'NEXTCLOUD_TRUSTED_DOMAINS': f'localhost 127.0.0.1 nextcloud-gateway {address}'},
    }
    for app in APPS:
        if app == 'woow-cf-tunnel':
            # Upstream's first run only creates settings and exits successfully.
            # Prepare the reviewed fresh-volume settings before invoking it.
            set_config(app, {})
        if app != 'woow-cf-tunnel':
            if app == 'odoo18':
                if not image_exists(LOCK['containers']['odoo18-web']['image_id']):
                    continue
                overrides[app] = {'WOOW_ODOO_TENANT_CLOUD': 'True', 'WOOW_ODOO_DEFAULT_DB': 'odoo', 'WOOW_ODOO_ADMIN_LOGIN': 'admin@example.invalid', 'WOOW_ODOO_GATEWAY_ENABLED': 'True', 'WOOW_ODOO_IMAGE': 'localhost/woow-release/odoo18-web@' + imported_digest('odoo18-web'), 'WOOW_ODOO_DB_IMAGE': 'localhost/woow-release/odoo18-db@' + imported_digest('odoo18-db')}
            set_config(app, overrides.get(app, {}))

def install_apps(selected):
    for app in selected:
        repo, args = APPS[app]
        print('Installing ' + app, flush=True)
        with (STATE / (app + '.log')).open('a') as log:
            if app == 'homeassistant' and subprocess.run(['podman', 'secret', 'exists', 'homeassistant-mcp-token']).returncode != 0:
                run(['bash', SOURCES / repo / 'scripts/install.sh', '--with-matter', '--without-mcp', '--no-smoke'], stdout=log, stderr=subprocess.STDOUT)
                run(['python3', ROOT / 'installer/bootstrap-ha.py'], stdout=log, stderr=subprocess.STDOUT)
            result = subprocess.run(['bash', str(SOURCES / repo / 'scripts/install.sh'), *args], stdout=log, stderr=subprocess.STDOUT, umask=0o022)
        if result.returncode:
            raise SystemExit(f'{app} failed; inspect the private log: {STATE / (app + ".log")}. Resume after correcting the cause.')
        if app == 'n8n':
            run(['python3', ROOT / 'installer/bootstrap-n8n.py'])
        if app == 'nextcloud':
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen('http://127.0.0.1:18082/status.php', timeout=10) as response:
                        status = json.load(response)
                    if status.get('installed') and not status.get('maintenance') and not status.get('needsDbUpgrade'):
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(5)
            else:
                raise SystemExit('Nextcloud initialization did not complete.')
            with (STATE / (app + '.log')).open('a') as log:
                for command in [['podman', 'exec', '-u', 'www-data', 'nextcloud-app', 'php', 'occ', 'background:cron'],
                                ['podman', 'exec', 'nextcloud-db', 'psql', '-U', 'nextcloud', '-d', 'nextcloud', '-c', 'CREATE EXTENSION IF NOT EXISTS vector'],
                                ['podman', 'exec', '-u', 'www-data', 'nextcloud-app', 'php', 'occ', 'db:add-missing-indices']]:
                    run(command, stdout=log, stderr=subprocess.STDOUT)
        print(app + ' installer passed', flush=True)

def office(address):
    secret = 'nextcloud-office-password'
    if subprocess.run(['podman', 'secret', 'exists', secret]).returncode != 0:
        import secrets
        run(['podman', 'secret', 'create', secret, '-'], input=secrets.token_urlsafe(32).encode(), stdout=subprocess.DEVNULL)
    for name in ['nextcloud-office', 'nextcloud-gateway']:
        text = (ROOT / 'overlays' / (name + '.container')).read_text().replace('@@NEXTCLOUD_AUTHORITY@@', address + ':18081')
        text = re.sub(r'^Image=.*$', 'Image=' + LOCK['containers'][name]['image'] + '\nPull=never', text, flags=re.M)
        (QDIR / (name + '.container')).write_text(text)
    shutil.copyfile(ROOT / 'overlays/nextcloud-gateway.conf', Path.home() / '.config/nextcloud/gateway.conf')
    (Path.home() / '.config/nextcloud/gateway.conf').chmod(0o644)
    run(['systemctl', '--user', 'daemon-reload'])
    run(['systemctl', '--user', 'start', 'nextcloud-office.service', 'nextcloud-gateway.service'])
    run(['python3', ROOT / 'installer/nextcloud-office-app.py'])
    run(['podman', 'exec', '--user', 'www-data', 'nextcloud-app', 'php', 'occ', 'config:app:set', 'richdocuments', 'wopi_url', '--value=http://' + address + ':18081'])
    run(['podman', 'exec', '--user', 'www-data', 'nextcloud-app', 'php', 'occ', 'config:app:set', 'richdocuments', 'public_wopi_url', '--value=http://' + address + ':18081'])

def native():
    repo = SOURCES / 'Woow_native_os_pi_agent'
    env = os.environ.copy()
    asset = LOCK['native_assets']['piweb']
    cached = STATE / 'assets' / asset['url'].rsplit('/', 1)[-1]
    cached.parent.mkdir(parents=True, exist_ok=True)
    if not cached.exists():
        partial = cached.with_suffix('.download')
        run(['curl', '-fsSL', '--retry', '3', asset['url'], '-o', partial])
        if digest(partial) != asset['sha256']:
            raise SystemExit('Native Pi artifact checksum mismatch; incomplete file not promoted.')
        partial.replace(cached)
    if digest(cached) != asset['sha256']:
        raise SystemExit('Native Pi artifact checksum mismatch.')
    Path(str(cached) + '.sha256').write_text(asset['sha256'] + '  ' + cached.name + '\n')
    env['PI_AGENT_PIWEB_ARTIFACT'] = str(cached)
    # Pi Web's password file comes first: the release drop-in (release-auth.conf, kept in a golden image)
    # names it as the unit's EnvironmentFile, and the pinned installer starts pi-web.service. On a flashed
    # device seal.py removed the build's file, so pi-web failed to start three times and hit its start
    # limit until this step wrote the file (VM end-to-end run, first-boot journal).
    write_piweb_env()
    with (STATE / 'native-pi.log').open('a') as log:
        result = subprocess.run(['bash', str(repo / 'install.sh')], env=env, stdout=log, stderr=subprocess.STDOUT, umask=0o022)
        if result.returncode:
            raise SystemExit('Native Pi installer failed; see private native-pi.log')
        install_native_clis(log)
    run(['python3', ROOT / 'installer/patch-native-startup.py'])
    dropin = Path.home() / '.config/systemd/user/pi-web.service.d'
    dropin.mkdir(parents=True, exist_ok=True)
    (dropin / 'release-auth.conf').write_text('[Service]\nEnvironmentFile=%h/.config/woow-release/piweb.env\n')
    run(['systemctl', '--user', 'daemon-reload'])
    run(['systemctl', '--user', 'restart', 'pi-web.service'])

def write_piweb_env():
    """Pi Web's password (kept across runs) in the EnvironmentFile of the release drop-in, private."""
    import secrets
    pwfile = STATE / 'piweb-password'
    if not pwfile.exists():
        pwfile.write_text(secrets.token_urlsafe(32))
        pwfile.chmod(0o600)
    envfile = Path.home() / '.config/woow-release/piweb.env'
    envfile.parent.mkdir(parents=True, exist_ok=True)
    envfile.write_text('PI_WEB_PASSWORD=' + pwfile.read_text() + '\n')
    envfile.chmod(0o600)
    return envfile

def install_native_clis(log, pins=None, native_root=None):
    """Replace the native installer's Claude Code and Codex with the release's versions.

    The pinned installer (lib/pins.sh) sets its own CLI versions and has no
    supported override, so this runs right after install.sh, on every native
    run (first boot reruns install.sh too). Each CLI comes from the committed
    npm lockfile it was installed from on the reference machine: the committed
    files must match the SHA-256 in provenance.json, and npm ci checks every
    package tarball against the lockfile's sha512 integrity before installing.

    install.sh keeps its default stages, clis included: the CLIs are downloaded
    twice (the installer pins, then these), and install.sh run by itself puts
    its older pins back (verify reports that; rerun native). Leaving the clis
    stage out would need an explicit stage list, which would have to repeat
    install.sh's own choice of its optional Antigravity stage.
    """
    pins = NATIVE_CLIS if pins is None else pins
    native_root = Path.home() / '.local/share/pi-agent' if native_root is None else native_root
    node = native_root / 'node/bin'
    env = os.environ.copy()
    env['PATH'] = str(node) + os.pathsep + env.get('PATH', '')
    release_dir = ROOT / 'releases' / RELEASE
    for name, pin in sorted(pins.items()):
        files = {}
        for key in ('package_json', 'package_lock'):
            path = release_dir / pin[key]['path']
            if path.is_symlink() or not path.is_file() or digest(path) != pin[key]['sha256']:
                raise SystemExit(f'{name}: committed npm file differs from provenance.json; no CLI changed.')
            files[key] = path
        locked = json.loads(files['package_lock'].read_text())['packages'].get('node_modules/' + pin['package'], {})
        if locked.get('version') != pin['version'] or locked.get('integrity') != pin['integrity']:
            raise SystemExit(f'{name}: the npm lockfile does not pin {pin["package"]}@{pin["version"]}; no CLI changed.')
        prefix = native_root / pin['prefix']
        prefix.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(files['package_json'], prefix / 'package.json')
        shutil.copyfile(files['package_lock'], prefix / 'package-lock.json')
        # npm ci installs exactly the lockfile (removing what install.sh put there).
        run([node / 'node', node / 'npm', 'ci', '--prefix', prefix, '--no-audit', '--no-fund'], env=env, stdout=log, stderr=subprocess.STDOUT)
        # Same as the installer's clis stage: drop musl builds on glibc Linux.
        for musl in prefix.glob('node_modules/*/*-linux-*-musl'):
            shutil.rmtree(musl)
        installed = json.loads((prefix / 'node_modules' / pin['package'] / 'package.json').read_text()).get('version')
        # With the native Node first on PATH, as for npm ci: a CLI started by '#!/usr/bin/env node' (codex) must not
        # depend on whatever node the system has.
        query = subprocess.run([prefix / 'node_modules/.bin' / pin['bin'], '--version'], capture_output=True, text=True,
                               timeout=120, env=env)
        found = re.search(r'\d+\.\d+\.\d+', query.stdout)
        if installed != pin['version'] or query.returncode or not found or found[0] != pin['version']:
            raise SystemExit(f'{name} is not {pin["version"]} after npm ci; see private native-pi.log')
        print(f'{name} {pin["version"]} installed from the committed npm lockfile', file=log, flush=True)

HEADSCALE_MCP_ENV = '.config/headscale-mcp-admin/headscale-mcp-admin.env'


def headscale_mcp_origins(port, env_file=None):
    """The --origin value for headscale-mcp-admin on this port, given on every install.

    Its installer validates the settings (validate_env.py of the pinned Woow_podman__mcp_server) and refuses a mixed
    list: with HEADSCALE_MCP_SECURE_COOKIE=true every origin must be HTTPS, otherwise the only origin allowed is the
    local HTTP one on the admin's own port. An existing settings file keeps its origin unless --origin replaces it, and
    --origin does not change the cookie setting. So an existing file with secure cookies keeps its HTTPS origins (of an
    operator's reverse proxy) and only those; in every other case the origin is the local one of this port (an earlier
    install on another port, such as 18509, would otherwise leave an origin the new port refuses). Nothing else of the
    file is read."""
    env_file = Path.home() / HEADSCALE_MCP_ENV if env_file is None else Path(env_file)
    local = f'http://127.0.0.1:{port}'
    try:
        text = env_file.read_text() if env_file.is_file() else ''
    except OSError:
        text = ''

    def setting(key):
        found = re.findall(rf'^{key}=(.*)$', text, re.M)
        return found[-1].strip().strip('"\'') if found else ''
    secure = setting('HEADSCALE_MCP_SECURE_COOKIE') == 'true'
    origins = []
    for raw in setting('HEADSCALE_MCP_ALLOWED_ORIGINS').split(','):
        origin = raw.strip()
        if re.match(r'(?i)https://', origin) and origin not in origins:
            origins.append(origin)
    # a local origin on any port becomes the one of this port; HTTPS origins only with secure cookies, never mixed
    return ','.join(origins) if secure and origins else local


def mcp():
    checkouts = mcp_checkouts()
    # Each checkout stays at the commit its image was built from (not today's
    # arbitrary main); the gate needs that commit's ancestry to origin/main.
    for commit, repo in sorted(set(checkouts.values())):
        if subprocess.run(['git', '-C', repo, 'merge-base', '--is-ancestor', commit, 'origin/main']).returncode:
            run(['git', '-C', repo, 'fetch', '--unshallow', 'origin', 'main'])
    for product, port in MCP_PRODUCTS:
        repo = checkouts[product][1]
        extra = ['--origin', headscale_mcp_origins(port)] if product == 'headscale' else []
        with (STATE / (product + '-mcp.log')).open('a') as log:
            # Existing owner-approved unsigned release flow still validates the clean
            # merged commit, image labels and immutable content ID before installation.
            proc = subprocess.run(['bash', str(repo / 'products/deploy/manage.sh'), product, 'install', '--skip-release-signature', '--port', str(port), *extra], stdout=log, stderr=subprocess.STDOUT, umask=0o022)
            if proc.returncode and product == 'k8s':
                # A fresh device deliberately has no cluster credentials. The
                # child can briefly report running before failing auto-detect;
                # repeat the upstream management test after that state settles.
                # Never accept a configured backend failure through this path.
                config = subprocess.run(['podman', 'exec', 'k8s-mcp-admin', 'cat', '/data/config.json'], capture_output=True, text=True)
                connection = json.loads(config.stdout).get('connection', {}) if config.returncode == 0 else None
                if connection is not None and not connection.get('kubeconfig') and str(connection.get('in_cluster', 'false')).lower() != 'true':
                    for _ in range(30):
                        with urllib.request.urlopen('http://127.0.0.1:18508/healthz', timeout=10) as response:
                            health = json.load(response)
                        if health.get('mcp') == 'not_running':
                            proc = subprocess.run(['bash', str(repo / 'products/deploy/manage.sh'), 'k8s', 'smoke'], stdout=log, stderr=subprocess.STDOUT, umask=0o022)
                            if proc.returncode == 0:
                                save_json(STATE / 'k8s-pending.json', {'management_smoke_passed': True, 'cluster_configured': False, 'cluster_tools_tested': False})
                                break
                        time.sleep(2)
        if proc.returncode:
            raise SystemExit(product + ' MCP install failed; inspect its private log.')

def component_image(container, public_only=False):
    """'present' when the locked image of a lock container is loaded and its deployment reference names it.

    'not-in-this-build' only with public_only (--public-images-only, CI scopes) for private image material, which
    such a build never loads. Anything else stops the step before it changes anything."""
    rec = LOCK['containers'][container]
    ident = rec['image_id']
    if image_exists(ident):
        found = subprocess.run(['podman', 'image', 'inspect', '--format', '{{.Id}}', rec['image']],
                               capture_output=True, text=True)
        if found.returncode or found.stdout.strip().removeprefix('sha256:') != ident:
            raise SystemExit(f'{container}: {rec["image"]} does not name the locked image {ident[:12]}; run the images '
                             'step again. Nothing was installed.')
        return 'present'
    if public_only and LOCK['images'][ident]['private_material']:
        return 'not-in-this-build'
    raise SystemExit(f'{container}: the locked image {ident[:12]} is not loaded; run the images step first. Nothing was '
                     'installed.')


def pinned_unit_problem(text, container):
    """Why a rendered Quadlet does not run the locked image of container with Pull=never, or None."""
    names = re.findall(r'^ContainerName=(.+)$', text, re.M)
    images = re.findall(r'^Image=(.+)$', text, re.M)
    pulls = re.findall(r'^Pull=(.+)$', text, re.M)
    if names != [container] or images != [LOCK['containers'][container]['image']] or pulls != ['never']:
        return (f'{container}: the unit must name ContainerName={container}, Image={LOCK["containers"][container]["image"]} '
                f'and Pull=never exactly once (found {names}, {images}, {pulls})')
    return None


def account_gate_dropin(unit):
    """The account gate drop-in of a gated user unit: the file and the text seal.py writes for it."""
    gate = ACCOUNT_GATES[unit]
    return USER_UNITS / (unit + '.d') / imagelib.ACCOUNT_DROPIN, imagelib.account_gate_text('user', gate)


def install_gated_unit(filename, text, unit):
    """Install an account-gated Quadlet without starting it: its account gate goes in first, so no start (a boot,
    default.target, a daemon-reload) ever sees the unit without the gate. A device starts it once it has its own
    account and creates the gate's .ready marker (first-boot-plan.json account_gated)."""
    dropin, gate_text = account_gate_dropin(unit)
    dropin.parent.mkdir(parents=True, exist_ok=True)
    dropin.write_text(gate_text)
    dropin.chmod(0o644)
    QDIR.mkdir(parents=True, exist_ok=True)
    (QDIR / filename).write_text(text)
    (QDIR / filename).chmod(0o644)
    run(['systemctl', '--user', 'daemon-reload'])


def run_component_installer(name, args, log, env=None):
    """A package's own installer, non-interactively, into the component's private log."""
    result = subprocess.run(['bash', *[str(a) for a in args]], stdout=log, stderr=subprocess.STDOUT, umask=0o022,
                            env=env)
    if result.returncode:
        raise SystemExit(f'component {name} failed (exit {result.returncode}); inspect the private log: '
                         f'{STATE / ("component-" + name + ".log")}. Resume after correcting the cause.')


def component_mcp_edge(log, public_only=False):
    """woow-mcp-edge with its own installer (--yes: the example settings, no second door, one shared hostname).

    Its nginx.conf holds no token: the path tokens are each MCP product's own (issued by the product at its first
    start on the device; first-boot.py mcp-edge-tokens checks them). seal.py removes the rendered nginx.conf and
    the settings file, and first boot runs this step again."""
    component_image('woow-mcp-edge', public_only)
    repo = SOURCES / COMPONENTS['mcp-edge']['repo']
    problem = pinned_unit_problem((repo / 'quadlet/woow-mcp-edge.container').read_text(), 'woow-mcp-edge')
    if problem:
        raise SystemExit(problem + '; run the images step first. Nothing was installed.')
    run_component_installer('mcp-edge', [repo / 'scripts/install.sh', '--yes'], log)
    return {'state': 'running', 'containers': ['woow-mcp-edge']}


def component_hc_watchdog(log, public_only=False):
    """podman-hc-watchdog with its own installer: the program, the timer and the path unit, both enabled and
    started (never account-gated: seal-manifest.json first_boot_gate never_gate_user_units)."""
    repo = SOURCES / COMPONENTS['hc-watchdog']['repo']
    run_component_installer('hc-watchdog', [repo / 'scripts/install.sh', '--yes'], log)
    return {'state': 'enabled', 'units': list(COMPONENTS['hc-watchdog']['units'])}


def component_headscale_ngrok(log, public_only=False):
    """headscale-ngrok, installed account-gated.

    The Headscale installer renders this optional unit only when ngrok is enabled and the device's own ngrok token
    is a Podman secret, and then starts it: an image has neither. So the package's own template is rendered with
    the package's own renderer (render-headscale-ngrok.sh: quadlet-lib ql_render and render_args) from the
    device's Headscale settings (the example settings where Headscale is not installed), pinned like every unit
    (patch_images) and installed behind its account gate, never started. A device that gets its own account stores
    the token (scripts/set-ngrok-token.sh), enables ngrok in its settings, creates the gate's .ready marker and runs
    the Headscale installer, which then renders this unit for its domain and starts it."""
    image = component_image('headscale-ngrok', public_only)
    repo = SOURCES / COMPONENTS['headscale-ngrok']['repo']
    settings = Path.home() / '.config/headscale/headscale.env'
    if not settings.is_file():
        settings = repo / 'config/headscale.env.example'
    STATE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='headscale-ngrok-', dir=STATE) as temp:
        run_component_installer('headscale-ngrok', [HEADSCALE_NGROK_RENDER, repo, settings, temp], log)
        text = (Path(temp) / 'out/headscale-ngrok.container').read_text()
    problem = pinned_unit_problem(text, 'headscale-ngrok')
    if problem:
        raise SystemExit(problem + '; run the images step first. Nothing was installed.')
    install_gated_unit('headscale-ngrok.container', text, 'headscale-ngrok.service')
    return {'state': 'account-gated', 'units': ['headscale-ngrok.service'],
            'gates': [ACCOUNT_GATES['headscale-ngrok.service']['id']], 'image': image}


def component_apporo_ingress(log, public_only=False):
    """The Apporo ingress: its tunnel connector installed account-gated; the Apporo PWA stays per device.

    The connector is the reviewed overlay (the reference machine's unit has no upstream template): cloudflared of
    the locked woow-cf-tunnel image, reading the device's own tunnel token from ~/.config/apporo-cockpit-tunnel/token,
    which the image never carries. The Apporo PWA (apporo-cockpit-pwa) needs this device's own public origin and Pi
    entrance, so each device installs it with distribution/installer/parallel-ingress.py; its image is already in
    the image (the same one as woow-cockpit-pwa)."""
    image = component_image('apporo-cockpit-tunnel', public_only)
    text = APPORO_TUNNEL_UNIT.read_text()
    if re.findall(r'^Image=(.+)$', text, re.M) != ['@@IMAGE@@']:
        raise SystemExit(f'{APPORO_TUNNEL_UNIT.name}: the overlay must carry Image=@@IMAGE@@ once. Nothing was installed.')
    text = text.replace('Image=@@IMAGE@@', 'Image=' + LOCK['containers']['apporo-cockpit-tunnel']['image'])
    problem = pinned_unit_problem(text, 'apporo-cockpit-tunnel')
    if problem:
        raise SystemExit(problem + '. Nothing was installed.')
    APPORO_TUNNEL_DIR.mkdir(parents=True, exist_ok=True)
    APPORO_TUNNEL_DIR.chmod(0o700)
    install_gated_unit('apporo-cockpit-tunnel.container', text, 'apporo-cockpit-tunnel.service')
    return {'state': 'account-gated', 'units': ['apporo-cockpit-tunnel.service'],
            'gates': [ACCOUNT_GATES['apporo-cockpit-tunnel.service']['id']], 'image': image,
            'per_device': list(COMPONENTS['apporo-ingress']['per_device'])}


def patch_woowtechbot(repo):
    """The installer overlay for an image build (WTB_PULL_BASE_OVERLAY); a source it does not fit stops the step."""
    script = Path(repo) / 'scripts/install.sh'
    text = script.read_text()
    if WTB_PULL_BASE_OVERLAY in text:
        return False
    if text.count(WTB_PULL_BASE) != 1:
        raise SystemExit('woowtechbot: scripts/install.sh of the pinned source has no single base-image step; the '
                         'overlay does not fit. Nothing was installed.')
    script.write_text(text.replace(WTB_PULL_BASE, WTB_PULL_BASE_OVERLAY, 1))
    return True


def woowtechbot_receipt(repo, ident):
    """The installer's receipt for the locked image (its own format, wtb_record_verified_image): written only after
    component_image checked the content ID against the lock. install.sh still runs its Antigravity probe."""
    repo = Path(repo)
    base = re.findall(r'^WTB_BASE_IMAGE=(sha256:[0-9a-f]{64})$', (repo / 'scripts/common.sh').read_text(), re.M)
    version = (repo / 'VERSION').read_text().strip()
    if len(base) != 1 or not re.fullmatch(r'[0-9A-Za-z.+-]+', version) or not re.fullmatch('[0-9a-f]{64}', ident):
        raise SystemExit('woowtechbot: the pinned source does not name its base image and version; nothing was installed.')
    folder = Path.home() / '.local/state/woow-quadlet/woowtechbot/verified-images'
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    receipt = folder / ident
    receipt.write_text('\n'.join((WTB_RECEIPT_HEADER, ident, version, base[0])) + '\n')
    receipt.chmod(0o600)
    return receipt


def component_woowtechbot(log, public_only=False):
    """woowtechbot and its Cockpit page, only when the authorized materials include its image (images leaves it out
    otherwise). INTERNAL-ONLY: the image contains the Google Antigravity runtime (provenance.json internal_only)."""
    ident = LOCK['containers']['woowtechbot']['image_id']
    if not image_exists(ident):
        return {'state': 'not-in-materials', 'internal_only': False}
    component_image('woowtechbot')
    repo = SOURCES / COMPONENTS['woowtechbot']['repo']
    patch_woowtechbot(repo)
    woowtechbot_receipt(repo, ident)
    run_component_installer('woowtechbot', [repo / 'scripts/install.sh', '--accept-defaults'], log)
    # the Cockpit page for this host's administrators; its root helper runs podman as the service account
    page = subprocess.run(['sudo', 'bash', str(repo / 'scripts/cockpit-page.sh'), 'install', '--owner',
                           output(['id', '-un'])], stdout=log, stderr=subprocess.STDOUT, umask=0o022)
    if page.returncode:
        raise SystemExit(f'component woowtechbot: the Cockpit page failed (exit {page.returncode}); inspect the private '
                         f'log: {STATE / "component-woowtechbot.log"}.')
    return {'state': 'running', 'containers': ['woowtechbot'], 'internal_only': True}


COMPONENT_INSTALLERS = {'mcp-edge': component_mcp_edge, 'hc-watchdog': component_hc_watchdog,
                        'headscale-ngrok': component_headscale_ngrok, 'apporo-ingress': component_apporo_ingress,
                        'woowtechbot': component_woowtechbot}


def components_record(path=None):
    """What the components step installed ({} before it ran)."""
    path = STATE / COMPONENTS_RECORD if path is None else Path(path)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (ValueError, OSError):
        data = {}
    return data if isinstance(data, dict) else {}


def lock_components(lock=None):
    """The build components the lock pins (its repository and containers); verify checks only these."""
    lock = LOCK if lock is None else lock
    return [name for name, spec in COMPONENTS.items() if spec['repo'] in lock.get('sources', {}) and
            all(c in lock.get('containers', {}) for c in (*spec['containers'], *spec.get('per_device', ())))]


def install_components(selected=None, public_only=False):
    """apply step components (golden-image build-plan steps component-*): each selected component, default all."""
    patch_images()  # every unit of the locked sources runs its locked image with Pull=never (idempotent)
    record = components_record()
    for name in selected or list(COMPONENTS):
        print('Installing component ' + name, flush=True)
        with (STATE / f'component-{name}.log').open('a') as log:
            state = COMPONENT_INSTALLERS[name](log, public_only)
        record[name] = state
        save_json(STATE / COMPONENTS_RECORD, record)
        mark = ' (INTERNAL-ONLY)' if state.get('internal_only') else ''
        print(f'component {name}: {state["state"]}{mark}', flush=True)
    return record


def pi_entrance(path=None):
    """This device's Pi entrance for Cockpit's deploy.py, or None when it has none.

    {"mode": "cloudflare", "cockpit_origin": "https://console.example.com"}, or
    {"mode": "vpn", "cockpit_origin": ..., "vpn_origin": "https://device.example.ts.net",
    "tailnet_label": optional}. deploy.py checks both origins again before it writes anything.
    """
    path = PI_ENTRANCE if path is None else Path(path)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        data = None if path.is_symlink() else json.loads(path.read_text())
    except ValueError:
        data = None
    mode = data.get('mode') if isinstance(data, dict) else None
    # a mode that is not a string (a list, for example) is refused like an unknown one, never looked up
    keys = PI_ENTRANCE_KEYS.get(mode) if isinstance(mode, str) else None
    origins = [data.get(k) for k in ('cockpit_origin', 'vpn_origin') if k in data] if keys else []
    if (keys is None or not set(data) <= keys or 'cockpit_origin' not in data
            or (data['mode'] == 'vpn' and 'vpn_origin' not in data)
            or not all(isinstance(o, str) and re.fullmatch(r'https://[a-z0-9.-]+', o) for o in origins)
            or not isinstance(data.get('tailnet_label', ''), str)):
        raise SystemExit(f'{path.name} is not a valid Pi entrance: mode cloudflare (cockpit_origin) or vpn '
                         '(cockpit_origin, vpn_origin, optional tailnet_label), HTTPS origins only. Nothing was changed.')
    return data

def deploy_args(entrance):
    """deploy.py arguments for this device's entrance (without --apply or --output)."""
    args = ['--mode', entrance['mode'], '--cockpit-origin', entrance['cockpit_origin']]
    if entrance['mode'] == 'vpn':
        args += ['--vpn-origin', entrance['vpn_origin']]
        if entrance.get('tailnet_label'):
            args += ['--tailnet-label', entrance['tailnet_label']]
    return args

def deployed_pi_mode(state=None):
    """The mode deploy.py installed on this device, or None when it never installed one."""
    state = PI_MODE_STATE if state is None else Path(state)
    if not state.is_file():
        return None
    try:
        mode = json.loads(state.read_text()).get('mode')
    except (ValueError, AttributeError):
        mode = None
    if state.is_symlink() or not isinstance(mode, str) or mode not in PI_ENTRANCE_KEYS:
        raise SystemExit(f'{state} is not a Pi entrance state that deploy.py writes; nothing was changed.')
    return mode

def installed_pwa_mode(receipt):
    """The Pi mode of the installed PWA from its receipt (pwa-gateway/install.sh), or None when it has none."""
    if not receipt.exists() and not receipt.is_symlink():
        return None
    try:
        mode = None if receipt.is_symlink() else json.loads(receipt.read_text()).get('mode')
    except (ValueError, AttributeError, OSError):
        mode = None
    if not isinstance(mode, str) or mode not in PI_ENTRANCE_KEYS:
        raise SystemExit(f'{receipt} is not a PWA receipt that pwa-gateway/install.sh writes (mode cloudflare or vpn). '
                         'Move it away and rerun to install the PWA again in vpn mode. Nothing was changed.')
    return mode

def pwa_mode(entrance, deployed, receipt=None):
    """The PWA must be installed in the Pi mode of the device; vpn (no Pi upstream) when it has none yet."""
    if entrance and deployed and entrance['mode'] != deployed:
        raise SystemExit(f'This device has the Pi entrance in {deployed} mode and pi-entrance.json asks for '
                         f'{entrance["mode"]}. Retire the old entrance first (Cockpit pi-web-integration README, '
                         'mode migration). Nothing was changed.')
    if deployed and not entrance:
        raise SystemExit(f'This device has a {deployed} Pi entrance but no {PI_ENTRANCE.name}; write it again with '
                         'the same mode and origins, then rerun. Nothing was changed.')
    if entrance:
        return entrance['mode']  # the device's choice wins over an installed PWA
    receipt = PWA_DIR / 'pi-web-mode.json' if receipt is None else Path(receipt)
    return installed_pwa_mode(receipt) or 'vpn'

def public_node_problem(node=Path('/usr/bin/node')):
    """deploy.py runs the public gateway with /usr/bin/node and refuses anything older than Node.js 20."""
    try:
        found = subprocess.run([str(node), '--version'], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        found = ''
    major = re.fullmatch(r'v(\d+)\.\d+\.\d+', found)
    if major and int(major[1]) >= 20:
        return None
    release = (f'nodejs {VENDOR_NODEJS["version"]} from provenance.json vendor_packages (golden-image build step '
               'vendor-nodejs)') if VENDOR_NODEJS else 'a newer nodejs package'
    return (f'The cloudflare Pi entrance runs its gateway with {node}, which must be Node.js 20 or later (found '
            f'{found or "none"}; Ubuntu 24.04 ships 18). Install {release} first. Nothing was changed.')

def pi_vpn_proxy_files(unit=None, config=None):
    """sha256 of the VPN proxy's user Quadlet and of the vpn-nginx.conf it mounts (None for a missing file)."""
    paths = (QDIR / (PI_VPN_PROXY + '.container') if unit is None else Path(unit),
             PI_VPN_NGINX if config is None else Path(config))
    return tuple(digest(path) if path.is_file() else None for path in paths)

def install_pi_vpn_proxy(source=None, before=None):
    """deploy.py's VPN proxy Quadlet, run on the image the lock already has for the PWA (by ID, no pull).

    before: pi_vpn_proxy_files() taken before deploy.py ran. The proxy is restarted only when its unit or
    vpn-nginx.conf changed since then (None: treated as changed); otherwise a running proxy is left alone."""
    source = PI_VPN_PROXY_SOURCE if source is None else Path(source)
    text = source.read_text()
    pwa = LOCK['containers']['woow-cockpit-pwa']
    images = re.findall(r'^Image=(.+)$', text, re.M)
    if (re.findall(r'^ContainerName=(.+)$', text, re.M) != [PI_VPN_PROXY] or len(images) != 1
            or images[0] not in LOCK['images'][pwa['image_id']]['tags']):
        raise SystemExit('The Pi VPN proxy is not the reviewed container on the locked PWA image; not installed.')
    text = re.sub(r'^Pull=.*\n?', '', text, flags=re.M)
    text = re.sub(r'^Image=.*$', 'Image=' + pwa['image'] + '\nPull=never', text, flags=re.M)
    QDIR.mkdir(parents=True, exist_ok=True)
    (QDIR / (PI_VPN_PROXY + '.container')).write_text(text)
    run(['systemctl', '--user', 'daemon-reload'])
    # A running proxy keeps the unit and the nginx file it started with (deploy.py replaces vpn-nginx.conf, which
    # the container mounts): after a change (new origins, a new image) it is restarted, which also starts a stopped
    # one. Without a change, start leaves a running proxy alone and starts a stopped one. On a golden-image device
    # the unit waits for its account marker (first-boot-plan.json, piweb-vpn).
    changed = before is None or pi_vpn_proxy_files() != tuple(before)
    run(['systemctl', '--user', 'restart' if changed else 'start', PI_VPN_PROXY + '.service'])

def cockpit(address, selection=None, presentation_only=False):
    branded = selection is not None and selection['mode'] in ('production', 'development')
    repo = brands.prepare_source(STATE, selection) if branded else SOURCES / 'Woow_cockpit'
    brand = selection['brand'] if branded else 'woowtech'
    brand_args = ['--brand', brand] if branded else []
    env = os.environ.copy()
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['BRAND'] = brand
    # Decided before anything changes: the PWA and the Pi entrance must agree on one mode.
    entrance = pi_entrance()
    mode = pwa_mode(entrance, deployed_pi_mode())
    if entrance and entrance['mode'] == 'cloudflare' and public_node_problem():
        raise SystemExit(public_node_problem())
    if branded:
        # Probe the agreed interface before touching the installed management UI.
        help_text = output(['python3', '-B', repo / 'scripts/manage.py', 'install', '--help'])
        if '--brand' not in help_text:
            raise ValueError('Pinned Cockpit source does not implement install --brand')
        # The separate brand source must retain the same PWA image as the lock.
        pwa_unit = repo / 'pwa-gateway/woow-cockpit-pwa.container'
        text = pwa_unit.read_text()
        if re.findall(r'^ContainerName=(.+)$', text, re.M) != ['woow-cockpit-pwa'] or len(re.findall(r'^Image=', text, re.M)) != 1:
            raise ValueError('Unexpected Cockpit PWA runtime identity')
        text = re.sub(r'^Pull=.*\n?', '', text, flags=re.M)
        text = re.sub(r'^Image=.*$', 'Image=' + LOCK['containers']['woow-cockpit-pwa']['image'] + '\nPull=never', text, flags=re.M)
        pwa_unit.write_text(text)
    run(['python3', ROOT / 'installer/patch-cockpit-held-packages.py', repo])
    run(['python3', ROOT / 'installer/patch-cockpit-backup-navigation.py', repo])
    if branded:
        save_json(STATE / 'brand.json', brands.receipt_for(selection, repo, 'installing'))
    owners = [] if presentation_only else ['--service-owner', output(['id', '-un'])]
    run(['sudo', 'env', 'PYTHONDONTWRITEBYTECODE=1', 'python3', repo / 'scripts/manage.py', 'install', *brand_args, *owners], env=env)
    # Fresh-host policy chosen by the product owner: HTTP on LAN; HTTPS belongs at an external tunnel.
    conf = '[WebService]\nAllowUnencrypted=true\nLoginTo=false\n\n[Session]\nIdleTimeout=0\n'
    if not presentation_only:
        run(['sudo', 'install', '-d', '-m', '755', '/etc/cockpit'])
        run(['sudo', 'tee', '/etc/cockpit/cockpit.conf'], input=conf.encode(), stdout=subprocess.DEVNULL)
        run(['sudo', 'systemctl', 'enable', '--now', 'cockpit.socket'])
    run(['sudo', 'env', 'PYTHONDONTWRITEBYTECODE=1', 'python3', repo / 'scripts/manage.py', 'verify'], env=env)
    run(['bash', repo / 'pwa-gateway/install.sh', '--pi-web-mode', mode], env=env)
    if entrance:
        # the proxy's unit and nginx file as they are before deploy.py: it is restarted only when either changes
        proxy_before = pi_vpn_proxy_files() if entrance['mode'] == 'vpn' else None
        # deploy.py renders every file from the pinned templates, the brand and this device's origins
        # (also on a brand change), and refuses before writing while another mode or a legacy unit is active.
        run(['sudo', 'env', 'PYTHONDONTWRITEBYTECODE=1', 'BRAND=' + brand, 'bash', repo / 'pi-web-integration/install.sh',
             *deploy_args(entrance), '--pwa-config', PWA_DIR / 'nginx.conf', '--apply'], env=env)
        if entrance['mode'] == 'vpn':
            install_pi_vpn_proxy(before=proxy_before)
    else:
        print(f'No Pi entrance configured for this device ({PI_ENTRANCE.name}); Cockpit shows no Pi page until one '
              'is set up (cloudflare or vpn).', flush=True)
    if branded:
        verify_presentation(repo, selection)
        save_json(STATE / 'brand.json', brands.receipt_for(selection, repo, 'applied'))


def verify_presentation(repo, selection, system_root=Path('/'), home=None, entrance=None, deployed=None):
    """Check the installed brand, the PWA and the Pi entrance against what the pinned sources render."""
    home = Path.home() if home is None else home
    entrance = pi_entrance() if entrance is None else entrance
    deployed = deployed_pi_mode(system_root / str(PI_MODE_STATE).lstrip('/')) if deployed is None else deployed
    marker = system_root / 'etc/cockpit/branding/brand.json'
    if marker.is_symlink() or json.loads(marker.read_text()).get('id') != selection['brand']:
        raise ValueError('Installed Cockpit brand profile mismatch')
    if digest(QDIR / 'woow-cockpit-pwa.container') != digest(repo / 'pwa-gateway/woow-cockpit-pwa.container'):
        raise ValueError('Cockpit PWA Quadlet differs from its locked source')
    pwa = home / '.local/share/woowtech-cockpit-pwa'
    receipt = json.loads((pwa / 'pi-web-mode.json').read_text()) if (pwa / 'pi-web-mode.json').is_file() else {}
    mode = receipt.get('mode') if isinstance(receipt, dict) else None
    if mode not in ('cloudflare', 'vpn') or (deployed and mode != deployed) or (entrance and mode != entrance['mode']):
        raise ValueError('Installed Cockpit PWA has no receipt for the Pi mode of this device')
    with tempfile.TemporaryDirectory(prefix='brand-check-', dir=STATE) as temp:
        expected = Path(temp) / 'pwa'
        proc = subprocess.run(['python3', '-B', str(repo / 'pwa-gateway/render.py'), '--brand', selection['brand'],
                               '--pi-web-mode', mode, '--output', str(expected)], capture_output=True)
        if proc.returncode:
            raise ValueError('Pinned Cockpit PWA renderer failed verification')
        for relative in ('nginx.conf', 'assets/manifest.webmanifest', 'assets/icon-192.png', 'assets/icon-512.png'):
            installed = pwa / relative
            if installed.is_symlink() or digest(installed) != digest(expected / relative):
                raise ValueError('Installed Cockpit PWA presentation drift: ' + relative)
        if not entrance and not deployed:
            return
        if not entrance or deployed != entrance['mode']:
            raise ValueError('The Pi entrance of this device is configured but not deployed in that mode')
        rendered = Path(temp) / 'pi'
        proc = subprocess.run(['python3', '-B', str(repo / 'pi-web-integration/deploy.py'), *deploy_args(entrance),
                               '--output', str(rendered)], capture_output=True,
                              env={**os.environ, 'BRAND': selection['brand'], 'PYTHONDONTWRITEBYTECODE': '1'})
        files = sorted(p for p in rendered.rglob('*') if p.is_file()) if proc.returncode == 0 else []
        if not files:
            raise ValueError('Pinned Cockpit Pi entrance renderer failed verification')
        for path in files:
            installed = system_root / path.relative_to(rendered)
            if installed.is_symlink() or not installed.is_file() or digest(installed) != digest(path):
                raise ValueError('Installed Pi entrance differs from the pinned Cockpit: /' + str(path.relative_to(rendered)))


def native_expectations(pins, pins_override=None, lock=None):
    """Expected native versions: the installer's pins (lib/pins.sh), except the CLIs this release overrides."""
    pins_override = NATIVE_CLIS if pins_override is None else pins_override
    lock = LOCK if lock is None else lock
    expected = {'pi': lock['native_pi_version']}
    for name, pin in (('node', 'NODE'), ('claude', 'CLAUDE'), ('codex', 'CODEX')):
        if name in pins_override:
            expected[name] = pins_override[name]['version']
        else:
            expected[name] = re.search('^PIN_' + pin + r'_VERSION=([0-9.]+)', pins, re.M)[1]
    return expected


def unit_active(unit, user=False):
    query = subprocess.run(['systemctl', *(['--user'] if user else []), 'is-active', unit], capture_output=True, text=True)
    return query.returncode == 0 and query.stdout.strip() == 'active'


def pi_entrance_status():
    """The Pi entrance this device chose and runs; a device without one passes with nothing to check."""
    try:
        entrance = pi_entrance()
        deployed = deployed_pi_mode()
    except (SystemExit, ValueError, OSError, TypeError) as error:
        return {'passed': False, 'error': str(error)}
    status = {'configured': entrance['mode'] if entrance else None, 'deployed': deployed,
              'legacy_units_active': [unit for unit in LEGACY_PI_UNITS if unit_active(unit)]}
    if entrance is None and deployed is None:
        status['passed'] = not status['legacy_units_active']
        status['detail'] = 'no Pi entrance configured for this device'
        return status
    unit, user = (PI_PUBLIC_UNIT, False) if deployed == 'cloudflare' else (PI_VPN_PROXY + '.service', True)
    status['unit'] = unit
    status['active'] = deployed is not None and unit_active(unit, user)
    status['passed'] = (entrance is not None and deployed == entrance['mode'] and status['active']
                        and not status['legacy_units_active'])
    return status


def verify_brand(selection=None):
    """Keep development validation distinct from release acceptance."""
    try:
        installed, repo = brands.verify_receipt(STATE, RELEASE, ROOT / 'releases' / RELEASE / 'lock.json')
        if installed is None:
            if selection and (selection['brand'] != 'woowtech' or selection['mode'] in ('production', 'development')):
                raise ValueError('Requested brand has not been installed')
            if Path('/etc/cockpit/branding/brand.json').exists():
                raise ValueError('Installed brand profile has no distribution receipt')
            return {'brand': 'woowtech', 'mode': 'legacy', 'passed': True, 'release_eligible': True}
        if selection and (installed['brand'] != selection['brand'] or
                          (selection['mode'] in ('production', 'development') and
                           any(installed[k] != selection[k] for k in ('mode', 'commit', 'tree', 'material_lock_sha256')))):
            raise ValueError('Installed branding differs from the requested material')
        # Cockpit verifies its managed-file journal, including renderer output.
        checked = subprocess.run(['sudo', 'env', 'PYTHONDONTWRITEBYTECODE=1', 'python3',
                                  str(repo / 'scripts/manage.py'), 'verify'], capture_output=True, text=True)
        if checked.returncode:
            raise ValueError('Cockpit managed-file verification failed')
        verify_presentation(repo, installed)
        return {'brand': installed['brand'], 'mode': installed['mode'], 'passed': True,
                'commit': installed['commit'], 'tree': installed['tree'],
                'release_eligible': installed['mode'] == 'production'}
    except (ValueError, OSError, KeyError, TypeError) as error:
        # No subprocess stdout, config, or credentials enter the public report.
        return {'passed': False, 'release_eligible': False, 'error': str(error)}

# What verify accepts for a lock container that is not running, besides 'running and healthy': each is a state the
# components step records and reports plainly, never a failure.
ACCEPTED_ABSENCE = ('account-gated', 'per-device', 'not-in-materials')


def gate_marker(unit):
    """The .ready marker of a gated user unit (first-boot-plan.json account_gated)."""
    return ACCOUNT_MARKERS / (ACCOUNT_GATES[unit]['id'] + '.ready')


def device_ci_scope(path=None):
    """The CI scope of the image this device was made from (image.json ci_scope: build.py --ci-scope, throwaway CI
    virtual machines only), or None: a shippable image, or a device installed by apply."""
    path = IMAGE_BUILD_FILES[1] if path is None else Path(path)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (ValueError, OSError):
        data = {}
    scope = data.get('ci_scope') if isinstance(data, dict) else None
    return scope if isinstance(scope, str) and scope else None


def image_left_out(state):
    """Why a component installed without its locked image is not acceptable here, or None.

    components records image 'not-in-this-build' only with --public-images-only, which build.py passes to CI-scoped
    builds: a device of a CI-scoped image accepts it (named, never asked for); any other device fails it."""
    if (state or {}).get('image') != 'not-in-this-build' or device_ci_scope() is not None:
        return None
    return ('installed without its locked image (--public-images-only is for CI-scoped images only): load the image '
            'with the images step and run the components step again')


def component_absence(container, record=None):
    """Why a lock container of a build component is not running, when that is its expected state; else None.

    account-gated: its unit waits for the device's own account (no .ready marker yet); per-device: each device
    installs it itself; not-in-materials: the internal-only image was not in the authorized materials."""
    record = components_record() if record is None else record
    for name, spec in COMPONENTS.items():
        state = record.get(name) if isinstance(record.get(name), dict) else {}
        if container in spec['containers'] and spec.get('gated') and state.get('state') == 'account-gated':
            unit = spec['gated'][spec['containers'].index(container)]
            left_out = image_left_out(state)
            if left_out:
                return {'status': 'image-not-in-this-build', 'unit': unit, 'detail': left_out}
            if not gate_marker(unit).exists():
                return {'status': 'account-gated', 'unit': unit, 'gate': ACCOUNT_GATES[unit]['id'],
                        'detail': f"waits for {ACCOUNT_GATES[unit]['account']}: create {gate_marker(unit).name} "
                                  'after configuring it, then start the unit' +
                                  ('; its locked image is private material, not in this CI-scoped image'
                                   if state.get('image') == 'not-in-this-build' else '')}
        if container in spec.get('per_device', ()) and name in record:
            return {'status': 'per-device', 'detail': 'each device installs it itself (parallel-ingress.py) once it has '
                                                      'its own Apporo public origin and Pi entrance'}
        if container in spec['containers'] and spec.get('optional') and state.get('state') == 'not-in-materials':
            return {'status': 'not-in-materials', 'detail': 'internal-only image not in the authorized materials of '
                                                            'this install; the component was left out'}
    return None


def container_passes(c):
    """A lock container passes when it runs its locked image and is not unhealthy or starting, or when its absence
    is an accepted component state (ACCEPTED_ABSENCE)."""
    if c.get('status') in ACCEPTED_ABSENCE:
        return True
    return bool(c.get('running') and c.get('image_matches') and c.get('health') not in ('unhealthy', 'starting'))


def components_status(record=None):
    """verify's components entry: what each build component's step recorded, and the watchdog's units active.

    A component the step never installed fails (apply installs every one; a golden image runs the steps); a
    component left out because its internal-only image was not in the materials passes and says so. A component
    installed without its locked image (--public-images-only) fails unless the device's image is CI-scoped."""
    record = components_record() if record is None else record
    status = {}
    for name in lock_components():
        spec = COMPONENTS[name]
        state = record.get(name) if isinstance(record.get(name), dict) else None
        entry = {'state': state.get('state') if state else 'not-installed',
                 'internal_only': bool(state and state.get('internal_only'))}
        if spec.get('units'):
            entry['units'] = {unit: unit_active(unit, user=True) for unit in spec['units']}
        left_out = image_left_out(state)
        if left_out:
            entry['problem'] = left_out
        elif (state or {}).get('image') == 'not-in-this-build':
            # named in the output, never silent: the CI scope installed it without its private image on purpose
            entry['image'] = ('not-in-this-build: installed with --public-images-only (CI scope '
                              f'{device_ci_scope()}); its locked image is private material, not in this image')
        entry['passed'] = state is not None and all(entry.get('units', {}).values()) and not left_out
        status[name] = entry
    return {'components': status, 'passed': all(e['passed'] for e in status.values()),
            'internal_only': sorted(n for n, e in status.items() if e['internal_only'])}


def verify(selection=None, allow_development=False):
    result = {'release': RELEASE, 'containers': {}, 'external_authorizations_pending': LOCK['external_authorizations']}
    result['sources'] = {}
    for _repo, expected, checkout in source_trees():
        actual = subprocess.run(['git', '-C', checkout, 'rev-parse', 'HEAD'], capture_output=True, text=True)
        overlays = subprocess.run(['git', '-C', checkout, 'diff', '--name-only'], capture_output=True, text=True)
        result['sources'][checkout.name] = {'commit_matches': actual.returncode == 0 and actual.stdout.strip() == expected, 'local_overlays': overlays.stdout.splitlines()}
    result['native_versions'] = {}
    native_root = Path.home() / '.local/share/pi-agent'
    expectations = native_expectations((SOURCES / 'Woow_native_os_pi_agent/lib/pins.sh').read_text())
    for name, executable in [('node', native_root / 'node/bin/node'), ('claude', native_root / 'bin/claude'), ('codex', native_root / 'bin/codex'), ('pi', native_root / 'bin/pi')]:
        expected = expectations[name]
        try:
            query = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=30)
            match = re.search(r'\d+\.\d+\.\d+', query.stdout)
            result['native_versions'][name] = {'version': match[0] if match else None, 'matches': query.returncode == 0 and bool(match) and match[0] == expected}
        except (OSError, subprocess.TimeoutExpired):
            result['native_versions'][name] = {'matches': False}
    overlay = STATE / 'native-startup-overlay.json'
    plugin_installer = native_root / 'plugins/pi-omnigent-plugin/src/installer.mjs'
    overlay_record = json.loads(overlay.read_text()) if overlay.is_file() else {}
    result['native_startup_overlay_matches'] = plugin_installer.is_file() and overlay_record.get('probe_timeout_ms') == 30000 and overlay_record.get('installed_sha256') == digest(plugin_installer)
    result['platform_packages'], platform_held = platform_status()
    # The release's vendor packages (vendor_packages: its Node.js). Required on an image build (build-plan step
    # vendor-nodejs installs it, and apply's vendor step installs a later release's pin there): missing or another
    # version fails. Only reported after a direct apply: such a machine keeps Ubuntu's nodejs 18 and still passes;
    # only a cloudflare Pi entrance needs Node.js 20, and cockpit refuses that entrance before any change
    # (public_node_problem).
    image_build = image_build_file()
    result['image_build'] = str(image_build) if image_build else None
    result['vendor_packages'] = vendor_status(image_build)
    policy = Path('/etc/needrestart/conf.d/woow-release.conf')
    result['maintenance'] = {
        'release_packages_held': platform_held,
        'backup_restart_policy_matches': policy.is_file() and digest(policy) == digest(ROOT / 'overlays/needrestart-woow-release.conf'),
    }
    stop_budget = subprocess.run(['systemctl', 'show', f'user@{os.getuid()}.service', '-p', 'TimeoutStopUSec', '--value'], capture_output=True, text=True)
    result['maintenance']['user_manager_stop_budget_matches'] = stop_budget.returncode == 0 and stop_budget.stdout.strip() in ('3min', '180s')
    result['native_units'] = {}
    for unit, user in [('pi-web.service', True), ('woow-native-connection.service', True), ('hermes-provision.service', True), ('cockpit.socket', False)]:
        result['native_units'][unit] = unit_active(unit, user)
    result['pi_entrance'] = pi_entrance_status()
    # A single read avoids one Podman startup/lock cycle per container under cold-boot load.
    # Podman may still return records for existing names when another is absent.
    proc = subprocess.run(['podman', 'inspect', *LOCK['containers']], capture_output=True, text=True)
    try:
        inspected = {c['Name'].lstrip('/'): c for c in json.loads(proc.stdout)}
    except (ValueError, TypeError, KeyError):
        inspected = {}
    for name, rec in LOCK['containers'].items():
        c = inspected.get(name)
        if c is None:
            result['containers'][name] = component_absence(name) or {'status': 'missing'}
            continue
        result['containers'][name] = {'running': c['State']['Running'], 'image_matches': c['Image'].removeprefix('sha256:') == rec['image_id'], 'health': c['State'].get('Health', {}).get('Status', 'not-declared')}
        absence = None if c['State']['Running'] else component_absence(name)
        if absence and absence['status'] == 'account-gated':
            # a gated container that an earlier start left stopped: still waiting for its account
            result['containers'][name].update(absence)
    result['components'] = components_status()
    result['http'] = {}
    for name, url in {'cockpit': 'http://127.0.0.1:9090/ping', 'ha': 'http://127.0.0.1:8123/', 'emqx': 'http://127.0.0.1:18083/', 'n8n': 'http://127.0.0.1:15678/healthz', 'nextcloud': 'http://127.0.0.1:18081/status.php', 'odoo': 'http://127.0.0.1:18080/web/login', 'litellm': 'http://127.0.0.1:4000/health/liveliness', 'pi-web': 'http://127.0.0.1:30141/'}.items():
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                result['http'][name] = response.status
        except Exception as e:
            result['http'][name] = type(e).__name__
    result['passed'] = all(container_passes(c) for c in result['containers'].values()) and all(v == 200 for v in result['http'].values()) and all(p['matches'] for p in result['platform_packages'].values()) and all(result['native_units'].values())
    result['passed'] = result['passed'] and all(s['commit_matches'] for s in result['sources'].values()) and all(v['matches'] for v in result['native_versions'].values())
    result['passed'] = result['passed'] and all(result['maintenance'].values())
    result['passed'] = result['passed'] and result['native_startup_overlay_matches']
    result['passed'] = result['passed'] and result['pi_entrance']['passed']
    result['passed'] = result['passed'] and all(p['matches'] for p in result['vendor_packages'].values() if p['required'])
    result['passed'] = result['passed'] and result['components']['passed']
    result['branding'] = verify_brand(selection)
    result['runtime_passed'] = result['passed'] and result['branding']['passed']
    result['release_eligible'] = result['branding']['release_eligible']
    result['passed'] = result['runtime_passed'] and result['release_eligible']
    save_json(STATE / 'verification.json', result)
    print(json.dumps(result, indent=2))
    return result['runtime_passed'] if allow_development else result['passed']

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['plan', 'brand', *APPLY_STEPS, 'apply'])
    p.add_argument('--materials', type=Path, default=Path('/mnt/materials/images'))
    p.add_argument('--address', help='LAN IPv4 address; detected automatically for a fresh device')
    p.add_argument('--apps', nargs='+', choices=APPS)
    p.add_argument('--components', nargs='+', choices=COMPONENTS,
                   help='images and components: these build components only (default: all)')
    p.add_argument('--public-images-only', action='store_true',
                   help='CI scopes only (build.py --ci-scope): images loads no private image material and '
                        'components installs an account-gated unit whose locked image is private without that '
                        'image; never for a device (verify fails such a component unless image.json names a CI '
                        'scope)')
    p.add_argument('--brand', choices=brands.BRANDS, help='Presentation only; defaults to installed brand, otherwise woowtech')
    p.add_argument('--brand-lock', type=Path, help='Committed material lock inside distribution/brand-materials')
    p.add_argument('--development', action='store_true', help='Allow a local Cockpit commit for plan/brand only; never release eligible')
    p.add_argument('--cockpit-source', type=Path, help='Explicit clean local Git checkout; requires --development')
    p.add_argument('--release', choices=RELEASES, default=RELEASE, help='plan only: render another committed release lock; every other action installs ' + RELEASE)
    args = p.parse_args()
    if (args.development or args.cockpit_source is not None) and args.action not in ('plan', 'brand'):
        p.error('Local development sources are allowed only for plan and brand')
    if args.release != RELEASE and args.action != 'plan':
        p.error('--release is for plan only; this installer installs release ' + RELEASE)
    lock_path = ROOT / 'releases' / args.release / 'lock.json'
    try:
        selection = brands.select(args.brand, args.release, lock_path,
                                  STATE if args.release == RELEASE else STATE.parent / args.release,
                                  args.brand_lock, args.cockpit_source, args.development)
    except (ValueError, OSError, KeyError, TypeError) as error:
        p.error(str(error))
    if args.action == 'plan':
        lock = LOCK if args.release == RELEASE else json.loads(lock_path.read_text())
        print(json.dumps({'release': args.release, 'applications': list(APPS), 'containers': len(lock['containers']), 'new_device': True, 'requires_authorized_materials': True, 'pending_authorizations': lock['external_authorizations'], 'branding': selection}, indent=2))
        return
    if args.action in ('apply', 'cockpit', 'brand') and not selection['ready']:
        p.error(selection['reason'])
    if args.action == 'brand' and not (STATE / 'device.json').is_file():
        p.error('brand requires an existing distribution-managed device; use apply for a new appliance')
    os.umask(0o077)
    args.address = device_address(args.address)
    STATE.mkdir(parents=True, exist_ok=True)
    # Native Pi has no containers/shared image state and may install while images load.
    guard_name = 'native.install.lock' if args.action == 'native' else 'install.lock'
    with (STATE / guard_name).open('w') as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Another installer is still running; wait for it before resuming.')
        preflight()
        if not (STATE / 'device.json').exists():
            import uuid
            save_json(STATE / 'device.json', {'device_id': str(uuid.uuid4()), 'release': RELEASE, 'address': args.address})
        if args.action in ('apply', 'cockpit', 'brand') and selection['mode'] in ('production', 'development'):
            # Validate source provenance before any platform/application changes.
            brands.prepare_source(STATE, selection)
        steps = APPLY_STEPS if args.action == 'apply' else [args.action]
        for step in steps:
            if step == 'vendor': vendor_install()
            elif step == 'platform': platform_install()
            elif step == 'sources': fetch_sources(args.materials); source_modes()
            elif step == 'images':
                import_images(args.materials, args.apps, args.components, args.public_images_only)
                patch_images(); patch_first_boot()
            elif step == 'apps': patch_first_boot(); configure(args.address); install_apps(args.apps or list(APPS))
            elif step == 'office': office(args.address)
            elif step == 'native': native()
            elif step in ('cockpit', 'brand'):
                cockpit(args.address, selection, presentation_only=step == 'brand')
                if step == 'brand' and not verify(selection, allow_development=args.development):
                    raise SystemExit(1)
            elif step == 'mcp': mcp()
            elif step == 'local-links': run(['python3', ROOT / 'installer/local-links.py'])
            elif step == 'backup-catalog': run(['python3', ROOT / 'installer/backup-catalog.py'])
            elif step == 'components': install_components(args.components, args.public_images_only)
            elif step == 'verify' and not verify(selection): raise SystemExit(1)

if __name__ == '__main__':
    main()
