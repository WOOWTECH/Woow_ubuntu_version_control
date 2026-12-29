# Fresh-install runs on GitHub-hosted runners

[`.github/workflows/fresh-install-e2e.yml`](../../../.github/workflows/fresh-install-e2e.yml)
installs each Podman package of release [2026.12.29-rc1](../../releases/2026.12.29-rc1/) (and
the commits merged on 2026-12-27; runs before 2026-12-29 used 2026.12.27-rc1, which pins the same
commits except Woow_podman_emqx and Woow_podman_nextcloud) on its own clean GitHub-hosted Ubuntu 24.04 runner:

1. `prepare-runner.sh`: rootless Podman 4.9 (the lock's package version), netavark and
   aardvark-dns, Quadlet under `systemd --user`, linger on (`loginctl enable-linger`). It fails
   unless the Podman package is exactly the lock's version, netavark and aardvark-dns are exactly
   the versions in `packages.json` `runner_packages` (the reference machine's; the lock's
   `platform_packages` take over once it records them), the user manager runs, container storage
   is at the default path, cgroups are v2 with the systemd manager, Quadlet is present, the network
   backend is netavark and the runner has no container and no Quadlet unit yet.
2. `run-package.sh <id>`: fetch the repository at the pinned commit, pull the public images the
   lock records **by digest** (`seed-images.py` checks each image ID against the lock and tags it
   the way the package's Quadlet pins it), then run the package's documented install path
   (`scripts/install.sh`, which ends with the package's own `tests/smoke.sh`; the MCP admins use
   `products/deploy/manage.sh <product> install`, which ends with `manage.sh <product> smoke`).
   An entry with a `backport` (`emqx-backport`) gets the recorded line added to the pinned
   template first (`apply-backport.py apply`: the file must be the recorded blob), the way the
   image build applies it; after the install `apply-backport.py verify` finds the line in the
   installed Quadlet file and in the generated unit, and `emqx-leftover-joiner.sh` tests what the
   line is for, both ways on the same runner (see "How a job passes").
   Each step's output is kept with UTC timestamps; the step list records every exit status.
3. `checks.py`: minimal real checks of what was installed: every Quadlet unit active, its
   container running and healthy, containers seeded from the lock running exactly the locked image
   ID, every published port accepting TCP, the package's health URLs answering one of the listed
   status codes, timers and paths active, no failed user unit.
4. `collect.sh`: masks every generated credential (`credentials.py`: one `::add-mask::` per
   line of every value, see "Rules" below), collects diagnostics (user unit journals, container
   logs, container-network journal lines), scrubs the log files, prints them and keeps logs and
   JSON results as a 7-day artifact. The logs stay outside the artifact directory until the file
   scrub (`credentials.py scrub`) has exited 0: if it fails, or the step stops before it has
   finished, no log is printed or uploaded (the result files stay).
5. The summary job merges the package results into one table and fails when a job did not pass
   or left no result.

After a run has completed, run `public-logs.sh <run id>` by hand (with `public-log-check.py`,
needs `gh` with read access; nothing runs it automatically): it streams the public log of every job
of the run whose collect step ran and fails when anything is shown between the start of the collect
step and its "masked N" line. GitHub hides the mask commands, so a line there is output printed
before the masks existed. It prints counts only and writes nothing. It is not a job of the run: run
52135114934 had it as one, and that job got no log of the run's other, already finished jobs
through its token (six attempts, 10 s apart).

The entries, their commits, images and what each one cannot cover are in
[`packages.json`](packages.json). `run-only.txt` limits a run to what is still to be proven: one
package id per line, or `experiment:<name>` for an experiment (below); the single id `none` runs
nothing (for a commit that changes only documentation or the post-run tools); a file without any
id runs every package and no experiment. Packages that already passed are not re-run; the
acceptance record ([English](../../docs/acceptance/fresh-install-2026-12-27.md),
[繁體中文](../../docs/acceptance/fresh-install-2026-12-27.zh-TW.md)) keeps the run URL and head
commit of each result. `"repeat": n` runs an entry on n separate fresh runners (jobs `<id>-1` to
`<id>-n`), to tell a deterministic failure from an intermittent one.

## Experiments and the masking self-test

An experiment isolates the platform part of a package finding, with public images only and no
package code. It produces data, not a pass or fail verdict: its job fails only when the experiment
could not run as designed (a pull or container start failed, or a phase has no data).

- `mask-experiment.sh` (with `mask-check.py`) is not an experiment but a self-test of the harness,
  run through the same job (`experiment:mask`); its job fails when a check fails. It creates real
  podman secrets of the multi-line shapes the packages create (the EMQX bootstrap CSV, the
  code-server config, an odoo.conf), a connection string under a plain key
  (`db_uri = postgres://user:password@host/db`), a one-line JSON secret whose URL holds a
  `token` query parameter and one whose URL (another token) is JSON inside a JSON string
  (backslash-escaped quotes), from values generated and masked in the job, an env file (with a
  database URL under a plain key) and a container whose log prints the secrets, the URL password in
  another URL and alone, and each token as `token=...`; it runs `collect.sh` with its console
  captured, and checks: only single-line mask commands before the "masked N" line, a mask for every
  line and every generated value (the URL passwords and the tokens included), no secret line or value
  in any collected file, and that the guard stops the output of the masking code up to `fea0b2c`
  (negative control). It then runs `collect.sh` once more with a file scrub that fails and checks
  that it failed for that reason (the guard passed and printed its "masked N" line, then
  `collect.sh` printed its scrub failure message), printed no log and left no log for the upload.
  The job's own collect step then runs on the same secrets, and `public-logs.sh`, run by hand after
  the run, checks that public log.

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
- `emqx-backport` adds three required steps: `backport` (the template is the recorded blob and
  gets the line right after `[Service]`), `backport-in-unit` (the installed Quadlet file has the
  line once, right after `[Service]`, and the generated `emqx.service` has it once) and
  `leftover-joiner`: after a clean stop, leftover `woow-emqx` and `woow-emqx-entrance` containers
  are created by hand and podman must refuse to remove the broker; with a drop-in that empties
  `ExecStartPre=` (the line is the unit's only one) the start must fail and the leftovers must
  stay; without the drop-in both units must start, both containers must become healthy within
  300 s and the package's `tests/smoke.sh` must pass.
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
- Throwaway credentials only, generated by the packages inside the job. `credentials.py`
  registers one `::add-mask::` per line of every value (podman secrets, credential keys of the env
  files and of the MCP admins' `/data/config.json`), plus the value of every `key = value` or
  `key: value` line with a credential-like key, the fields of a CSV column with a
  credential-like header and every password inside a URL under any key or none (the password of
  `scheme://user:password@host` and credential-like query parameters such as `?password=`, as
  written and percent-decoded: `db_uri = postgres://u:PW@db/x` names no credential key; a URL is
  read up to a quote or an angle bracket, so a URL inside one-line JSON or YAML gives the bare
  value, and also as far as the URL syntax allows, for a password that holds such a character; a
  JSON or YAML string ends the URL at its closing quote, no value keeps the punctuation or a
  backslash after the URL, and a URL written inside a JSON string with escapes such as `\"`, `\/`
  or `\u0026` is also read with the escapes undone); the joined multi-line value is used only to
  scrub the log files. Until
  the masks are registered, the guard (`credentials.py guard`) lets nothing but the mask commands
  and the "masked N" line reach the console; any other line is withheld and fails the step, and
  then no log is printed or kept. **Up to `fea0b2c` this was not so:** a multi-line secret went to
  one `::add-mask::` command, GitHub masked only its first line, and the other lines were printed in
  clear before their own masks existed. Run 52105140803 did that in four public job logs (emqx-lock
  and emqx-main: the MQTT bootstrap CSV line; odoo: 90 lines of the gateway config and odoo.conf;
  code-server: its config). The values were generated on runners that no longer exist; the
  uploaded artifacts were clean (the file scrub worked). Runs 2 to 6 had no multi-line secret
  (`public-log-check.py` over their 12 job logs and the other 14 of run 1: nothing shown). Run
  52135114934, on the fixed harness: both job logs show nothing before "masked N".
- The environment is never printed and `podman inspect` is never dumped. IPv4 addresses other than
  127.0.0.1 are replaced in every log, and the runner's host names from `cb20ce9` on (run 2's logs
  and artifacts still hold GitHub runner machine names); journal and container logs also lose long
  mixed-case tokens. If a credential source cannot be read, or the file scrub does not exit 0, no
  log is printed or kept.
- `workload-container.sh` gives the watchdog a container to watch (a delivered device always has
  its applications' containers). `watchdog-heal-test.sh` deliberately replaces the user manager's
  private socket. Both exist for the throwaway runner only; never run them on a real machine.

## Wave-b candidate runs (lane branch only)

Entries with `"wave": "b"` in `packages.json` test the next update wave of six components against what
release 2026.12.29-rc1 locks: `<id>-head` installs the component's default-branch head (pinned by commit)
on a fresh runner; `<id>-upgrade` (`"upgrade_from": {"source": "lock"}`, `wave-upgrade.sh`) installs the
locked commit, leaves test data, runs the candidate's documented update path from a second checkout and
checks that the data survived and the candidate runs, while `uptime-probe.py` records the outage windows
(data for the expected downtime, never a check by itself). They run only by a manual dispatch with
`only=<ids>` on the lane branch.
