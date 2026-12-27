# Golden image for new N100 devices

> **INTERNAL USE ONLY.** The image contains woowtechbot with Google Antigravity.
> Google's terms forbid sharing one Antigravity entitlement across users, and the
> image also carries private image material. Never publish the image, never put it
> in a public place, never hand it to customers, until Google has agreed in writing
> to wider distribution. `capture.py` writes `"internal_only": true` into every
> image manifest.

A golden image is a copy of a fully installed WOOW appliance disk (Ubuntu 24.04
Desktop, the Cockpit platform packages, all application containers from their
preinstalled images, native Pi and Cockpit). Before the copy is taken the build
machine is *sealed*: everything that must belong to one device only is removed.
Every N100 flashed from the image then creates its own identities and secrets
the first time it starts.

Plain Traditional Chinese version for the owner: [golden-image.zh-TW.md](golden-image.zh-TW.md).
Acceptance checklist: [golden-image-acceptance.md](golden-image-acceptance.md).

## What is never inside the image

| Never in the image | Removed by | First boot creates |
| --- | --- | --- |
| machine-id, D-Bus machine-id | seal `machine-id`, `dbus-machine-id` | new machine-id (systemd) |
| SSH host keys | seal `ssh-host-keys` | new keys (`ssh-keygen -A`) |
| self-signed TLS keys (Cockpit, snakeoil, Pi Web gateway) | seal `tls-self-signed`, `cockpit-device-tls-and-ingress` | new certificates |
| RustDesk ID and keys | seal `rustdesk` | new ID; new permanent password in the hand-over file |
| Tailscale keys and state | seal `tailscale` | nothing: stays logged out until the customer joins |
| Tunnel identities (cloudflared, ngrok, Apporo tunnel) | seal `tunnels` | nothing: account services stay off |
| Claude, Codex, ChatGPT, Gemini/Antigravity logins | seal `agent-logins`, `native-pi-user-data` | nothing: the customer signs in |
| Per-device service secrets (database and admin passwords, MCP tokens, Pi Web password) | seal `app-env-files`, `release-state`, `podman-secrets` | new secrets from the release installer actions |
| Owner data, app data, Podman volumes, backups and backup keys | seal `app-bind-data`, `podman-volumes`, `backup-keys-and-archives` | fresh databases; the backup engine makes its own key |
| Logs, shell history, caches, user folders | seal `logs`, `shell-history`, `caches-and-trash`, `user-folders` | nothing |
| Network connections, Wi-Fi passwords, DHCP leases | seal `network-identity` | DHCP on first boot |
| Build-only sudo rule, build marker | seal `build-sudo`, seal record | temporary rule during first boot only |

The full list with paths is [`distribution/image/seal-manifest.json`](../image/seal-manifest.json).
`verify.py static` re-checks every entry on the sealed disk and also scans the
configuration directories for private keys and known token formats.

## Phases and status

| Phase | What | Status |
| --- | --- | --- |
| 1 | New lock from the reference machine (`lock-from-host.py`) | Candidate generated read-only; gaps must be resolved by maintainers before a lock is committed |
| 2 | Clean-machine validation of the new lock with `woow-release.py` | Waiting for the spare N100 |
| 3 | Split the install into image build and first boot | Tools in this directory; to be proven on the build machine |
| 4 | Produce the image and flash a second N100 | Waiting for phases 2 and 3; follow the acceptance checklist |

`woow-release.py` is still pinned to release `2026.11.15-rc1` (47 containers).
The five newer containers (woowtechbot, woow-mcp-edge, headscale-ngrok,
apporo-cockpit-pwa, apporo-cockpit-tunnel), the health-check watchdog,
Tailscale and RustDesk are steps in `build-plan.json` marked `pending-new-lock`.
`build.py` refuses a release build while any step is pending; `--allow-pending`
is for lab builds that are never shipped.

## Who does what

| Who | Does |
| --- | --- |
| Owner | Decides the open questions below; prepares the spare N100 (at least 256 GB) and a second N100 for the flash test; provides USB sticks; signs in to accounts only on internal devices; signs off the acceptance checklist. |
| Maintainer (engineer) | Reviews the candidate lock gaps and commits the new lock; runs the build, seal, capture and flash commands over SSH or at the console; records every acceptance result. |
| Automation (Claude) | Writes and tests the scripts; never changes production machines, never signs in, never merges or publishes. |

## Tools

All tools are Python 3 standard library only and live in `distribution/image/`.

| Tool | Runs on | Purpose |
| --- | --- | --- |
| `preflight.py` | build machine, as the service account | Refuses unless the machine is a fresh Ubuntu 24.04 Desktop on x86_64 with at least 150 GiB free and no WOOW services, containers, images or busy appliance ports. Read-only; prints every reason. |
| `build.py` | build machine, as the service account | Runs `build-plan.json`: preflight, marks the build machine, installs desktop extras, then the `woow-release.py` actions (platform, sources, images, apps, office, native, cockpit, mcp, local-links, backup-catalog, verify), installs the first-boot tools. Every step is logged privately and recorded, so a rerun resumes. `--dry-run` changes nothing. |
| `seal.py` | build machine, with sudo, last step before capture | Stops services, removes everything in `seal-manifest.json`, keeps images and unit files, adds first-boot and account gates, enables the first-boot units, writes `/etc/woow-image/seal.json`. Refuses unless the machine carries the build marker with its own machine-id, or `--root` is a test tree. |
| `verify.py static` | live USB, sealed disk mounted read-only | Checks the sealed tree: no identities, logins, secrets, logs or history; images, Quadlets, gates and first-boot units present. |
| `capture.py capture` | live USB, as root | Refuses a mounted or swapped disk, a partition, an output on the same disk, or a disk without a seal record. Streams the whole disk into `.img.zst` plus `.sha256` and `.manifest.json`. |
| `capture.py verify` / `flash` | any / live USB on the target | Verifies both checksums; writes the image to an unmounted disk only when the disk path is repeated with `--confirm-erase`, then reads it back. |
| `first-boot.py` + `systemd/*.service` | every flashed device, automatically | `identity`: new machine-id check, SSH host keys, certificate, hostname `woow-xxxxxx`, a new service-account password that must be changed at the first login. `run`: new RustDesk password, then the user phase through `runuser` with a temporary sudo rule: new device record, then the release installer actions from `first-boot-plan.json` using the preinstalled images (no pulls), then opens the gates and starts the account-free services. Each step leaves a marker; an interrupted first boot resumes. |
| `verify.py dynamic` | flashed device after first boot, with sudo | New identities, all non-account containers running and healthy, account services still off, no image pulled, no build address left, Tailscale not joined; `--with-release-verify` also runs `woow-release.py verify`. |
| `lock-from-host.py` | reference machine, read-only | Writes a candidate lock in the rc1 lock format plus a gaps report; refuses to write a lock that would contain host details. |

## Step by step

Replace the values in angle brackets. The service account in the examples is `woow`.

1. **Prepare the build machine.** Install Ubuntu 24.04 Desktop on the spare N100
   (whole disk, at least 256 GB), create the service account with sudo, connect
   wired network, reserve its address in the router, enable SSH.
2. **Get the reviewed commit.** As the service account:
   `git clone https://github.com/WOOWTECH/Woow_ubuntu_version_control ~/Woow_ubuntu_version_control`
   and check out the reviewed commit.
3. **Preflight.** `python3 distribution/image/preflight.py` must print
   `Preflight passed`.
4. **Plan.** `python3 distribution/image/build.py --dry-run --address <build-lan-ip>`
   shows every command and the preflight verdict without changing anything.
5. **Build.** Mount the authorized image materials and run
   `python3 distribution/image/build.py --address <build-lan-ip> --materials <materials-dir> --temporary-sudo`.
   If a step fails, read its private log in `~/.local/state/woow-image/build/logs/`,
   fix the cause and run the same command again; finished steps are skipped.
6. **Check before sealing.** All containers running and healthy, the release
   verification passed, `~/.local/state/woow-image/build/record.json` says
   `release_eligible: true` for a shippable image.
7. **Seal.** Log out of the desktop. From a text console (Ctrl+Alt+F3) or SSH:
   `sudo python3 distribution/image/seal.py --dry-run` (read the list), then
   `sudo python3 distribution/image/seal.py --yes-seal-this-build-machine --poweroff`.
   Do not start the machine from its own disk again: that would start the first boot.
8. **Static check and capture from a live USB.** Boot an Ubuntu 24.04 live USB
   and plug in a second USB disk for the image (at least 64 GiB free). Then:
   `sudo mount -o ro /dev/<root-partition> /mnt`,
   `cp -r /mnt/usr/local/lib/woow-image /tmp/woow-image` (the tools travel inside the image),
   `sudo python3 /tmp/woow-image/verify.py static --root /mnt` (must pass), `sudo umount /mnt`,
   `sudo python3 /tmp/woow-image/capture.py capture --device /dev/<disk> --output <usb-disk>/woow-golden-<release>.img.zst`,
   `python3 /tmp/woow-image/capture.py verify --image <usb-disk>/woow-golden-<release>.img.zst`,
   and keep the tools next to the image: `cp -r /tmp/woow-image <usb-disk>/`.
9. **Flash the second N100.** Boot it from the live USB, plug in the image disk:
   `sudo python3 <usb-disk>/woow-image/capture.py flash --image <usb-disk>/woow-golden-<release>.img.zst --device /dev/<disk> --confirm-erase /dev/<disk>`.
10. **First boot.** Start the device from its disk. First boot runs by itself;
    `sudo python3 /usr/local/lib/woow-image/first-boot.py status` shows progress,
    `journalctl -u woow-first-boot.service` shows its log.
11. **Hand-over.** `sudo cat /var/lib/woow-image/handover/device-handover.json`
    shows the initial login password and the RustDesk ID and password. The login
    screen shows the initial password until it has been changed.
12. **Dynamic check.** `sudo python3 /usr/local/lib/woow-image/verify.py dynamic --with-release-verify`.
13. **Turn on an account service** only after the customer configured their own
    account: `mkdir -p ~/.config/woow-image/accounts && touch ~/.config/woow-image/accounts/<id>.ready`
    then `systemctl --user start <unit>` (system units: `/etc/woow-image/accounts/<id>.ready`
    with sudo, then `sudo systemctl start <unit>`). The ids are in `first-boot-plan.json`.

## Safety design

- The build marker stores a hash of the build machine's machine-id; `seal.py`
  refuses any other machine. Tests run on a fake tree that carries
  `.woow-image-test-root`; system directories can never be a test tree.
- `seal.py` never follows symlinks and refuses paths whose parent leaves the tree.
- `capture.py` reads nothing and writes nothing when the disk or any partition is
  mounted, used as swap, or holds the output.
- First boot records a marker per step, refuses the build machine's machine-id,
  SSH keys or RustDesk ID, removes its temporary sudo rule even after a crash,
  and fails if any image appears that was not in the seal record.
- Done markers and reports never contain secrets; passwords are passed on stdin
  where the program allows it (RustDesk only accepts an argument; it runs once,
  as root, before anyone can log in).

## Known limitations and open items

- Whether every package installer regenerates all of its secrets when its env
  file and Podman secrets are missing, and needs no Internet when re-run, must be
  proven on the build machine in phase 3. The Cockpit production brand source may
  fetch from Git; the Pi installer may download if its cache is incomplete.
- Addresses: first boot uses the address the device has at first boot. A later
  DHCP change has the same effect as on rc1 devices; reserve the address.
- Not handled yet: snapd device serial, popularity-contest id, other per-install
  identifiers of optional Ubuntu components.
- The image is as large as the disk; unused blocks compress well only if they
  are zero (an offline `zerofree` from the live USB before capture helps).

## Rollback and re-flash

Keep the previous image file and its manifest. Re-flashing erases the device; take
a Cockpit backup of customer data first. A re-flashed device runs first boot again
and gets new identities and secrets.

## Open questions for the owner

1. Service-account password model: random initial password shown on the login
   screen and forced change at first login (implemented), or Ubuntu's OEM first-run
   setup instead.
2. Keep SSH enabled on delivered devices?
3. How the customer signals that an account is ready (marker files are implemented).
4. Default Cockpit brand for the image.
5. Which Pi Agent and woowtechbot versions go into the image (both are being
   tested on newer versions right now).
6. Is it acceptable that first boot may need Internet access?
