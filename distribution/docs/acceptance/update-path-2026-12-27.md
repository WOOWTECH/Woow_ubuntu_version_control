# Update path acceptance: Cockpit add-ons, Apporo entrance, EMQX, Nextcloud (2026-12-27)

Traditional Chinese: [update-path-2026-12-27.zh-TW.md](update-path-2026-12-27.zh-TW.md).

The reference machine's next maintenance step was run for real, end to end, on throwaway GitHub-hosted runners.
Each run started from the versions the reference machine runs (release lock `distribution/releases/2026.12.27-rc1`
and its provenance) and used the written procedure's own commands, one step at a time.

**Result: the procedure works, with one product problem in the EMQX step.** Two full runs passed every check. One
run found that the EMQX update can roll itself back when an MQTT client connects while the old broker stops; a
separate job reproduced it on the first try (see [EMQX finding](#emqx-finding-a-connecting-clients-password-in-the-log-makes-the-update-roll-back)).

| | |
| --- | --- |
| Latest full run | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52130839828>, commit `faa83ccadc3c0aa0f7c3fefd7ef9f0c02fb05ad2`: 209 checks, 199 passed, 0 failed, 10 recorded for information |
| Earlier full run | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373>, commit `35be033`: 204 checks, 194 passed, 0 failed, 10 recorded |
| EMQX finding | run <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52127384081> (commit `72179e3`) failed in step 2; reproduced by job `repro-emqx-password-log` of run 52130839828 |
| Workflow | `.github/workflows/update-path-e2e.yml`, harness `distribution/ci/update-path/` (branch `feat/update-path-e2e-20261227`) |
| Runner | GitHub-hosted `ubuntu-24.04`: Ubuntu 24.04.5, kernel 7.0.0-1020-azure, 4 CPUs, 16 GB, systemd 255, podman 4.9.3 |
| EMQX main at run time | `25a2352d24a7973b200a1abdfa431c87ecfe1fe5` (all runs) |
| Owner block | `distribution/ci/update-path/owner-sudo-step.sh`, sha256 `ec94d9391608ab51d95664ba3d1e51bdd960d39805a69328706f08ec92dc7dc8` (the same bytes as the block in the owner's instructions) |

## Start state (as on the reference machine)

| Part | Version and how it was installed |
| --- | --- |
| Platform packages | cockpit, cockpit-bridge, cockpit-networkmanager, cockpit-packagekit, cockpit-storaged, cockpit-system, cockpit-ws 362-1~bpo24.04.1; cockpit-podman 124-1~bpo24.04.1; podman 4.9.3+ds1-1ubuntu0.2 (apt offered all nine lock versions) |
| Cockpit add-ons | 2026.12.12.2 (`457111554e`), plus the two apps page files the reference machine got by hand (from `29befbc911`) |
| Apporo parallel entrance | installed from `6cb2ca08b5` (the commit its record names), Pi Web mode `cloudflare`, its own configuration file; placeholder public origin `https://apporo.example.test` |
| EMQX | `937ab4b15f` through its installer, plus the same hand-made `ExecStartPre` line in `emqx.container` |
| Nextcloud | `19a76095e0` through its installer (Nextcloud app, database, Redis, Collabora, gateway) |
| Test data | an MQTT retained message (QoS 1) and a persistent session (clean session off, QoS 1 subscription); a Nextcloud user with a 256 KiB file (sha256 recorded) |

## Steps and results

Numbers are from run 52130839828; run 52122615373 in brackets where it differs.

| # | Step | Result | Measured downtime | Restarted (= prediction) |
| --- | --- | --- | --- | --- |
| 1 | Owner sudo block, pasted into a terminal of a second sudo account that cannot read the main account's home; sudo asks for that account's password: Cockpit add-ons 2026.12.27.1 from a root-only 0700 checkout of `f6f74cd53e` (HEAD, tree and VERSION checked; installs only if the plan is the rehearsed one), Apporo entrance installed again from the same checkout (plan, install, verify), 9 apt holds, firewall rules printed | passed (46 checks); one password prompt, answered once; the block ran 7.8 s [7.6 s] and exited 0 | Apporo entrance: one refused request (0.25 s probe interval, so under 0.5 s). Main Cockpit, EMQX, Nextcloud, Collabora: none | backup timer (stop, enable --now), `cockpit-apporo-pi-public`, `cockpit-apporo-pi-local`, `apporo-cockpit-pwa` (container replaced). Main Cockpit not restarted |
| 2 | EMQX `upgrade.sh` from a checkout of main at run time (`25a2352d24`), after the dry-run gate (the dry run must print exactly the rehearsed lines) | passed (35 checks); upgrade complete, smoke test 16 passed, 0 failed, 1 warning. See the EMQX finding: in run 52127384081 this step rolled back | MQTT connect loop 5.0 s [3.5 s], steady MQTT client 4.2 s [3.2 s], EMQX dashboard 5.5 s [4.3 s]. Others: none | `emqx.service`, `emqx-entrance.service` (containers replaced) |
| 2b | An EMQX setting saved through the Cockpit settings backend (log level warning to notice) | passed (10 checks); background run `succeeded`, new level in the env file, the running broker and the settings page | MQTT connect loop 4.8 s [3.8 s], steady MQTT client 4.2 s [4.0 s], EMQX dashboard 5.8 s [4.3 s]. Others: none | `emqx.service`, `emqx-entrance.service` |
| 3 | Nextcloud `install.sh` from `maint/image-v1` at `284266aa33`, after the dry-run gate | passed (31 checks); `build-app.sh` printed `localhost/woow-nextcloud:35.0.1-office2 is cached` and built nothing; smoke passed; Office edit test passed | Nextcloud status.php 0.5 s [6.0 s], Collabora discovery 4.5 s [4.0 s]. Others: none | `nextcloud-office`, `nextcloud-gateway` (containers replaced); Nextcloud app, database, Redis and cron not restarted |

Downtime is the longest time from a probe's first failed attempt to its next successful one, inside the step's
window (from its start to 20 s after its end); for the steady MQTT client, the longest time between losing and
regaining the connection. Probes: MQTT connect, CONNACK and disconnect every 0.25 s; one MQTT client that stays
connected; HTTP every 0.25 s to the EMQX dashboard, Nextcloud `status.php` (`installed` true, `maintenance` false)
and the Apporo entrance; every 0.5 s to Collabora `hosting/discovery` and the main Cockpit page.

### Checks after step 1 (owner block)

- The terminal: the block was pasted the way xterm.js pastes (bracketed paste), Enter pressed once; sudo asked for
  the second account's password once, the terminal typed it, and the password is not in the transcript (sudo does
  not echo it).
- RESULT block as printed in the terminal and in `/var/log/woow-owner-step/<time>.log` (root, group adm, mode 640):
  `cockpit installed 2026.12.27.1; verify=verified; drift=[]`, source commit, tree and VERSION as pinned,
  `parallel ... verify=verified: apporo:reinstalled`, `replay settings engine 2.0.8 bound in the installed helper:
  yes`, timer `enabled/active`, `holds held (9 packages)`.
- The installer's plan check (6 files, no directories, no removals, no packages, brand woowtech, timer stop and
  enable --now) and the parallel plan check (same source commit and tree, same configuration, writes only the
  entrance's own directory, shared backend and public access policy unchanged) both passed before anything changed.
- The temporary root checkout is gone; the 5 installed files match their release hashes; the newest source backup
  is the RESULT's backup_id; the installer record says 2026.12.27.1, brand woowtech.
- Apporo: the entrance record names `f6f74cd53e`; its recorded backend equals the installed helper; `verify` from a
  checkout of the same commit says `verified`; through the entrance (login by the entrance's own auth path) the new
  apps page file is served (sha256 `2f2d2c34...`); the Cockpit `Origins` line is unchanged.
- MQTT retained message and persistent session (queued message delivered) intact; the Nextcloud file intact.

### Checks after step 2 (EMQX)

- The hand-made line is gone; the packaged cleanup line replaces it; the hand-edited copy is kept by the installer
  and in the upgrade's unit snapshot; a second dry run of the same checkout has nothing left to change.
- `woow-emqx` healthy, image digest unchanged and equal to the lock's image; `emqx.service` NRestarts 0;
  `package-dir` points at the new checkout; the steady client reconnected by itself.
- Cockpit 2026.12.27.1 reads the EMQX settings: schema 2, engine 2.0.8. Bound replay: the new helper refuses a
  made-up run id as `stale-run` (it accepted the engine), and the 2026.12.12.2 helper refuses the same request as
  `replay-unsupported`. This is why Cockpit must be updated before EMQX.
- The 9 holds are in place; the retained message (disc storage) and the Nextcloud file are intact.

### Checks after step 3 (Nextcloud)

- `nextcloud-office.container` pins `--o:hexify_embedded_urls=false`; `gateway.conf` is the one of `284266aa33`; a
  second dry run has nothing left to change; the app container was not restarted (same ActiveEnterTimestamp).
- The gateway answers `200 200 404 404 404 404` on the six paths of the procedure (before: `200 200 302 401 401 403`).
- Office in a real browser (the harness's edit test, passed before and after the update): a new ODT opens in
  Collabora, its word count shows, typed text is saved and read back over WebDAV 2.4 s after saving.
- The Nextcloud user and file, the MQTT retained message and persistent session, and the EMQX log level saved through
  Cockpit are all still in effect; the 9 holds are in place.

### Recorded for information (not gates)

- The MQTT persistent session does not survive the broker restart of step 2 (EMQX 5.8.9 keeps sessions in memory;
  durable sessions are not enabled). Clients with clean session off must subscribe again after the EMQX update.
- Saving the log level restarts `emqx-entrance.service` together with `emqx.service` (the entrance unit is
  `PartOf=emqx.service`); the settings page names only `emqx.service`.
- The Nextcloud package's own browser test (`tests/office_browser.py`) fails on the runner before and after the
  update in the same way: it reads Collabora's word count the moment the document canvas appears, and the count shows
  about 0.5 s later. Its next step would also stop: the close button of Collabora's welcome overlay never becomes
  visible (the harness test closes the overlay with a click event on that button). The server side worked in every
  attempt (CheckFileInfo and GetFile answered 200).

## EMQX finding: a connecting client's password in the log makes the update roll back

What happens (EMQX 5.8.9, the image both 937ab4b1 and main use):

1. An MQTT client that logs in as the package's user connects while emqx.service is stopping (the window is short
   but real devices reconnect all the time).
2. EMQX logs the failed authentication call with its arguments, the client's password in plain text included:
   `[error] ... msg: failed_to_execute ... reason: badarg ... {ets,lookup,[emqx_authn_chains,'tcp:default']} ...
   failed_call: {emqx_authn_chains,authenticate,[#{... password => <<"...">>, username => <<"woow">> ...}]}`.
   The line lands in the emqx.service journal.
3. The package's smoke test (A8, the same in 937ab4b1 and main) searches the whole emqx.service journal for that
   password and fails, so `upgrade.sh` rolls the update back. The previous broker comes back healthy.
4. While the line stays in the journal, every later smoke test and upgrade attempt fails the same way.

Evidence:

- Run 52127384081: one connect probe (4 per second) reached the old broker during step 2's restart; smoke `FAIL A8`;
  `upgrade.sh: ERROR: upgrade failed and was rolled back; the previous version is running again`.
- Run 52130839828, main job: step 2 passed, but the restart of step 2b (the Cockpit settings save) wrote such a line
  (15:44:43). No check failed there (the settings save runs no smoke test); a later EMQX update would have.
- Run 52130839828, job `repro-emqx-password-log` (minimal reproduction, EMQX 937ab4b1 as on the reference machine):
  8 clients connecting, `systemctl --user restart emqx.service`: the password appeared in 60 journal lines on the
  first restart; the installed smoke test then failed on A8; `upgrade.sh` at main failed on A8 and rolled back on
  both attempts; the broker stayed healthy. Passwords were compared in-process; only counts and masked lines were
  recorded.

What it means for the procedure (decisions belong to the owner):

- Before step 2, count (never print) how often the package user's MQTT password appears in the emqx.service
  journal and the container log. Not 0 means step 2 will roll back.
- During step 2 the same can happen if a client connects at the wrong moment; `upgrade.sh` then rolls back by
  itself. Do not retry blindly: a retry fails the same way while the line is in the journal.
- The password itself now sits in the journal, readable by the account and by journal readers.
- Possible fixes, none applied here: the smoke test could only look at log lines of the current broker start; EMQX
  should not log the password (upstream); the journal lines go away only with journal rotation or deletion.

## Problems these runs found in the procedure (fixed)

1. **Owner block, Apporo reinstall (fixed; would have failed on the reference machine too).** The parallel
   installer runs podman as the service owner (`runuser`). Started from the root-only 0700 checkout, that process
   could not enter the current directory (`cannot chdir ... Permission denied`), the image pull failed and the
   installer's transaction put the entrance back (run 52120973508). The block now starts `manage.py` from `/` with
   its absolute path (the installer finds its source through its own file path).
2. **Why the Apporo reinstall is needed (confirmed).** In the same run, with the Cockpit part installed and the
   entrance not reinstalled, `verify` from the new source reported `Parallel ingress drift:
   usr/local/libexec/woowtech-cockpit-services`, and the entrance still served the old apps page.
3. Runner only (harness changes, nothing for the reference machine): `runner.temp` is not allowed in a job's `env`;
   the runner's `/etc/environment` sets `XDG_CONFIG_HOME` for every login, which made the second account's Cockpit
   bridge fail (removed in the runner preparation); the Apporo installer needs the owner's Quadlet directory to
   exist (it does on the reference machine); an MQTT test client bug; the Office baseline (above).

## Runner and reference machine: differences

- A fresh GitHub VM, not the reference hardware; fresh installs of the start versions instead of a machine that
  grew over time; only the four packages of this procedure are present (other services of the reference machine,
  and the main brand's PWA entrance, are absent; that entrance proxies Cockpit on the reference machine and needs no
  reinstall).
- A documentation-range address on a dummy interface (`192.0.2.10`) stands in for the LAN address.
- The terminal is a pseudo-terminal driver (`ptypaste.py`) that pastes like xterm.js (bracketed paste) and types the
  password at sudo's prompt, not Cockpit's terminal page in a browser.
- The runner's `XDG_CONFIG_HOME` line in `/etc/environment` was removed (see above).
- Node.js 20.20.2 from the official tarball (checksum checked) for the two Pi gateways; the Apporo entrance has a
  placeholder public origin, no tunnel and no Pi upstream behind it; the Quadlet directory was created before the
  entrance install.
- The Nextcloud app image `localhost/woow-nextcloud:35.0.1-office2` was built on the runner from the pinned base
  (the lock keeps the reference build as private material); the other images were pulled by the lock's digests.
- The only MQTT clients were the test probes (one connect loop at 4 per second and one steady client).
- Test credentials were generated in the job and masked; no file, secret or image from a real device was used.
  Nextcloud's short-lived WOPI access tokens are redacted from the collected logs.

## All runs

| Run | Commit | Result |
| --- | --- | --- |
| [52113785126](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113785126) | `cc7b34e` | workflow rejected: `runner.temp` in a job's `env` |
| [52113895548](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113895548) | `7f56ece` | before state: Cockpit login of the second account answered 500 |
| [52115831247](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52115831247) | `11fd272` | diagnosis: the runner's `XDG_CONFIG_HOME` made the Cockpit bridge read the owner's home |
| [52116881960](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116881960) | `c85d528` | before state: the Apporo installer needs an existing Quadlet directory |
| [52118051694](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118051694) | `9f993d9` | before state complete; the package's Office browser test failed (made informational) |
| [52119597802](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52119597802) | `5346e22` | test data: MQTT test client bug |
| [52120973508](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120973508) | `145f186` | step 1: Cockpit part passed; Apporo reinstall failed (procedure problem 1 above) |
| [52122615373](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373) | `35be033` | **passed**, all steps |
| [52127384081](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52127384081) | `72179e3` | step 1 (with the password prompt) passed; step 2 rolled back: the EMQX finding |
| [52130839828](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52130839828) | `faa83cc` | **passed**, all steps, with the password prompt and the Office edit test; the reproduction job confirmed the EMQX finding |

Each run's artifact (logs and JSON only, kept 7 days) holds every check with its output, the probe logs, the owner
terminal transcript and the owner block's log; the reproduction job's artifact is `repro-emqx-password-log`.

## Not covered by these runs

- Cockpit's terminal page in a real browser (the paste and the password prompt were driven through a pseudo-terminal
  as described above).
- The reference machine's other services, its real public origins, tunnels, Pi upstreams and real MQTT devices.
- A rollback of any step other than `upgrade.sh`'s own automatic rollback (seen in the EMQX finding).
