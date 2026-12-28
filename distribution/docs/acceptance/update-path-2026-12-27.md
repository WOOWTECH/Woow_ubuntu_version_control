# Update path acceptance: Cockpit add-ons, Apporo entrance, EMQX, Nextcloud (2026-12-27)

Traditional Chinese: [update-path-2026-12-27.zh-TW.md](update-path-2026-12-27.zh-TW.md).

The reference machine's next maintenance step was run for real, end to end, on throwaway GitHub-hosted runners.
Each run started from the versions the reference machine runs (release lock `distribution/releases/2026.12.27-rc1`
and its provenance) and used the written procedure's own commands, one step at a time. On 2026-12-28 the owner block
moved to the Cockpit add-ons release that was current then, 2026.12.27.2, and later that day to 2026.12.28.1 with a
new one-command pin refresh; the whole path was run again each time (see
[Cockpit release 2026.12.27.2](#cockpit-release-202612272-2026-12-28) and
[Cockpit release 2026.12.28.1](#cockpit-release-202612281-2026-12-28)).

**Result (2026-12-28, [package candidates](#package-candidates-2026-12-28)): the procedure works, and the two product
problems these runs found are fixed in the packages: with EMQX PR #24 (merged into main on 2026-12-28) and Nextcloud
PR #17 (a draft that waits for the owner), the whole path passed 6 of 6 times on fresh runners, with no password in
any log, no accepted bad login, no stop of `install.sh` and the bridge's MAC address kept in every step 3.** Before the
fixes: EMQX step 2 (a client that connects while the old broker stops gets its password written to the journal, and
`upgrade.sh` then rolls the update back) and Nextcloud step 3 (`install.sh` can exit 1 without a message while the
Nextcloud app stalls for 20 to 40 s after its restart of Office and the gateway: 1 of 3 full runs with 2026.12.28.1,
and 1 of 35 such restarts in CI in all). A smaller run later that day validated the harness fixes of the non-author
acceptance with the same candidates: 2 of 2 samples and the reproduction job passed (see
[Harness fixes](#harness-fixes-after-the-non-author-acceptance-2026-12-28)). Six full runs passed
every check: three with Cockpit 2026.12.27.1, the last of them after a fix round of the harness (see
[Fix round](#fix-round-2026-12-28)), one with Cockpit 2026.12.27.2 (see
[Cockpit release 2026.12.27.2](#cockpit-release-202612272-2026-12-28)) and two with Cockpit 2026.12.28.1 (see
[Cockpit release 2026.12.28.1](#cockpit-release-202612281-2026-12-28); the first run with that release stopped in
the Nextcloud step, described there, and the [second fix round](#second-fix-round-2026-12-28) measured that stall).
One run found that the EMQX update can roll itself back when an MQTT client connects while the old broker stops; a
separate job reproduced it on the first restart, in six runs (see
[EMQX finding](#emqx-finding-a-connecting-clients-password-in-the-log-makes-the-update-roll-back)).

| | |
| --- | --- |
| Harness fixes (validation run) | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52219339620>, commit `9fcf27459567772216e34cebca708c005242edff`: 2 samples of the whole path, each 244 checks, 227 passed, 0 failed, 17 recorded; the reproduction job 43 passed, 0 failed (its new positive control counted the control broker's leak 32 times); the table PASS and its final comparison passed; EMQX = main `cdc9036307f7` (PR #24 merged), Nextcloud = `refs/pull/17/merge` `3fac49c1` (see [Harness fixes](#harness-fixes-after-the-non-author-acceptance-2026-12-28)) |
| Package candidates run | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52207324200>, commit `15d0e712f16b7efcd82c4f4b991085c3ce01487d`: 6 samples of the whole path, each 244 checks, 227 passed, 0 failed, 17 recorded; the reproduction job 42 passed, 0 failed; EMQX = `refs/pull/24/merge` `76e3df83` (now main `cdc90363`, the same tree), Nextcloud = `refs/pull/17/merge` `3fac49c1` (see [Package candidates](#package-candidates-2026-12-28)) |
| Latest full run before the candidates | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52172716787>, commit `dbd8af84ceeeacaae5059e47b215f366b89abb6c` (Cockpit 2026.12.28.1, the [second fix round](#second-fix-round-2026-12-28)): 217 checks, 204 passed, 0 failed, 13 recorded for information |
| Earlier full run (Cockpit 2026.12.28.1) | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52164090132>, commit `b69a7c4`: 215 checks, 204 passed, 0 failed, 11 recorded |
| Nextcloud step-3 measurement | job `measure-nextcloud-stall` of run 52172716787 (12 `install.sh` runs) and run <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52175936288>, commit `42bba68` (16 runs and a forced stop; the other jobs skipped on purpose): passed, 39 checks each |
| Earlier full run (Cockpit 2026.12.27.2) | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52145126489>, commit `f30452a`: 213 checks, 203 passed, 0 failed, 10 recorded |
| Earlier full runs (Cockpit 2026.12.27.1) | **passed**: <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52137807532>, commit `2de0203` (the [fix round](#fix-round-2026-12-28)): 211 checks, 201 passed, 0 failed, 10 recorded; <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52130839828>, commit `faa83cc`: 209 checks, 199 passed, 0 failed, 10 recorded; <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373>, commit `35be033`: 204 checks, 194 passed, 0 failed, 10 recorded |
| EMQX finding | run <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52127384081> (commit `72179e3`) failed in step 2; reproduced by job `repro-emqx-password-log` of runs 52130839828, 52137807532, 52145126489, 52161599630, 52164090132 and 52172716787 |
| Workflow | `.github/workflows/update-path-e2e.yml`, harness `distribution/ci/update-path/` (branch `feat/update-path-e2e-20261227`) |
| Runner | GitHub-hosted `ubuntu-24.04`: Ubuntu 24.04.5, 4 CPUs, 16 GB, systemd 255, podman 4.9.3 (aardvark-dns 1.4.0-5, netavark 1.4.0-4); kernel 7.0.0-1020-azure (runs 52130839828, 52145126489 and 52164090132, both measurement jobs), 7.0.0-1018-aws (runs 52137807532, 52161599630 and 52172716787) |
| EMQX main at run time | `25a2352d24a7973b200a1abdfa431c87ecfe1fe5` (all runs up to 52175936288); the candidates run tested `refs/pull/24/merge` `76e3df8322894b4a8f8a1bd967e93272d0109ad9` instead, the tree of main `cdc9036307f7` after the merge |
| Owner block | `distribution/ci/update-path/owner-sudo-step.sh`, sha256 `845cd08909ec3cd93757d1c5e9e186228fe8df6c50e350e0dcbf02051c10cc44` since `1e93348` (Cockpit 2026.12.28.1, the same bytes as the block in the owner's instructions); `d87dcb1764a624d92c11c04e3ac313862d6f77cc383c4a762bf57a3205f9c932` in run 52145126489 (Cockpit 2026.12.27.2); `ec94d9391608ab51d95664ba3d1e51bdd960d39805a69328706f08ec92dc7dc8` in the runs before (Cockpit 2026.12.27.1) |
| Cockpit release in the owner block | 2026.12.28.1: commit `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45` (main's merge of Woow_cockpit PR #60), tree `902bcf94deb8a1aa1659a903dbed33319f508887`, since run 52161599630; 2026.12.27.2 (`f26173a7df1ebad0c0dcf7d224e0e3fa505f9d6e`, tree `7ad2f133b8514fe55cac2f3fcae879a74fcc3d6a`) in run 52145126489; 2026.12.27.1 (`f6f74cd53efb1f6603b0c501944d1bd17eb8c0df`, tree `74f6515661970aa9872733d83fa00e23c4dc6d97`) in the runs before |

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

This section describes the runs with Cockpit 2026.12.27.1. Numbers are from run 52130839828; run 52122615373 in
brackets where it differs. Run 52137807532 passed the same checks plus two new masking checks, with similar
downtimes; its numbers are in the [fix round](#fix-round-2026-12-28) section. The latest run, 52145126489 with Cockpit
2026.12.27.2, passed the same checks with that release's commit, tree and VERSION, plus two checks of the one installed
file that release changed; its numbers are in [Cockpit release 2026.12.27.2](#cockpit-release-202612272-2026-12-28).
Run 52164090132 with Cockpit 2026.12.28.1 passed them too, plus a check that the harness and the owner block pin the
same release; its numbers are in [Cockpit release 2026.12.28.1](#cockpit-release-202612281-2026-12-28).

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
  both attempts; the broker stayed healthy. The job compared passwords in-process, and its collected results hold
  only counts and the logged line with the password replaced by `***`. Its job log still showed the generated
  password once, through the masking defect described under [Fix round](#fix-round-2026-12-28).
- Run 52137807532, job `repro-emqx-password-log` (after the fix round): the same again. The password appeared in 39
  journal lines on the first restart; the installed smoke test failed on A8; `upgrade.sh` at main failed on A8 and
  rolled back on both attempts; the broker stayed healthy. No line of a secret appears in plain text in its job log.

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

## Fix round (2026-12-28)

A non-author review of the runs above found these problems in the harness and in this record. All are fixed or
added here; the procedure and the owner block did not change (the owner block's sha256 is still `ec94d939...`).

1. **A generated password in the public job logs (fixed in `2de0203`).** Up to commit `faa83cc`, the harness's
   `scrub.py` printed the two-line EMQX bootstrap secret (a CSV header, then the MQTT user line with its password) as
   one `::add-mask::` command. GitHub reads a workflow command only up to the end of its line, so it registered the
   header alone, and the user line with the generated throwaway password appeared once in plain text in the
   `emqx-before` part of the job log. Affected: runs 52118051694, 52119597802, 52120973508, 52122615373, 52127384081
   and 52130839828 (both jobs). Later lines of those logs show `***`, because each line was also registered as a mask
   right after. The password belonged to a broker on a runner that no longer exists (bound to a documentation address
   on a dummy interface) and is used nowhere else. Still, it broke this branch's rule to mask every credential before
   use, and earlier versions of this record said that all credentials were masked. Whether to delete those runs'
   logs is the owner's decision (a repository change outside this branch). Now `scrub.py` never prints a value with
   a line break as one command; each of its lines is masked on its own (unit tests
   `distribution/tests/test_update_path_scrub.py`, which fail on the previous version). The job also checks, after
   the EMQX and the Nextcloud install, that every line the masking step prints is a mask command.
2. **A weak step-2 check (fixed in `2de0203`).** `smoke test summary: 0 failed` searched the whole `upgrade.sh` log
   for `N passed, 0 failed`. In run 52127384081 it passed by matching the quick smoke test that `upgrade.sh` runs
   after its rollback (`10 passed, 0 failed, 0 warnings (quick)`), while the full smoke test had said `15 passed, 1
   failed`. Nothing passed that should not have (three other step-2 checks failed), but the check could read the
   wrong line. It now reads the last full smoke summary before `upgrade complete` and requires `0 failed` (tried on
   the logs of runs 52127384081: fails, and 52130839828: passes).
3. **Runner differences that were missing (added below):** the docker.io registry mirror, NetworkManager's unmanaged
   devices, and the second account's passwordless sudo during the preparation phases.

Run [52137807532](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52137807532) at `2de0203` ran the whole path again with these
fixes and **passed**: 211 checks, 201 passed, 0 failed, 10 recorded for information. Its reproduction job confirmed
the EMQX finding again. In both of its job logs no line of the EMQX bootstrap secret appears in plain text (counted,
never printed); the same count is 1 in each of the seven affected job logs listed above and 0 in the runs before
them.

| # | Result (run 52137807532) | Measured downtime | Restarted (= prediction) |
| --- | --- | --- | --- |
| Masking | after the EMQX install the masking step printed 6 lines and after the Nextcloud install 9, all of them mask commands (reproduction job: 5, all mask commands) | | |
| 1 | passed (46 checks); one password prompt, typed once; the block finished after 6.3 s and exited 0 | none on any probe (the Apporo entrance had no refused request this time) | backup timer (stop, enable --now), `cockpit-apporo-pi-public`, `cockpit-apporo-pi-local`, `apporo-cockpit-pwa` (container replaced) |
| 2 | passed (35 checks); last full smoke summary before `upgrade complete`: `16 passed, 0 failed, 1 warnings`; EMQX main still `25a2352d24` | MQTT connect loop 3.5 s, steady MQTT client 3.7 s, EMQX dashboard 4.0 s | `emqx.service`, `emqx-entrance.service` |
| 2b | passed (10 checks) | MQTT connect loop 3.5 s, steady MQTT client 3.2 s, EMQX dashboard 4.0 s | `emqx.service`, `emqx-entrance.service` |
| 3 | passed (31 checks); the app image was cached, nothing built; the Office edit test passed before and after | Nextcloud status.php 0.25 s (one failed request), Collabora discovery 2.0 s | `nextcloud-office`, `nextcloud-gateway` |

## Cockpit release 2026.12.27.2 (2026-12-28)

Lead decision: when the owner approves, the procedure installs the Cockpit add-ons release that is current then,
after a CI re-run. Woow_cockpit main got release 2026.12.27.2 after the runs above, so the owner block and the
harness moved to it and the whole path ran again.

- **Which commit.** The newest release at run time (2026-12-27 17:28 UTC) was 2026.12.27.2: main's merge of PR #57,
  `f26173a7df1ebad0c0dcf7d224e0e3fa505f9d6e`, with the tree of the release commit `ebef4e43` (`7ad2f133...`), VERSION
  `2026.12.27.2`. Main's head `892588394545` (PR #58: the Omnigent settings page writes feature flags the way the
  package stores them, full-width commas, upper case and repeats included) came after the release, did not change
  VERSION and is not part of any release, so it is not pinned and was not tested. Woow_cockpit has no tags; releases
  are the `release/<version>` branches, their merges into main and VERSION.
- **What changed since 2026.12.27.1 (`f6f74cd5`).** `apps-catalog/omnigent-settings.js` (the Omnigent settings page
  explains `features-too-many` in Chinese) and VERSION are the only installed files with new content; the parity
  pins (`app-settings/parity/`, not installed on devices), README, docs and tests changed too. The installer
  (`scripts/`), the parallel entrance installer (`parallel-ingress/`) and the service helper
  (`services/service-manager.py`, `BOUND_REPLAY_ENGINES` 2.0.3 to 2.0.8) are byte-identical.
- **What that means for the owner block.** Only the pin changed: full commit, tree and VERSION. The installer flags
  are the same. The plan check is the same: the release's own `plan` on a copy of the reference machine's installed
  files lists the same 6 files (README.md, app-settings.js, omnigent-settings.js, the helper, VERSION,
  installed.json), no directories, removals or packages, brand woowtech. The Apporo reinstall stays: the release notes
  skip it only where 2026.12.27.1 is already installed, and the reference machine still runs 2026.12.12.2, whose
  helper differs (the entrance records the helper it was built against). The settings engine binding is unchanged.
- **Harness.** New expected hashes for omnigent-settings.js (`f32bb157...`) and VERSION (`273841fd...`); the release
  version is one variable in `run.sh`; two new checks after step 1: the main Cockpit and the Apporo entrance both
  serve the new release's `omnigent-settings.js` (the main one from the common layer, the Apporo one from its own
  release copy).

Run [52145126489](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52145126489) at `f30452a`
**passed**: 213 checks, 203 passed, 0 failed, 10 recorded for information. EMQX main at run time was still `25a2352d24`. The unit tests of the branch (workflow `Reproducible Ubuntu distribution`,
223 tests) passed on the same commit.

| # | Result (run 52145126489) | Measured downtime | Restarted (= prediction) |
| --- | --- | --- | --- |
| 1 | passed (48 checks, the 2 new ones included); one password prompt, typed once; the block finished after 10.2 s and exited 0; RESULT `cockpit installed 2026.12.27.2; verify=verified; drift=[]`, source `f26173a7...` / `7ad2f133...` / `2026.12.27.2`, `parallel from 2026.12.27.2 (f26173a7...), verify=verified: apporo:reinstalled`, engine 2.0.8 bound, timer `enabled/active`, 9 packages held | Apporo entrance: one refused request (0.25 s probe interval, so under 0.5 s). Main Cockpit, EMQX, Nextcloud, Collabora: none | backup timer (stop, enable --now), `cockpit-apporo-pi-public`, `cockpit-apporo-pi-local`, `apporo-cockpit-pwa` (container replaced). Main Cockpit not restarted |
| 2 | passed (35 checks); last full smoke summary before `upgrade complete`: `16 passed, 0 failed, 1 warnings`; Cockpit 2026.12.27.2 reads the EMQX settings (engine 2.0.8); bound replay: the new helper accepts the engine (the made-up run id itself is refused as `stale-run`), and the 2026.12.12.2 helper refuses the same request as `replay-unsupported` | MQTT connect loop 4.75 s, steady MQTT client 4.26 s, EMQX dashboard 5.25 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 2b | passed (10 checks) | MQTT connect loop 4.25 s, steady MQTT client 4.4 s, EMQX dashboard 5.5 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 3 | passed (31 checks); the app image was cached, nothing built; the Office edit test passed before and after | Nextcloud status.php 2.0 s, Collabora discovery 5.5 s. Others: none | `nextcloud-office`, `nextcloud-gateway` |

The new checks after step 1: `omnigent-settings.js` through the main Cockpit (login as the second account) and
through the Apporo entrance, both 22858 bytes with sha256 `f32bb157...` (the release's file). The 5 installed files
match `expected-cockpit-after.sha256`; the installer record says 2026.12.27.2, brand woowtech; the Apporo entrance
record names `f26173a7`, its recorded backend equals the installed helper, and `verify` from a checkout of the same
commit says `verified`.

The reproduction job of the same run confirmed the EMQX finding again: the password appeared in 108 journal lines on
the first restart, the installed smoke test failed on A8, `upgrade.sh` at main failed on A8 and rolled back on both
attempts, and the broker stayed healthy. The main job's step 2 did not roll back this time.

Masking in this run: after the EMQX install the masking step printed 6 lines and after the Nextcloud install 9, all
of them mask commands (reproduction job: 5); in both public job logs no line of the EMQX bootstrap secret appears in
plain text (counted with the pattern of its user line, `<user>,<password>,false`, never printed: 0 in each).

## Cockpit release 2026.12.28.1 (2026-12-28)

Woow_cockpit main got release 2026.12.28.1 after run 52145126489, so the owner block and the harness moved to it,
this time with a tool that does the pin refresh in one command, and the whole path ran again.

- **Which commit.** The newest release at run time (2026-12-27 19:43 UTC) was 2026.12.28.1: main's merge of PR #60,
  `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45`, with the tree of the release branch head `2987656f`
  (`902bcf94...`), VERSION `2026.12.28.1`. It contains PR #58 (main's head at the previous refresh) and PR #59; main's
  head is the release merge itself.
- **What changed since 2026.12.27.2 (`f26173a7`).** Installed files with new content: `apps-catalog/omnigent-settings.js`
  (the Omnigent settings page normalises feature flags the way the package stores them: full-width commas, upper
  case, spaces, repeats), the service helper `services/service-manager.py` (installed as
  `/usr/local/libexec/woowtech-cockpit-services`: a protocol-1 value, used only by the Omnigent settings, that is
  longer than its limit or contains NUL is now answered with the package's own refusal code, such as
  `features-invalid` or `password-too-long`, and audited as `refused:<code>`, instead of a helper error; nothing is
  passed to the package) and VERSION. README, docs and tests changed too. The installer (`scripts/`) and the parallel
  entrance installer (`parallel-ingress/`, `pi-web-integration/`) are byte-identical; the helper's
  `BOUND_REPLAY_ENGINES` is unchanged (2.0.3 to 2.0.8) and its EMQX path (settings protocol 2) did not change.
- **What that means for the owner block.** Only the pin changed (full commit, tree, VERSION); the block's comments no
  longer name a release. The installer flags are the same, and the release's own `plan` on a copy of the reference
  machine's installed files lists the same 6 files, no directories, removals or packages, brand woowtech. The Apporo
  reinstall stays, and this time the release notes ask for it: the helper changed, so a host with the Apporo entrance
  runs `parallel-ingress/manage.py install` again from the same source after the common layer.
- **One-command refresh.** New `distribution/ci/update-path/refresh-cockpit-pin.py` finds the newest release (release
  branches merged into main and merged release pull requests, by merge or squash; a release branch that is not merged
  yet is not a release), prints what changed
  in the installed files since the pinned release, and rewrites the pins in `owner-sudo-step.sh` (and its `.sha256`),
  `run.sh` and `expected-cockpit-after.sha256` when only installed file content changed. New installer flags, other
  plan files or a helper that no longer binds engine 2.0.8 are refused; a change to the helper, the parallel entrance
  installer or the installer code is refused until a person has read it and passes `--reviewed`. Here it refused
  first (the helper changed); after the helper change was read (above), `--reviewed helper` rewrote the pins.
  `--check` answers whether the pinned release is still the newest one: exit 0 (OK), 3 (a newer merged release, or
  something to look at first) and, since the [second fix round](#second-fix-round-2026-12-28), 4 (wait: a newer
  release branch is not merged into main yet); every run records its answer in step 1, and the lead's check 0 uses
  it. Unit tests: `distribution/tests/test_update_path_refresh_pin.py` (27 tests on made-up release histories, 30
  since the second fix round); the branch's 250 unit tests passed on the run's commit.
- **Harness checks that could not fail (fixed).** `the terminal shows the same RESULT block` ran `grep ... | tail -n 1`
  in `bash -c` without pipefail, so it passed even when nothing matched; it now compares the 9 RESULT lines of the
  terminal transcript with those of the owner log and fails when either lacks them or they differ. Reading every other
  `bash -c` pipeline of `run.sh` the same way found five more: the expected-hash checks (before and after step 1)
  counted a fixed 5 or passed on an unreadable list, and now need one result line per listed file; the typed-password
  check now fails when the password file or the transcript is missing or grep fails; the temporary-directory check
  fails when `find` fails; the hand-edited copy check needs a copy in each of its two places (one was enough); the
  Apporo `verify` pipeline runs with pipefail. In the other pipelines the last command decides and fails on empty
  input, or the command exits explicitly. New: step 1 checks that the harness pins equal the owner block's `PIN_`
  lines.

Run [52164090132](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52164090132) at `b69a7c4` **passed**: 215 checks, 204 passed, 0 failed, 11 recorded for
information. EMQX main at run time was still `25a2352d24`.

| # | Result (run 52164090132) | Measured downtime | Restarted (= prediction) |
| --- | --- | --- | --- |
| 1 | passed (49 checks, the pin check included); one password prompt, typed once; the block finished after 6.8 s and exited 0; the terminal and the log show the same 9 RESULT lines: `cockpit installed 2026.12.28.1; verify=verified; drift=[]`, source `6c24bd78...` / `902bcf94...` / `2026.12.28.1`, `parallel from 2026.12.28.1 (6c24bd78...), verify=verified: apporo:reinstalled`, engine 2.0.8 bound, timer `enabled/active`, 9 packages held | none on any probe (the Apporo entrance had no refused request this time) | backup timer (stop, enable --now), `cockpit-apporo-pi-public`, `cockpit-apporo-pi-local`, `apporo-cockpit-pwa` (container replaced). Main Cockpit not restarted |
| 2 | passed (35 checks); last full smoke summary before `upgrade complete`: `16 passed, 0 failed, 1 warnings`; Cockpit 2026.12.28.1 reads the EMQX settings (engine 2.0.8); bound replay: the new helper accepts the engine (the made-up run id is refused as `stale-run`), the 2026.12.12.2 helper refuses the same request as `replay-unsupported` | MQTT connect loop 4.25 s, steady MQTT client 3.83 s, EMQX dashboard 4.5 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 2b | passed (10 checks) | MQTT connect loop 4.25 s, steady MQTT client 4.44 s, EMQX dashboard 4.75 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 3 | passed (31 checks); the app image was cached, nothing built; smoke passed; the Office edit test passed before and after | Nextcloud status.php 20.0 s (the app did not answer for 20 s right after the Office and gateway restart; earlier runs 0.25 to 6.0 s), Collabora discovery 4.5 s. Others: none | `nextcloud-office`, `nextcloud-gateway` |

After step 1, `omnigent-settings.js` through the main Cockpit (login as the second account) and through the Apporo
entrance was 23617 bytes with sha256 `551e05b9...` (the release's file) on both; the 5 installed files match
`expected-cockpit-after.sha256`; the installer record says 2026.12.28.1, brand woowtech; the Apporo entrance record
names `6c24bd78`, its recorded backend equals the installed helper (`277c5d6e...`), and `verify` from a checkout of the
same commit says `verified`.

The first run with this release, [52161599630](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52161599630) at `1e93348`, passed steps 1, 2 and 2b the same way
(block 6.6 s; one refused request on the Apporo entrance, under 0.5 s; MQTT connect 3.5 s, steady client 3.3 s,
dashboard 4.0 s in step 2 and 3.5 s, 3.1 s, 4.0 s in 2b) but **failed in step 3**: Nextcloud's `install.sh` exited 1
without a message right after its line `status.php: version 35.0.1, maintenance false`. Right after the restart of
`nextcloud-office` and `nextcloud-gateway`, the Nextcloud app stopped answering for 38 s (status.php through the
gateway timed out from 4 s to 42 s after the step started; the container's own health request got HTTP 500 after
41 s), and the next command of `install.sh`, an `occ` call whose output goes to `/dev/null`, failed in that window.
Every other step-3 check passed (gateway answers, Office edit test, restarted units, data intact); the smoke test did
not run. The artifacts do not show the cause. The harness now keeps the tail of Nextcloud's own log as a result file
when this happens (diagnosis only, scrubbed, not printed). The next run passed, with a shorter stall of the same kind
(20 s). For step 3 on the reference machine this means: expect status.php not to answer for up to about 40 s after
the restart, and if `install.sh` stops without a message, step 3 is not done. The package says its configuration
steps are idempotent and a failed first run can be resumed, but a second `install.sh` was not run in CI; whether to
run it is the lead's decision. The [second fix round](#second-fix-round-2026-12-28) measured how often the stall
happens and what causes it.

The reproduction jobs of both runs confirmed the EMQX finding again: the password appeared in 68 (52161599630) and 37
(52164090132) journal lines on the first restart, the installed smoke test failed on A8, `upgrade.sh` at main failed
on A8 and rolled back on both attempts, and the broker stayed healthy. The main job's step 2 did not roll back in
either run.

Masking in run 52164090132: after the EMQX install the masking step printed 6 lines and after the Nextcloud install 9,
all of them mask commands (reproduction job: 5). The public job logs of both runs (both jobs each) were searched for
the EMQX bootstrap user line with a visible password (`<user>,<password>,false`, the line that leaked before the fix
round): 0 lines in each (counted, never printed). That count covers only this pattern; the other generated values
are protected by masks registered before use.

## Second fix round (2026-12-28)

The non-author acceptance of the 2026.12.28.1 runs found one product risk in step 3 (medium) and four small problems
in the refresh tool and the written checks (low). Commit `dbd8af8` changed the harness and the tool; update-path run
[52172716787](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52172716787) passed all three jobs.
Commit `42bba68` changed only the measurement job; run
[52175936288](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52175936288) ran only that job (its
head commit message carries `[measure-only]`, see the workflow) and passed. The owner block did not change (sha256
`845cd089...`).

| # | Result (run 52172716787) | Measured downtime | Restarted (= prediction) |
| --- | --- | --- | --- |
| 1 | passed (49 checks); one password prompt, typed once; the block finished after 6.8 s and exited 0; the terminal and the log show the same 9 RESULT lines; `--check` at run time: `OK: the pinned release 2026.12.28.1 is the newest release` | Apporo entrance: one refused request (0.25 s). Others: none | backup timer, `cockpit-apporo-pi-public`, `cockpit-apporo-pi-local`, `apporo-cockpit-pwa` (container replaced). Main Cockpit not restarted |
| 2 | passed (35 checks); last full smoke summary before `upgrade complete`: `16 passed, 0 failed, 1 warnings` | MQTT connect loop 3.5 s, steady MQTT client 2.9 s, EMQX dashboard 4.3 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 2b | passed (10 checks) | MQTT connect loop 3.8 s, steady MQTT client 3.6 s, EMQX dashboard 4.0 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 3 | passed (31 checks); `install.sh` exited 0 on its first run (no second run needed), smoke passed; the app image was cached | Nextcloud status.php 0.5 s, Collabora discovery 2.0 s; the step took 16 s. Others: none | `nextcloud-office`, `nextcloud-gateway` |

The reproduction job confirmed the EMQX finding again (the password in 69 journal lines on the first restart; the
installed smoke test failed on A8; `upgrade.sh` at main failed on A8 and rolled back on both attempts; the broker stayed
healthy). Masking: after the EMQX install the masking step printed 6 lines and after the Nextcloud install 9, all of
them mask commands; the public job logs of both runs (all four jobs) have 0 lines that match the EMQX bootstrap user
line with a visible password (counted, never printed).

**Nextcloud step 3: the stall after the restart, measured.** In run 52161599630 Nextcloud's `install.sh` exited 1
without a message, and in run 52164090132 the app stalled for 20 s without consequences (both described in
[Cockpit release 2026.12.28.1](#cockpit-release-202612281-2026-12-28)).

- Added to the harness: in step 3 of the main job, probes inside the app container (`ncprobe.php`, run with
  `podman exec -u www-data nextcloud-app php`: TCP connects to PostgreSQL and Redis by container name and by address,
  and the name lookups alone, every second), Nextcloud's own log entries of the step (always, not only on a failure),
  and one more run of the same `install.sh` if the first one stops (recorded; the first exit code still decides the
  check `install.sh exited 0`). A new job, `measure-nextcloud-stall`, builds the same Nextcloud before state and runs
  `install.sh` again and again, alternately at 284266aa (step 3) and back at 19a76095: the scripts are identical in
  both commits and every run restarts `nextcloud-office` and `nextcloud-gateway`, so each run is a sample of step 3's
  window. `ncstall.py` analyses the windows.
- In the main job of run 52172716787 step 3 had no stall: inside the app container none of the 72 connects by name,
  72 connects by address or 72 lookups was slow or failed.

| Restarts of `nextcloud-office` and `nextcloud-gateway` by `install.sh` | Restarts | status.php outage over 10 s | `install.sh` stopped |
| --- | --- | --- | --- |
| Step 3 of the full runs with Cockpit 2026.12.27.1 and 2026.12.27.2 (52122615373, 52130839828, 52137807532, 52145126489) | 4 | 0 (0.25 to 6.0 s) | 0 |
| Step 3 of the full runs with Cockpit 2026.12.28.1 (52161599630, 52164090132, 52172716787) | 3 | 2 (38 s, 20 s) | 1 (52161599630) |
| Measurement job of run 52172716787 | 12 | 2 (22 s, 22 s) | 0 |
| Measurement job of run 52175936288 | 16 | 1 (14 s; one more of 6.5 s) | 0 |
| All | 35 | 5 | 1 |

- The cause is name resolution inside the Podman network, not PostgreSQL, Redis, PHP or Apache. In each of the four
  measured restarts with an outage, the lookups of the container names inside the app container failed or hung right
  after the restart: `gethostbyname('nextcloud-db')` gave up after 20 s (not resolved; a connect by name failed with
  `php_network_getaddresses: getaddrinfo for nextcloud-db failed: Temporary failure in name resolution`; in two of
  them the next lookup took another 5 s) or took 10 s. In the same windows every connect to PostgreSQL and Redis by
  address answered within a few milliseconds (no slow or failed one in any of the 29 measured windows). In the
  restarts without an outage no lookup was slow. The process id of `aardvark-dns`, rootless Podman's name server for
  the network, never changed. The app container has one name server, the search list `dns.podman` and no resolver
  options, so a lookup that gets no answer gives up after 20 s (the default 5 s timeout and 2 attempts, for the name
  with and without `dns.podman`).
  Nextcloud's own log file had 1 line before and after the 16 runs: Nextcloud logged nothing about these stalls.
- Why `install.sh` stops only sometimes: its status check goes through the gateway right after the restart; when it
  passes just before the lookups start failing, the next command, `occ background:cron` (output to `/dev/null`), meets
  the failing lookups. The forced stop shows how long they must fail: in run 52175936288 the harness stopped
  `aardvark-dns` (SIGSTOP) for 30 s from the moment `install.sh` printed its status line (2.5 s after it started).
  `install.sh` did not stop: its `occ` calls waited and finished after the name server ran again (status.php through
  the gateway did not answer for 26 s). In run 52161599630 the stall lasted about 40 s (the app's own health request
  got HTTP 500 after 41 s), so `occ` most likely met two failing lookups in a row. Every other measured stall was 22 s
  or shorter, and `install.sh` waited it out (it took up to 36 s instead of about 16 s).
- A second `install.sh`: in the forced run the same `install.sh` ran again 30 s after the name server ran again: 0 of
  9 files changed, nothing restarted, the configuration steps ran again, smoke passed, exit 0. No measured run stopped,
  so a second `install.sh` right after a real stop was not seen. After such a stop the files and the units are already
  updated, the state the forced run's second `install.sh` started from; what is still missing then are the steps after
  the stop (cron mode, the vector extension, missing indices, the Office configuration) and the smoke test, which that
  second run repeats.
- What it means for step 3 on the reference machine: expect status.php not to answer for up to about 40 s after the
  restart. If `install.sh` exits non-zero without a message right after its line `status.php: version 35.0.1,
  maintenance false`, the update itself is in place but step 3 is not done. Options, for the lead or the owner to
  choose before the block is handed out: (a) in the procedure, wait a minute and run the same `install.sh` again
  (evidence above); (b) in the Nextcloud package, report the output of the `occ` calls after the restart and retry them
  instead of stopping silently, or wait after the restart until the app container resolves `nextcloud-db` and
  `nextcloud-redis` again; (c) both. Why replacing two containers on the network makes the lookups fail for up to
  40 s with Ubuntu 24.04's aardvark-dns 1.4.0-5 and netavark 1.4.0-4 is not known.

**Refresh tool and written checks (low).**

- `refresh-cockpit-pin.py --check` has three answers now: exit 0 `OK`; exit 3 for a newer merged release or something
  to look at first (`NEWER`, `NO RELEASE FOUND`, `NOT FOUND`, `DIFFERENT`); exit 4 `WAIT` when a newer
  `release/<version>` branch is not merged into main yet (before, that was only a note and the answer was `OK`). When
  no merged release is found at all it says so (exit 3) instead of failing with a KeyError. The README and this record
  define a release as a release branch merged into main or a merged release pull request (merge or squash). Unit
  tests: 30 for the tool (3 new), 8 for `ncstall.py`; the branch's 261 unit tests passed on `dbd8af8`.
- The lead's written checks (outside this repository) now list in check 0 what to refresh from this branch after a new
  passed run (the owner block and its sha256, the expected file hashes, and the expected version, commit and tree in
  checks 3 and 8 and in the RESULT example), and read `--check` exit 4 as "wait". The README says that the tool
  rewrites only the copies in this repository.
- The headline of this record and of the pull request names both product problems.
- The measurement job's workflow step is still named "install.sh 12 times"; it runs 16 since `42bba68` (renaming it
  would start another run).

## Package candidates (2026-12-28)

Both product problems are fixed in the packages, by two pull requests that waited for the owner when this run
started: Woow_podman_emqx PR #24 (main + the start gate of the MQTT listeners; it brings PR #23 into main) and
Woow_podman_nextcloud PR #17 (maint/image-v1 + the bridge MAC pin, the wait after restarts and occ calls retried with
their error shown; draft). Commit `15d0e71` points steps 2 and 3 at them: the job `candidates` resolves both pull
request merge refs once per run (commit, tree, parents, product paths) and every job tests those commits. Update-path
run [52207324200](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52207324200) ran the whole path
6 times, each on a fresh runner (at most 2 at a time), plus the EMQX reproduction job and a job that puts every sample
into one table: **all 6 samples and the reproduction job passed** (244 checks per sample: 227 passed, 0 failed, 17
recorded). The table job's own verdict was PASS; only its last step failed: PR #24 was merged during the run (02:50
UTC), GitHub dropped its merge ref, and the comparison treated the missing ref as an error. Commit `df03744` (no
workflow run, `[skip ci]`) makes it take the base branch head of a merged pull request; its live comparison afterwards
confirmed both candidates (below). Step 1 (Cockpit 2026.12.28.1, the owner block, sha256 `845cd089...`) did not change and passed in
every sample.

| Candidate | Tested commit | Tree | Parents | Now (02:57 UTC) |
| --- | --- | --- | --- | --- |
| EMQX: Woow_podman_emqx `refs/pull/24/merge` | `76e3df8322894b4a8f8a1bd967e93272d0109ad9` | `ba1f9c4d0ddba55d4d879cebf3f4e581994ee2f3` | main `acb6b232` + PR head `c00b7523` | **merged**: main `cdc9036307f7344c97ad962ecc50d662c9e856e5`, the same tree |
| Nextcloud: Woow_podman_nextcloud `refs/pull/17/merge` | `3fac49c1d91f2da095d0ebfdf687eb41d5c36401` | `51ca9a674f7a44c56520774d16d4c7252d95d4dc` | maint/image-v1 `5fc9e732` + PR head `ec25659c` | still open (draft); the merge ref is the same commit |

Product paths (what an install runs or installs) of the tested commits, the same now: EMQX `scripts`
`1dd3ee37c154`, `quadlet` `250dcb77021d`, `config` `892c5ef2ea50` (no `systemd`, no `Containerfile`); Nextcloud
`scripts` `1925904e9a34`, `quadlet` `b4cd2e0ea814`, `systemd` `0c94956082d3`, `config` `79788d5453a7`, `Containerfile`
`e0bb3de996e5`. The Nextcloud merge ref moved once before this run (the other lane merged maint/image-v1 into PR #17
and changed its CI and README): its product paths stayed the same as those of the earlier merge ref `32a6b5dd`.

| Sample (kernel) | Step 2 MQTT connect / steady client / dashboard (s) | Settings save (s) | Start gate opened after (s) | Passwords found | Bad logins accepted / tried | Step 3 `install.sh` | status.php / Collabora (s) | Bridge MAC | An unfixed bridge would have moved |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 (aws) | 4.75 / 4.02 / 5.50 | 4.75 / 4.87 / 5.50 | 3.2, 3.1 | 0 | 0 / 1347 | exit 0, no retry | 0.50 / 2.0 | kept, fixed after | yes |
| 2 (azure) | 5.75 / 5.44 / 6.75 | 6.50 / 5.91 / 7.50 | 3.9, 4.7 | 0 | 0 / 989 | exit 0, no retry | 1.25 / 4.5 | kept, fixed after | no |
| 3 (azure) | 4.75 / 4.54 / 5.50 | 4.75 / 4.55 / 5.75 | 3.2, 3.1 | 0 | 0 / 946 | exit 0, no retry | 0.50 / 4.0 | kept, fixed after | no |
| 4 (azure) | 4.75 / 4.20 / 5.75 | 5.00 / 4.25 / 6.00 | 3.2, 3.2 | 0 | 0 / 973 | exit 0, no retry | 0.50 / 4.0 | kept, fixed after | yes |
| 5 (aws) | 4.75 / 4.64 / 5.50 | 4.75 / 4.81 / 5.50 | 3.2, 3.2 | 0 | 0 / 932 | exit 0, no retry | 0.50 / 2.0 | kept, fixed after | no |
| 6 (azure) | 5.00 / 4.22 / 5.75 | 6.50 / 6.19 / 7.50 | 3.2, 4.7 | 0 | 0 / 983 | exit 0, no retry | 0.50 / 4.5 | kept, fixed after | yes |

- **Step 2, EMQX (6 of 6):** the dry run printed exactly the predicted lines (the rehearsed ones plus
  `[dry-run] would write ~/.config/emqx/listener-gate.sh` and `changed: emqx.container config/listener-gate.sh`);
  `upgrade.sh` completed (full smoke 16 passed, 0 failed); its A8 counted the journal since `upgrade.sh` started. Per
  broker start (the upgrade and the Cockpit settings save): the gate's journal lines show one gate start and one open
  "authentication and authorization are ready: opened the MQTT listeners" 3.1-4.7 s after the start, no ERROR; the
  broker's hooks afterwards: the authenticate hook of `emqx_authn_chains` and the authorize hook of `emqx_authz` in
  place, their deny hooks gone, an authenticator configured, `boot_modules` back to the default, `tcp:default`
  running; `NRestarts` 0. The MQTT and dashboard passwords were counted (never shown) in every journal since each step
  started, in the whole journal at the end and in the broker's container log: 0 everywhere. A bad-login probe (the
  right user with a wrong password, no credentials, an unknown user, every 0.25 s from the probes start to the end):
  6170 attempts, 0 accepted, 5920 refused (the rest met the closed listeners during the restarts). Units restarted:
  `emqx.service` and `emqx-entrance.service` only, as before.
- **Client gap per restart is about 1-2 s longer than before** (MQTT connect 4.75-6.50 s, steady client 4.02-6.19 s,
  dashboard 5.50-7.50 s over the 12 restarts, against 3.5-4.25 s, 2.9-4.44 s and 4.0-4.75 s in the last two runs with
  main 25a2352, 52164090132 and 52172716787): the listeners close before the broker stops and open only once
  authentication and authorization are ready.
- **Step 3, Nextcloud (6 of 6):** the dry run printed exactly the predicted lines (`changed: nextcloud-gateway.container
  nextcloud-office.container`, both `would write` lines, `would install ~/.config/nextcloud/gateway.conf`);
  `install.sh` exited 0 at its first run in every sample (no stop at all, so no silent stop and no second run), no occ
  call needed a retry, and it waited 5-6 s for the app (`occ status runs (two checks in a row)`). The bridge of
  `nextcloud-network`, polled every 0.1 s inside the rootless network namespace, kept its MAC address in all 6 samples
  (`addr_assign_type` 1 before, 3 after); both `install.sh` and the gateway's start logged the pin of that address. In
  3 of the 6 samples the restart would have moved a bridge without the fix (its lowest port address differed from the
  bridge's at the end). status.php was unreachable for 0.50-1.25 s (the gateway restart; the stall of the earlier runs,
  14-38 s, did not occur), Collabora discovery 2.0-4.5 s; nextcloud-app was not restarted; Office edit test and the
  gateway codes (200 200 404 404 404 404) passed.
- **Reproduction job:** the control with the installed 937ab4b1 reproduced the finding again (the password in 149
  journal lines on restart 1; its smoke test failed A8) and showed the boot window: 11 of 50 bad logins were accepted
  while it restarted. Then, on that machine and under the same load of 8 clients connecting as fast as they can, the
  EMQX candidate: `upgrade.sh` passed (full smoke 16 passed, 0 failed; A8 reported the control's password as one of an
  earlier broker run, not counted), then 5 restarts: the gate opened at all 6 starts (5.0-5.2 s after the start), 0
  errors, hooks as above, passwords 0, bad logins 1174 tried and 0 accepted, `NRestarts` 0, final smoke 16 passed, 0
  failed. Client gap per start under that load: MQTT connect 7.0-9.8 s, steady client 6.95-7.33 s.
- Plain-text count in the public job logs of this run (all 9 jobs): 0 lines shaped like the EMQX bootstrap user line
  (counted, never printed).
- Unit tests: 285 passed on `15d0e71` (distribution workflow, push and pull request). `df03744` adds 4 tests (28 in
  `distribution/tests/test_update_path_candidates.py`, run once locally); the distribution workflow runs them on the
  next documentation commit (they passed with the rest on `9fcf274`: 301 tests).

## Harness fixes after the non-author acceptance (2026-12-28)

The non-author acceptance of the candidates run named five weak spots of the harness. Commit `9fcf274` fixes them, and
update-path run [52219339620](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52219339620) validated it with the same candidates as a smaller run: 2 samples of the whole
path (at most 2 at a time), the reproduction job, and the table job, which now needs both samples and the reproduction
job (`aggregate.py --min-samples 2`). **All 5 jobs passed**: both samples 244 checks (227 passed, 0 failed, 17
recorded), the reproduction job 49 (43 passed, 0 failed, 6 recorded), the table PASS, and its final comparison passed
against the candidates of that moment (04:04 UTC): EMQX main still `cdc9036307f7344c97ad962ecc50d662c9e856e5` (PR #24
merged; tree `ba1f9c4d`, the tree tested before), Nextcloud `refs/pull/17/merge` still
`3fac49c1d91f2da095d0ebfdf687eb41d5c36401` (tree `51ca9a67`; PR #17 still a draft); product paths identical. The step
labels now name the resolved ref (`candidates.py` writes `<name>_ref`; EMQX: `refs/heads/main`).

| Weak spot | Fix (`9fcf274`) | Evidence in run 52219339620 |
| --- | --- | --- |
| The bridge watcher wrote a line only on a change, so a watcher that died after its first line still passed "kept its MAC address" | `bridgewatch.py watch` writes a heartbeat line every second and a last line when it is told to stop; `analyze` fails when the lines end before the window does (step 3 plus the settle time) or leave a gap above 5 s | both samples: 51 and 52 lines (45 and 46 heartbeats), longest gap 1.04 s and 1.06 s, the stop line 1.10 s and 1.18 s after the end of the window; unit tests for a watcher that died after its first line, one that died inside the window, and a gap |
| check3 only looked for `install.sh`'s "keeps the MAC address" line somewhere in its log | `bridgewatch.py pin-order`: that line must come before `install.sh`'s first restart line (`restarting (changed):` or `starting:`) | both samples: the pin at line 16, the first restart at line 17 |
| The password count every sample relies on (`emqxcheck.py pwcount`) never had a positive control | `pwcount --until` and `--expect-found NAME`; the reproduction job runs it over the control broker's restarts only and requires a count above 0 | the control (937ab4b1) leaked on its first restart; the count over that window found the MQTT password in 32 journal lines (234 lines read) |
| `aggregate.py` passed when the reproduction artifact was missing (None) | a missing or failed reproduction job fails the table, and so does a positive control of 0 | the table: reproduction present and passed, positive control 32; unit tests for a missing artifact, a failed job and a control of 0 |
| The bad-login probe drew a new random wrong password for every attempt; the control broker logs a failed login's password while it stops, and one such value appeared unmasked in the artifact of run 52207324200 (`repro-emqx-password-log`, `journal-user.log`, one line; a random value that never was a credential; the artifact expires with its 7-day retention) | the wrong password is generated once per job, registered with `::add-mask::` before the probe starts and scrubbed from the results like every other generated value (`run.sh` keeps one list of those files for the masks and the scrub) | the reproduction job masked and scrubbed one value more than in run 52207324200 (masks 5, 6, 7 instead of 5, 5, 6; the scrub 8 values instead of 7); 0 unmasked password values in all artifacts and job logs |

| Sample (kernel) | Step 2 MQTT connect / steady client / dashboard (s) | Settings save (s) | Start gate opened after (s) | Passwords found | Bad logins accepted / tried | Step 3 `install.sh` | status.php / Collabora (s) | Bridge MAC | An unfixed bridge would have moved |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 (azure) | 6.50 / 5.95 / 7.50 | 6.75 / 6.24 / 7.50 | 4.8, 4.8 | 0 | 0 / 1006 | exit 0, no retry | 0.50 / 4.5 | kept, fixed after | no |
| 2 (azure) | 7.00 / 7.15 / 8.26 | 6.75 / 6.20 / 8.00 | 5.0, 5.0 | 0 | 0 / 1043 | exit 0, no retry | 0.75 / 4.5 | kept, fixed after | yes |

- Both sample runners were slower than those of run 52207324200 (both `7.0.0-1020-azure`): the start gate opened
  4.8-5.0 s after the start (3.1-4.7 s there), and the client gap of the step-2 restart was 6.50-7.00 s (MQTT
  connect), 5.95-7.15 s (steady client) and 7.50-8.26 s (dashboard), against 4.75-5.75 s, 4.02-5.44 s and 5.50-6.75 s.
  The reproduction job's runner was faster: under 8 clients connecting as fast as they can, its 6 starts had MQTT
  connect gaps of 4.75-6.43 s and the steady client 4.32-4.95 s (7.0-9.8 s and 6.95-7.33 s in run 52207324200).
- Step 1 (Cockpit 2026.12.28.1, the owner block, sha256 `845cd089...`, unchanged) passed in both samples; step 3:
  `install.sh` exited 0 at its first run, no occ retry, it waited 5 s and 6 s for the app; nextcloud-app was not
  restarted; the gateway codes and the Office edit test passed.
- Reproduction job: the control (937ab4b1) leaked the password on restart 1 (32 journal lines; its smoke test failed
  A8) and accepted 4 of 43 bad logins while it restarted; the EMQX candidate's `upgrade.sh` passed, then 5 restarts: the
  gate opened at all 6 starts (3.1-3.4 s after the start), 0 errors, passwords 0, bad logins 0 of 980 accepted (677
  refused), `NRestarts` 0.
- Job logs (all 5 jobs): 0 lines shaped like the EMQX bootstrap user line and 0 lines with a logged password (counted,
  never printed). Artifacts: the 32 logged password values of the control are all replaced by `***`.
- Unit tests: 301 passed on `9fcf274` (distribution workflow, push and pull request).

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
  entrance install. Vendor packages such as Node.js 20 are not part of this update path: on devices they come with
  `woow-release.py apply` (draft PR #15, `vendor_packages.update_path` in its provenance).
- The Nextcloud app image `localhost/woow-nextcloud:35.0.1-office2` was built on the runner from the pinned base
  (the lock keeps the reference build as private material); the other images were pulled by the lock's digests.
- The only MQTT clients were the test probes (one connect loop at 4 per second and one steady client).
- docker.io pulls on the runner try the public mirror `mirror.gcr.io` first
  (`/etc/containers/registries.conf.d/50-ci-docker-mirror.conf`, against Docker Hub's rate limits); every pull names
  a digest. The reference machine has no mirror: its pulls go to docker.io. This matters in step 1: the Apporo
  reinstall always runs `podman pull` of its nginx image by digest, even when the image is present. If that pull
  fails, the parallel part stops before it changes anything, but the common layer (the main Cockpit add-ons) is
  already updated by then. The RESULT then says `parallel NOT REINSTALLED: parallel install for apporo failed (its
  transaction put the entrance back)`: the entrance keeps its previous files and keeps answering, still with the old
  apps page, and `verify` from the new source reports drift on the shared helper. Run 52120973508 ended in this state
  (its pull failed for another reason; the Apporo probe saw no failed request).
- NetworkManager (installed with cockpit-networkmanager) is told to leave every device alone on the runner
  (`unmanaged-devices=*` in `/etc/NetworkManager/conf.d/99-ci-unmanaged.conf`), so that it does not take over the
  runner's network. A runner-only setting.
- The second sudo account has passwordless sudo (`/etc/sudoers.d/90-ci-admin`) during the preparation phases only.
  The file is removed before step 1 (checks `step1-pre`), so in step 1 its sudo asks for its password, as on the
  reference machine.
- Test credentials are throwaway values generated in the job; no file, secret or image from a real device was used.
  They are masked in the job log (the runs up to `faa83cc` printed one of them once: see the fix round), and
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
| [52137807532](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52137807532) | `2de0203` | **passed**, all steps (fix round: secrets masked line by line, step-2 smoke check anchored); the reproduction job confirmed the EMQX finding again |
| [52145126489](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52145126489) | `f30452a` | **passed**, all steps with Cockpit 2026.12.27.2 (`f26173a7`); the reproduction job confirmed the EMQX finding again |
| [52161599630](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52161599630) | `1e93348` | steps 1, 2 and 2b passed with Cockpit 2026.12.28.1 (`6c24bd78`); step 3: Nextcloud `install.sh` exited 1 without a message while the app did not answer for 38 s (see [Cockpit release 2026.12.28.1](#cockpit-release-202612281-2026-12-28)); the reproduction job confirmed the EMQX finding again |
| [52164090132](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52164090132) | `b69a7c4` | **passed**, all steps with Cockpit 2026.12.28.1 (`6c24bd78`); the reproduction job confirmed the EMQX finding again |
| [52172716787](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52172716787) | `dbd8af8` | **passed**, all steps with Cockpit 2026.12.28.1 ([second fix round](#second-fix-round-2026-12-28): probes inside the Nextcloud app, `--check` exit 4); the reproduction job confirmed the EMQX finding again; the measurement job: 12 `install.sh` runs, 2 stalls of 22 s, none stopped |
| [52175936288](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52175936288) | `42bba68` | measurement job only (`[measure-only]`): **passed**; 16 `install.sh` runs, 1 stall over 10 s, none stopped; the forced 30 s name-server stop did not stop `install.sh`, and the second `install.sh` ended healthy |
| [52207324200](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52207324200) | `15d0e71` | [package candidates](#package-candidates-2026-12-28) (EMQX `refs/pull/24/merge`, Nextcloud `refs/pull/17/merge`): **all 6 samples and the reproduction job passed**; the table job's verdict PASS, its last step (comparison with the merge refs) failed because PR #24 was merged during the run. `df03744` (`[skip ci]`, no run) fixes that step; its live comparison passed |
| [52219339620](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52219339620) | `9fcf274` | [harness fixes](#harness-fixes-after-the-non-author-acceptance-2026-12-28) (2 samples, the same candidates: EMQX main `cdc9036`, Nextcloud `refs/pull/17/merge` `3fac49c1`): **all 5 jobs passed**; the table PASS (the reproduction job required, its positive control 32) and the final comparison passed |

Each run's artifact (logs and JSON only, kept 7 days) holds every check with its output, the probe logs, the owner
terminal transcript and the owner block's log; the reproduction job's artifact is `repro-emqx-password-log`, the
measurement job's `measure-nextcloud-stall`; since the candidates run: `candidates`, `update-path-results-<n>` per
sample and `update-path-aggregate` (the table).

## Not covered by these runs

- Cockpit's terminal page in a real browser (the paste and the password prompt were driven through a pseudo-terminal
  as described above).
- The reference machine's other services, its real public origins, tunnels, Pi upstreams and real MQTT devices.
- A rollback of any step other than `upgrade.sh`'s own automatic rollback (seen in the EMQX finding).
- The 2026.12.28.1 helper's new answers for over-size Omnigent settings values: no Omnigent package runs on the
  runner; Woow_cockpit's own tests cover them.
- A second `install.sh` right after a real step-3 stop like the one in run 52161599630: none of the 28 measured runs
  stopped, and the forced 30 s stop of the name server did not make `install.sh` stop. A second `install.sh` on the
  already updated system ran (healthy); see the [second fix round](#second-fix-round-2026-12-28).
- Why replacing two containers on the Podman network makes the container name lookups fail for up to about 40 s
  (answered after these runs by the Nextcloud package's CI: the bridge moves its MAC address; see
  [Package candidates](#package-candidates-2026-12-28)).
- If a release newer than 2026.12.28.1 exists when the owner approves: `refresh-cockpit-pin.py` in
  `distribution/ci/update-path/` moves the pins (or says what a person must read first), and a push runs this
  workflow again before the new block is handed out.
- The commit that merging Nextcloud PR #17 will create: the candidates run tested its merge ref; the written procedure
  checks the product paths of maint/image-v1 after the merge against the tested ones before step 3. EMQX main after
  the merge of PR #24 (`cdc9036307f7`) has exactly the tested tree.
- A stop of the fixed `install.sh`: none of the 6 step-3 samples stopped, no occ call needed a retry, so the retry and
  the error output (shown in the Nextcloud package's own CI, PR #17) and the procedure's one-retry safety net did not
  run here.
- The Nextcloud package's own known limits of the pin (its README): at a start of the whole stack (boot) office can
  join after the app with a lower address before the gateway starts; a restart of the gateway or office by hand on a
  bridge that nothing has fixed yet. Neither is part of step 3.
- The longer EMQX client gap (about 1-2 s) with real devices and their reconnect timing.
- A wrong password of the bad-login probe in a logged line: in run 52219339620 no probe login hit the control broker's
  stop window with a password (all 32 logged lines came from the connect clients and their real password), so the
  scrub of that value in a real log line did not run end to end there; the counts of masked and scrubbed values (one
  more than before) and the unit tests show that the value is masked and scrubbed.
- The validation run of the harness fixes had 2 samples (the candidates run before it had 6).
