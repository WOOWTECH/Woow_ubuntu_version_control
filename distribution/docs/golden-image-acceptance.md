# Golden image acceptance checklist

> **INTERNAL USE ONLY.** The image contains woowtechbot with Google Antigravity and
> private image material. Keep image files on internal storage only; never publish
> them or hand them to customers until Google has agreed in writing.

Use this list for every image release. Record the result (pass / fail / not run)
and evidence (command output with secrets masked, screenshots) for every item.
An image ships only when every item passed or the owner accepted a written
exception. Never paste a password, token or private key into the record: compare
secrets by `sha256sum` only.

Placeholders: `<build>` is the build machine, `<A>` and `<B>` are two devices
flashed from the same image (if only one second N100 exists, flash it twice and
record the values of both runs). The service account is `woow` in the examples.
Guide: [golden-image.md](golden-image.md). Traditional Chinese: [golden-image-acceptance.zh-TW.md](golden-image-acceptance.zh-TW.md).

## A. Build machine preparation

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| A1 | Hardware | Spare N100, internal disk at least 256 GB, wired network | Matches |
| A2 | Fresh Ubuntu 24.04 Desktop | `lsb_release -ds`; `dpkg -l ubuntu-desktop-minimal` | Ubuntu 24.04, desktop installed, nothing else installed by hand |
| A3 | Service account | `id woow` | Exists, member of `sudo` |
| A4 | Stable address | Router shows a reserved address for the build machine | Reserved |
| A5 | Preflight | `python3 distribution/image/preflight.py` | Prints `Preflight passed`; exit code 0 |
| A6 | Image materials | Materials exported with `export-materials.py --target-dir` or `--ssh-target` (golden-image.md, "Image materials on build day"); in the materials directory, the `sha256sum -c` line from that section; `materials.json` equal to `distribution/releases/<release>/materials.json` of the reviewed commit | All archives `OK`; the two files are identical |
| A7 | Reviewed commit | `git rev-parse HEAD` of the checkout | Equals the commit named in the release notes; `git status` clean |
| A8 | Disk layout | `findmnt -n -o SOURCE,FSTYPE /`; `ls /sys/firmware/efi`; `swapon --show`; `lsblk -f /dev/<disk>` | Root is ext4 directly on a partition (no `/dev/mapper`); UEFI; swap TYPE `file`; the disk holds one EFI system partition (vfat, the only FAT partition) and exactly one ext2/3/4 partition, the root (no separate `/home`, `/var` or `/boot`), and nothing else except possibly a BIOS boot partition; preflight checks `uefi`, `root-ext4-partition`, `one-ext-partition`, `fat-only-efi-partition`, `no-other-partitions`, `no-swap-partition` pass |
| A9 | Preflight cannot be skipped (negative test, on any machine that fails preflight) | `python3 distribution/image/build.py --allow-pending --only mark-build-machine --temporary-sudo` | `REFUSED: Preflight refused ...`, exit code 2; no `/etc/woow-image/build-machine.json`, no `/etc/sudoers.d/woow-image-build` |

## B. Build

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| B1 | Dry run reviewed | `build.py --dry-run --address <build-ip>` | Plan read by the maintainer; preflight passed |
| B2 | Build finished | `build.py ...` (rerun until it ends) | Ends with `Build steps finished`; no `[skip]` lines for a shippable image |
| B3 | Release verification | Step `release-verify` and `~/.local/state/woow-release/<release>/verification.json` | `passed: true` |
| B4 | Build record | `~/.local/state/woow-image/build/record.json` | `release_eligible: true` (lab builds: write down why not) |
| B5 | All containers healthy | `podman ps -a --format '{{.Names}} {{.Status}}'` | Every container `Up`, none `unhealthy` or `starting` |
| B6 | First-boot tools installed, not enabled | `systemctl is-enabled woow-first-boot.service` | Prints `disabled`; `/etc/woow-image/image.json` exists |
| B7 | Logs private | `ls -l ~/.local/state/woow-image/build/logs` | Files readable by the service account only |
| B8 | Canary planted | Step `plant-canary` done; `sudo python3 -m json.tool /etc/woow-image/canary.json` (the record holds the canary reversed: do not paste `needle_reversed` into the record) | Record exists with `needle_reversed` and six locations: Podman secret (`podman-secret:`), env file (`~/.config/woow-image-canary/canary.env`), journal (`journal:`), removed container (`podman-database:`), build log (`build-log`) and root file (`/var/tmp/woow-image-canary`) |
| B9 | popularity-contest purged | Step `purge-unneeded-packages` done; `dpkg-query -W -f='${Status}\n' popularity-contest` | The step is recorded as done; dpkg reports no such package, or `not-installed` (never `installed` or `config-files`) |
| B10 | Node.js 20 from the release pin | Step `vendor-nodejs` done; `dpkg-query -W -f='${Package} ${db:Status-Status} ${Version}\n' nodejs npm libnode109`; `node --version`; `grep -rli nodesource /etc/apt/sources.list /etc/apt/sources.list.d /etc/apt/keyrings /usr/share/keyrings`; again on `<A>` after first boot | The step is recorded as done; `nodejs` is installed at the version of the release's `provenance.json` (`vendor_packages`, release `2026.12.30-rc1` as `2026.12.29-rc1` and `2026.12.27-rc1`: `20.20.2-1nodesource1`) and `node --version` prints its `node_version` (`v20.20.2`); Ubuntu's `npm` and `libnode109` are not installed (no such package, or `not-installed`); grep finds no NodeSource apt source or key (the build installs the checked package file only); the same on `<A>` |
| B11 | MCP edge component | Step `component-mcp-edge` done (`record.json`); `podman ps --filter name=woow-mcp-edge --format '{{.Status}}'`; `grep -E '^(Image|Pull)=' ~/.config/containers/systemd/woow-mcp-edge.container`; `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18591/healthz http://127.0.0.1:18590/` | Done; container `Up (healthy)`; the unit names the locked image (`localhost/woow-release/...`) and `Pull=never`; healthz `200`, the edge door `404` (token URLs only); D1 shows `component-mcp-edge` pass |
| B12 | Health-check watchdog component | Step `component-hc-watchdog` done; `systemctl --user is-enabled podman-hc-watchdog.timer podman-hc-watchdog.path`; `systemctl --user is-active podman-hc-watchdog.timer podman-hc-watchdog.path` | Done; both `enabled` and `active` (never gated); D1 shows `component-hc-watchdog` pass |
| B13 | Headscale ngrok channel component (account-gated) | Step `component-headscale-ngrok` done; `grep -E '^(Image|Pull|Exec|Secret)=' ~/.config/containers/systemd/headscale-ngrok.container`; `ls ~/.config/systemd/user/headscale-ngrok.service.d/`; `systemctl --user show -p ActiveState -p ConditionResult -p ConditionTimestampMonotonic -p DropInPaths headscale-ngrok.service`; `podman secret exists headscale-ngrok-authtoken; echo $?` | Done; the unit names the locked ngrok image and `Pull=never`, its `Exec=` has no domain; the account gate `10-woow-account-gate.conf` names `headscale-ngrok.ready` and `DropInPaths` lists it; `ActiveState=inactive`, and with Headscale installed `ConditionResult=no` with a non-zero `ConditionTimestampMonotonic` (skipped by its gate at boot; `0` means systemd never tried to start it, which F7 names "not attempted"); no ngrok token secret (exit 1); D1 and F7 show `component-account-gated` pass |
| B14 | Apporo ingress component (tunnel account-gated, PWA per device) | Step `component-apporo-ingress` done; `grep -E '^(Image|Pull|Volume)=' ~/.config/containers/systemd/apporo-cockpit-tunnel.container`; `ls -la ~/.config/apporo-cockpit-tunnel`; `ls ~/.config/systemd/user/apporo-cockpit-tunnel.service.d/`; `podman ps -a --filter name=apporo` | Done; the unit names the locked woow-cf-tunnel image and `Pull=never` and reads `~/.config/apporo-cockpit-tunnel/token`; that folder is empty with mode `drwx------`; the account gate names `apporo-tunnel.ready`; no `apporo-cockpit-tunnel` or `apporo-cockpit-pwa` container (the PWA is installed per device with `parallel-ingress.py`) |
| B15 | woowtechbot component (internal only) | Step `component-woowtechbot` done; `python3 -m json.tool ~/.local/state/woow-release/<release>/components.json`; `sudo python3 -m json.tool /etc/woow-image/image.json`; the last lines of `build.py` | Materials with the woowtechbot image: state `running`, `image.json` has `internal_only: true` and `internal_only_components: ["woowtechbot"]`, `build.py` printed `INTERNAL-ONLY image: contains woowtechbot`, `podman ps` shows `woowtechbot` healthy. Materials without it: state `not-in-materials`, `internal_only_components: []`, no woowtechbot container or unit |

## C. Seal

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| C1 | Desktop logged out | Seal runs from a text console or SSH | No desktop session of the service account |
| C2 | Seal dry run reviewed | `sudo python3 distribution/image/seal.py --dry-run` | The list contains no file that must stay; reviewer agrees |
| C3 | Seal ran | `sudo python3 distribution/image/seal.py --yes-seal-this-build-machine --poweroff` | Report shows `mode: build-machine`, `warnings` empty or explained; machine powers off |
| C4 | Seal refuses elsewhere (negative test, on a scratch VM or the second N100 before flashing) | `sudo python3 distribution/image/seal.py --user woow` on a machine without the build marker | Prints `REFUSED`, exit code 2, nothing changed |
| C5 | Seal is the last step over SSH | Seal report (`ssh` line); after the power-off, reach the build machine only at its console or the live USB | The report says `off: ssh.service and ssh.socket are masked ...`; nothing is run over SSH on the build machine after seal (D7 confirms the masks) |

## D. Static verification and capture (live USB on `<build>`)

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| D1 | Static verification | Mount the root partition read-only at `/mnt`; `sudo python3 /tmp/woow-image/verify.py static --root /mnt` | `passed: true`; every `warn` explained (D6 for the release blockers); includes `netplan-reset`, `cloud-init-off`, `swap-cleared`, `no-password-hashes`, `removed:podman-database`, `canary-recorded`, `canary-not-in-kept-files`, `not-booted`, `journal-empty`, `no-allow-new-images`, `removed:installer-system-backups`, `removed:native-pi-update-history`, `ssh-masked`, `package-absent:popularity-contest`, `piweb-preview-key-rotation`, `secret-scan` (its detail names how many kept program trees, the keep entries marked `skip-program-files`, were not searched for key formats; the canary search covers them) |
| D2 | Capture refuses a mounted disk (negative test) | Run `capture.py capture --dry-run` while `/mnt` is still mounted | Prints `REFUSED ... in use`, exit code 2 |
| D3 | Capture plan | Unmount; `sudo python3 /tmp/woow-image/capture.py capture --device /dev/<disk> --output <usb>/woow-golden-<release>.img.zst --dry-run` | Layout lists the GPT parts and the EFI partition as `raw`, the root as the only `ext` (e2image), everything else `zero`; `canary_check: true` (the canary search itself runs only during the real capture, D3b) |
| D3b | Capture | The same command without `--dry-run` | Three files written: `.img.zst`, `.img.zst.sha256`, `.manifest.json`; manifest has `canary_checked: true`, `canary_found: false`, `seal_state: "sealed"`, `started_since_seal_checked: true` and the e2image `capture_method` |
| D4 | Image verification | `python3 /tmp/woow-image/capture.py verify --image <usb>/woow-golden-<release>.img.zst` (add `--work-dir <folder>` if the image disk lacks room for a temporary copy of the used part of the disk plus 1 GiB) | `passed: true`, `canary_absent: true`, `disk_checked: true`, `seal_state: "sealed"`, `started_since_seal: false`, `boot_traces: []`; no `.woow-verify-*` file left in the image folder or work folder |
| D4b | Independent canary search | Reverse the manifest's `canary.needle_reversed` to get `<canary>`; `zstd -dc <image> \| grep -c -a -F '<canary>'` | Prints `0` |
| D5 | Internal-only marking | Read the manifest; the output of `capture.py capture` and `flash` | `internal_only: true`; `internal_only_components` lists `woowtechbot` exactly when the image contains it (B15), and then capture and flash printed `INTERNAL-ONLY: this image contains woowtechbot`; file stored only on internal storage |
| D6 | **Open blocker for an external release:** snapd device identity | In the D1 output read `snapd-device-identity` (it prints names only, never values) | Internal image: a `warn` is accepted until a reset is tested on the real build machine; record it. External release: pass only when `seal.py` has a reviewed reset method that was tested on a build machine and the check shows `pass`, or the owner accepted a written exception; a `warn` without that means the image must not be released externally |
| D7 | SSH masked in the image (release setting `ssh`, default off) | In the D1 output read `ssh-masked`, `ssh-package-kept`, `ssh-host-keys-absent`; `ls -l /mnt/etc/systemd/system/ssh.service /mnt/etc/systemd/system/ssh.socket` before unmounting | All three `pass`; both files are links to `/dev/null` |
| D8 | popularity-contest not in the image | In the D1 output read `package-absent:popularity-contest` | `pass` |

## E. Flash a second N100 (live USB on `<A>`)

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| E1 | Confirmation required (negative test) | Run `flash` with `--confirm-erase` naming a different disk | `REFUSED`, nothing written |
| E2 | Flash | `sudo python3 <usb>/woow-image/capture.py flash --image <file> --device /dev/<disk> --confirm-erase /dev/<disk>` | `raw_sha256_matches: true`, `readback_checked: true` |
| E3 | Larger target disk (when one is available) | Flash a disk larger than the build disk; after first boot `lsblk`, `sudo sgdisk -v /dev/<disk>` | Root partition reaches the end of the disk; `sgdisk -v` reports no problems; F7 shows `root-fills-disk` pass |

## F. First boot (`<A>`)

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| F1 | Boots | Start from the internal disk with network connected | Login screen appears; note the minutes until `first-boot.py status` shows done |
| F2 | First boot finished | `sudo python3 /usr/local/lib/woow-image/first-boot.py status` | `first_boot_done: true`, `user_done: true` |
| F3 | No temporary sudo left | `ls -a /etc/sudoers.d/` | No `woow-first-boot`, no `woow-image-build`, no `.woow-first-boot.partial`, no `.woow-image-build.partial` |
| F4 | Initial password shown and forced change | Login screen banner; log in with it | Ubuntu asks for a new password; login works after the change |
| F5 | Banner removed after change | Wait 3 minutes, look at the login screen | Banner gone; hand-over file has `initial_password: null` |
| F6 | Hand-over file private | `sudo ls -l /var/lib/woow-image/handover/` | Owner root, mode `-rw-------` |
| F7 | Dynamic verification | `sudo python3 /usr/local/lib/woow-image/verify.py dynamic --with-release-verify` | `passed: true` |
| F8 | No image pulled | Part of F7 (`no-image-pulled`) | pass |
| F9 | Offline first boot (optional, on a re-flash) | Unplug network before first boot; plug in after it waited; `sudo systemctl restart woow-first-boot.service` | Clear failure message while offline; completes after the restart; no duplicate passwords. Record which steps needed Internet (see the guide's network table) |
| F10 | Disk growth record | `sudo cat /var/lib/woow-image/first-boot/grow-root.json` | Same-size disk: `grown: false` with a small `unused_mib`; larger disk: `grown: true`, no `problems` |
| F11 | First boot refuses the build machine (negative test, on a scratch VM or before sealing) | `sudo python3 /usr/local/lib/woow-image/first-boot.py identity` on the build machine | `first boot step failed: ... build machine ...`, nothing changed |
| F12 | An account service starts once its account is set up | Configure one account, for example `headscale-ngrok` with this device's own ngrok account (store its token with the Headscale package's `scripts/set-ngrok-token.sh` and set `HEADSCALE_NGROK_ENABLED=true` in `~/.config/headscale/headscale.env`; after the marker below, the package's `scripts/install.sh` renders the unit for the device's domain and starts it); as the service account: `mkdir -p ~/.config/woow-image/accounts && touch ~/.config/woow-image/accounts/headscale-ngrok.ready`, `systemctl --user start headscale-ngrok.service`, `systemctl --user show -p ConditionResult -p ActiveState headscale-ngrok.service`, `ls ~/.config/systemd/user/headscale-ngrok.service.d/` (system units: `/etc/woow-image/accounts/<id>.ready` with sudo, then `sudo systemctl start <unit>`) | `ConditionResult=yes`, `ActiveState=active`; the first-boot gate `05-woow-first-boot-gate.conf` is gone; only the account gate `10-woow-account-gate.conf` stays (its condition is now met) |
| F13 | The seal record says the disk has started | `sudo python3 /usr/local/lib/woow-image/first-boot.py status`; F7 | `seal_state: "booted"`; F7 shows `seal-state-booted` pass |
| F14 | A started disk is never captured (negative test, after F2) | Shut `<A>` down cleanly, boot it from the live USB, plug in the image disk; `sudo python3 <usb>/woow-image/capture.py capture --device /dev/<A-disk> --output <usb>/must-not-exist.img.zst --min-output-free-gib 0 --dry-run`, then the same without `--dry-run` | Both print `REFUSED: This disk has started since it was sealed (seal state 'booted'; found: ...)`, exit code 2; `<usb>/must-not-exist.img.zst` and `.partial` do not exist |
| F15 | No SSH on the delivered device | `systemctl is-enabled ssh.socket ssh.service`; `ss -ltn 'sport = :22'`; `ls /etc/ssh/ssh_host_*`; F7 | Both units print `masked`; nothing listens on port 22; no host key files right after first boot; F7 shows `ssh-masked`, `no-ssh-listener` and `ssh-host-keys-absent` pass (a later openssh-server update creates host keys while SSH stays masked; `ssh-host-keys-absent` then warns, and it fails when a host key is one of the build machine's) |
| F16 | SSH can be turned on for one device (optional, on a test device that is re-flashed afterwards) | Follow "SSH on delivered devices" in the guide: `sudo systemctl unmask ssh.service ssh.socket`, `sudo ssh-keygen -A` (SSH still closed: `ss -ltn 'sport = :22'` shows nothing), `sudo systemctl enable --now ssh.socket`; connect from another computer | Host keys exist (note the fingerprint), SSH login works; `verify.py dynamic` now fails exactly `ssh-masked` and `no-ssh-listener` and warns `ssh-host-keys-absent`; the device is re-flashed before delivery |
| F17 | Unattended upgrades wait for first boot | During first boot: `systemctl list-jobs` (an upgrade started then, by its timer or with `sudo systemctl start --no-block apt-daily-upgrade.service`, shows as `apt-daily-upgrade.service start waiting`); after it: `systemctl show -p InvocationID -p NRestarts -p Result woow-first-boot.service`, `journalctl -b -u woow-first-boot.service` (one start, no stop), `systemctl show -p InactiveExitTimestamp apt-daily-upgrade.service`, `systemctl is-active apt-daily.timer apt-daily-upgrade.timer`, `cat /etc/needrestart/conf.d/woow-image.conf`; F7 | The upgrade run starts only after `woow-first-boot.service` has finished; first boot ran once and was never restarted; both timers `active` and `enabled`; D1 shows `upgrade-hold`, `needrestart-first-boot` and `upgrade-timers-enabled` pass, F7 shows `upgrade-timers-active` and `upgrade-hold-loaded` pass |

## G. Identities and secrets (`<A>` versus `<B>` and `<build>`)

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| G1 | machine-id | `cat /etc/machine-id` on A and B | Different from each other; `verify.py dynamic` says `machine-id-new` pass |
| G2 | SSH host keys | `ls /etc/ssh/ssh_host_*` on A and B; only for a release that keeps SSH: `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` | No host key files on A and B right after first boot (SSH off, the default); a release that keeps SSH: fingerprints differ between A and B and from the build machine |
| G3 | Hostname | `hostname` | `woow-` plus six characters; different on A and B |
| G4 | RustDesk | `sudo rustdesk --get-id` | Different IDs on A and B; permanent password from the hand-over file works |
| G5 | Service secrets | `podman secret ls --format '{{.Name}}'`, then for each name `podman secret inspect --showsecret --format '{{.SecretData}}' <name> \| sha256sum`; `sha256sum ~/.local/state/woow-release/*/*password*`; in `~/.config/*/*.env` the secret-like values (a name with PASS, PWD, SECRET, TOKEN, KEY, SALT, AUTH, CRED or PRIVATE, a random-looking value or a password inside a URL) that differ from the package's `.env.example`, each as `printf %s '<value>' \| sha256sum` | Same secret names on A and B; every Podman secret value, every password file and every secret-like env value has a different hash on A, B and the build machine. Whole env files are not compared: an env file that holds only settings is the same on every device by design, and the service secrets are new Podman secrets on each device |
| G6 | Tailscale | `tailscale status` | Logged out / needs login |
| G7 | Agent logins | `ls -a ~ ~/.config`; look for login files in the agent and browser folders: `find ~/.claude ~/.claude.json ~/.codex ~/.gemini ~/.antigravity ~/.config/antigravity ~/.config/claude ~/.config/openai ~/.mozilla ~/.config/google-chrome ~/.config/chromium \( -name auth.json -o -name .credentials.json -o -name credentials.json -o -name oauth_creds.json -o -name google_accounts.json -o -name auth_tokens.json -o -name logins.json -o -name key4.db -o -name 'Login Data' -o -name Cookies \) 2>/dev/null`; `grep -c -E 'oauthAccount\|primaryApiKey\|customApiKeyResponses' ~/.claude.json` | D1 shows `removed:agent-logins` pass (the image holds no agent or browser folder); `find` prints nothing and grep counts 0 (or the file is missing). Folders the device made itself are fine (the native Pi Agent writes `~/.codex/config.toml`); a login file or login key is not |
| G8 | Tunnels | `ls ~/.cloudflared ~/.config/ngrok ~/.config/apporo-cockpit-tunnel` | Missing or empty; `headscale-ngrok` and `apporo-cockpit-tunnel` not running |
| G9 | Owner data and history | `ls ~/Desktop ~/Documents ~/Downloads`; `cat ~/.bash_history`; Cockpit backup list | Empty, no build history, no backups from the build |
| G10 | Build address | Part of F7 (`no-build-address`) | pass |
| G11 | Network profiles | `ls -l /etc/netplan/`; `nmcli -t -f NAME connection show` | Only `01-network-manager-all.yaml` plus profiles created on this device; no Wi-Fi or wired profile names from the build machine |
| G12 | Passwords | `sudo passwd -S woow` before and after the first login | `P` after the change; D1 `no-password-hashes` passed for the image |
| G13 | Swap | `swapon --show` | Swap active; D1 `swap-cleared` passed for the image |

## H. Every application works (`<A>`)

Open each application from the Cockpit apps page (`https://<A-ip>:9090`, log in
as the service account). Per-device admin credentials created by first boot are
in the service account's `~/.config/<app>/` files; read them on the device only.

| ID | Application (containers) | How to check | Pass when |
| --- | --- | --- | --- |
| H1 | Cockpit (platform) | Log in; open Applications | All application links listed and reachable |
| H2 | Home Assistant (homeassistant, homeassistant-mcp, homeassistant-matter) | Log in with the device admin; Settings > Devices & services | Loads; MQTT integration connected to the local EMQX; Matter server running; MCP container healthy |
| H3 | EMQX (woow-emqx, woow-emqx-entrance) | Dashboard login with the device password | Loads; Clients shows Home Assistant connected |
| H4 | n8n (n8n, n8n-worker, n8n-webhook, n8n-runners, n8n-worker-runners, n8n-postgres, n8n-valkey) | Owner setup or login; create and run a manual test workflow | Execution succeeds; all seven containers healthy |
| H5 | LiteLLM (litellm, litellm-postgres) | `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:4000/health/liveliness`; admin UI login | `200`; login works; no provider keys present |
| H6 | Hermes (hermes-agent, hermes-postgresql, hermes-redis) | Open the Hermes page | Loads; no provider keys present until the customer adds them |
| H7 | Open Design (open-design, open-design-mcp, open-design-nginx, open-design-terminal) | Open the page; open the terminal | Loads; all four containers healthy |
| H8 | Omnigent (omnigent-server, omnigent-runner, omnigent-postgres) | Open the page; native Pi shows the local Omnigent connection | Loads; runner connected |
| H9 | Nextcloud (nextcloud-app, nextcloud-db, nextcloud-redis, nextcloud-gateway, nextcloud-office) | `curl -s http://127.0.0.1:18081/status.php`; log in; create a document in Nextcloud Office and type a line | `"installed":true`; editor opens and saves |
| H10 | Odoo (odoo18-web, odoo18-db, odoo18-gateway) | Open `/web/login`; log in with the device admin | Loads; login works |
| H11 | Headscale (headscale, headplane, headscale-entrance; headscale-ngrok account-gated) | Open Headplane | Loads; `headscale-ngrok` not running |
| H12 | Cloudflare tunnel web GUI (woow-cf-tunnel) | Open the page | Loads; no tunnel configured |
| H13 | code-server | Open the page; log in with the device password | Editor loads |
| H14 | MCP management (9 `*-mcp-admin` containers) | `podman ps --filter name=mcp-admin` | All 9 healthy; token file hashes differ on A and B |
| H15 | MCP edge (woow-mcp-edge) | `podman ps --filter name=woow-mcp-edge`; `python3 -m json.tool ~/.local/state/woow-image/steps/mcp-edge-tokens.json` (fingerprints only, never tokens) | Healthy; every installed MCP product is listed `present` with a fingerprint and `build_value: false`; the fingerprints differ on A and B (the same salt for one image, so they compare); F7 shows `component-mcp-edge-tokens` pass |
| H16 | Cockpit PWA (woow-cockpit-pwa; apporo-cockpit-pwa per device; apporo-cockpit-tunnel account-gated) | Open the PWA page; `podman ps -a --filter name=apporo` | Loads; `apporo-cockpit-pwa` exists only on a device that installed its Apporo route (`parallel-ingress.py`); `apporo-cockpit-tunnel` not running |
| H17 | woowtechbot (internal only, when the image contains it: B15) | Open the page | Loads; no Google sign-in carried over from the build; a device of an image without it has no woowtechbot unit (F7 `component-woowtechbot` pass) |
| H18 | Native Pi Web and gateway | Open Pi Web on the LAN; log in with the device password | Loads; Pi version equals `native_pi_version` of the lock; public and VPN gateways stay off |
| H19 | Backup | Cockpit Backup page; make a test backup | Catalog lists the apps; a device key is created (fingerprint differs on A and B) |
| H20 | Health-check watchdog | `systemctl --user is-active podman-hc-watchdog.timer podman-hc-watchdog.path` | Both `active`; F7 shows `component-hc-watchdog` pass |
| H21 | RustDesk | Connect from another computer with the hand-over ID and password | Connects |
| H22 | Tailscale | `tailscale status` | Installed and logged out |

## I. Reboot test (`<A>`)

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| I1 | Services return | `sudo reboot`; wait 10 minutes; `podman ps -a` | All non-account containers up and healthy |
| I2 | First boot does not run again | `journalctl -b -u woow-first-boot.service` | Skipped by its condition; no new passwords in the hand-over file |
| I3 | Verification still passes | `sudo python3 /usr/local/lib/woow-image/verify.py dynamic` | `passed: true` |

## J. Rollback and re-flash

| ID | Check | How to check | Pass when |
| --- | --- | --- | --- |
| J1 | Previous image kept | Previous `.img.zst` and manifest on internal storage; `capture.py verify` | Passes |
| J2 | Re-flash | Flash the same image to `<A>` again | First boot runs again; new machine-id and secrets (G1 to G5 differ from the first run) |
| J3 | Customer data warning | Hand-over notes | State that re-flashing erases the device and a Cockpit backup must be taken first |

## K. Sign-off

| Role | Name | Date | Result | Notes |
| --- | --- | --- | --- | --- |
| Builder (ran A to E) | | | | |
| Verifier (ran F to J) | | | | |
| Owner (accepts; confirms internal-only handling) | | | | |
