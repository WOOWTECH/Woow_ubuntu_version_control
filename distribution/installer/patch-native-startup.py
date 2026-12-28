#!/usr/bin/env python3
"""Allow measured N100 cold CLI startup time without changing login/host guards."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path

_release_spec = importlib.util.spec_from_file_location('woow_release', Path(__file__).with_name('woow-release.py'))
_release = importlib.util.module_from_spec(_release_spec)
_release_spec.loader.exec_module(_release)  # the one release this installer installs

OLD = 'const result = await run(command, args, { env, timeoutMs: 5_000 });'
NEW = 'const result = await run(command, args, { env, timeoutMs: 30_000 }); // WOOW x86 release: cold CLI probe budget'
# Newer plugins (0.3.51 in native v0.2.27) give the dependency probes a 30-second
# default upstream (PROBE_TIMEOUT_MS in src/common.mjs); nothing is patched then.
UPSTREAM_PROBE = 'const result = await run(command, args, { env, timeoutMs: probeTimeoutMs(env) });'
UPSTREAM_DEFAULT = 'export const PROBE_TIMEOUT_MS = 30_000;'
# The plugin versions whose upstream default was reviewed (the one native v0.2.27 pins). Any other
# version is refused even when both lines above match: it needs its own review first.
REVIEWED_UPSTREAM_DEFAULT = ('0.3.51-antigravity.0',)


def main():
    os.umask(0o077)
    root = Path.home() / '.local/share/pi-agent/plugins/pi-omnigent-plugin'
    version = json.loads((root / 'package.json').read_text())['version']
    target = root / 'src/installer.mjs'
    text = target.read_text()
    if version == '0.3.31':
        if NEW not in text:
            if text.count(OLD) != 1:
                raise SystemExit('Omnigent dependency probe contract changed.')
            target.write_text(text.replace(OLD, NEW))
        source = 'release-overlay'
    elif (version in REVIEWED_UPSTREAM_DEFAULT and text.count(UPSTREAM_PROBE) == 1
          and UPSTREAM_DEFAULT in (root / 'src/common.mjs').read_text()):
        source = 'upstream-default'
    else:
        raise SystemExit('Unreviewed Omnigent plugin version; startup overlay not applied.')
    report = {'plugin_version': version, 'probe_timeout_ms': 30000, 'source': source,
              'installed_sha256': hashlib.sha256(target.read_bytes()).hexdigest()}
    state = Path.home() / '.local/state/woow-release' / _release.RELEASE
    (state / 'native-startup-overlay.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Native dependency probes allow 30 seconds; login and host identity checks retained.')


if __name__ == '__main__':
    main()
