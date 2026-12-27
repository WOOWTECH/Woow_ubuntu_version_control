# Fresh-install runs on GitHub-hosted runners

[`.github/workflows/fresh-install-e2e.yml`](../../../.github/workflows/fresh-install-e2e.yml)
installs each Podman package of release [2026.12.27-rc1](../../releases/2026.12.27-rc1/) (and
the commits merged on 2026-12-27) on its own clean GitHub-hosted Ubuntu 24.04 runner:

1. `prepare-runner.sh`: rootless Podman 4.9 (the lock's package version), netavark and
   aardvark-dns, Quadlet under `systemd --user`, linger on (`loginctl enable-linger`). It fails
   unless the Podman package is exactly the lock's version, the user manager runs, container
   storage is at the default path, cgroups are v2 with the systemd manager, Quadlet is present,
   the network backend is netavark and the runner has no container and no Quadlet unit yet.
2. `run-package.sh <id>`: fetch the repository at the pinned commit, pull the public images the
   lock records **by digest** (`seed-images.py` checks each image ID against the lock and tags it
   the way the package's Quadlet pins it), then run the package's documented install path
   (`scripts/install.sh`, which ends with the package's own `tests/smoke.sh`; the MCP admins use
   `products/deploy/manage.sh <product> install`, which ends with `manage.sh <product> smoke`).
   Each step's output is kept with UTC timestamps; the step list records every exit status.
3. `checks.py`: minimal real checks of what was installed: every Quadlet unit active, its
   container running and healthy, containers seeded from the lock running exactly the locked image
   ID, every published port accepting TCP, the package's health URLs answering one of the listed
   status codes, timers and paths active, no failed user unit.
4. `collect.sh`: masks every generated credential (`::add-mask::`), collects diagnostics (user
   unit journals, container logs, container-network journal lines), scrubs the log files, prints
   them and keeps logs and JSON results as a 7-day artifact.
5. The summary job merges the package results into one table and fails when a job did not pass
   or left no result.

The entries, their commits, images and what each one cannot cover are in
[`packages.json`](packages.json). `run-only.txt` limits a run to what is still to be proven: one
package id per line, or `experiment:<name>` for an experiment (below); a file without any id
runs every package and no experiment. Packages that already passed are not re-run; the
acceptance record ([English](../../docs/acceptance/fresh-install-2026-12-27.md),
[繁體中文](../../docs/acceptance/fresh-install-2026-12-27.zh-TW.md)) keeps the run URL and head
commit of each result. `"repeat": n` runs an entry on n separate fresh runners (jobs `<id>-1` to
`<id>-n`), to tell a deterministic failure from an intermittent one.

## Experiments

An experiment isolates the platform part of a package finding, with public images only and no
package code. It produces data, not a pass or fail verdict: its job fails only when the experiment
could not run as designed (a pull or container start failed, or a phase has no data).

- `dns-join-experiment.sh` (with `dns-join-analyze.py`): on a Podman network with DNS, a probe
  container resolves a peer container's name every 0.5 s while other containers join the network
  (three joins with `--userns keep-id`, the way `omnigent-runner` starts, and three without),
  after a control phase in which nothing joins. It records every lookup's duration and error and
  reports the stall windows per phase (`dns-join.json`, `dns-join-table.log`). Behind it: the
  omnigent first-install failure in the acceptance record.
- `bridge-mac-experiment.sh` (with the same analysis): the same probe, but the network bridge's
  MAC address (where aardvark-dns answers) is changed on purpose inside the rootless network
  namespace, twice: first to a value no port has (until the probe's ARP entry shows it), then
  away from it, which is what a joining container with a lower MAC does with netavark before
  1.9.0. Records the stall windows and when the probe's ARP entry of the gateway changes
  (`bridge-mac.json`, `bridge-mac-table.log`, `bridge-mac-facts.log`).

## How a job passes, and what cannot make it pass

- A job passes only when every **required** step exited 0 and `checks.py` found no problem.
  `checks.py` also fails a job in which no required install step (`install` or `install-*`) ran,
  and `run-package.sh` stops (exit 2) when `packages.json` names a recipe it does not define.
- **Informational** steps (`[informational]` in the log, `"required": false` in the step list)
  never decide a result. They are: a reproduction of a known package defect
  (`empty-host-dry-run`), diagnostics (`diagnose`), the documented re-run after a failed first
  install (`install-rerun`: the first run still decides), the Office admin-console record of the
  commit before Woow_podman_nextcloud PR #13, and `install-k8s`, whose failure is accepted only
  when the k8s admin reports "no cluster configured" and the upstream smoke then passes
  (`k8s-no-cluster-smoke`, required).
- Background diagnostics only write data and never decide a result: the omnigent watchers
  (`omnigent-db-watch.py`, `omnigent-dns-probe.py`) and the experiments below.
- Waits end in a failure, never in a pass: container health still `starting` after 240 s, a URL
  without an answer, a k8s admin that never settles, a heal that does not happen in 150 s.
- Commands whose exit status is deliberately not a check are labelled where they run: cleanup
  (`podman rm -f` of the heal test's probe containers), the heal test's break attempt
  (`systemd-analyze --user verify`, only the socket state after it counts) and display helpers
  in the diagnostics.

## Rules this harness keeps

- Public sources only: repositories at pinned commits, images by digest. Private images are never
  pulled; the woowtechbot image and anything Antigravity-related are never built or pulled.
- Where the lock records an image built locally from a public repository, the package's own
  install path builds it in the job from the pinned commit (the image ID then differs from the
  reference machine: builds are not byte-reproducible; the result says so).
- Throwaway credentials only, generated by the packages inside the job, masked before any log is
  printed. The environment is never printed and `podman inspect` is never dumped. IPv4 addresses
  other than 127.0.0.1 and the runner's host names are replaced in every log; journal and
  container logs also lose long mixed-case tokens. If a credential source cannot be read, no log
  is printed or kept.
- `workload-container.sh` gives the watchdog a container to watch (a delivered device always has
  its applications' containers). `watchdog-heal-test.sh` deliberately replaces the user manager's
  private socket. Both exist for the throwaway runner only; never run them on a real machine.
