# Update path acceptance: Cockpit add-ons, Apporo entrance, EMQX, Nextcloud (2026-12-27)

Traditional Chinese: [update-path-2026-12-27.zh-TW.md](update-path-2026-12-27.zh-TW.md).

The reference machine's next maintenance step was run for real, end to end, on a throwaway GitHub-hosted runner.
The run started from the versions the reference machine runs (release lock `distribution/releases/2026.12.27-rc1`
and its provenance) and used the written procedure's own commands, one step at a time.

| | |
| --- | --- |
| Result | **passed**: 204 checks, 194 passed, 0 failed, 10 recorded for information |
| Run | <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373> |
| Commit | `35be033140a41bc49a6e03825465b6b2c5ec6dac` (branch `feat/update-path-e2e-20261227`) |
| Workflow | `.github/workflows/update-path-e2e.yml`, harness `distribution/ci/update-path/` |
| Runner | GitHub-hosted `ubuntu-24.04`: Ubuntu 24.04.5, kernel 7.0.0-1020-azure, 4 CPUs, 16 GB, systemd 255, podman 4.9.3 |
| EMQX main at run time | `25a2352d24a7973b200a1abdfa431c87ecfe1fe5` |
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

| # | Step | Result | Measured downtime | Restarted (= prediction) |
| --- | --- | --- | --- | --- |
| 1 | Owner sudo block, pasted into a terminal of a second sudo account that cannot read the main account's home: Cockpit add-ons 2026.12.27.1 from a root-only 0700 checkout of `f6f74cd53e` (HEAD, tree and VERSION checked; installs only if the plan is the rehearsed one), Apporo entrance installed again from the same checkout (plan, install, verify), 9 apt holds, firewall rules printed | passed (40 checks); the block ran 7.6 s and exited 0 | Apporo entrance: one refused request (0.25 s probe interval, so under 0.5 s). Main Cockpit, EMQX, Nextcloud, Collabora: none | backup timer (stop, enable --now), `cockpit-apporo-pi-public`, `cockpit-apporo-pi-local`, `apporo-cockpit-pwa` (container replaced). Main Cockpit not restarted |
| 2 | EMQX `upgrade.sh` from a checkout of main at run time (`25a2352d24`), after the dry-run gate (the dry run must print exactly the rehearsed lines) | passed (35 checks); upgrade complete, smoke test 16 passed, 0 failed, 1 warning | MQTT connect loop 3.5 s, steady MQTT client 3.2 s, EMQX dashboard 4.3 s. Others: none | `emqx.service`, `emqx-entrance.service` (containers replaced) |
| 2b | An EMQX setting saved through the Cockpit settings backend (log level warning to notice) | passed (10 checks); background run `succeeded`, new level in the env file, the running broker and the settings page | MQTT connect loop 3.8 s, steady MQTT client 4.0 s, EMQX dashboard 4.3 s. Others: none | `emqx.service`, `emqx-entrance.service` |
| 3 | Nextcloud `install.sh` from `maint/image-v1` at `284266aa33`, after the dry-run gate | passed (30 checks); `build-app.sh` printed `localhost/woow-nextcloud:35.0.1-office2 is cached` and built nothing; smoke passed | Nextcloud status.php 6.0 s, Collabora discovery 4.0 s. Others: none | `nextcloud-office`, `nextcloud-gateway` (containers replaced); Nextcloud app, database, Redis and cron not restarted |

Downtime is the longest time from a probe's first failed attempt to its next successful one, inside the step's
window (from its start to 20 s after its end); for the steady MQTT client, the longest time between losing and
regaining the connection. Probes: MQTT connect, CONNACK and disconnect every 0.25 s; one MQTT client that stays
connected; HTTP every 0.25 s to the EMQX dashboard, Nextcloud `status.php` (`installed` true, `maintenance` false)
and the Apporo entrance; every 0.5 s to Collabora `hosting/discovery` and the main Cockpit page.

### Checks after step 1 (owner block)

- RESULT block as printed in the second account's terminal and in `/var/log/woow-owner-step/<time>.log`
  (root, group adm, mode 640): `cockpit installed 2026.12.27.1; verify=verified; drift=[]`, source commit, tree and
  VERSION as pinned, `parallel ... verify=verified: apporo:reinstalled`, `replay settings engine 2.0.8 bound in the
  installed helper: yes`, timer `enabled/active`, `holds held (9 packages)`.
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
- The Nextcloud user and file, the MQTT retained message and persistent session, and the EMQX log level saved through
  Cockpit are all still in effect; the 9 holds are in place.

### Recorded for information (not gates)

- The MQTT persistent session does not survive the broker restart of step 2 (EMQX 5.8.9 keeps sessions in memory;
  durable sessions are not enabled). Clients with clean session off must subscribe again after the EMQX update.
- Saving the log level restarts `emqx-entrance.service` together with `emqx.service` (the entrance is bound to the
  broker unit); the settings page names only `emqx.service`.
- The Nextcloud package's own browser test (`tests/office_browser.py`) failed on the runner before and after the
  update in the same way, three attempts each: the Collabora editor opens and its document canvas shows, but the
  page does not show the expected word count (`4 words, 30 characters`) at that moment. Not a change caused by this
  update; the cause (timing or a status bar text of Collabora 26.04) was not investigated. Office editing in a
  browser is therefore not covered by this run.

## Problems these runs found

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
   exist (it does on the reference machine); an MQTT test client bug; the Office browser baseline (above).

## Runner and reference machine: differences

- A fresh GitHub VM, not the reference hardware; fresh installs of the start versions instead of a machine that
  grew over time; only the four packages of this procedure are present (other services of the reference machine,
  and the main brand's PWA entrance, are absent; that entrance proxies Cockpit on the reference machine and needs no
  reinstall).
- A documentation-range address on a dummy interface (`192.0.2.10`) stands in for the LAN address.
- The second sudo account uses passwordless sudo, so no password prompt appeared; the terminal is a pseudo-terminal
  driver (`ptypaste.py`) that pastes like xterm.js (bracketed paste), not Cockpit's terminal page.
- The runner's `XDG_CONFIG_HOME` line in `/etc/environment` was removed (see above).
- Node.js 20.20.2 from the official tarball (checksum checked) for the two Pi gateways; the Apporo entrance has a
  placeholder public origin, no tunnel and no Pi upstream behind it; the Quadlet directory was created before the
  entrance install.
- The Nextcloud app image `localhost/woow-nextcloud:35.0.1-office2` was built on the runner from the pinned base
  (the lock keeps the reference build as private material); the other images were pulled by the lock's digests.
- Test credentials were generated in the job and masked; no file, secret or image from a real device was used.

## Earlier iterations

| Run | Commit | Result |
| --- | --- | --- |
| [52113785126](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113785126) | `cc7b34e` | workflow rejected: `runner.temp` in a job's `env` |
| [52113895548](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113895548) | `7f56ece` | before state: Cockpit login of the second account answered 500 |
| [52115831247](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52115831247) | `11fd272` | diagnosis: the runner's `XDG_CONFIG_HOME` made the Cockpit bridge read the owner's home |
| [52116881960](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116881960) | `c85d528` | before state: the Apporo installer needs an existing Quadlet directory |
| [52118051694](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118051694) | `9f993d9` | before state complete; the Office browser baseline failed (made informational) |
| [52119597802](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52119597802) | `5346e22` | test data: MQTT test client bug |
| [52120973508](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120973508) | `145f186` | step 1: Cockpit part passed; Apporo reinstall failed (problem 1 above) |
| [52122615373](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373) | `35be033` | **passed**, all steps |

The run's artifact (`update-path-results`, logs and JSON only, kept 7 days) holds every check with its output, the
probe logs, the owner terminal transcript and the owner block's log.

## Not covered by this run

- The real Cockpit terminal page and a real password prompt (the paste path was emulated as described above).
- The reference machine's other services, its real public origins, tunnels and Pi upstreams.
- Office editing in a browser (see above).
- A rollback of any step.
