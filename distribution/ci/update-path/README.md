# Update path run on GitHub-hosted runners

`.github/workflows/update-path-e2e.yml` runs the reference machine's next maintenance step for real on a
throwaway GitHub-hosted Ubuntu 24.04 runner, starting from the versions the reference machine runs (release lock
`distribution/releases/2026.12.27-rc1`, with its provenance), one step at a time:

1. **Owner sudo block** (`owner-sudo-step.sh`): pasted as one heredoc block into an interactive shell of a
   second sudo account, through a terminal. Cockpit refuses the main account, so on the reference machine the
   owner's Cockpit terminal is such an account and cannot read the main account's home; the block reads nothing
   from any home. As root, in a new root-owned 0700 temporary directory, it clones `WOOWTECH/Woow_cockpit`,
   checks out the pinned release by its full commit (`PIN_COMMIT`, `PIN_TREE`, `PIN_VERSION` in the block), checks
   `git rev-parse HEAD` (and the tree and VERSION), installs only when the installer's plan is the rehearsed one
   (6 files, no directories, no removals, no packages, brand woowtech, the backup timer stop and start), verifies,
   installs the Apporo parallel entrance again from the same checkout with its own Pi Web mode and configuration,
   and puts the 9 platform packages on hold.
2. **EMQX**: `upgrade.sh` from a checkout of `WOOWTECH/Woow_podman_emqx` main at run time (the SHA is recorded).
3. **Nextcloud**: `install.sh` from `maint/image-v1` at 284266aa.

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

A second job, `repro-emqx-password-log`, reproduces a finding of run 52127384081: MQTT clients that connect while
emqx.service stops get their password written to the broker's log (EMQX 5.8.9 logs the failed authentication
call with its arguments); the package's smoke test then fails on A8 (it searches the whole emqx.service journal),
so `upgrade.sh` rolls the EMQX update back, again on every later attempt. The job builds the same EMQX before
state, restarts the broker while 8 clients connect, runs the installed smoke test and then `upgrade.sh` at main
twice.

Files:

| File | What it does |
|---|---|
| `run.sh <phase>` | the phases of the workflow, one per step (`repro-emqx`: the reproduction job) |
| `owner-sudo-step.sh`, `.sha256` | the owner block (byte-identical to the one in the owner's instructions) |
| `refresh-cockpit-pin.py` | moves the pins to a newer Woow_cockpit release in one command, or refuses and says what a person must read first (below) |
| `ptypaste.py` | the terminal: pastes the block into an interactive shell of the second account like xterm.js does |
| `dryrun_gate.py` | the procedure's "the dry run must print exactly this" rule for EMQX and Nextcloud |
| `snapshot.py` | unit and container snapshots; what restarted between two of them |
| `results.py` | check records, downtime windows, the summary |
| `mqttlite.py`, `httpprobe.py` | the downtime probes and MQTT test data (stdlib only) |
| `nctest.py`, `cockpit_checks.py` | Nextcloud WebDAV data; Cockpit helper calls, logins and pages |
| `scrub.py` | `::add-mask::` for every generated credential, one single-line command each (a multi-line secret is masked line by line); scrubs the results before upload |
| `emqx-hand-edit.txt` | the reference machine's hand-made EMQX unit lines (resolved upstream by PR #18) |
| `expected-cockpit-after.sha256` | the installed files of the pinned release that its plan changes on the reference machine (public file hashes) |
| `requirements-playwright.txt` | hash-pinned test tooling for the Nextcloud package's own Office browser test |
| `office_edit.py` | the harness's own Office test: a new ODT opens in Collabora, typed text is saved back (waits for Collabora instead of reading the word count at once) |

Moving to a newer Woow_cockpit release: `python3 refresh-cockpit-pin.py` (from this directory; `--dry-run` to only
look, `--check` to only ask whether the pinned release is still the newest). It finds the newest release (the
`release/<version>` branches and the release pull requests merged into main), prints what changed in the installed
files since the pinned one, and rewrites the pins in `owner-sudo-step.sh` (and its `.sha256`), `run.sh` and
`expected-cockpit-after.sha256` when only installed file content changed: the same installer flags, no change to the
parallel entrance installer or the service helper, the same plan files. Otherwise it refuses and writes nothing. A
helper, parallel entrance or installer change that a person has read and found harmless for the owner block is
passed with `--reviewed helper` (or `parallel-ingress`, `installer`); new installer flags or other plan files need
hand edits of the owner block first. Then push: this workflow runs again, and only a passed run makes the new block
the one the owner gets. Unit tests: `distribution/tests/test_update_path_refresh_pin.py`.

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

Acceptance record of the green run: `distribution/docs/acceptance/update-path-2026-12-27.md` (and `.zh-TW.md`).
