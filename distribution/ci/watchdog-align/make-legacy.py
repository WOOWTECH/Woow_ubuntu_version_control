#!/usr/bin/env python3
"""make-legacy.py: build a stand-in for a hand-installed podman-hc-watchdog (CI only).

Before Woow_podman_hc_watchdog existed, the watchdog was installed by hand: the same three units and
a program that differs from the package's first commit only in
  - one extra graph root hard-coded in the program (the package reads ~/.config/podman-hc-watchdog/stores),
  - no PODMAN_HC_WATCHDOG_* test overrides (the units set none, so the commands are the same),
  - its docstring, and one comment line in the .service unit.
This script derives that layout from the package at its first commit, with a neutral extra store path.
Every replacement must match exactly once, so a changed source fails loudly instead of silently.

  make-legacy.py <package checkout> <output dir> <extra store, relative to HOME>
"""
import sys
from pathlib import Path

src, out, extra = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
out.mkdir(parents=True, exist_ok=True)


def sub(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit('make-legacy: %s: expected 1 match, found %d' % (what, n))
    return text.replace(old, new)


prog = (src / 'bin/podman-hc-watchdog').read_text()
for var, path in (('PODMAN', '/usr/bin/podman'), ('SYSTEMCTL', '/usr/bin/systemctl'),
                  ('SYSTEMD_RUN', '/usr/bin/systemd-run')):
    prog = sub(prog, "os.environ.get('PODMAN_HC_WATCHDOG_%s', '%s')" % (var, path), "'%s'" % path, var)
prog = sub(prog, "Path(os.environ.get('PODMAN_HC_WATCHDOG_PROC', '/proc'))", "Path('/proc')", 'PROC')
prog = sub(prog, 'roots = set(stores())',
           "roots = set([DEFAULT_STORE, HOME / '%s'])  # hand-made build: one extra store hard-coded" % extra,
           'stores')
prog = sub(prog, 'Installed and removed by scripts/install.sh and scripts/uninstall.sh of WOOWTECH/Woow_podman_hc_watchdog.',
           'Installed by hand. Remove: systemctl --user disable --now podman-hc-watchdog.timer podman-hc-watchdog.path,\n'
           'delete the three podman-hc-watchdog.* units in ~/.config/systemd/user, this file and the state folder.',
           'docstring')
(out / 'podman-hc-watchdog').write_text(prog)
(out / 'podman-hc-watchdog').chmod(0o755)

svc = (src / 'systemd/podman-hc-watchdog.service').read_text()
svc = sub(svc, '# Installed by scripts/install.sh of WOOWTECH/Woow_podman_hc_watchdog; scripts/uninstall.sh removes it.',
          "# Installed by hand. Removal steps are at the top of the script.", 'service comment')
(out / 'podman-hc-watchdog.service').write_text(svc)
for unit in ('podman-hc-watchdog.timer', 'podman-hc-watchdog.path'):
    (out / unit).write_text((src / 'systemd' / unit).read_text())
print('make-legacy: wrote', ' '.join(sorted(p.name for p in out.iterdir())))
