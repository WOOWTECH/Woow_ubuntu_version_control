#!/usr/bin/env python3
"""Make a candidate release lock (schema_version 1) from a reference host. Read-only.

It reads the running containers and their images, the pinned package checkouts
(~/.config/<app>/package-dir, ~/woow-<name>-<sha12>, ~/Woow_* clones), the
platform package versions and the native Pi artifact, and writes a lock with the
same keys as distribution/releases/2026.11.15-rc1/lock.json. The lock never
contains host details (addresses, host or user names, home paths, e-mails),
token-shaped values or private keys, or an entry of the optional local deny list
WOOW_HOST_DENYLIST (comma-separated names of this machine, never written into
the repository); the writer refuses if it would. Everything that could not be
tied to a source and commit with confidence goes to a separate gaps report
instead of the lock.

Nothing on the host is changed: only podman ps/inspect, git rev-parse/status
(without optional locks), dpkg-query and file reads. --online additionally asks
the public GitHub repositories for release tags and the Pi Web asset digest.
"""
import argparse
import getpass
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import urllib.request

_spec = importlib.util.spec_from_file_location('imagelib', Path(__file__).resolve().with_name('imagelib.py'))
lib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lib)

PREVIOUS = lib.DISTRIBUTION / 'releases/2026.11.15-rc1/lock.json'
ORG = 'WOOWTECH'
EXCLUDE = re.compile(r'^(portable-|lab1227-|ha3-|tri-)|(^|-)(test|soak|rollback)(-|$)|immich')
PUBLIC_REGISTRIES = {'docker.io', 'ghcr.io', 'quay.io', 'registry.k8s.io', 'gcr.io', 'mcr.microsoft.com', 'public.ecr.aws'}
LABEL_REPOS = {
    'homeassistant': 'Woow_podman_homeassistant', 'emqx': 'Woow_podman_emqx', 'n8n': 'Woow_podman_n8n',
    'litellm': 'Woow_podman_litellm', 'litellm-gw': 'Woow_podman_litellm', 'hermes': 'Woow_podman_hermes',
    'open-design': 'Woow_podman_opendesign', 'nextcloud': 'Woow_podman_nextcloud', 'odoo18': 'Woow_podman_odoo',
    'headscale': 'Woow_podman_vpn_headscale_package', 'woow-cf-tunnel': 'Woow_cloudflare_tunnel_webgui',
    'woowtechbot': 'Woow_podman_woowtechbot', 'woow-mcp-edge': 'Woow_podman_mcp_edge',
}
NAME_REPOS = [
    (r'-mcp-admin$', 'Woow_podman__mcp_server'), (r'^omnigent-', 'Woow_podman_omnigent_package'),
    (r'^code-server$', 'Woow_podman_code_server_package'), (r'^(woow|apporo)-cockpit-', 'Woow_cockpit'),
    (r'^homeassistant', 'Woow_podman_homeassistant'), (r'^headscale', 'Woow_podman_vpn_headscale_package'),
    (r'^(woow-)?emqx', 'Woow_podman_emqx'), (r'^odoo', 'Woow_podman_odoo'), (r'^woow-mcp-edge$', 'Woow_podman_mcp_edge'),
]
USER_UNIT_REPOS = {'podman-hc-watchdog.service': 'Woow_podman_hc_watchdog'}
MCP_LABELS = ('io.woowtech.canonical-source', 'io.woowtech.release-build', 'org.opencontainers.image.revision')
FULL_SHA = re.compile(r'^[0-9a-f]{40}$')


def repo_from_url(url):
    match = re.search(r'github\.com[:/]+' + ORG + r'/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/#?].*)?$', url or '', re.I)
    return match[1] if match else None


# -- collection (the only part that touches the host) ----------------------------
class HostReader:
    def __init__(self, home=None, runner=None, online=False):
        self.home = Path(home or Path.home())
        self.runner = runner or lib.Runner()
        self.online = online

    def run(self, args, cwd=None):
        env = dict(os.environ, GIT_OPTIONAL_LOCKS='0', LC_ALL='C')
        try:
            result = self.runner.run(args, check=False, capture=True, env=env, cwd=cwd, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout if result.returncode == 0 else None

    def label(self, path):
        text = str(path)
        return '~' + text[len(str(self.home)):] if text == str(self.home) or text.startswith(str(self.home) + '/') else text

    def git(self, path):
        head = self.run(['git', '-C', str(path), 'rev-parse', 'HEAD'])
        if not head:
            return None
        status = self.run(['git', '--no-optional-locks', '-C', str(path), 'status', '--porcelain', '--untracked-files=no'])
        return {'path': self.label(path), 'repo': repo_from_url((self.run(['git', '-C', str(path), 'remote', 'get-url', 'origin']) or '').strip()),
                'head': head.strip(), 'branch': (self.run(['git', '-C', str(path), 'rev-parse', '--abbrev-ref', 'HEAD']) or '').strip(),
                'dirty': status is None or bool(status.strip()),
                'tags': (self.run(['git', '-C', str(path), 'tag', '--points-at', 'HEAD']) or '').split()}

    def expand_sha(self, repo, short, checkouts):
        for checkout in checkouts:
            if checkout['repo'] == repo:
                full = self.run(['git', '-C', str(self.home / checkout['path'][2:]) if checkout['path'].startswith('~/') else checkout['path'],
                                 'rev-parse', '--verify', '--quiet', short + '^{commit}'])
                if full and FULL_SHA.match(full.strip()):
                    return full.strip()
        return None

    def containers(self):
        data = json.loads(self.run(['podman', 'ps', '-a', '--format', 'json']) or '[]')
        found = []
        for item in data:
            image = item.get('Image', '')
            if re.fullmatch(r'[0-9a-f]{64}', image):
                image = 'sha256:' + image
            found.append({'name': item['Names'][0], 'image_id': item['ImageID'].removeprefix('sha256:'), 'image': image,
                          'labels': item.get('Labels') or {}, 'state': item.get('State')})
        return found

    def images(self, ids):
        if not ids:
            return {}
        data = json.loads(self.run(['podman', 'image', 'inspect', *sorted(ids)]) or '[]')
        return {i['Id'].removeprefix('sha256:'): {'digest': i.get('Digest'), 'repo_tags': i.get('RepoTags') or [],
                                                   'repo_digests': i.get('RepoDigests') or [], 'size': i.get('Size'),
                                                   'manifest_type': i.get('ManifestType', ''), 'labels': i.get('Labels') or {}}
                for i in data}

    def quadlets(self):
        qdir = self.home / '.config/containers/systemd'
        result = {}
        for path in sorted(qdir.glob('*.container')) if qdir.is_dir() else []:
            text = path.read_text(errors='replace')
            name = re.search(r'^ContainerName=(.+)$', text, re.M)
            result[path.stem] = {'container_name': name[1].strip() if name else path.stem,
                                 'documentation': ' '.join(re.findall(r'^Documentation=(.+)$', text, re.M)).split()}
        return result

    def checkouts(self):
        found = []
        for pointer in sorted(self.home.glob('.config/*/package-dir')):
            target = Path(os.path.expanduser(pointer.read_text().strip()))
            info = self.git(target) if target.is_dir() else None
            if info:
                found.append({'kind': 'package-dir', 'app': pointer.parent.name, **info})
        for path in sorted(self.home.glob('woow-*')):
            if (path / '.git').exists() and not any(c['path'] == self.label(path) for c in found):
                info = self.git(path)
                if info:
                    found.append({'kind': 'pinned', **info})
        for path in sorted(self.home.glob('Woow_*')):
            if (path / '.git').exists() and not any(c['path'] == self.label(path) for c in found):
                info = self.git(path)
                if info:
                    found.append({'kind': 'working', **info})
        return found

    def native(self):
        base = self.home / '.local/share/pi-agent'
        result = {}
        artifact = base / 'piweb/pi-agent-artifact.json'
        if artifact.is_file():
            data = json.loads(artifact.read_text())
            result.update({'artifact_version': data.get('version'), 'piweb_version': data.get('piWebVersion')})
        package = base / 'piweb/lib/node_modules/@agegr/pi-web/node_modules/@earendil-works/pi-coding-agent/package.json'
        if package.is_file():
            result['pi_version'] = json.loads(package.read_text()).get('version')
        return result

    def version_hints(self, native):
        hints = {}
        if native.get('artifact_version'):
            hints['Woow_native_os_pi_agent'] = {'version': native['artifact_version'], 'from': 'installed Pi artifact manifest'}
        engine = Path('/usr/local/lib/woowtech-cockpit-backup/VERSION')
        if engine.is_file():
            hints['Woow_cockpit'] = {'version': engine.read_text().strip(), 'from': 'installed Cockpit backup engine VERSION'}
        return hints

    def packages(self, names):
        versions = {}
        for name in names:
            out = self.run(['dpkg-query', '-W', '-f=${Version}', name])
            versions[name] = out.strip() if out else None
        return versions

    def remote_refs(self, repo, version):
        wanted = {f'refs/tags/v{version}', f'refs/tags/v{version}^{{}}', f'refs/tags/{version}', f'refs/tags/{version}^{{}}',
                  f'refs/heads/release/{version}'}
        out = self.run(['git', 'ls-remote', '--tags', '--heads', f'https://github.com/{ORG}/{repo}']) or ''
        pairs = (line.split('\t', 1) for line in out.splitlines() if '\t' in line)
        return {ref: sha for sha, ref in pairs if ref in wanted}

    def piweb_digest(self, version, piweb):
        request = urllib.request.Request(f'https://api.github.com/repos/{ORG}/Woow_native_os_pi_agent/releases/tags/v{version}',
                                         headers={'User-Agent': 'woow-lock-generator', 'Accept': 'application/vnd.github+json'})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                release = json.loads(response.read())
        except Exception:
            return None
        for asset in release.get('assets', []):
            if asset.get('name') == f'piweb-{piweb}-linux-x64.tar.gz' and str(asset.get('digest', '')).startswith('sha256:'):
                return asset['digest'].split(':', 1)[1]
        return None

    def user_units(self):
        unit_dir = self.home / '.config/systemd/user'
        return sorted(p.name for p in unit_dir.glob('*.service')) if unit_dir.is_dir() else []

    def collect(self, package_names):
        containers = self.containers()
        included = [c for c in containers if not EXCLUDE.search(c['name'])]
        checkouts = self.checkouts()
        native = self.native()
        hints = self.version_hints(native)
        facts = {'os': {'id': lib.os_release().get('ID'), 'version': lib.os_release().get('VERSION_ID')},
                 'architecture': platform.machine(), 'containers': containers,
                 'images': self.images({c['image_id'] for c in included}), 'quadlets': self.quadlets(),
                 'checkouts': checkouts, 'platform_packages': self.packages(package_names), 'native': native,
                 'version_hints': hints, 'user_units': self.user_units(), 'online': {}, 'expanded': {}}
        for image in facts['images'].values():
            repo = repo_from_url(image['labels'].get('org.opencontainers.image.source'))
            revision = image['labels'].get('org.opencontainers.image.revision', '')
            if repo and re.fullmatch(r'[0-9a-f]{7,39}', revision):
                full = self.expand_sha(repo, revision, checkouts)
                if full:
                    facts['expanded'][revision] = full
        if self.online:
            facts['online']['refs'] = {repo: self.remote_refs(repo, hint['version']) for repo, hint in hints.items()}
            if native.get('artifact_version') and native.get('piweb_version'):
                facts['online']['piweb_sha256'] = self.piweb_digest(native['artifact_version'], native['piweb_version'])
        return facts


# -- lock building (pure: facts in, lock and report out) --------------------------
def repo_for(container, quadlets):
    unit = container['labels'].get('PODMAN_SYSTEMD_UNIT', '').removesuffix('.service')
    quadlet = quadlets.get(unit) or next((q for q in quadlets.values() if q['container_name'] == container['name']), None)
    for url in (quadlet or {}).get('documentation', []):
        repo = repo_from_url(url)
        if repo:
            return repo, 'quadlet-documentation'
    for key in ('io.woowtech.app', 'io.woowtech.stack'):
        value = container['labels'].get(key)
        if value in LABEL_REPOS:
            return LABEL_REPOS[value], 'label:' + key
    for pattern, repo in NAME_REPOS:
        if re.search(pattern, container['name']):
            return repo, 'name-pattern'
    repo = repo_from_url(container['labels'].get('org.opencontainers.image.source'))
    if repo:
        return repo, 'image-source-label'
    return None, None


def split_reference(reference):
    """registry, repository-with-registry for a normalized image reference."""
    if reference.startswith('sha256:') or '/' not in reference:
        return None, None
    name = reference.split('@', 1)[0]
    last = name.rsplit('/', 1)
    if ':' in last[-1]:
        name = name[:name.rfind(':')]
    return name.split('/', 1)[0], name


def resolve_commit(repo, facts, image_revisions):
    """Best evidence for the commit of one source repository."""
    candidates = []
    for checkout in facts['checkouts']:
        if checkout['repo'] != repo:
            continue
        kind = {'package-dir': 'package-dir', 'pinned': 'pinned-checkout', 'working': 'working-checkout'}[checkout['kind']]
        if checkout['dirty']:
            kind += '-dirty'
        candidates.append({'commit': checkout['head'], 'evidence': kind, 'where': checkout['path'], 'branch': checkout['branch']})
    hint = facts['version_hints'].get(repo)
    refs = facts.get('online', {}).get('refs', {}).get(repo, {})
    if hint and refs:
        version = hint['version']
        for ref in (f'refs/tags/v{version}^{{}}', f'refs/tags/{version}^{{}}', f'refs/tags/v{version}', f'refs/tags/{version}'):
            if ref in refs:
                candidates.append({'commit': refs[ref], 'evidence': 'version-tag', 'where': ref.removesuffix('^{}'), 'branch': None})
                break
        else:
            if f'refs/heads/release/{version}' in refs:
                candidates.append({'commit': refs[f'refs/heads/release/{version}'], 'evidence': 'release-branch',
                                   'where': f'release/{version}', 'branch': f'release/{version}'})
    for revision in sorted(image_revisions.get(repo, set())):
        full = revision if FULL_SHA.match(revision) else facts.get('expanded', {}).get(revision)
        candidates.append({'commit': full, 'evidence': 'image-label' if full else 'image-label-short', 'where': revision, 'branch': None})
    order = {'version-tag': 0, 'package-dir': 1, 'image-label': 2, 'release-branch': 3, 'pinned-checkout': 4}
    strong = sorted((c for c in candidates if c['evidence'] in order and c['commit']), key=lambda c: order[c['evidence']])
    distinct = sorted({c['commit'] for c in strong if c['evidence'] == strong[0]['evidence']}) if strong else []
    if strong and len(distinct) == 1:
        chosen = strong[0]
        # Old pinned checkouts stay on disk after upgrades; only strong evidence can disagree.
        conflicts = sorted({c['commit'] for c in strong if c['evidence'] in ('version-tag', 'package-dir', 'image-label')}
                           - {chosen['commit']})
        return chosen, candidates, conflicts
    return None, candidates, distinct


def build_lock(facts, release, previous):
    report = {'schema_version': 1, 'tool': 'golden-image-lock-from-host', 'release': release, 'gaps': [], 'sources': {},
              'containers_excluded': [], 'container_repos': {}, 'notes': []}
    included = []
    for container in sorted(facts['containers'], key=lambda c: c['name']):
        if EXCLUDE.search(container['name']):
            report['containers_excluded'].append(container['name'])
        else:
            included.append(container)
    previous_names = {}
    for image_id, record in (previous or {}).get('images', {}).items():
        previous_names[image_id] = record['deployment_reference'].rsplit('/', 1)[-1].split(':')[0]

    repos, image_revisions = {}, {}
    by_name = {c['name']: c for c in included}
    for container in included:
        repo, how = repo_for(container, facts['quadlets'])
        report['container_repos'][container['name']] = {'repo': repo, 'how': how}
        if repo:
            repos.setdefault(repo, []).append(container['name'])
        else:
            report['gaps'].append({'kind': 'container-without-source', 'container': container['name'],
                                   'detail': 'no Quadlet Documentation, label or name rule names a WOOWTECH repository'})
        image = facts['images'].get(container['image_id'], {})
        labels = image.get('labels', {})
        label_repo = repo_from_url(labels.get('org.opencontainers.image.source'))
        revision = labels.get('org.opencontainers.image.revision')
        if label_repo and revision:
            image_revisions.setdefault(label_repo, set()).add(revision)
    for unit, repo in USER_UNIT_REPOS.items():
        if unit in facts.get('user_units', []):
            repos.setdefault(repo, []).append(unit)
    for repo in ('Woow_cockpit', 'Woow_native_os_pi_agent'):
        repos.setdefault(repo, [])

    sources = {}
    for repo in sorted(repos):
        chosen, candidates, conflicts = resolve_commit(repo, facts, image_revisions)
        report['sources'][repo] = {'used_by': sorted(repos[repo]), 'candidates': candidates,
                                   'chosen': chosen and {k: chosen[k] for k in ('commit', 'evidence', 'where')}}
        if chosen:
            sources[repo] = chosen['commit']
            if conflicts:
                report['gaps'].append({'kind': 'source-commit-disagreement', 'repo': repo, 'chosen': chosen['commit'],
                                       'others': conflicts, 'detail': 'other evidence points at different commits; review before use'})
            if chosen['evidence'] == 'release-branch':
                report['notes'].append(f'{repo}: commit taken from the head of {chosen["where"]} (a branch can move; pin a tag when one exists)')
        else:
            earlier = (previous or {}).get('sources', {}).get(repo)
            same = bool(repos[repo]) and all(
                (previous or {}).get('containers', {}).get(name, {}).get('image_id') == by_name[name]['image_id']
                for name in repos[repo] if name in by_name)
            if earlier and same:
                # Same images as the earlier release: its commit is a hint, but package files may have changed since.
                candidates.append({'commit': earlier, 'evidence': 'previous-lock-same-images', 'where': 'previous lock', 'branch': None})
            report['gaps'].append({'kind': 'source-commit-unknown', 'repo': repo, 'used_by': sorted(repos[repo]),
                                   'candidates': [{k: c[k] for k in ('commit', 'evidence', 'where', 'branch')} for c in candidates],
                                   'detail': 'no package-dir pointer, release tag, clean pinned checkout or full image revision agrees on one commit'})

    images, containers, mcp = {}, {}, {}
    by_image = {}
    for container in included:
        by_image.setdefault(container['image_id'], []).append(container)
    for image_id, users in sorted(by_image.items(), key=lambda item: sorted(c['name'] for c in item[1])[0]):
        info = facts['images'].get(image_id)
        names = sorted(c['name'] for c in users)
        if not info:
            report['gaps'].append({'kind': 'image-not-inspectable', 'image': image_id[:12], 'containers': names})
            continue
        primary = previous_names.get(image_id) if previous_names.get(image_id) in names else names[0]
        deployment = f'localhost/woow-release/{primary}:{image_id[:12]}'
        source = users[0]['image']
        registry, repository = split_reference(source)
        tags = sorted(t for t in info['repo_tags'] if not t.startswith('localhost/woow-release/'))
        reference, private = deployment, True
        if registry in PUBLIC_REGISTRIES:
            digests = [d for d in info['repo_digests'] if d.split('@', 1)[0] == repository]
            preferred = [d for d in digests if d.split('@', 1)[1] != info['digest']] or digests
            if preferred:
                reference, private = sorted(preferred)[0], False
            else:
                report['gaps'].append({'kind': 'public-image-without-digest', 'image': image_id[:12], 'containers': names,
                                       'detail': 'kept as private material because no registry digest is recorded'})
        if registry == 'ghcr.io' and repository.split('/')[1:2] == [ORG.lower()] and not private:
            report['notes'].append(f'{repository}: confirm that an anonymous pull works before relying on it as public')
        images[image_id] = {'id': 'sha256:' + image_id, 'manifest_digest': info['digest'], 'source_reference': source,
                            'tags': tags, 'reference': reference, 'private_material': private, 'size': info['size'],
                            'archive_format': 'docker-archive' if 'docker.distribution' in (info['manifest_type'] or '') else 'oci-archive',
                            'deployment_reference': deployment}
        for container in users:
            containers[container['name']] = {'image_id': image_id, 'image': deployment}
            if container['name'].endswith('-mcp-admin'):
                mcp[container['name']] = {k: info['labels'][k] for k in MCP_LABELS if k in info['labels']}
    mcp_revisions = sorted({v.get('org.opencontainers.image.revision') for v in mcp.values()} - {None})
    if len(mcp_revisions) > 1:
        report['gaps'].append({'kind': 'mcp-admin-revisions-differ', 'revisions': mcp_revisions,
                               'detail': 'MCP admin images come from different builds; one source commit cannot describe all of them'})

    native = facts.get('native', {})
    if native.get('pi_version') is None:
        report['gaps'].append({'kind': 'native-pi-version-unknown'})
    piweb = {}
    if native.get('artifact_version') and native.get('piweb_version'):
        piweb = {'url': f'https://github.com/{ORG}/Woow_native_os_pi_agent/releases/download/v{native["artifact_version"]}/'
                        f'piweb-{native["piweb_version"]}-linux-x64.tar.gz',
                 'sha256': facts.get('online', {}).get('piweb_sha256')}
        if not piweb['sha256']:
            report['gaps'].append({'kind': 'piweb-sha256-unknown', 'detail': 'run with --online or pass --piweb-sha256'})
    else:
        report['gaps'].append({'kind': 'piweb-artifact-unknown'})
    packages = facts.get('platform_packages', {})
    for name, version in packages.items():
        if not version:
            report['gaps'].append({'kind': 'platform-package-missing', 'package': name})
    authorizations = list((previous or {}).get('external_authorizations', []))
    if 'woowtechbot' in containers and 'google-antigravity' not in authorizations:
        authorizations.append('google-antigravity')
        report['notes'].append('woowtechbot includes Google Antigravity: the image stays internal-only until Google agrees otherwise')
    lock = {'schema_version': 1, 'release': release, 'architecture': facts['architecture'],
            'native_pi_version': native.get('pi_version'), 'os': facts['os'], 'sources': sources, 'images': images,
            'containers': dict(sorted(containers.items())), 'external_authorizations': authorizations,
            'platform_packages': {k: v for k, v in packages.items() if v}, 'mcp_provenance': dict(sorted(mcp.items())),
            'native_assets': {'piweb': piweb} if piweb else {}}
    report['summary'] = {'containers': len(containers), 'images': len(images), 'sources': len(sources),
                         'private_images': sum(1 for i in images.values() if i['private_material']),
                         'image_bytes': sum(i['size'] or 0 for i in images.values()), 'gaps': len(report['gaps'])}
    return lock, report


def host_values(home):
    values = [('user-name', getpass.getuser()), ('host-name', socket.gethostname()), ('home-path', str(home))]
    try:
        out = subprocess.run(['ip', '-j', 'addr', 'show'], capture_output=True, text=True, timeout=10).stdout
        for link in json.loads(out or '[]'):
            for info in link.get('addr_info', []):
                if info.get('local') and not info['local'].startswith(('127.', '::1', 'fe80')):
                    values.append(('host-address', info['local']))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return [(label, value) for label, value in values if value and len(value) > 2]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--release', required=True, help='Release name for the candidate, for example 2026.12.27-candidate')
    parser.add_argument('--output', required=True, type=Path, help='Lock file to write (keep it out of Git until reviewed)')
    parser.add_argument('--report', type=Path, help='Gaps report to write next to the lock')
    parser.add_argument('--previous-lock', type=Path, default=PREVIOUS, help='Earlier lock for deployment names and authorizations')
    parser.add_argument('--online', action='store_true', help='Resolve release tags and the Pi Web digest from public GitHub')
    parser.add_argument('--piweb-sha256', help='Known sha256 of the Pi Web release asset')
    parser.add_argument('--facts-in', type=Path, help='Build from saved facts instead of reading this host (tests)')
    parser.add_argument('--facts-out', type=Path, help='Save the collected facts (local use only)')
    args = parser.parse_args(argv)
    previous = lib.load_json(args.previous_lock) if args.previous_lock and args.previous_lock.is_file() else {}
    if args.facts_in:
        facts = lib.load_json(args.facts_in)
        extra = []
    else:
        reader = HostReader(online=args.online)
        facts = reader.collect(list(previous.get('platform_packages', {})))
        extra = host_values(reader.home)
        if args.facts_out:
            lib.write_json(args.facts_out, facts)
    if args.piweb_sha256:
        facts.setdefault('online', {})['piweb_sha256'] = args.piweb_sha256
    lock, report = build_lock(facts, args.release, previous)
    text = json.dumps(lock, indent=2) + '\n'
    found = lib.host_detail_findings(text, extra)
    if found:
        print('REFUSED: the lock would contain host details or secret values: ' + ', '.join(sorted(set(found))),
              file=sys.stderr)
        return 3
    if lib.exists(args.output) and args.output.is_symlink():
        print('REFUSED: output is a symlink', file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text)
    report['lock_sha256'] = lib.sha256_bytes(text.encode())
    report['host_detail_check'] = 'passed'
    if args.report:
        report_text = json.dumps(report, indent=2, sort_keys=True) + '\n'
        leaked = lib.host_detail_findings(report_text, extra)
        if leaked:
            report['host_detail_warning'] = sorted(set(leaked))
        lib.write_json(args.report, report, mode=0o644)
    print(json.dumps(report['summary'], indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
