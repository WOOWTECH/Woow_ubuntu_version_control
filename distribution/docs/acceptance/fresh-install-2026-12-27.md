# Fresh-install acceptance, 2026-12-27 (release 2026.12.27-rc1)

[繁體中文](fresh-install-2026-12-27.zh-TW.md)

Each Podman package of the release lock
[2026.12.27-rc1](../../releases/2026.12.27-rc1/lock.json), plus the commits merged on
2026-12-27, was installed on its own **clean GitHub-hosted runner** (Ubuntu 24.04.5 LTS, x86_64)
through the package's documented install path, at the commit the lock records (or the merge
commit named below), and then checked. Workflow:
[`.github/workflows/fresh-install-e2e.yml`](../../../.github/workflows/fresh-install-e2e.yml);
harness and the per-package entries: [`distribution/ci/fresh-install/`](../../ci/fresh-install/).

## What each job does

1. **Prepare** (`prepare-runner.sh`): rootless Podman `4.9.3+ds1-1ubuntu0.2` (the version the lock
   records), netavark, aardvark-dns, Quadlet under `systemd --user`, linger on. The job stops
   unless the user manager runs, Quadlet is present, the network backend is netavark and the runner
   has no container and no Quadlet unit. From head `deebc1f891ea` it also stops unless the Podman
   package is exactly the lock's version, container storage is at the default path and cgroups are
   v2 with the systemd manager; earlier heads recorded these as facts, and all 29 jobs of runs 1 to 5
   recorded all three as met. From head `666b035f6b23` it also installs netavark `1.4.0-4` and
   aardvark-dns `1.4.0-5` at exactly these versions (the versions the reference machine runs) and
   stops on any other; before, they were installed unpinned, runs 2 to 6 recorded these same
   versions and run 1 did not record them.
2. **Images** (`seed-images.py`, required step `seed-images`): every public image the lock records
   for the package is pulled **by its locked digest**; the image ID must equal the lock's. Images
   the lock records as local builds of public repositories are built in the job by the package's
   own install path from the pinned commit. No private image is pulled.
3. **Install** (required step `install`, plus `install-first-run` where the package's README says
   the first run only writes the env file): the package's `scripts/install.sh`, which ends with the
   package's own `tests/smoke.sh` (the MCP admins: `products/deploy/manage.sh <product> install`,
   which ends with `manage.sh <product> smoke`).
4. **Minimal real checks** (`checks.py`, the step "Minimal real checks"): every Quadlet unit
   active; every container running, and healthy when it has a healthcheck; seeded containers run
   exactly the locked image ID; every published TCP port accepts connections; the health URLs
   answer the listed status; enabled timers and paths active; no failed user unit.
5. Credentials are generated inside the job by the packages themselves. From head `666b035f6b23`
   every line of every value gets its own `::add-mask::` (and so do credential-like `key = value`
   values and CSV columns), a guard lets nothing else reach the console before the masks are
   registered, and `public-logs.sh`, a tool run by hand after a run (nothing runs it
   automatically), checks a run's public job logs; the log files are scrubbed before anything is
   printed or kept. From `fb7658db9be5` a password inside a URL gets its own mask under any key,
   and a scrub that fails (or does not finish) leaves no log printed or kept; from `8b4ada82eb96`
   a URL inside one-line JSON or YAML gives the bare value. Up to `fea0b2c5630b` multi-line values were not
   masked properly: see "Throwaway credentials in four public logs of run 1" below.

A job passes only when every required step exits 0 and the checks find no problem (see "How a job
passes" in the [harness README](../../ci/fresh-install/README.md)).

**Run 1 ran on a weaker harness than the one described there** (head `29afd835c142`):
`packages.json` accepted any HTTP status for emqx-lock and emqx-main `:18083`, opendesign
`/api/health` and cf-tunnel `:18000`; the env file edits (n8n, homeassistant) were not steps, so
their results were not checked; there was no "required install step ran" guard; `summarize.py`
always exited 0 (run 1's summary job was green with two failed jobs); `k8s-no-cluster.sh` ended in
`|| true`; and the runner preparation gates were recorded, not enforced. The data run 1 recorded
meets the final criteria: all four of those URLs answered 200, every required install step of the
16 passing jobs exited 0, `install-k8s` exited 0 (so `k8s-no-cluster.sh` did not run), n8n's smoke
shows queue mode with the worker and the webhook processor, and the gate facts were met in all 18
jobs. It cannot confirm two things: that Home Assistant's edits `HA_PRIVILEGED=false` and
`HA_TZ=Asia/Taipei` took effect (**unverified**), and restart counts (`NRestarts` was not
recorded). Nothing was re-run for this.

## Results

- Run 1: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803> (head `29afd835c142`): 18 jobs, 16 passed.
- Run 2: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663> (head `05625055b3f3`): only the two packages that failed in run 1, omnigent on 3
  separate fresh runners; the 16 others are not re-run.
- Run 3: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646> (head `cb20ce950b00`): the DNS join experiment behind the omnigent finding,
  and hc-watchdog once more as the end-to-end check of that head's harness changes. The job
  passed; the run's summary job failed because of a harness bug (with a single job,
  download-artifact unpacks the artifact one level higher than with several, and the summary
  listed the passed job as missing), fixed in `63fd1973441c`.
- Run 4: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315> (head `63fd1973441c`): omnigent on 4 more fresh runners with name-lookup
  probes inside its containers (diagnostic data; the install step still decides).
- Run 5: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120121946> (head `817a4cf684ee`): the bridge MAC experiment behind the omnigent finding; no
  package re-run.
- Run 6: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122509044> (head `deebc1f891ea`): the bridge MAC experiment again on another fresh runner,
  and the end-to-end check of the stricter runner preparation (it passed: Podman = lock, default
  storage, cgroups v2 with systemd).
- Run 7: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934> (head
  `666b035f6b23`), the fix round after the non-author acceptance: the masking self-test
  (`experiment:mask`) and the new entry emqx-backport. Both passed, and so did the summary job. The
  run is red only because of its [public-logs
  job](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934/job/161214363131):
  through its token it got no log of the run's own, already finished jobs (six attempts per job, 10
  s apart), so it found no collect step. The same check run by hand after the run (`public-logs.sh
  52135114934`) passed for both job logs; the job was then removed from the workflow, and the check
  is now a tool run by hand after a run, not an automatic step (see the harness README).
- Run 8: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52149627094> (head `fb7658db9be5`), the polish round of
  2026-12-28: the masking self-test (`experiment:mask`) again, because `collect.sh` and
  `credentials.py` changed (the file scrub fails closed; a password inside a URL gets its own mask
  under any key), now with URL shapes and a failing file scrub. It passed; no package ran.
- Run 9: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52155067962> (head `8b4ada82eb96`), the fix round of the polish
  after the non-author acceptance: the masking self-test again, because `credentials.py` changed (a
  URL inside one-line JSON or YAML gives the bare query value, not the value with the JSON
  punctuation after it) and so did `mask-check.py` (stricter failing-scrub checks), now with a
  one-line JSON secret. It passed; no package ran.
- Run 10: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52163283028> (head `91981a4ca383`), 2026-12-28: the masking
  self-test again, because `credentials.py` changed (no value found in a URL keeps JSON punctuation
  or a trailing backslash; a URL inside a JSON string with escapes is also read with the escapes
  undone), now with a secret holding JSON inside a JSON string. It passed; no package ran.

Two runs repeated work that had already passed, one runner each: hc-watchdog in run 3, as the
end-to-end check of that head's harness changes (the install-step guard, the recipe guard and the
host-name scrub change every job), and the bridge MAC experiment in run 6, as a second sample on the
other runner fleet and the end-to-end check of the stricter runner preparation. Run 7 repeated no
passed entry: the masking fix is checked by a self-test and by a new entry. Runs 8, 9 and 10
repeated none either: each ran the self-test again because the code it checks had changed. Runs of
heads whose `run-only.txt` selects nothing (documentation only, such as 52137742853, 52150304044
and 52156044598) ran only the plan job, which selected nothing, and have no number here.

| Package (job) | Repository | Commit | Result | Job | Steps that prove it |
| --- | --- | --- | --- | --- | --- |
| n8n | Woow_podman_n8n | `0c8ac412d0aa` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529096) | install-first-run, install (smoke: "all checks passed"; queue mode with webhook processor, 7 containers), checks |
| emqx-lock | Woow_podman_emqx | `937ab4b15fb7` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529087) | install (`--without-ngrok`, smoke), checks (5 broker ports, dashboard 200) |
| emqx-main | Woow_podman_emqx | `25a2352d24a7` (main head at 2026-12-27T12:15Z; still the head at 14:17Z) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529162) | install (smoke), settings-engine (`scripts/settings.py get`: engine = the vendored engine version), checks |
| emqx-backport | Woow_podman_emqx | `937ab4b15fb7` (lock) + the cleanup line of `a0f1eac0f295` as a recorded backport (the EMQX unit as the first image ships it: one part of that image, not the whole image) | **pass** | [run 7](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934/job/161213252557) | backport (blob checked; the line added after `[Service]`), install (smoke), backport-in-unit (the line once, right after `[Service]`, in the installed `emqx.container`, and once in the generated `emqx.service`), leftover-joiner (a leftover broker with a dependent entrance container: without the line `emqx.service` did not start, exit status 125, and the leftovers stayed; with the line both units started and both containers were healthy; smoke 16 passed, 0 failed, 1 warning: the package's own note that `podman inspect` shows the env-type dashboard secret), checks |
| homeassistant | Woow_podman_homeassistant | `b0de21826827` (lock = PR #7 merge) | **pass** (with a stand-in image) | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529147) | install-first-run, install (`--with-matter --without-mcp`, smoke), checks (`/manifest.json` 200) |
| litellm | Woow_podman_litellm | `a8e6d748b2ae` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529077) | install (image built from the pinned commit, smoke), checks (`/health/liveliness` 200) |
| hermes | Woow_podman_hermes | `4fb676c93285` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529120) | install (`--no-llm`, image built in the job, smoke), checks (`/health` 200) |
| nextcloud-lock | Woow_podman_nextcloud | `19a76095e00f` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529166) | install-first-run, install (smoke), checks (`/status.php` 200); informational record: the Office admin paths are not refused at the gateway (302, 401, 403, 400; one 404) |
| nextcloud-284266 | Woow_podman_nextcloud | `284266aa33c1` (maint/image-v1, PR #13 merge) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529097) | install-first-run, install (smoke), office-admin-console (required: all 7 admin paths answer 404, both editing paths 200), checks |
| odoo | Woow_podman_odoo | `c578b8ab9d7d` (lock) | **pass** (package default images) | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529129) | install (gateway on, smoke), checks (`/web/health` 200, gateway `/nginx-health` 200) |
| omnigent | Woow_podman_omnigent_package | `fa10bbb585e2` (lock) | **fail: package defect 1** (the first install failed on 3 of the 4 fresh runners of runs 1 and 2, and on none of the 4 of run 4, which also probed from inside the runner container; the documented re-run passed every time) | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529187) (fail); run 2: [omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582494) (pass), [omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582474) (fail), [omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582557) (fail); run 4 (with lookup probes): [omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396287), [omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396253), [omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396280), [omnigent-4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396188) (all pass) | install (the first run decides), diagnose and install-rerun (informational: after the re-run, smoke 17 passed, 0 failed) |
| opendesign | Woow_podman_opendesign | `ba19a59e73a8` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529178) | install (`WOOW_OD_PASEO=off`, image built in the job, smoke), checks (`/api/health` 200) |
| headscale | Woow_podman_vpn_headscale_package | `f580cf123a0f` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529126) | install (headscale and headplane built in the job, smoke), checks (`/health` 200) |
| code-server | Woow_podman_code_server_package | `e7dbbea1a184` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529144) | install (`--no-build`, locked image by digest), smoke-full (`tests/smoke.sh` without `--quick`), checks (`/healthz` 200) |
| cf-tunnel | Woow_cloudflare_tunnel_webgui | `e6226c53db2c` (lock) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529158) | install-first-run, install (image built in the job, smoke), checks (web GUI 200) |
| mcp-admins | Woow_podman__mcp_server | `a63ba8574a8d` (the build commit the lock records for 8 admins) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529168) | build-images (the 8 admin images from the pinned commit), install-headscale, -emqx, -hermes, -n8n, -litellm, -nextcloud, -opendesign (each `manage.sh install` + smoke), install-k8s (passed outright), checks (8 admins healthy) |
| mcp-odoo-admin | Woow_podman__mcp_server | `b17fa3d7e4b4` (the build commit the lock records for the Odoo admin) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529252) | build-images, install-odoo (`manage.sh install` + smoke), checks |
| mcp-edge | Woow_podman_mcp_edge | `988662a51e66` (lock = PR #1 merge) | **pass** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529222) | install (smoke: the edge's routing rules), checks (`/healthz` 200) |
| hc-watchdog | Woow_podman_hc_watchdog | `f232c9fe6d15` (lock = PR #1 merge) | **pass once a container exists; fail on a host without containers (package defect 2)** | [run 1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529289) (fail: empty runner), [run 2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582466) (pass), [run 3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646/job/161151371694) (pass) | empty-host-dry-run (informational, exit 1: reproduces defect 2), workload-container (one container with a healthcheck), install (smoke: "socket ok; 1 running containers with a healthcheck, 1 healthcheck timers"), heal-test (the watchdog repairs a replaced private socket: daemon-reexec, socket answers again, healthcheck timers kept and created for a new container), checks |

Images in the passed jobs: every container that runs a public locked image ran **exactly the locked
image ID** (checked per container). Run 1's result files label n8n-webhook, n8n-worker and
n8n-worker-runners "built in this job or the package default" although n8n-webhook and n8n-worker
ran the locked n8n image ID (`c8d7cd6bf08e`, pulled by digest for the n8n container) and
n8n-worker-runners the locked n8n-runners image ID (`28c5a510d762`, pulled by digest for the
n8n-runners container); from `666b035f6b23` `checks.py` labels such containers "lock digest".
Locally built images (litellm, hermes-agent, nextcloud-app,
open-design*, headscale, headplane, woow-cf-tunnel, the 9 MCP admins) were built in the job from
the pinned public commit; their image IDs differ from the reference machine's because these builds
are not byte-reproducible.

Runner facts (every job): Ubuntu 24.04.5 LTS, runner image ubuntu-24.04 `20261129.29.1` (agent
`20261111.635`; the headers of all 40 jobs of runs 1 to 6), kernel 7.0 (`7.0.0-1020-azure`,
or `7.0.0-1018-aws` on GitHub's other runner fleet), Podman `4.9.3+ds1-1ubuntu0.2`
(= lock), systemd 255, cgroup v2 with the systemd cgroup manager, netavark, Quadlet present,
linger on, no container and no Quadlet unit before the package.

## Throwaway credentials in four public logs of run 1

**What happened.** Up to head `fea0b2c5630b`, `collect.sh` gave each multi-line podman secret to a
single `::add-mask::` command. GitHub masks only the first line of such a value, so its other lines
were printed in clear, and, because values were sorted longest first, before their own per-line
masks existed. In run 1 this put generated credentials into four public job logs: emqx-lock and
emqx-main (the line of the MQTT bootstrap CSV with the MQTT password), odoo (90 lines of the rendered
gateway config and odoo.conf, including `db_password` and `admin_passwd`) and code-server (its config
with the password). `public-log-check.py`, run over the public logs of all 30 package and experiment
jobs of runs 1 to 6, flags exactly these four (1, 1, 90 and 2 lines); runs 2 to 6 had no multi-line
secret.

**Exposure.** The values were generated inside those jobs on GitHub runners that no longer exist,
for packages installed only there; nothing from the reference machine or any device was involved.
The uploaded artifacts were clean (the file scrub worked; they expire on 2027-01-03). The logs of run
52105140803 were not deleted: deleting them would also remove the job logs this record cites, and
that decision is left to the owner.

**Fix (head `666b035f6b23`).** `credentials.py` registers one `::add-mask::` per line of every value,
plus the value of every credential-like `key = value` or `key: value` line and every field of a
credential-like CSV column; the joined multi-line value is used only to scrub the log files. Until
the masks are registered, the guard (`credentials.py guard`) lets nothing but mask commands and the
"masked N" line reach the console; any other line is withheld and fails the step, and no log is
printed or kept. `public-logs.sh`, a tool run by hand after a run (nothing runs it automatically),
reads the run's public job logs and fails when anything is shown between the start of a collect
step and its "masked N" line (run 7 had this check as a job of the run; that job got no job log of
its own run, so it became a tool to run by hand after a run). Unit tests: `distribution/tests/test_fresh_install_credentials.py`.

**Checked in run 7.** The self-test passed all seven checks. Three multi-line podman secrets of the EMQX, code-server and Odoo shapes, an env file and five values generated in the job gave 18 strings that must be masked; the inner `collect.sh` printed 18 single-line mask commands and nothing else before its "masked 21" line, with no mask missing; the log of a container that printed the secrets was collected and scrubbed; none of the 3 collected files held a secret line or value; and the guard stopped the output of the old masking code (negative control). In the public logs, the job's own collect step showed only "masked 21 generated credential values (18 single-line masks)" before its logs, and emqx-backport's only "masked 6 generated credential values (5 single-line masks)"; `public-logs.sh` over both job logs (run by hand after the run): nothing shown before "masked N". Job: [experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52135114934/job/161213252402).

**Polish (head `fb7658db9be5`, 2026-12-28).** The file scrub is now `credentials.py scrub`, and
`collect.sh` checks its exit status: the logs leave the artifact directory before anything else and
come back only when the scrub exited 0, so a failed scrub, or a step that stops before the scrub has
finished, prints no log and leaves none for the upload (the result files stay). A password inside a
URL gets its own mask under any key or none (`db_uri = postgres://u:PW@db/x` names no credential
key): the password of the URL's user information and credential-like query parameters, as written
and percent-decoded. Unit tests (made-up values) run `collect.sh` itself with stand-ins for every
outside command: a passing scrub, a failing one, and a step stopped during the scrub.

**Checked in run 8.** The self-test passed all 11 checks. Four podman secrets (the three shapes
above and a connection string under the plain key `db_uri`), an env file with a database URL under
a plain key and seven values generated in the job gave 21 strings that must be masked; the inner
`collect.sh` printed 21 single-line mask commands and nothing else before its "masked 24" line,
with no mask missing; both URL passwords had masks of their own; none of the 4 collected files (a
package log holding both URL passwords among them) held a secret line or value. The second inner
run, with a file scrub that fails, exited non-zero, printed one console line besides the masks and
no log, and left no file in its artifact directory (which line it was, the self-test did not check
until run 9). The job's own collect step
showed only "masked 24 generated credential values (21 single-line masks)" before its logs. In the
kept artifact the printing container's URL line reads
`connecting to postgresql://other:***@elsewhere:5432/app?sslmode=disable`; in the public log it
reads `connecting to ***elsewhere:5432/app?sslmode=disable`: the public log shows the URL's scheme
and user masked as well (an observation; the cause was not confirmed). `public-logs.sh 52149627094`, run by hand after the
run: nothing shown before "masked 24". Job: [experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52149627094/job/161257302140).

**Fix round of the polish (head `8b4ada82eb96`, 2026-12-28).** The non-author acceptance found that
a URL inside one-line JSON gave its query value with the JSON punctuation after it
(`{"url":"https://h/x?token=T"}` gave `T"}`), so the bare value had no mask of its own and a log line
`token=T` was neither masked nor scrubbed. `credentials.py` now reads each URL up to a quote or an
angle bracket, and also as far as the URL syntax allows (for a password that holds such a
character), and keeps both readings; a later `@` in another JSON string no longer swallows a
user-information password either. It also found that the three failing-scrub checks passed for a
run withheld for any reason; they now also require the guard's "masked N" line and `collect.sh`'s
exact scrub failure message, and unit tests run the real `collect.sh` with stand-ins to show that a
run stopped by the guard and a run with an unreadable secret fail them.

**Checked in run 9.** The self-test passed all 13 checks. Five podman secrets (those of run 8 and a
one-line JSON secret whose URL holds a `token` query parameter), the env file and eight values
generated in the job gave 23 strings that must be masked; the inner `collect.sh` printed 23
single-line mask commands and nothing else before its "masked 26" line, with no mask missing; the
two URL passwords and the token had masks of their own; none of the 4 collected files (the package
log holds both URL passwords and `token=` with the token) held a secret line or value. The second
inner run, with a file scrub that fails, exited non-zero; besides its mask commands it printed the
guard's "masked N" line and one more line, `collect.sh: the file scrub did not exit 0: logs withheld
(not printed, not kept)`, then no log, and it left no file in its artifact directory. The job's own collect
step showed only "masked 26 generated credential values (23 single-line masks)" before its logs; in
the public log the printing container's lines read `calling the hook with token=***` and, as in run
8, `connecting to ***elsewhere:5432/app?sslmode=disable`. `public-logs.sh 52155067962`, run by hand
after the run: nothing shown before "masked 26". Job: [experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52155067962/job/161274779567).

**URL values without JSON punctuation (head `91981a4ca383`, 2026-12-28).** A value found in a URL
could still keep JSON or YAML punctuation: `{"url":"https://h/x?token=T","mode":"ro"}` also gave
`T","mode":"ro`, the YAML flow `{url: https://h/x?token=T, mode: ro}` also gave `T,`, and a URL inside a
JSON string with backslash-escaped quotes (`{\"url\":\"https://h/x?token=T\"}`) gave only `T\`, so
there the bare `T` had no mask of its own. `credentials.py` now ends each JSON or YAML string at its
closing quote (a quote, with the backslashes that escape it, before a comma, a closing bracket, a
colon or the end of a line), removes the quotes before a value and the punctuation and backslashes
after it (as written and percent-decoded), and also reads the text with its JSON string escapes
undone (`\"`, `\\`, `\/`, `\u0020` to `\u007e`; up to three levels deep). Unit tests (made-up values)
check the exact values for each shape. The self-test gets a sixth secret, JSON inside a JSON string
whose URL holds another token; the printing container prints that token alone, and the package log
holds it.

**Checked in run 10.** The self-test passed all 13 checks. Six podman secrets (those of run 9 and
the JSON-inside-a-JSON-string secret), the env file and nine values generated in the job gave 25
strings that must be masked; the inner `collect.sh` printed 25 single-line mask commands and nothing
else before its "masked 28" line, with no mask missing; the two URL passwords and both tokens had
masks of their own; none of the 4 collected files held a secret line or value. The second inner run,
with a file scrub that fails, exited non-zero; besides its mask commands it printed the guard's
"masked N" line and `collect.sh`'s scrub failure message as its only other line, then no log, and it
left no file in its artifact directory. The job's own collect step showed only "masked 28 generated
credential values (25 single-line masks)" before its logs; in the public log the printing
container's lines read `calling the hook with token=***` and `calling the escaped hook with
token=***`. `public-logs.sh 52163283028`, run by hand after the run: nothing shown before "masked
28". Job: [experiment-mask](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52163283028/job/161301066618).

## Package defects found

### 1. Woow_podman_omnigent_package `fa10bbb585e2`: the first install can fail at the admin settings

**What happens.** On a clean host, `scripts/install.sh --yes` creates and starts every unit, sees
`/health` answer 200 and right away runs `scripts/admin-sync.sh` once: a new process inside
`omnigent-server` that opens a new connection to `omnigent-postgres`. On 3 of the 4 fresh runners
of runs 1 and 2 this ended about 22 s later with
`ERROR: the admin settings were not applied: could not apply the admin settings (OperationalError)`
and install.sh exited 1 before its smoke checks (run 1 had no probe; run 2 had only a watcher
inside `omnigent-server`, once a second). None of the 4 runners of run 4 failed; run 4 resolved
names every 0.5 s from inside both `omnigent-server` and `omnigent-runner` (see below why these
figures are kept apart).

**Evidence.**

- [Run 1, omnigent](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529187): install exit 1 with that message.
- Run 2, three fresh runners: [omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582494) passed (admin-sync ran 2.4 s
  after the runner container started: "'admin' already matches the settings");
  [omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582474) and [omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582557) failed the same way.
- [Run 4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315), four more fresh runners with lookup probes inside the containers: all four
  passed (see "Platform finding" below).
- Timeline, omnigent-2 (UTC, from the step log, the unit journals and the watcher): 13:17:21.3
  install.sh restarts every unit; 13:17:34.27 to .33 the `omnigent-runner` container is created
  and started (the `UserNS=keep-id` image copy takes about 10 s before it); 13:17:34.36 `/health`
  200, 30 ms after the runner joined the network; 13:17:56.8 OperationalError. omnigent-3: runner
  started 13:18:25.515, `/health` 200 at 13:18:25.538, OperationalError 13:18:48.1.
- Watcher (`omnigent-db-watch.py`: once a second, inside `omnigent-server`, resolve
  `omnigent-postgres` and open a new database connection with a 5 s connect timeout): in both
  failing jobs the first probe after the runner start did not finish within 30 s. omnigent-2:
  probes from 13:18:10 on all succeeded. omnigent-3: the same probe, run by the diagnose step,
  started at about 13:18:57 (about 31 s after the runner start) and ended at 13:19:17 with
  `gaierror: [Errno -3] Temporary failure in name resolution` for the lookup (the lookup gave up
  after 20 s); the database connection of the same probe succeeded. omnigent-1: every probe from
  0.9 s after the runner start succeeded.
- PostgreSQL logged no error for these attempts; its connection logging is off by default, so this
  does not show whether they reached it. Run 1 had no watcher, so the watcher is not the cause.
- The documented re-run converges: `install-rerun` (informational) passed in both failing jobs
  (admin-sync "ok", smoke 17 passed, 0 failed).
- Platform: Podman `4.9.3+ds1-1ubuntu0.2`, netavark `1.4.0-4`, aardvark-dns `1.4.0-5` (Ubuntu
  24.04 packages, the versions the reference machine runs); network `omnigent` with DNS enabled;
  one aardvark-dns process.

**Cause.** Two parts.

- Likely trigger (inferred), in the platform (see "Platform finding" below). The failing runs
  recorded no MAC data, so this rests on the timing, the failure signature, the MAC change run 4
  saw at the runner's join (which caused no loss) and the reproduction of runs 5 and 6, where the
  MAC was changed on purpose: `omnigent-runner` joins the `omnigent` network last. With netavark
  1.4.0 its interface can become the network bridge's MAC address;
  `omnigent-server` keeps the old MAC in its ARP entry of the gateway, where aardvark-dns answers,
  and its name lookups get no answer until that entry is refreshed: 15 to 32 s when the change
  was made on purpose in runs 5 and 6 (8 changes of 8, the same `Temporary failure in name
  resolution`).
  The server's existing database connections go from container to container, not through the
  gateway, so `/health` keeps answering 200.
- In the package: `scripts/install.sh` (lines 222 to 239) waits for `/health` 200 and then runs
  admin-sync once; `scripts/admin-sync.py` reports any exception as "could not apply the admin
  settings (type)" and exits 1, with no retry. The runner starts about 30 ms before `/health`
  first answers 200, so if its join changes the bridge MAC, the single attempt falls into the
  window. The package's CI covers an upgrade from a legacy install and a VM cold boot, not a
  first install on a clean host; its legacy-install test fixture
  (`tests/rootless-legacy-fixtures.py`) already retries OperationalError with SQLSTATE none,
  08001, 08003 or 08006 when it seeds the database.

**Minimal reproduction.**

1. A clean GitHub-hosted `ubuntu-24.04` runner with rootless Podman 4.9.3, netavark,
   aardvark-dns and linger (`distribution/ci/fresh-install/prepare-runner.sh`).
2. `git clone https://github.com/WOOWTECH/Woow_podman_omnigent_package` and check out
   `fa10bbb585e2150f9758fd20a884e579e27df017`.
3. `scripts/install.sh --yes`: exit 1 with the message above on 3 of the 4 runners of runs 1
   and 2. Running it again exits 0 (smoke 17 of 17).

The platform part without package code, when the bridge MAC is changed on purpose:
`distribution/ci/fresh-install/bridge-mac-experiment.sh` on the same kind of runner (runs 5 and 6):
each of the 8 changes left a running container without name answers for 15 to 32 s.

**Suggested fix (for the package owner; nothing was changed in that repository).** In admin-sync,
retry transient connection errors (OperationalError with SQLSTATE none, 08001, 08003 or 08006: the
set the package's test fixture already retries) for up to about 120 s, well beyond the 15 to 32 s
window; or, before admin-sync, wait until `omnigent-postgres` resolves and accepts a connection from
inside `omnigent-server`.

**Effect on a new device.** When the first install fails this way, it stops with an error before
the smoke checks and the operator has to run install.sh again. Two figures, kept apart because the
conditions differ: **3 of 4** first installs failed in runs 1 and 2 (no probe in run 1, a
once-a-second watcher inside the server in run 2), the closer match for a device install; **0 of
4** failed in run 4, a diagnostic run whose probes resolved names every 0.5 s from inside
`omnigent-server` and `omnigent-runner`. That probe traffic
may itself shorten or prevent the stall (in run 4's omnigent-4 the server's ARP entry followed a
join-induced MAC change within about 0.24 s), so run 4's conditions may differ from a real device.
Pooled, 3 of 8 would understate the risk. Upgrades of existing machines were not tested here.

### 2. Woow_podman_hc_watchdog `f232c9fe6d15`: install fails on a host without any container

**What happens.** `scripts/install.sh` ends with `podman-hc-watchdog --dry-run` as its smoke check.
On a host where `podman ps -a` lists no container, `known_ids()` (`bin/podman-hc-watchdog`, line
243, called by `reconcile()` on every run) raises "podman ps -a listed no container; not deciding
what is an orphan", `main()` returns 1, and install.sh stops with
`install.sh: ERROR: podman-hc-watchdog --dry-run failed` (exit 1).

**Evidence.** [Run 1, hc-watchdog](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529289): install exit 1 with these two lines on
the empty runner. [Run 2, hc-watchdog](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582466): the same command run first
(`empty-host-dry-run`, informational) exits 1 with the same message; after one container with a
healthcheck is started (`workload-container`), `install` and `heal-test` pass.

**Minimal reproduction.** On a clean host with rootless Podman and no container: clone
`https://github.com/WOOWTECH/Woow_podman_hc_watchdog`, check out
`f232c9fe6d15df524cf4c3e938f4fe393cb36f33`, run `python3 bin/podman-hc-watchdog --dry-run`: it
prints the error and exits 1 (`scripts/install.sh` fails the same way).

**Suggested fix (for the package owner).** When there is no healthcheck unit, nothing can be an
orphan: skip the `podman ps -a` lookup and report "nothing to check" with exit 0; keep the refusal
for the case where healthcheck units exist but `podman ps -a` lists nothing.

**Effect.** Installing the watchdog before any application container fails. From the source (not
run separately here): on such a host, the timer (every 2 minutes) and the path unit would also
exit 1 on every run until a container exists.

## Platform finding: a bridge MAC change cuts name lookups for 15 to 32 s; a joining container can cause one

Not a package defect: it comes from netavark `1.4.0-4`, the version Ubuntu 24.04 ships and the
reference machine runs. It is the likely trigger of defect 1 (inferred: the failing runs recorded no
MAC data). Evidence in three steps (runs 3 to 6), then what it means beyond omnigent.

### Experiment: name lookups while a container joins (run 3)

Run 3, job [experiment-dns-join](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646/job/161151371681) (`dns-join-experiment.sh`; public images
by the locked digests, no package code): on a new Podman network with DNS, a probe container (the
omnigent-server image) resolved a peer container's name every 0.5 s, each lookup in its own
thread, while other containers joined: a 40 s control phase, then three times a container started
with `--userns keep-id:uid=1000,gid=1000` (the way `omnigent-runner` starts) and a container
without keep-id, 45 s apart.

| Phase | Lookups | Failed | Slower than 2 s | Longest |
| --- | --- | --- | --- | --- |
| control (nothing joins) | 80 | 0 | 0 | 0 ms |
| 3 joins with keep-id | 278 | 0 | 0 | 1 ms |
| 3 joins without keep-id | 271 | 0 | 0 | 0 ms |

**Result: no stall in this run.** A join alone does not cut lookups. Runs 5 and 6 show that a
change of the bridge MAC does, when the probe's cached MAC no longer belongs to the bridge; whether
a join causes such a change depends on the random MAC of the joining interface (this run did not
record the bridge MAC). Two more
observations from runs 1 and 2:

- The failure happened on both GitHub runner fleets: kernel `7.0.0-1020-azure` in run 1,
  `7.0.0-1018-aws` in both failures of run 2; the passing job of run 2 ran on `azure`. The
  experiment ran on `azure`.
- During the failing window, `omnigent-runner`, which had just joined, reached `omnigent-server`
  by name (its logins got HTTP 401 answers at 10 s intervals, until the operator account
  existed), while new processes in `omnigent-server` could not resolve `omnigent-postgres`.

### Probes inside the package's containers (run 4)

Run 4, <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315>: omnigent on 4 more fresh runners (all on the `azure` fleet) with
`omnigent-dns-probe.py`: inside `omnigent-server` and inside `omnigent-runner`, a lookup of
`omnigent-postgres` every 0.5 s (IPv4 only, and any family) for 180 s from each container's
start, with the container's ARP entry of its default gateway after each lookup. All 4 first
installs passed; 720 lookups per container and job, none failed, the longest took 20 ms. In
[omnigent-4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396188), the gateway MAC that `omnigent-server` saw changed at the moment
`omnigent-runner` started (13:54:31.5 UTC; the runner saw the new MAC from its start), and the
server's entry followed about 0.24 s after the runner first saw the new MAC, so no lookup failed
that time: the only join-induced MAC change observed in these runs caused no loss. In omnigent-1
the server's probe ran from 10 s before the join and the MAC it saw did not change. In omnigent-2
and omnigent-3 the server's first recorded lookup came 78 ms and 60 ms after the runner's probe
started, so a change at the join could not be observed there.

That change is a known netavark behaviour, fixed upstream in netavark 1.9.0 (commit
`730e1bffb6e0`, "bridge: force static mac on bridge interface"): the kernel gives a Linux bridge
the lowest MAC address of its ports, so a container that joins can change the bridge's MAC;
existing ARP entries keep the old MAC and packets sent to it are lost until the entry is
refreshed (the upstream report saw about 100 s). Ubuntu 24.04 ships netavark `1.4.0-4`, the
version the reference machine runs. Whether a join changes the MAC depends on the random MAC of
the joining container's interface, which fits a failure that hits some fresh installs and not
others.

### The bridge MAC change, made on purpose (runs 5 and 6)

Run 5, job [experiment-bridge-mac](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120121946/job/161163070316) (`bridge-mac-experiment.sh`; public
images by the locked digests, no package code; `azure` runner): the same probe, while the bridge's
MAC address was changed inside the rootless network namespace (`ip link set dev <bridge> address`),
twice to a MAC no port has (`a1`, `a2`, each time waiting until the probe's ARP entry showed it)
and twice away from it (`b1`, `b2`). The bridge had `arp_notify` 0 (no gratuitous ARP when its MAC
changes); the probe had the kernel's default neighbour settings (base reachable time 30 s, first
probe after 5 s, 3 unicast probes).

| Change | Lookups stalled from | First answer after the change | Stalled lookups (failed) |
| --- | --- | --- | --- |
| none (control, 30 s) | no stall | | 0 (0) |
| first MAC to `a1` | +0.3 s | +31.9 s | 63 (33) |
| `a1` to `b1` | +0.2 s | +23.7 s | 47 (17) |
| `b1` to `a2` | +0.2 s | +28.7 s | 57 (27) |
| `a2` to `b2` | +0.5 s | +23.0 s | 45 (15) |

Run 6, job [experiment-bridge-mac](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122509044/job/161171174170) (the same script on another fresh runner,
`aws` fleet; same `arp_notify` and neighbour settings): every change cut lookups again; the first
answer came back at +16.0 s (`a1`), +15.2 s (`b1`), +16.7 s (`a2`) and +14.8 s (`b2`); 4 lookups
failed with the same error, about 30 per change were answered only after 5 to 15 s.

**Result: every change of the bridge MAC (8 of 8, on two runners) left the running container
without name answers for 15 to 32 s.** Lookups in that window failed after 20 s with
`gaierror: [Errno -3] Temporary failure in name resolution`, the error of the omnigent failures,
or were answered only after 5 to 15 s. The probe's ARP entry of the gateway switched to the new
MAC when the answers came back.

### What it means beyond omnigent (for the owner; nothing was decided or changed)

- Every Podman network with DNS on this netavark version is exposed: when a container starts on a
  network (first install, update, or a restart by `Restart=always`), its interface's random MAC
  can become the bridge's MAC, and then the other containers on that network can lose name
  answers, for 15 to 32 s when the change was made on purpose (runs 5 and 6). How often a start
  does this was not measured: run 3's six joins showed no stall, and the one join-induced change
  observed (run 4) caused no loss. By the same mechanism, other traffic to the gateway (outbound
  connections) should be lost too; that was not tested here.
- A single attempt right after a container start, like omnigent's admin-sync, fails when it falls
  into the window; a step that retries for longer than the window does not. The 16 packages that
  passed were not examined for whether the window hit them.
- Possible directions, none tested here: a netavark with the upstream fix (1.9.0 or newer; the
  Ubuntu 24.04 archive has 1.4.0), a fixed MAC on each bridge (what the fix does), or retries in
  the packages for steps that run right after their containers start.

## What was not covered, and why

- **Woow_podman_woowtechbot**: internal only (the image contains the Google Antigravity runtime);
  never built or pulled in public CI.
- **Woow_native_os_pi_agent**: a native installer, not a Podman package; its pins include the
  Antigravity CLI.
- **Woow_cockpit** (and its containers `woow-cockpit-pwa`, `apporo-cockpit-pwa`): a system
  package (apt Cockpit and add-ons through sudo), covered by the image build lane. The EMQX job
  checks settings engine 2.0.8 only through `scripts/settings.py get`; the Cockpit page replay
  needs Cockpit 2026.12.27.1.
- **Private images**: Home Assistant's locked image is built from a private source; the job runs
  the public upstream base image it starts FROM (Home Assistant Core 2026.9.1) as a stand-in, so
  the WOOWTECH preinstall layer and `homeassistant-mcp` are not covered. Odoo's locked images come
  from a private PaaS base and registry; the job runs the package's own default public images
  (official Odoo 18.0-20260817, pgvector PostgreSQL 16).
- **External authorizations** (accounts, tokens, hardware): real Cloudflare tunnels
  (`apporo-cockpit-tunnel`, the cf-tunnel token), ngrok (`headscale-ngrok`, EMQX's tunnel), VPN
  peers, Tailscale, model provider sign-ins and LLM keys, SMTP and public URLs, k8s cluster
  credentials, Zigbee and Bluetooth devices.
- **Upgrades and existing data**: every job is a first install on a clean runner; upgrades from
  earlier package versions and the reference machine's live data were not exercised.
- **EMQX as the first image ships it**: emqx-lock tested `937ab4b` alone. The decided first image
  adds the upstream cleanup line of `a0f1eac` as a recorded backport (this supersedes the earlier
  "never re-applied" wording, which meant the reference machine's hand-made variant: that is still
  never copied). The new entry emqx-backport covers that combination, the EMQX unit of the first
  image and not the rest of that image (run 7, pass), including a broker start with a leftover
  entrance container made by hand; not covered: ngrok, a real unclean shutdown, and the first image
  build's own patch step (there the build applies the backport; here `apply-backport.py` applies the
  same recorded line to the same blob).
- **The signed release path of the MCP admins**: they were installed with
  `manage.sh install --skip-release-signature`, whose gate only checks the image labels against the
  clean checkout; the signed path (`--release-manifest` and `--source-checkout`) never ran.
- **Other hardware**: the runners are x86_64 virtual machines; ARM devices and real peripherals
  were not covered.
- **Byte-identical images** for the locally built ones (see above), and the reference machine's
  host-local edits (never re-applied by hand: they are dropped or already fixed upstream; the EMQX
  cleanup line reaches the first image only as the recorded upstream backport above).
- Per package, `not_covered` in [packages.json](../../ci/fresh-install/packages.json) lists the
  details.
