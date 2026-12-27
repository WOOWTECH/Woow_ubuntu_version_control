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
| Logs, shell history, caches, crash dumps, user folders | seal `logs`, `shell-history`, `caches-and-trash`, `user-folders` | nothing |
| Network connections, Wi-Fi passwords, DHCP leases | seal `network-identity`, `network-profiles` (Ubuntu 24.04 keeps NetworkManager profiles in `/etc/netplan/90-NM-*.yaml`; only the standard "NetworkManager manages everything" file stays) | DHCP through NetworkManager on first boot |
| Installer account data | seal `cloud-init` (disabled, `/var/lib/cloud` emptied) | nothing |
| Password hashes of every account, and the `/etc/shadow-` copy | seal `password-hashes` | a new service-account password |
| Memory pages in the swap file | seal `swap-contents` (zeros, then a new swap header) | nothing |
| Old container settings in Podman's database | seal `podman-database` (removed; Podman makes a new one) | new containers from the Quadlets |
| Desktop session cookies, installer backup copies | seal `desktop-session-secrets`, `installer-backups` | nothing |
| Build-only sudo rule, build marker, build canary | seal `build-sudo`, `build-canary`, seal record | temporary rule during first boot only |
| **Contents of deleted files** still in free disk blocks | `capture.py` (see below) | nothing |

The full list with paths is [`distribution/image/seal-manifest.json`](../image/seal-manifest.json).
`verify.py static` re-checks every entry on the sealed disk and also scans the
configuration directories for private keys and known token formats.

**Deleted is not erased.** Removing a file leaves its old blocks on the disk, so
a raw copy of the disk would carry every secret the build ever wrote. The image
therefore never is a raw copy: `capture.py` copies each ext4 file system with
`e2image -ra`, which reads only the blocks that files still use and writes zeros
for every free block; the space outside the partitions becomes zeros too. To
prove it, `build.py` plants one random *canary* (a marker text, not a secret) in a
Podman secret, an env file, the journal, a removed container's settings and a
root file. Seal removes all of them. `capture.py` searches the whole image stream
for the canary, as text and in the base64 form Podman uses, and deletes the
output if it is found; `capture.py verify` searches again on the finished file.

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
| `preflight.py` | build machine, as the service account | Refuses unless the machine is a fresh Ubuntu 24.04 Desktop on x86_64 with at least 150 GiB free, UEFI boot, the root file system on ext4 directly on a partition (no LVM or encryption), swap as a file (not a partition), and no WOOW services, containers, images or busy appliance ports. Read-only; prints every reason. |
| `build.py` | build machine, as the service account | Every run first evaluates the preflight, whatever `--only` says; every step after marking needs the build marker of this machine. Runs `build-plan.json`: preflight, marks the build machine, installs desktop extras, then the `woow-release.py` actions (platform, sources, images, apps, office, native, cockpit, mcp, local-links, backup-catalog), plants the canary, runs the release verification, installs the first-boot tools. Every step is logged privately and recorded, so a rerun resumes. `--dry-run` changes nothing. |
| `seal.py` | build machine, with sudo, last step before capture | Stops services and the service account's user manager, removes everything in `seal-manifest.json` (including network profiles, cloud-init data, password hashes and Podman's database), zeroes swap files, keeps images, unit files and the offline download cache, adds first-boot and account gates, enables the first-boot units, writes `/etc/woow-image/seal.json` with the canary. Refuses unless the machine carries the build marker with its own machine-id (an interrupted seal resumes only when its progress record names the same machine), or `--root` is a test tree without symlinked top-level folders. Never writes through a symlinked folder. |
| `verify.py static` | live USB, sealed disk mounted read-only | Checks the sealed tree: no identities, logins, secrets, logs, history, network profiles, password hashes or swap contents; the canary is recorded and absent from kept files; images, Quadlets, gates and first-boot units present. |
| `capture.py capture` | live USB, as root | Refuses a mounted, swapped or busy disk (it holds the disk exclusively while reading), a partition, an output on the same disk, a disk without a seal record or canary, a partition other than the EFI system partition, BIOS boot or ext4, and an ext4 file system that is not cleanly unmounted or fails `e2fsck -fn`. Writes the filesystem-aware copy into `.img.zst` plus `.sha256` and `.manifest.json`; deletes the output when the canary appears. `--dry-run` prints the copy plan. |
| `capture.py verify` / `flash` | any / live USB on the target | `verify` checks both checksums and searches the image for the canary again. `flash` writes the image only when the disk path is repeated with `--confirm-erase`, holds the disk exclusively, flushes and reads it back. |
| `first-boot.py` + `systemd/*.service` | every flashed device, automatically | Refuses unless the disk carries a sealed image and no build marker. `identity`: new machine-id check, grows the root partition onto a larger disk, SSH host keys, certificate, hostname `woow-xxxxxx`, a new service-account password that must be changed at the first login. `run`: new RustDesk password, then the user phase through `runuser` with a temporary sudo rule: new device record, then the release installer actions from `first-boot-plan.json` using the preinstalled images (no pulls), checks that no image was added, then opens the gates and starts the account-free services. Each step leaves a marker; an interrupted first boot resumes. |
| `verify.py dynamic` | flashed device after first boot, with sudo | New identities, all non-account containers running and healthy, account services still off, no image pulled, no build address left, Tailscale not joined, the root partition fills the disk; `--with-release-verify` also runs `woow-release.py verify`. |
| `lock-from-host.py` | reference machine, read-only | Writes a candidate lock in the rc1 lock format plus a gaps report; refuses to write a lock that would contain host details. |

## Step by step

Replace the values in angle brackets. The service account in the examples is `woow`.

1. **Prepare the build machine.** Install Ubuntu 24.04 Desktop on the spare N100
   with the installer's default layout: UEFI, whole disk (at least 256 GB), ext4,
   no LVM and no encryption (the default swap file is fine). Create the service
   account with sudo, connect wired network, reserve its address in the router,
   enable SSH. The target devices need disks at least as large as this one.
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
   `sudo python3 /tmp/woow-image/capture.py capture --device /dev/<disk> --output <usb-disk>/woow-golden-<release>.img.zst --dry-run`
   (prints the copy plan: EFI partition copied, ext4 through e2image, the rest zeros),
   then the same command without `--dry-run`,
   `python3 /tmp/woow-image/capture.py verify --image <usb-disk>/woow-golden-<release>.img.zst`
   (must report `"canary_absent": true`),
   and keep the tools next to the image: `cp -r /tmp/woow-image <usb-disk>/`.
   If capture reports an ext4 file system that is not clean, run
   `sudo e2fsck -f -p /dev/<root-partition>` once and capture again. If it reports
   the canary, no image was written: the message names the region that still
   holds it. Do not start the build machine from its own disk (that would start
   its first boot); fix the cause, rebuild and seal again.
9. **Flash the second N100.** Boot it from the live USB, plug in the image disk:
   `sudo python3 <usb-disk>/woow-image/capture.py flash --image <usb-disk>/woow-golden-<release>.img.zst --device /dev/<disk> --confirm-erase /dev/<disk>`.
   The target disk must be at least as large as the image; a larger disk is used
   fully after first boot grows the root partition.
10. **First boot.** Connect the wired network (see "First boot and the network"),
    then start the device from its disk. First boot runs by itself;
    `sudo python3 /usr/local/lib/woow-image/first-boot.py status` shows progress,
    `journalctl -u woow-first-boot.service` shows its log. If it stops, see
    "When first boot stops".
11. **Hand-over.** `sudo cat /var/lib/woow-image/handover/device-handover.json`
    shows the initial login password and the RustDesk ID and password. The login
    screen shows the initial password until it has been changed.
12. **Dynamic check.** `sudo python3 /usr/local/lib/woow-image/verify.py dynamic --with-release-verify`.
13. **Turn on an account service** only after the customer configured their own
    account: `mkdir -p ~/.config/woow-image/accounts && touch ~/.config/woow-image/accounts/<id>.ready`
    then `systemctl --user start <unit>` (system units: `/etc/woow-image/accounts/<id>.ready`
    with sudo, then `sudo systemctl start <unit>`). The ids are in `first-boot-plan.json`.

## First boot and the network

First boot uses the preinstalled images and the files kept in the image. What
still uses the network:

| Need | Why | Without it |
| --- | --- | --- |
| A LAN IPv4 address (DHCP) | the release actions write the device address into the apps | first boot waits up to 15 minutes, then stops; connect and restart `woow-first-boot.service` |
| Internet for the Cockpit **production** brand | the brand step fetches the reviewed brand source from GitHub in production mode | the cockpit step fails; connect and restart |
| Internet only if a cache is incomplete | the office step downloads the Collabora app archive only when `~/.cache/woow-release` lacks it (seal keeps that cache); the Pi installer may download when its cache is incomplete (not yet proven) | that step fails; connect and restart |
| No Internet | images, Quadlets, release sources, native Pi programs | |

Open question 6 asks the owner whether the first boot may rely on Internet access.

## When first boot stops

1. `sudo python3 /usr/local/lib/woow-image/first-boot.py status` names the
   finished steps; `journalctl -u woow-first-boot.service` names the failing one.
   Release steps keep a private log in `~/.local/state/woow-image/logs/`.
2. Fix the cause, then `sudo systemctl restart woow-first-boot.service`. Finished
   steps are skipped; nothing is created twice.
3. "pulled images that are not in the golden image": the services are still off.
   Either remove those images (`podman rmi <id>` as the service account) or, if
   the maintainer accepts them, create `/etc/woow-image/allow-new-images` as root;
   then restart the service. `verify.py dynamic` then reports them as a warning.
4. The root partition did not grow (`grow-root` marker shows problems): the
   device works with the image size. To grow by hand:
   `sudo sgdisk -e /dev/<disk>`, `sudo growpart /dev/<disk> <partition-number>`,
   `sudo resize2fs /dev/<root-partition>`.
5. If the device cannot be repaired, flash it again; it runs first boot again
   and gets new identities.

## Safety design

- Marking the build machine needs a passing preflight in the same run, whatever
  `--only` says, and every later build step needs the marker. The marker stores
  a hash of the build machine's machine-id; `seal.py` refuses any other machine,
  and resumes an interrupted seal only when its progress record names the same
  machine. Tests run on a fake tree that carries `.woow-image-test-root`; system
  directories and trees with symlinked top-level folders can never be a test tree.
- `seal.py` never follows symlinks and refuses every write whose folder resolves
  outside the tree.
- `capture.py` reads nothing and writes nothing when the disk or any partition is
  mounted, used as swap, held by another program, or holds the output. Free
  blocks and unused space never reach the image, and the canary proves it.
- First boot records a marker per step, refuses an unsealed disk or the build
  machine, refuses the build machine's machine-id, SSH keys or RustDesk ID,
  removes its temporary sudo rule even after a crash, and stops before any
  service starts if an image appears that was not in the seal record.
- Done markers and reports never contain secrets; passwords are passed on stdin
  where the program allows it (RustDesk only accepts an argument; it runs once,
  as root, before anyone can log in).

## Known limitations and open items

- Whether every package installer regenerates all of its secrets when its env
  file and Podman secrets are missing must be proven on the build machine in
  phase 3. Network needs at first boot: see the table above.
- Addresses: first boot uses the address the device has at first boot. A later
  DHCP change has the same effect as on rc1 devices; reserve the address.
- Not handled yet: snapd device serial, popularity-contest id, other per-install
  identifiers of optional Ubuntu components.
- The EFI system partition is copied as it is (seal deletes nothing there).
- The disk and partition GUIDs and the file-system UUIDs are the same on every
  device flashed from one image; this matters only if two such disks are ever
  attached to the same computer.
- The login-screen banner with the initial password is compiled into a database
  that every local program can read (the login screen must read it) until the
  password is changed; see open question 1.
- Capture, flash, the exclusive disk hold and growing the root partition were
  tested on disk image files, not yet on real N100 disks.

## Rollback and re-flash

Keep the previous image file and its manifest. Re-flashing erases the device; take
a Cockpit backup of customer data first. A re-flashed device runs first boot again
and gets new identities and secrets.

## Open questions for the owner

1. Service-account password model: random initial password shown on the login
   screen and forced change at first login (implemented; until the change, any
   program on the device can read that password), or Ubuntu's OEM first-run
   setup instead.
2. Keep SSH enabled on delivered devices?
3. How the customer signals that an account is ready (marker files are implemented).
4. Default Cockpit brand for the image.
5. Which Pi Agent and woowtechbot versions go into the image (both are being
   tested on newer versions right now).
6. Is it acceptable that first boot may need Internet access?
