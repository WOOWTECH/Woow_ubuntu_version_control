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
| SSH host keys, and SSH itself | seal `ssh-host-keys`; seal masks `ssh.service` and `ssh.socket` (release setting `ssh`, default: no SSH on delivered devices; the openssh-server package stays) | nothing while SSH is off; new keys only in a release that keeps SSH (see "SSH on delivered devices") |
| self-signed TLS keys (Cockpit, snakeoil, Pi Web gateway) | seal `tls-self-signed`, `cockpit-device-tls-and-ingress` | new certificates |
| RustDesk ID and keys | seal `rustdesk` | new ID; new permanent password in the hand-over file |
| Tailscale keys and state (`/var/lib/tailscale`, the service account's `~/.config/tailscale` and `~/.local/share/tailscale`) | seal `tailscale` | nothing: stays logged out until the customer joins |
| Tunnel identities (cloudflared, ngrok, Apporo tunnel) | seal `tunnels` | nothing: account services stay off |
| Claude, Codex, ChatGPT, Gemini/Antigravity logins | seal `agent-logins`, `native-pi-user-data` | nothing: the customer signs in |
| Per-device service secrets (database and admin passwords, MCP tokens, Pi Web password) | seal `app-env-files`, `release-state`, `podman-secrets` | new secrets from the release installer actions |
| Owner data, app data, Podman volumes, backups and backup keys | seal `app-bind-data`, `podman-volumes`, `backup-keys-and-archives` | fresh databases; the backup engine makes its own key |
| Logs (including the journal folder named after the build machine-id), shell history, caches, crash dumps, user folders | seal `logs`, `shell-history`, `caches-and-trash`, `user-folders` | nothing |
| Network connections, Wi-Fi passwords, DHCP leases | seal `network-identity`, `network-profiles` (Ubuntu 24.04 keeps NetworkManager profiles in `/etc/netplan/90-NM-*.yaml`; only the standard "NetworkManager manages everything" file stays) | DHCP through NetworkManager on first boot |
| Installer account data | seal `cloud-init` (disabled, `/var/lib/cloud` emptied) | nothing |
| Password hashes of every account, and the `/etc/shadow-` copy | seal `password-hashes` | a new service-account password |
| Memory pages in the swap file | seal `swap-contents` (zeros, then a new swap header) | nothing |
| Old container settings in Podman's database | seal `podman-database` (removed; Podman makes a new one) | new containers from the Quadlets |
| Desktop session cookies, installer backup copies (including the Cockpit installer's root-only copies in `/var/backups/woowtech-*`) | seal `desktop-session-secrets`, `installer-backups`, `installer-system-backups` | nothing |
| Build-only sudo rule, build marker, build canary, the lab switch `/etc/woow-image/allow-new-images` | seal `build-sudo`, `build-canary`, `first-boot-markers`, seal record | temporary rule during first boot only |
| The popularity-contest package and its host ID (`MY_HOSTID`) | `build.py` purges the package (step `purge-unneeded-packages`); `verify.py static` fails `package-absent:popularity-contest` if any of it is on the sealed disk | nothing |
| snapd's device key and Snap Store serial | **not handled yet: open blocker for an external release**, accepted for internal images until a reset is tested on the build machine (`verify.py static` warns `snapd-device-identity`; checklist D6) | |
| **Contents of deleted files** still in free disk blocks | `capture.py` (see below) | nothing |

The full list with paths is [`distribution/image/seal-manifest.json`](../image/seal-manifest.json).
`verify.py static` re-checks every entry on the sealed disk and also scans the
configuration directories, `~/.local/share` and `/var/backups` for private keys
and known token formats. Two kinds of folders are not scanned for those formats:
Podman's image storage, and the kept program trees of native Pi (the keep entries
marked `"secret_scan": "skip-program-files"`: Node, Python and their packages,
whose upstream docs and tests carry example keys; the shared Pi runtime
`~/.local/share/pi-agent/shared-runtime` is one of them, its hidden update history
is removed). The skipped folders are read from those keep entries, so the two
lists cannot drift apart, and the canary search still reads every file in them.
A kept program path that is a symlink (for example `node -> node-v22.12.0-linux-x64`)
is followed inside the sealed tree, the way the device sees it; its target is
skipped only when it is a folder next to the link that no remove entry names, so a
link never hides other data from the scan.

**A disk that has started is never an image.** The first thing first boot does,
before it creates any identity, is to change the seal record
(`/etc/woow-image/seal.json`) from `"state": "sealed"` to `"state": "booted"`.
`capture.py capture`, and `capture.py verify` for an existing image file, read the
disk with `debugfs` (never mounted) and refuse unless the record says exactly
`sealed` and nothing shows a start since sealing: `/var/lib/woow-image/first-boot.done`,
`first-boot-running`, `first-boot/`, `handover/`, the service account's
`~/.local/state/woow-image/first-boot-user.done`, `first-boot-running` and `steps/`,
a non-empty or symlinked `/etc/machine-id`, any `/etc/ssh/ssh_host_*` file, or a
journal folder named after a machine-id (also a journal namespace folder,
`<machine-id>.<namespace>`). `verify.py static` checks the same list (`not-booted`).
These checks read the root file system, so the disk must hold exactly one ext
file system: an EFI system partition and one ext4 root, no separate `/home`,
`/var` or `/boot`. FAT is allowed only once, as the EFI system partition (by its
GPT type): capture copies a FAT partition whole, deleted files included, so any
other FAT partition is refused. Apart from these, only a BIOS boot partition may be
on the disk: any other partition (swap, LVM, LUKS, NTFS, exFAT, unknown content)
cannot be copied without its deleted data. `preflight.py` refuses a build machine
with another layout, and `capture.py capture` and `capture.py verify` refuse such a
disk.
Such a disk has made its own machine-id, keys, passwords and app secrets, and an
image of it would give them to every device. If the sealed build machine was
started from its own disk, rebuild and seal it again.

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

`woow-release.py` installs release `2026.12.30-rc1`
([its README](../releases/2026.12.30-rc1/README.md); it differs from `2026.12.29-rc1` only in the
Headscale, LiteLLM and n8n commits and the LiteLLM image, and `2026.12.29-rc1` differs from
`2026.12.27-rc1` only in the Cockpit, EMQX and Nextcloud commits). Tailscale, RustDesk and
Node.js 20 are vendor packages pinned in that release's `provenance.json`
(steps `remote-tailscale`, `remote-rustdesk`, `vendor-nodejs`). `build.py`
refuses a release build while any step is still marked `pending-new-lock`;
`--allow-pending` is for lab builds that are never shipped. No step is pending
now: the five build components below are real steps.

### Build components

The lock containers and packages that `release-apps` does not install are
build components: one build-plan step `component-<name>` each, run by
`woow-release.py components` (also the apply step `components`, before
`verify`). Each comes from its locked commit and its locked image: the image
is checked by content ID and the unit is pinned to `Pull=never`. Nothing per
device goes into the image.

| Component | Installed as | On each device |
| --- | --- | --- |
| `mcp-edge` (woow-mcp-edge) | the package's own `scripts/install.sh --yes`, running | Its `nginx.conf` holds no token: the path tokens of `/<product>/private_<token>/mcp` are each MCP product's own token, which the product issues at its first start on the device. Seal removes the rendered `nginx.conf` and settings; first boot runs the component again, then the step `mcp-edge-tokens` waits until every installed product has its token and records them as fingerprints salted per image (never values). A token equal to one of the build machine's (seal records their fingerprints) stops first boot |
| `hc-watchdog` (podman-hc-watchdog) | the package's own `scripts/install.sh --yes`: program, timer and path unit, enabled and never gated | nothing; seal empties its state folder (`~/.local/state/podman-hc-watchdog`: the status, actions log, lock, incident snapshots and file backups of its runs during the build) |
| `headscale-ngrok` | the package's optional unit, rendered by the package's own renderer (`installer/render-headscale-ngrok.sh`) from the device's Headscale settings, behind its account gate; never started | the device's own ngrok account: store the token with the package's `scripts/set-ngrok-token.sh`, set `HEADSCALE_NGROK_ENABLED=true` (and the domain), create `~/.config/woow-image/accounts/headscale-ngrok.ready`, run the package's `scripts/install.sh` |
| `apporo-ingress` | the tunnel connector `apporo-cockpit-tunnel` (`overlays/apporo-cockpit-tunnel.container`: the reference machine's unit has no upstream template) on the locked woow-cf-tunnel image, behind its account gate; never started | the device's own Apporo tunnel token in `~/.config/apporo-cockpit-tunnel/token`, then `apporo-tunnel.ready`; the Apporo PWA (`apporo-cockpit-pwa`) needs the device's public origin and Pi entrance, so `distribution/installer/parallel-ingress.py` installs it per device (its image is already in the image) |
| `woowtechbot` | only when the authorized materials include its private image (`images` leaves it out otherwise; the step records `not-in-materials`): the package's own installer from the loaded image (an installer overlay skips the base image, which only a build needs, and the step writes the installer's own image receipt after the content-ID check), and its Cockpit page | new settings and data volume at first boot; no Google sign-in from the build. An image that contains it is **INTERNAL-ONLY**: `build.py` writes `internal_only` and `internal_only_components` into the build record and `image.json`, `seal.py` copies them into the seal record, `capture.py capture` and `flash` print the mark. It is never built, pulled or copied in public CI |

Account-gated units get the same account gate drop-in as `seal.py` writes,
before the unit file goes in, so they never start without their `.ready`
marker (also after a direct `apply`). `woow-release.py verify` reports a gated
unit waiting for its account, the per-device Apporo PWA and a woowtechbot left
out of the materials plainly instead of failing them; a gated unit installed
without its locked image (`--public-images-only`, CI scopes only) fails unless
the device's `image.json` names a CI scope. `verify.py static` and `dynamic`
check each component (checklist B11 to B15, H15, H20): static compares each
component unit with the image reference of the release lock in the repository
copy; dynamic checks that each gated unit is loaded with its account gate and
says whether systemd skipped it by that gate on this boot or never tried to
start it. The MCP products are installed on the ports the edge's own map passes
their token URLs to (`headscale` on 18500 to `k8s` on 18508;
`test_pinned_sources.py` compares them with the pinned edge). The VM
end-to-end workflow installs the four public components in its stage 2 (the
Apporo tunnel image is private material and named outside the CI scope).

## Who does what

| Who | Does |
| --- | --- |
| Owner | Made the decisions below (2026-12-27) and still decides the default Cockpit brand; prepares the spare N100 (at least 256 GB) and a second N100 for the flash test; provides USB sticks; signs in to accounts only on internal devices; signs off the acceptance checklist. |
| Maintainer (engineer) | Reviews the candidate lock gaps and commits the new lock; runs the build and seal commands over SSH or at the console, capture and flash at the live USB console (the sealed disk has no SSH); records every acceptance result. |
| Automation (Claude) | Writes and tests the scripts; never changes production machines, never signs in, never merges or publishes. |

## Tools

All tools are Python 3 standard library only and live in `distribution/image/`.

| Tool | Runs on | Purpose |
| --- | --- | --- |
| `preflight.py` | build machine, as the service account | Refuses unless the machine is a fresh Ubuntu 24.04 Desktop on x86_64 with at least 150 GiB free, UEFI boot, the root file system on ext4 directly on a partition (no LVM or encryption), exactly one ext2/3/4 partition on the root disk (`one-ext-partition`: the root, no separate `/home`, `/var` or `/boot`; read with `lsblk`), swap as a file (not a partition), at most one FAT partition on the root disk and only as the EFI system partition (`fat-only-efi-partition`, by GPT type from `lsblk`: capture copies FAT whole), no other partition on the root disk except a BIOS boot partition (`no-other-partitions`: no swap, LVM, LUKS, NTFS or exFAT partition, which capture would refuse only after the whole build), and no WOOW services, containers, images or busy appliance ports. Read-only; prints every reason. |
| `build.py` | build machine, as the service account | Every run first evaluates the preflight, whatever `--only` says; every step after marking needs the build marker of this machine. Runs `build-plan.json`: preflight, marks the build machine, installs desktop extras, purges popularity-contest if it is installed (`purge-unneeded-packages`), then the `woow-release.py` actions (platform, sources, images, apps, office, native, cockpit, mcp, local-links, backup-catalog), plants the canary, runs the release verification, installs the first-boot tools (with them the local `/etc/pam.d/systemd-user`, see "The service account's user manager and the initial password"). Every step is logged privately and recorded, so a rerun resumes. `--dry-run` changes nothing. `--temporary-sudo` checks the rule with `sudo visudo -cf` in a private temporary file, then installs it with mode 0440 (under a name sudo skips, renamed into place), so no unchecked file is ever in `/etc/sudoers.d`. |
| `seal.py` | build machine, with sudo, last step before capture | Stops services and the service account's user manager, removes everything in `seal-manifest.json` (including network profiles, cloud-init data, password hashes, Podman's database, the journal folders named after the machine-id and the journal namespace folders, Tailscale state, the Cockpit installer's copies in `/var/backups` and the lab switch `allow-new-images`), zeroes swap files, keeps images, unit files and the offline download cache, adds first-boot and account gates, enables the first-boot units, masks `ssh.service` and `ssh.socket` (links to `/dev/null` written into the tree, never through `systemctl`; release setting `ssh`, default off; the openssh-server package stays), writes `/etc/woow-image/seal.json` (`"state": "sealed"`, the canary, the service account and its home, the SSH setting). Refuses an SSH setting other than `off` or `on`. Refuses unless the machine carries the build marker with its own machine-id (an interrupted seal resumes only when its progress record names the same machine), or `--root` is a test tree without symlinked top-level folders. Never writes through a symlinked folder. |
| `verify.py static` | live USB, sealed disk mounted read-only | Checks the sealed tree: seal record `sealed` and no trace of a start since sealing (`not-booted`); no identities, logins, secrets, logs (also no journal folder named after a machine-id), history, network profiles, password hashes or swap contents (an empty regular `/etc/machine-id`, never a symlink); no lab switch (`no-allow-new-images`); no key formats outside the kept program trees (`secret-scan`); the canary is recorded and absent from kept files, kept program trees included; images, Quadlets, gates and first-boot units present; SSH masked (`ssh-masked`; a warning instead when the release keeps SSH) and the openssh-server package kept (`ssh-package-kept`, a warning); popularity-contest not installed and none of its files left (`package-absent:popularity-contest`); the kept Pi Web launcher replaces its Next.js preview keys before every start (`piweb-preview-key-rotation`; a warning when the tree has no Pi Web); build.py's local `/etc/pam.d/systemd-user` is there and equal to what build.py renders from the vendor file now (`service-account-manager-pam`; a warning when it drifted from the vendor file, a failure when it is missing or not build.py's). Warns about the open release blocker `snapd-device-identity` (names only, never values). |
| `capture.py capture` | live USB, as root | Refuses a mounted, swapped or busy disk (it holds the disk exclusively while reading), a partition, an output on the same disk, a disk without a seal record or canary, a disk whose seal record is not exactly `sealed` or that shows any trace of a start since sealing (see "A disk that has started is never an image"), build-time files left on the disk, a partition other than the EFI system partition, BIOS boot or ext4, a FAT partition that is not the one EFI system partition (by GPT type; a FAT partition is copied whole, deleted files included), more than one ext2/3/4 partition (a separate `/home`, `/var` or `/boot` would escape the checks), and an ext4 file system that is not cleanly unmounted or fails `e2fsck -fn`. All of this is checked before the output file is created. Writes the filesystem-aware copy into `.img.zst` plus `.sha256` and `.manifest.json` (with `seal_state` and `started_since_seal_checked`); deletes the output when the canary appears. `--dry-run` prints the copy plan; the canary search runs only during a real capture, so a dry run cannot prove the copy clean. |
| `capture.py verify` / `flash` | any / live USB on the target | `verify` checks both checksums, searches the image for the canary again, and checks the disk inside the image like capture does (layout, seal state and traces of a start). For that it decompresses into a sparse temporary copy in `--work-dir` (default: the image folder; it must exist and needs free space for the used part of the disk plus 1 GiB, otherwise verify reports a problem and does not pass) and always deletes it. `flash` writes the image only when the disk path is repeated with `--confirm-erase`, holds the disk exclusively, flushes and reads it back. |
| `first-boot.py` + `systemd/*.service` | every flashed device, automatically | Refuses unless the disk carries a sealed image and no build marker. `identity`: first changes the seal record to `"state": "booted"` (before anything else, so this disk can never be captured again), then the new machine-id check, grows the root partition onto a larger disk, SSH host keys only when the release keeps SSH (by default it creates none and never unmasks SSH), certificate, hostname `woow-xxxxxx`, a new service-account password that must be changed at the first login. `run`: new RustDesk password, then the user phase through `runuser` with a temporary sudo rule (checked with `visudo -cf` in a private temporary file, then installed with mode 0440): new device record, then the release installer actions from `first-boot-plan.json` using the preinstalled images (no pulls), checks that no image was added, then opens the gates and starts the account-free services (only the gated system units the image installs; systemd reports the others not-found). The user phase refuses unless the seal record says `booted`. Each step leaves a marker; an interrupted first boot resumes. `login-check` (`woow-first-login-check.timer`, every 2 minutes): once the initial password has been changed, removes the login-screen banner and build.py's local `/etc/pam.d/systemd-user`, then turns its timer off. |
| `verify.py dynamic` | flashed device after first boot, with sudo | Seal record `booted` (`seal-state-booted`), new identities, SSH still masked with nothing listening on TCP port 22 (`ssh-masked`, `no-ssh-listener`; `ssh-host-keys-absent` warns about host keys made on the device and fails on a build machine key; `ssh-host-keys-new` instead when the release keeps SSH), all non-account containers running and healthy, account services still off, no image pulled, no build address left, Tailscale not joined, the root partition fills the disk, and the systemd-user PAM file (`service-account-manager-pam`: build.py's local file passes while it is current; once the initial password has been changed, no local file passes too; no local file while the password must still be changed fails; a drifted or foreign file warns); `--with-release-verify` also runs `woow-release.py verify`. On a device flashed from a CI-scoped image (`build.py --ci-scope`, CI virtual machines only) it warns `ci-scoped-image` and names what the scope does not install in the checks it leaves out (`outside_ci_scope`: the entry points of those applications, and the service secrets when no application is in the scope) instead of asking for it; it trusts the scope only when `image.json`, the seal record and the installed first-boot plan name the same one, and checks everything otherwise. |
| `lock-from-host.py` | reference machine, read-only | Writes a candidate lock in the rc1 lock format plus a gaps report; refuses to write a lock that would contain host details (addresses, host or user names, home paths, e-mails), a token-shaped value or private key, or an entry of the optional local deny list `WOOW_HOST_DENYLIST` (this machine's own names, comma-separated; set only in the environment, never written into the repository; reported by position, never by value). |

## Step by step

Replace the values in angle brackets. The service account in the examples is `woow`.

1. **Prepare the build machine.** Install Ubuntu 24.04 Desktop on the spare N100
   with the installer's default layout: UEFI, whole disk (at least 256 GB), ext4,
   no LVM and no encryption (the default swap file is fine): one EFI system
   partition and one ext4 root partition, nothing else (no separate `/home`,
   `/var` or `/boot`, no swap partition; preflight and capture refuse a second ext
   partition, any FAT partition other than the EFI system partition and any other
   partition except a BIOS boot partition). Create the service
   account with sudo, connect wired network, reserve its address in the router,
   enable SSH for the build (`sudo apt install openssh-server` if needed; the build
   machine uses SSH while building, seal turns it off for the image). The target
   devices need disks at least as large as this one.
2. **Get the reviewed commit.** As the service account:
   `git clone https://github.com/WOOWTECH/Woow_ubuntu_version_control ~/Woow_ubuntu_version_control`
   and check out the reviewed commit.
3. **Preflight.** `python3 distribution/image/preflight.py` must print
   `Preflight passed`.
4. **Plan.** `python3 distribution/image/build.py --dry-run --address <build-lan-ip>`
   shows every command and the preflight verdict without changing anything.
5. **Build.** Bring the authorized image materials (see "Image materials on build day" below) and run
   `python3 distribution/image/build.py --address <build-lan-ip> --materials <materials-dir> --temporary-sudo`.
   If a step fails, read its private log in `~/.local/state/woow-image/build/logs/`,
   fix the cause and run the same command again; finished steps are skipped.
6. **Check before sealing.** All containers running and healthy, the release
   verification passed, `~/.local/state/woow-image/build/record.json` says
   `release_eligible: true` for a shippable image.
7. **Seal.** Log out of the desktop. From a text console (Ctrl+Alt+F3) or SSH:
   `sudo python3 distribution/image/seal.py --dry-run` (read the list), then
   `sudo python3 distribution/image/seal.py --yes-seal-this-build-machine --poweroff`.
   **Seal is the last step that may run over SSH.** It masks SSH in the sealed tree:
   the SSH session that runs seal keeps working until the power-off, but the build
   disk never accepts SSH again. Everything after it runs at the live USB console.
   **Do not start the machine from its own disk again**: that would start the first
   boot, which marks the disk `booted` and gives it its own identities and secrets;
   capture and verify then refuse that disk for good, and the build must be redone.
   Change the boot order to the live USB before powering on.
8. **Static check and capture from a live USB.** Boot an Ubuntu 24.04 live USB
   and plug in a second USB disk for the image (at least 64 GiB free). Then:
   `sudo mount -o ro /dev/<root-partition> /mnt`,
   `cp -r /mnt/usr/local/lib/woow-image /tmp/woow-image` (the tools travel inside the image),
   `sudo python3 /tmp/woow-image/verify.py static --root /mnt` (must pass), `sudo umount /mnt`,
   `sudo python3 /tmp/woow-image/capture.py capture --device /dev/<disk> --output <usb-disk>/woow-golden-<release>.img.zst --dry-run`
   (prints the copy plan: EFI partition copied, ext4 through e2image, the rest zeros),
   then the same command without `--dry-run`,
   `python3 /tmp/woow-image/capture.py verify --image <usb-disk>/woow-golden-<release>.img.zst`
   (must report `"passed": true`, `"canary_absent": true`, `"disk_checked": true`,
   `"seal_state": "sealed"`, `"started_since_seal": false`; it needs free space on the
   image disk for a temporary copy of the used part of the disk, or give
   `--work-dir <folder-with-space>`),
   and keep the tools next to the image: `cp -r /tmp/woow-image <usb-disk>/`.
   If capture reports an ext4 file system that is not clean, run
   `sudo e2fsck -f -p /dev/<root-partition>` once and capture again. If it reports
   the canary, no image was written: the message names the region that still
   holds it. If it reports that the disk "has started since it was sealed", no
   image was written and none can be: rebuild and seal again. Do not start the
   build machine from its own disk (that would start its first boot); fix the
   cause, rebuild and seal again.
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
    screen shows the initial password until it has been changed. Within about two
    minutes after the change, the first-login check removes the banner, the initial
    password in the hand-over record and build.py's local `/etc/pam.d/systemd-user`
    (see "The service account's user manager and the initial password").
12. **Dynamic check.** `sudo python3 /usr/local/lib/woow-image/verify.py dynamic --with-release-verify`.
    `service-account-manager-pam` passes before the password change (build.py's file)
    and after it (no local file).
13. **Turn on an account service** only after the customer configured their own
    account: `mkdir -p ~/.config/woow-image/accounts && touch ~/.config/woow-image/accounts/<id>.ready`
    then `systemctl --user start <unit>` (system units: `/etc/woow-image/accounts/<id>.ready`
    with sudo, then `sudo systemctl start <unit>`). The ids are in `first-boot-plan.json`.
    First boot already removed the first-boot gate (`05-woow-first-boot-gate.conf`);
    the account gate (`10-woow-account-gate.conf`) stays and is satisfied by the
    marker (checklist F12).

## Image materials on build day

The build loads the private images of the release from authorized archives (`--materials`, default
`/mnt/materials/images`). For lock 2026.12.30-rc1 that is 21 images: 33.45 GB (31.2 GiB)
uncompressed, measured on the reference machine on 2026-12-30 for lock 2026.12.29-rc1 (the sum of the
image sizes; every archive carries all layers of its image; 2026.12.30-rc1 replaces only the LiteLLM
image, 1,535 bytes larger). The archives are zstd level 3; two sample images compressed
to 31 to 33 percent, so expect roughly 10 to 15 GB of archives. The reference machine has about 18 GB
free and must keep 12 GB, so it can never stage the set on its own disk: use one of the two streaming
modes of `distribution/installer/export-materials.py`. Both stream `podman save | zstd` straight to the
target, check the image identity on the stream, compute the SHA-256 on the stream and verify it again
on the target, and write `materials.json` only there. Nothing is written under the reference
machine's own filesystem.

Podman writes an `oci-archive` image (7 of the 21, the largest 8.70 GB) uncompressed into its
temporary directory before it streams it. In directory mode that temporary directory is a folder on
the target; in SSH mode `--tmpdir` must name a directory on another disk with room for the largest
such image plus the margin (about 11 GB). Both modes first check, and refuse without writing
anything: a target on the same filesystem as the Podman storage (directory mode), a target with less
free space than the remaining set (uncompressed sizes, an upper bound) plus the spool (directory
mode) plus a 2 GiB margin, a missing target, a target of another release, and in SSH mode a missing
`--tmpdir`, one on the Podman storage filesystem or one without room. A
re-run skips archives whose checksum still verifies and redoes damaged or missing ones, so an
interrupted export is simply run again.

**Path A, USB disk (recommended).** A USB 3 SSD or hard disk, not a thumb stick (blue port, at least 45 GB free, so a 64 GB disk or
larger; ext4 or exFAT, not FAT32, an archive can pass 4 GB) plugged into the reference machine. The
preflight asks for 33.45 GB + 8.70 GB + 2 GiB = about 44.3 GB; the archives themselves take 10 to
15 GB.

1. On the reference machine, from a clean checkout of the reviewed commit, as the account that runs
   the containers: mount the disk, then
   `python3 distribution/installer/export-materials.py --lock distribution/releases/<release>/lock.json --target-dir <usb>/images --preflight-only`
   (prints the free space and the size it needs; writes nothing).
2. The same command without `--preflight-only`. It prints one line per image
   (`streamed; identity and checksum verified on the target`).
3. `cd <usb>/images && python3 -c "import json; [print(e['sha256'] + '  ' + e['file']) for e in json.load(open('materials.json'))['images'].values()]" | sha256sum -c`
   must print `OK` for all 21 archives. Unmount the disk.
4. Plug the disk into the build machine and mount it so that the archives are in
   `/mnt/materials/images` (or pass `--materials <dir>` to `build.py`). Run the same `sha256sum -c`
   line there again, in `/mnt/materials/images`: right after writing, part of the file can still be
   read from memory, so only this second check proves what is really on the disk.

**Path B, wired network over SSH.** Both machines wired to the same gigabit switch; the build machine
has SSH on during the build (step 1 of "Step by step"). Use a key login from the reference machine to
the build machine's service account. A USB stick of at least 16 GB still has to be plugged into the
reference machine for podman's spool (`--tmpdir <usb>/spool`); it ends empty. Prefer a USB 3 SSD
for it too: podman writes about 18 GB to it and reads it back (see the time below). Path B is for when only
a small stick is at hand; otherwise path A is simpler.

1. On the build machine (the reference machine's SSH key is already in the service account's
   `~/.ssh/authorized_keys`): `sudo mkdir -p /mnt/materials/images && sudo chown woow: /mnt/materials/images`.
2. On the reference machine:
   `python3 distribution/installer/export-materials.py --lock distribution/releases/<release>/lock.json --ssh-target woow@<build-lan-ip>:/mnt/materials/images --tmpdir <usb>/spool --preflight-only`,
   then the same without `--preflight-only` (extra ssh arguments with `--ssh-option=-i<key>`).
3. On the build machine: `cd /mnt/materials/images && python3 -c "import json; [print(e['sha256'] + '  ' + e['file']) for e in json.load(open('materials.json'))['images'].values()]" | sha256sum -c` must print `OK` for all 21 archives.
4. The archives then sit on the build machine's own disk. Seal does not remove them: delete
   `/mnt/materials` after the step `release-images` and before seal (capture copies only used blocks,
   so deleted archives do not travel into the image).

**Order on build day.** Export (path A or B) and check, then commit the target's `materials.json` as
`distribution/releases/<release>/materials.json` in a reviewed pull request (the installer trusts only
the committed index and refuses any archive whose entry differs), then steps 1 to 5 of "Step by step"
with that commit checked out.

**Time for about 34 GB (an estimate, not measured end to end).** The reference machine compressed
about 50 to 57 MB/s of image data per sample while busy, so plan 15 to 30 minutes of export for the
whole set, plus about 2 to 3 minutes of writing on a USB 3 disk or gigabit network (10 to 15 GB) and
the same again for each check. On top of that, podman writes the 7 `oci-archive` images uncompressed
(18.13 GB in all) into its spool and reads them back: on the USB disk (path A) or on the `--tmpdir`
stick (path B). A USB 3 SSD does that in a few minutes; a slow thumb stick (20 to 30 MB/s writing)
adds 15 minutes or more, which is why a USB 3 SSD is recommended for both paths. Plan one to one and
a half hours. The containers keep running; the export only reads the images.

## First boot and the network

First boot uses the preinstalled images and the files kept in the image. What
still uses the network:

| Need | Why | Without it |
| --- | --- | --- |
| A LAN IPv4 address (DHCP) | the release actions write the device address into the apps | first boot waits up to 15 minutes, then stops; connect and restart `woow-first-boot.service` |
| Internet for the Cockpit **production** brand | the brand step fetches the reviewed brand source from GitHub in production mode | the cockpit step fails; connect and restart |
| Internet only if a cache is incomplete | the office step downloads the Collabora app archive only when `~/.cache/woow-release` lacks it (seal keeps that cache); the Pi installer may download when its cache is incomplete (not yet proven) | that step fails; connect and restart |
| No Internet | images, Quadlets, release sources, native Pi programs | |

Decided 2026-12-27: first boot may use the network for exactly these needs. An
offline mode for the Cockpit brand is not required for the first image; it stays a
later improvement.

### Unattended upgrades and first boot

Delivered devices keep Ubuntu's unattended security upgrades (`apt-daily.timer`,
`apt-daily-upgrade.timer`), but never during first boot (decided 2026-12-28). Seal
writes two files, and `verify.py static` compares both with the texts in `imagelib.py`:

- `/etc/systemd/system/apt-daily.service.d/05-woow-first-boot-hold.conf` and the same
  for `apt-daily-upgrade.service`: both services are ordered after the first-boot units.
  An upgrade that starts during first boot (by its timer, or by hand) waits as a queued
  job and runs as soon as first boot has finished. It is held, never skipped, and the
  timers keep their schedule. On later boots the first-boot units are skipped at once,
  so nothing waits.
- `/etc/needrestart/conf.d/woow-image.conf`: needrestart, which every apt upgrade runs,
  never restarts `woow-first-boot-identity.service`, `woow-first-boot.service` or
  `woow-first-login-check.service`. First boot installs packages itself, and an upgrade
  can still run while a stopped first boot is started again by hand.

If first boot is restarted anyway, it resumes from its step records (see "When first
boot stops"). After first boot `verify.py dynamic` checks that both timers are active
and enabled and that the loaded services carry the hold (`upgrade-timers-active`,
`upgrade-hold-loaded`; checklist item F17).

## SSH on delivered devices

Decided 2026-12-27: delivered devices have no SSH. Maintenance goes through the
Cockpit terminal, RustDesk or Tailscale. This is the release setting `ssh` in
[`first-boot-plan.json`](../image/first-boot-plan.json):

- `"delivered_devices": "off"` (the default): `seal.py` masks `ssh.service` and
  `ssh.socket` by writing `/etc/systemd/system/ssh.service` and
  `/etc/systemd/system/ssh.socket` as links to `/dev/null` into the sealed tree. It
  never calls `systemctl` for this, so the SSH session that runs seal keeps working
  until the power-off. The openssh-server package stays installed. First boot
  creates no SSH host keys and never unmasks SSH (cloud-init, which could also make
  keys, is disabled by seal). `verify.py static` fails `ssh-masked` when a mask
  is missing; `verify.py dynamic` fails `ssh-masked` when a mask is missing and
  `no-ssh-listener` when a program listens on TCP port 22.
- `"delivered_devices": "on"`: seal leaves SSH alone and first boot creates new
  host keys; `verify.py static` warns that the image keeps SSH.

Package upgrades keep the mask: openssh-server's own scripts only remove masks
that the package itself created, and do not start a masked unit (checked in the
Ubuntu 24.04 package `1:9.6p1-3ubuntu13.20`). An openssh-server update does create
the missing host keys on the device (its setup makes them on every configure); SSH
stays masked and nothing listens, and `verify.py dynamic` then reports
`ssh-host-keys-absent` as a warning. Such keys are made on the device itself: the
sealed image has none (`verify.py static` fails `ssh-host-keys-absent` otherwise).
`verify.py dynamic` fails `ssh-host-keys-absent` when a host key on the device is
one of the build machine's keys (compared by hash with the seal record): it can only
have been copied there by hand, and turning SSH on would keep it.

Turning SSH on for one device later (an engineer, at the device's console, in the
Cockpit terminal or over RustDesk):

1. `sudo systemctl unmask ssh.service ssh.socket`
2. `sudo ssh-keygen -A`: creates the missing host keys (RSA, ECDSA and Ed25519, the
   `HostKey` entries of the default `sshd` configuration) and keeps existing ones.
   SSH is still closed after this step.
3. `sudo systemctl enable --now ssh.socket`: from now on SSH listens on port 22.
4. Check: `ss -ltn 'sport = :22'` shows the listener, and
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` prints the fingerprint to
   compare on the first connection.

`sudo dpkg-reconfigure openssh-server` also creates the missing keys (the package's
own setup), but after step 1 it opens SSH at once: seal left the units' enable links
in place, so the package restarts the SSH unit that was enabled before seal. It may
also ask what to do with a locally changed `sshd_config`. Use it instead of step 2
only when SSH may open right away.

`verify.py dynamic` then reports `ssh-masked` and `no-ssh-listener` as failures
and `ssh-host-keys-absent` as a warning on that device; record the exception.

## The service account's user manager and the initial password

Login option A (decision 1) gives every device an initial password that must be
changed at the first desktop login: first boot sets it expired (`chage -d 0`). The
service account's user manager (`user@<uid>.service`, started at boot because the
account lingers) runs every account service, and systemd checks the account with the
PAM service `systemd-user` before it starts that manager. Ubuntu's file for it,
`/usr/lib/pam.d/systemd-user`, includes `common-account`, where `pam_unix` answers
"new password required" for the expired password, and systemd then refuses to start
the user manager: after any reboot before the first desktop login, no account service
would run (found by the VM end-to-end run).

`build.py` (step `install-first-boot`) therefore writes a local
`/etc/pam.d/systemd-user`, which PAM reads instead of the vendor file. It is the
vendor file whole and in order, under the first line
`# Written by build.py (install-first-boot) from /usr/lib/pam.d/systemd-user.`,
with a comment and two rules in front of the vendor file's `@include common-account`:

```
account [success=ignore default=1] pam_succeed_if.so quiet user = woow
account [success=done default=die] pam_unix.so no_pass_expiry
```

For the service account (here `woow`), `pam_unix` with `no_pass_expiry` alone
decides the account check: an expired password no longer stops its user manager, an
expired account (the shadow file's expiry date) still does. Every other account skips the second rule and
keeps the vendor checks (`common-account`). Upstream systemd ships its own
`systemd-user` PAM file with `no_pass_expiry` for this reason: starting a user manager
is no login. The PAM service keeps the name `systemd-user` because `pam_systemd`
knows the user manager by that name. `build.py` refuses to replace a local file it
did not write, an account name outside `[a-z_][a-z0-9_-]{0,31}`, and a vendor file
that does not include `common-account` exactly once.

Checks (both `verify.py` modes report `service-account-manager-pam`):

| State of `/etc/pam.d/systemd-user` | `verify.py static` (sealed image) | `verify.py dynamic` (device) |
| --- | --- | --- |
| build.py's file, equal to what build.py renders from the vendor file now | pass | pass |
| build.py's file, but different (the vendor file was updated after the build, or the local file was edited; PAM reads the local file, so that change is hidden) | warning: review the difference, rerun step `install-first-boot` on the build machine | warning |
| a local file build.py did not write, or build.py's file without a readable vendor file | fail | warning |
| no local file | fail: the image needs it for first boot | pass once the initial password has been changed; fail while it must still be changed (the user manager would not start after a reboot) |

Removal: `woow-first-login-check.timer` runs `first-boot.py login-check` two minutes
after boot and every two minutes after that, while the login-screen banner marker or
the local file exists. As long as the initial password must still be changed, it
keeps both. Once the password has been changed (the account's last-change field in
`/etc/shadow` is neither 0 nor empty), it removes the local file (only build.py's own, current or drifted,
and only while the vendor file is there to take over; any other file is kept and
named in its result), removes the banner and the initial password in the hand-over
record, and disables its timer. From then on PAM reads the vendor file again, with
its later updates and any account module added to `common-account`. The VM
end-to-end run tests who the file lets through (row VM-PAM-SCOPE) and its removal
after a password change (VM-PAM-RESTORED).

On 2026-12-28 this exception was decided on the owner's behalf, as recommended (accept it), with the owner
able to change it (see "Decisions", item 1): the file stays as built and is removed by the login check as described.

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
- A disk that has started is never an image: first boot marks the seal record
  `booted` as its very first write, and `capture.py capture` and `capture.py verify`
  refuse unless the record says exactly `sealed` and `debugfs` finds no trace of a
  start (first-boot markers, hand-over folder, user-phase markers, a machine-id or a
  symlinked `/etc/machine-id`, SSH host keys, journal machine-id and namespace
  folders). They first check that `debugfs` can list the folder of the seal record,
  so a reading problem cannot hide a trace, and they accept only a disk with one ext
  file system, so no copied file system escapes the check.
- First boot records a marker per step, refuses an unsealed disk or the build
  machine, runs its user phase only after the identity phase marked the disk
  `booted`, refuses the build machine's machine-id, SSH keys or RustDesk ID,
  installs its temporary sudo rule only after `visudo -cf` accepted it in a
  private temporary file, removes the rule even after a crash, and stops before
  any service starts if an image appears that was not in the seal record.
- Done markers and reports never contain secrets; passwords are passed on stdin
  where the program allows it (RustDesk only accepts an argument; it runs once,
  as root, before anyone can log in).

## Known limitations and open items

- Whether every package installer regenerates all of its secrets when its env
  file and Podman secrets are missing must be proven on the build machine in
  phase 3. Network needs at first boot: see the table above.
- Addresses: first boot uses the address the device has at first boot. A later
  DHCP change has the same effect as on rc1 devices; reserve the address.
- **Open blocker for an external release: snapd device identity.** snapd keeps
  a device key (`/var/lib/snapd/device/private-keys-v1`) and the serial the Snap
  Store issued for it (in `/var/lib/snapd/state.json`). Every device flashed from
  one image would share them. Seal does not touch them yet because no reset method
  has been tested; `verify.py static` reports `snapd-device-identity` as a warning
  (names only, never values). It blocks any external release and is accepted for
  internal images (the image is internal-only anyway because of
  the woowtechbot terms) until a reset is tested on the real build machine
  (checklist D6). Other per-install identifiers of optional Ubuntu components are
  not handled yet either.
- **popularity-contest** (opt-in usage reports with a per-machine host ID) is not
  part of the image: `build.py` purges it when it is installed
  (the reference machine does not have it) and `verify.py static` fails
  `package-absent:popularity-contest` while the package, its configuration or its
  files are on the sealed disk.
- **Pi Web's Next.js preview keys** (`previewModeId` and its signing and encryption
  keys, in `.next/server/preview-props.json` and `.next/prerender-manifest.json`)
  must differ on every device: a request that carries the `previewModeId` skips Pi
  Web's password and request-origin checks (Next.js does not run Pi Web's middleware
  for on-demand revalidation). Pi Web 0.25.0 and later, the version on the reference
  machine, replaces all three with new random values every time it starts, before
  Next.js starts, and refuses to start when it cannot replace them; the native Pi
  Agent start script runs its own replacement first, as a second guard. So the values
  in the image (from the build machine's last Pi Web start) never serve on a device:
  each device gets its own at its first Pi Web start, and new ones at every restart.
  `verify.py static` fails `piweb-preview-key-rotation` when the kept Pi Web launcher
  no longer replaces the keys before it starts. The check is a heuristic, not a
  JavaScript parser: it looks for a call statement of `preparePreviewSecrets` at the
  start of a statement in the launcher's code. A call that is commented out or only in
  a string does not count, and neither does a definition (also one with its brace on
  the next line), an export or a method of another object (`x.preparePreviewSecrets(`);
  a launcher that calls the function in another way therefore fails the check and
  needs a look by hand.
  Seal must not delete these files: Pi Web refuses to start without them. The
  server-action key (`encryptionKey` in
  `.next/server/server-reference-manifest.json`) is a per-build value that nothing
  uses: Pi Web has no server actions. It is accepted as it is.
- The EFI system partition is copied as it is (seal deletes nothing there).
- The disk and partition GUIDs and the file-system UUIDs are the same on every
  device flashed from one image; this matters only if two such disks are ever
  attached to the same computer.
- The login-screen banner with the initial password is compiled into a database
  that every local program can read (the login screen must read it) until the
  password is changed; see decision 1.
- **Decided on 2026-12-28 on the owner's behalf (the owner can change it): the local `/etc/pam.d/systemd-user`** (see "The service
  account's user manager and the initial password"). Until the initial password has
  been changed, the service account's user manager starts although its password is
  expired. The owner's security review of this exception is closed: on 2026-12-28 it was
  decided on the owner's behalf, as recommended, with the owner able to change it, so it
  is no longer an open item; the file stays as built.
- Capture (including the started-disk check), flash, the exclusive disk hold and
  growing the root partition were tested on disk image files, not yet on real
  N100 disks.

## Rollback and re-flash

Keep the previous image file and its manifest. Re-flashing erases the device; take
a Cockpit backup of customer data first. A re-flashed device runs first boot again
and gets new identities and secrets.

## Decisions

Decided 2026-12-27 (design decisions; they change no production machine):

- **(1) Service-account password:** a random initial password per device, shown on
  the login screen, with a forced change at the first login (implemented; until the
  change, any program on the device can read that password). So that the account
  services start before the change, the image carries a local systemd-user PAM file
  that first boot's login check removes after the change (see "The service account's
  user manager and the initial password"). The PAM first-password exception was
  decided on 2026-12-28 on the owner's behalf, as recommended, with the owner able to change it.
- **(2) SSH:** delivered devices have no SSH (release setting `ssh`, default off;
  see "SSH on delivered devices"). The build machine uses SSH while building; seal
  is the last step over SSH.
- **(3) Account services** start when their `.ready` marker file exists
  (implemented).
- **(5) Versions in the first image:** exactly what the reference machine runs now
  (Pi Agent and woowtechbot included). Newer upstream versions go into the second
  image.
- **(6) First boot may use the network:** a LAN address, GitHub for the production
  Cockpit brand, and downloads when a cache is incomplete (see "First boot and the
  network"). An offline Cockpit brand mode is not required for the first image; it
  is a later improvement.
- **(7) Unattended upgrades** (decided 2026-12-28): delivered devices keep Ubuntu's
  unattended security upgrades, but never during first boot (see "Unattended upgrades
  and first boot").

Still open:

- **(4) Default Cockpit brand** for the image: woowtech or apporo. Both stay
  supported; the build takes the brand as input (`build.py --brand woowtech` or
  `--brand apporo`, passed to the cockpit step; without it the release installer
  uses woowtech).

Related handling (see "Known limitations and open items"): popularity-contest is
purged from the image; the snapd device identity is an open blocker for any
external release and is accepted for internal images until a reset is tested on the
build machine.
