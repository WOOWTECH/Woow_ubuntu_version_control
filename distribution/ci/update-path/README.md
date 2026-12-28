# Update path run on GitHub-hosted runners

`.github/workflows/update-path-e2e.yml` runs the reference machine's next maintenance step for real on
throwaway GitHub-hosted Ubuntu 24.04 runners, starting from the versions the reference machine runs (release lock
`distribution/releases/2026.12.27-rc1`, with its provenance), one step at a time. The whole path runs as N samples
(job `update-path`, at most 2 at a time; N is the dispatch input `samples`, 1 to 6, default 2, also on a push to main
that changes the workflow, this folder or the release lock; a full acceptance run uses 6, as run 52207324200 did; the later validation
run of the harness fixes ran 2), each on a fresh runner:

1. **Owner sudo block** (`owner-sudo-step.sh`): pasted as one heredoc block into an interactive shell of a
   second sudo account, through a terminal. Cockpit refuses the main account, so on the reference machine the
   owner's Cockpit terminal is such an account and cannot read the main account's home; the block reads nothing
   from any home. As root, in a new root-owned 0700 temporary directory, it clones `WOOWTECH/Woow_cockpit`,
   checks out the pinned release by its full commit (`PIN_COMMIT`, `PIN_TREE`, `PIN_VERSION` in the block), checks
   `git rev-parse HEAD` (and the tree and VERSION), installs only when the installer's plan is the rehearsed one
   (6 files, no directories, no removals, no packages, brand woowtech, the backup timer stop and start), verifies,
   installs the Apporo parallel entrance again from the same checkout with its own Pi Web mode and configuration,
   and puts the 9 platform packages on hold.
2. **EMQX**: `upgrade.sh` from a checkout of the EMQX candidate: the commit of `WOOWTECH/Woow_podman_emqx`
   `refs/pull/24/merge` (main + the start gate of the MQTT listeners: the broker boots without them and
   `config/listener-gate.sh`, the unit's `ExecStartPost=`, opens them once authentication and authorization are
   ready; the unit's `ExecStop=` closes them before the broker stops). PR #24 was merged on 2026-12-28, so the
   candidate is now `main` at the time of the run.
3. **Nextcloud**: `install.sh` from a checkout of the Nextcloud candidate: the commit of
   `WOOWTECH/Woow_podman_nextcloud` `refs/pull/17/merge` (`maint/image-v1` + the bridge MAC pin before any restart
   and at every gateway start, the wait until the app answers after a restart, occ calls retried with their error
   shown).

The job `candidates` (`candidates.py resolve`) resolves both merge refs once per run: commit, tree, parents and the
git object of every product path (`scripts/`, `quadlet/`, `systemd/`, `config/`, the `Containerfile`). Every job
tests those commits; when a merge ref has moved on meanwhile, a job fetches the recorded commit by its SHA or merges
the same two parents again and requires the same tree (`candidates-used.json` says which). The last job,
`aggregate`, puts every sample and the reproduction job into one table (`aggregate.py --min-samples N`: at least N
passed samples, the workflow passes N for its N samples; the reproduction job's results must be there and pass, its
positive control included; over all of them no silent `install.sh` stop, no bridge MAC change, no accepted bad login,
no password in a log, no start gate error) and resolves the candidates again (`candidates.py compare`): their product
paths must still be the tested ones. Once
a pull request is merged, GitHub drops its merge ref; `candidates.py` then takes the base branch head, which holds the
pull request head (EMQX PR #24 was merged during run 52207324200: main `cdc9036` has the tested tree).

Before state: the platform packages at the lock versions (apt still offers all nine; a missing one would be
recorded), Cockpit add-ons 2026.12.12.2 with the two apps page files the reference machine got by hand, an Apporo
parallel entrance installed from the commit its record names (placeholder public origin), EMQX 937ab4b1 plus the
same hand-made `ExecStartPre` line, Nextcloud 19a76095, each through its documented install path.

Test data: an MQTT retained message and a persistent session, a Nextcloud user with a file, an EMQX setting saved
through the Cockpit settings backend (after step 2: EMQX 937ab4b1 has no settings contract).

After each step: measured downtime (MQTT connect loop and a steady client, EMQX dashboard, Nextcloud status.php,
Collabora discovery, the Apporo entrance, the main Cockpit), test data intact, which units restarted against the
rehearsal's prediction, the EMQX settings replay bound by the pinned Cockpit release (engine 2.0.8), both entrances
serving the pinned release's apps page files, the 9 holds.

EMQX checks after each broker restart (step 2 and the settings save): the start gate's journal lines (every gate
start ends with "authentication and authorization are ready: opened the MQTT listeners", no ERROR), the broker's
hooks after the open (the authenticate hook of `emqx_authn_chains` and the authorize hook of `emqx_authz` in place,
their deny hooks gone, an authenticator configured, `boot_modules` back to the default, `tcp:default` running), the
MQTT and dashboard passwords counted (never shown) in every journal since the step started and in the broker's
container log (`emqxcheck.py pwcount`), no bad login accepted (a bad-login probe runs from the probes start to the
end: the right user with a wrong password, no credentials, an unknown user; `mqttlite.py badprobe`), and the client
gap of the restart. The bad-login probe's wrong password is generated once per job and masked and scrubbed like
the other generated values (EMQX 5.8.9 writes a failed login's password to its log while it stops, so the
reproduction job's control broker logs it). Nextcloud checks of step 3: `install.sh` exits 0 at the first run and
never stops without a message, the bridge of `nextcloud-network` keeps its MAC address (polled every 0.1 s inside the
rootless network namespace, `bridgewatch.py`; the watcher writes a heartbeat line every second and a last line when
it is told to stop, and the check fails when its lines end before the window does, step 3 plus the settle time, or
leave a gap above 5 s) and is fixed afterwards (`addr_assign_type` 3), `install.sh` logs the pin before its first
restart line (`bridgewatch.py pin-order`) and the gateway's start logs it too, and the `status.php` downtime of each
sample (`nc-step3.json`).

A second job, `repro-emqx-password-log`, shows a finding of run 52127384081 as a control: MQTT clients that connect
while emqx.service stops get their password written to the broker's log (EMQX 5.8.9 logs the failed authentication
call with its arguments); the package's smoke test then fails on A8. The job builds the same EMQX before state
(937ab4b1), restarts the broker while 8 clients connect as fast as they can until the password appears, and runs the
installed smoke test (A8 must fail). The same leak is the positive control of the password count every sample uses:
`emqxcheck.py pwcount --expect-found mqtt` over the control's restarts only must count the MQTT password above 0.
Then, on that machine (the password stays in its journal) and under the same load, the EMQX candidate: `upgrade.sh`
(must pass: its A8 counts the broker run since `upgrade.sh` started and reports the earlier password as a warning), 5
restarts, and per broker start the start gate, the hooks, the password counts since the upgrade started, the
bad-login probe and the client gap.

Retired: the job `measure-nextcloud-stall` (removed from the workflow after run 52175936288; the phase stays in
`run.sh`) measured a finding of runs 52161599630 and 52164090132: right after
`install.sh` restarted `nextcloud-office` and `nextcloud-gateway`, the Nextcloud app did not answer for 38 s and 20 s,
and in the first run `install.sh` exited 1 without a message (its next `occ` call failed in that window and its
output goes to `/dev/null`). The job builds the same Nextcloud before state (19a76095) and runs `install.sh` 16 times,
alternately at 284266aa (step 3) and back at 19a76095: the scripts are identical in both commits, and every run
restarts the same two units, so every run is a sample of step 3's window. Probes: `status.php` through the gateway
every 0.25 s, and `ncprobe.php` inside the app container (PostgreSQL and Redis by name, by address, and the name
lookups alone, every second). After each run it keeps Nextcloud's own log entries of the run; an `install.sh` that
stops is run once more, as the owner would. Last, the stop of run 52161599630 on purpose: the network's name server
(`aardvark-dns`) is stopped (SIGSTOP) for 30 s as soon as `install.sh` prints its status line, an `occ status` in
that window shows what the silent call meets, and after the name server runs again the same `install.sh` runs once
more. The main job's step 3 still records the same probes and log entries, and runs `install.sh` once more if the
first run stops (the written procedure's safety net; the first exit code still decides the step). The cause was found
by the Nextcloud package's own CI (PR #17): the bridge moved its MAC address when containers joined or left, which
the package now prevents.

Files:

| File | What it does |
|---|---|
| `run.sh <phase>` | the phases of the workflow, one per step (`repro-emqx`: the reproduction job; `measure-nextcloud`: the retired measurement job) |
| `candidates.py` | resolves the package candidates (pull request merge commits, or the base branch head of a merged pull request; trees, parents, product paths) once per run; compares the candidates' product paths now with the tested ones |
| `emqxcheck.py` | EMQX checks: start gate journal lines, the hooks after the open, password counts in the logs (a positive control with `--expect-found`), bad logins, client gap per restart |
| `bridgewatch.py` | the bridge MAC address of `nextcloud-network` around step 3 (watch inside the rootless network namespace with a heartbeat, analyze with the watcher's coverage, the pin's order in `install.sh`'s log) |
| `aggregate.py` | one table over every sample of a run and the run's acceptance |
| `owner-sudo-step.sh`, `.sha256` | the owner block (byte-identical to the one in the owner's instructions) |
| `refresh-cockpit-pin.py` | moves the pins to a newer Woow_cockpit release in one command, or refuses and says what a person must read first (below) |
| `ptypaste.py` | the terminal: pastes the block into an interactive shell of the second account like xterm.js does |
| `dryrun_gate.py` | the procedure's "the dry run must print exactly this" rule for EMQX and Nextcloud |
| `snapshot.py` | unit and container snapshots; what restarted between two of them |
| `results.py` | check records, downtime windows, the summary |
| `mqttlite.py`, `httpprobe.py` | the downtime probes, the bad-login probe and MQTT test data (stdlib only) |
| `nctest.py`, `cockpit_checks.py` | Nextcloud WebDAV data; Cockpit helper calls, logins and pages |
| `scrub.py` | `::add-mask::` for every generated credential, one single-line command each (a multi-line secret is masked line by line); scrubs the results before upload |
| `emqx-hand-edit.txt` | the reference machine's hand-made EMQX unit lines (resolved upstream by PR #18) |
| `expected-cockpit-after.sha256` | the installed files of the pinned release that its plan changes on the reference machine (public file hashes) |
| `requirements-playwright.txt` | hash-pinned test tooling for the Nextcloud package's own Office browser test |
| `office_edit.py` | the harness's own Office test: a new ODT opens in Collabora, typed text is saved back (waits for Collabora instead of reading the word count at once) |
| `ncprobe.php` | runs inside the Nextcloud app container (`podman exec -u www-data ... php`): connects to PostgreSQL and Redis by name or by address, or only looks the names up; one JSON line per attempt |
| `ncstall.py` | what the Nextcloud app did around the restart: the `status.php` outage, the `ncprobe.php` samples, Nextcloud's own log entries (shortened, tokens replaced); the measurement job's run list and totals |

Moving to a newer Woow_cockpit release: `python3 refresh-cockpit-pin.py` (from this directory; `--dry-run` to only
look, `--check` to only ask whether the pinned release is still the newest). It finds the newest release (release
branches merged into main and merged release pull requests, by merge or squash; a release branch that is not merged
yet is not a release), prints what changed in the installed
files since the pinned one, and rewrites the pins in `owner-sudo-step.sh` (and its `.sha256`), `run.sh` and
`expected-cockpit-after.sha256` when only installed file content changed: the same installer flags, no change to the
parallel entrance installer or the service helper, the same plan files. Otherwise it refuses and writes nothing. A
helper, parallel entrance or installer change that a person has read and found harmless for the owner block is
passed with `--reviewed helper` (or `parallel-ingress`, `installer`); new installer flags or other plan files need
hand edits of the owner block first. Then push: this workflow runs again, and only a passed run makes the new block
the one the owner gets. The tool rewrites only the copies in this directory: a copy of the owner block outside this
repository (the owner's instructions, with the block's sha256, the expected file hashes and the expected version,
commit and tree in the lead's checks) is refreshed from this branch after the run passed. `--check` exits 0 when the
pinned release is the newest one, 3 when a newer release is merged (or something else needs a look first: main names a
newer VERSION than any release, no release found, a different tree), and 4 when a newer `release/<version>` branch is
not merged into main yet: wait, and ask again once it is merged (then refresh) or gone. Unit tests:
`distribution/tests/test_update_path_refresh_pin.py`.

Vendor packages (Node.js 20 from NodeSource) are not part of this update path: they reach devices through
`woow-release.py apply` (draft PR #15, `provenance.json`, `vendor_packages.update_path`). The runner installs the
reference machine's Node.js 20.20.2 from the official tarball only so that the Apporo entrance's Pi gateways run.

CI only: the scripts change the machine they run on (apt, sudo, users, systemd --user, podman). Nothing from a
real device goes into this run: public repositories at pinned commits, public images by digest, Node.js by its
published checksum, throwaway credentials generated in the job. Each credential, and each line of a multi-line
one, is registered with `::add-mask::` as soon as the step that creates it ends (installer output goes to a file
first and is printed only after that); the job checks that every line the masking step prints is a mask command.
The artifact holds logs and JSON only (retention 7 days); Nextcloud's short-lived WOPI access tokens are redacted
from the collected logs as well.

Runs up to commit `faa83cc` did not meet this: `scrub.py` printed the two-line EMQX bootstrap secret as one
`::add-mask::` command, GitHub registered only its first line (the CSV header), and the second line, the generated
MQTT user line with its throwaway password, appeared once in plain text in the `emqx-before` part of each job log.
The acceptance record lists those runs.

Acceptance record: `distribution/docs/acceptance/update-path-2026-12-27.md` (and `.zh-TW.md`). Unit tests of the
candidates run's tools: `distribution/tests/test_update_path_candidates.py`.
