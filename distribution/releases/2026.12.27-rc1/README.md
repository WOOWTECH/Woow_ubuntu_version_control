# Release 2026.12.27-rc1: first golden-image lock

[繁體中文](README.zh-TW.md)

This is the release lock for the **first golden image**. It records exactly what
the reference machine ran on 2026-12-27, except one side stack that is left out
on purpose (see [Not in this release](#not-in-this-release)). Rule (decided
2026-12-27): the first image uses the reference machine's versions; newer
upstream versions go into the second image (all decisions:
[Decisions](#decisions-decided-2026-12-27)).

- 52 containers; 39 images, 21 private (20 built locally, 1 from a private
  registry); 18 source repositories; native Pi Agent v0.2.27; and the RustDesk
  and Tailscale versions for remote access. Same `schema_version` 1 shape as
  [2026.11.15-rc1](../2026.11.15-rc1/lock.json).
- [lock.json](lock.json): the lock.
- [provenance.json](provenance.json): how each source was proven, host-local
  changes, pending changes, native versions, the remote-access packages and
  the Node.js 20 package (machine-readable).
- [../../brand-materials/2026.12.27-rc1-dual-brand.json](../../brand-materials/2026.12.27-rc1-dual-brand.json):
  the Cockpit brand material bound to this lock (both brands).

Status: candidate. `distribution/installer/woow-release.py` and both brand
profiles now install this lock (phase 2); the open items are in
[Known phase-2 work](#known-phase-2-work). It is not validated on a clean
machine yet.

## Decisions (decided 2026-12-27)

Design decisions; they change no production machine. The golden-image guide
([golden-image.md](../../docs/golden-image.md), section "Decisions") explains
the first five.

- Login password: option A. Each device gets a random initial password, shown
  on the login screen, and must change it at the first login.
- Delivered devices have no SSH. They are maintained through the Cockpit
  terminal, RustDesk or Tailscale.
- Account services start when their `.ready` marker exists.
- The first image is what the reference machine runs (this lock). Newer
  upstream versions go into the second image.
- First boot may use the network: the LAN address, the production Cockpit
  brand from GitHub, and downloads when a cache is incomplete.
- The native CLIs in the image keep the reference versions, Claude Code 2.1.346
  and Codex 0.177.4. The build overrides the v0.2.27 installer pins (Claude
  Code 2.1.296, Codex 0.162.1).
- Host-local hand edits are never re-applied by the build. Each one becomes a
  GitHub change or is dropped (status in
  [Host-local changes](#host-local-changes)).
- The company commit identity on golden-image tools commit `0fb5f17` (PR #11)
  is accepted as is; the history is not rewritten.
- The image runs Node.js 20 like the reference machine: nodejs
  `20.20.2-1nodesource1` from the NodeSource apt repository, installed by the
  build instead of Ubuntu's nodejs 18 (see [Node.js 20](#nodejs-20)). A
  `cloudflare` Pi entrance can therefore be installed; a device still gets no
  Pi entrance until its `pi-entrance.json` exists.

Still open (owner):

- The default Cockpit brand: woowtech or apporo. Both stay supported; the
  build takes `--brand`.
- Whether the reference machine gets the current Cockpit release, EMQX
  `a28604d21cd9` and Nextcloud `284266aa33c1` before the build (see
  [Pending swaps](#pending-swaps): the Cockpit release is the one current at
  the owner's approval, tested by the update-path workflow; 2026.12.27.1 or
  later).
- Whether delivered devices run RustDesk on a headless display like the
  reference machine (see [Remote access](#remote-access-rustdesk-and-tailscale)).

## How each source was proven

Images, containers, platform packages, MCP labels and the Pi Web asset come
unchanged from `distribution/image/lock-from-host.py --online` (read-only),
except two platform packages added by hand (see
[Platform packages: netavark and aardvark-dns](#platform-packages-netavark-and-aardvark-dns)).
The generator proved 10 sources itself. The other 8 sources, and the split
MCP build, were proven by hand as listed here. Every commit exists on GitHub.

| Repository | Commit | Proof |
| --- | --- | --- |
| Woow_cockpit | `457111554ef1` (release 2026.12.12.2) | byte match: backup engine 51/51 and VERSION, services helper, backup and services pages, branding |
| Woow_native_os_pi_agent | `0dc491446c11` (tag v0.2.27) | installed artifact manifest, upgrade record, release asset digest |
| Woow_podman_homeassistant | `b0de21826827` (PR #7 merge) | image labels, unit templates; the merge tree equals the PR head |
| Woow_podman_emqx | `937ab4b15fb7` | byte match (7 files), template plus one hand-added line (1 file) |
| Woow_podman_litellm | `a8e6d748b2ae` (package-2026-12-25.2) | pinned checkout, unit templates |
| Woow_podman_hermes | `4fb676c93285` (v0.23.6-quadlet.1) | pinned checkout, image label, unit templates |
| Woow_podman_n8n | `0c8ac412d0aa` | pinned checkout, unit templates |
| Woow_podman_nextcloud | `19a76095e00f` (`maint/image-v1`) | byte and template match of all 9 files; the commit just before the PR #13 merge |
| Woow_podman_odoo | `c578b8ab9d7d` | unit templates; images unchanged since 2026.11.15-rc1 |
| Woow_podman_omnigent_package | `fa10bbb585e2` (0.21.0-5) | package pointer, image tag, unit templates |
| Woow_podman_opendesign | `ba19a59e73a8` | package pointer, image label, unit templates |
| Woow_podman_vpn_headscale_package | `f580cf123a0f` | pinned checkout, unit templates |
| Woow_podman_code_server_package | `e7dbbea1a184` (4.139.1-8) | image label, byte match (5 files), template plus two hand edits (1 file) |
| Woow_cloudflare_tunnel_webgui | `e6226c53db2c` | image label, unit templates |
| Woow_podman__mcp_server | `a63ba8574a8d` | image label on 8 of 9 admins; `odoo-mcp-admin` was built from `b17fa3d7e4b4` |
| Woow_podman_woowtechbot | `74aea20ac030` (PR #27 merge) | committed deployment record names the running image ID; page, helper and units match |
| Woow_podman_mcp_edge | `988662a51e66` (PR #1 merge) | packaged from the reference machine's edge; differences listed |
| Woow_podman_hc_watchdog | `f232c9fe6d15` (PR #1 merge) | packaged from the reference machine's watchdog; timer and path byte-identical |

Proof words: *byte match* = git blob IDs of the deployed files searched in every
commit; *unit templates* = deployed unit files equal the templates once the
installer placeholders are filled; *pinned checkout* / *package pointer* = the
installed package runs from a clean checkout at the commit.

## Sources with more than one commit

- **Woow_cockpit**: two apps-page files (`app-settings.js`, `apps.css`) were
  copied from `29befbc91173` (main after PR #46) on 2026-12-18. The lock keeps
  the release commit, and the build does not copy the two files (a host-local
  edit, see [Host-local changes](#host-local-changes)). The Pi Web gateway
  program on the reference machine is older
  (2026-11-15) than the one the pinned commit ships.
- **Cockpit Pi Web gateway units**: `woowtech-piweb-gateway.service` (LAN),
  `woowtech-piweb-gateway-vpn.service` (VPN) and
  `woowtech-piweb-gateway-public.service` (public) are what the 2026-11-13..15
  installer (`pi-web-integration/install.sh`, `93c975789041`..`98647b082d37`)
  renders from the `pi-web-integration` templates. They differ from the
  templates only in the filled-in Environment values (not recorded). The pinned
  commit keeps the same templates, but its `deploy.py` calls the LAN and VPN
  units legacy listeners and installs the public gateway or a VPN proxy
  container instead. The build installs none of them: each device chooses its
  own Pi entrance in `~/.config/woow-release/pi-entrance.json`, and
  `woow-release.py cockpit` runs the pinned `deploy.py` in that mode
  (`cloudflare`: the public gateway, which needs Node.js 20 or later at
  `/usr/bin/node`, which the image has from the build step `vendor-nodejs`;
  `vpn`: the `woow-pi-vpn-proxy` container on the locked nginx image ID).
  Without the file no Pi entrance is installed. A rerun with a changed file
  restarts the proxy, so it serves the new origins.
- **Woow_podman__mcp_server**: 8 admins run images built from `a63ba8574a8d`,
  `odoo-mcp-admin` runs an image built from `b17fa3d7e4b4`. Both are recorded in
  `mcp_provenance`.

## Pending swaps

EMQX and Nextcloud stay pinned to what the reference machine runs until the
reference machine is updated. Planned swaps:

- **EMQX stays on `937ab4b15fb7`** (the reference machine also has a
  hand-added cleanup line, which the build does not re-apply). Until the swap
  the build adds the exact upstream line from PR #18 as a recorded backport
  (see [Backports](#backports)). Planned swap: `a28604d21cd9`, the PR #18 merge
  on main. PR #18 packages that cleanup line; the commit also contains PR #19
  (settings engine 2.0.8), which needs Cockpit 2026.12.27.1 (`f6f74cd53efb`)
  or later installed first. Order: Cockpit, then EMQX. No Cockpit version is
  fixed here: the swap takes the Woow_cockpit release that is current when the
  owner approves it, once the update-path workflow (`update-path-e2e.yml`,
  draft PR #14) has tested that release; any release from 2026.12.27.1 on
  meets the engine's need. EMQX main is now `25a2352d24a7` (PR #20, settings
  only).
- **Nextcloud stays on `19a76095e00f`**: that commit is on `maint/image-v1`
  (the commit just before the PR #13 merge), so it stays reachable. It is also
  the head of open draft PR #7, which targets main. Main is 13 commits past
  their common base, with changes the reference machine does not run. **Never
  swap to a merge of PR #7 into main.** Planned swap: `284266aa33c1`, the
  PR #13 merge into `maint/image-v1` (2026-12-27, approved exception). This is
  the only planned Nextcloud swap.
- Whether the reference machine gets these updates before the build is still
  open (owner). After an update, the lock is collected again from the
  reference machine.
- Merged while this lock was made: Home Assistant #7, MCP edge #1 and
  watchdog #1. The lock already uses their merge commits.

## Host-local changes

Decided 2026-12-27: the build never re-applies a hand edit made on the
reference machine. Each one becomes a GitHub change or is dropped.

| Host-local edit | Status |
| --- | --- |
| EMQX: the cleanup line `ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance` | fixed upstream by Woow_podman_emqx #18 (`a0f1eac0f295`, merged as `a28604d21cd9`); the build applies the exact upstream line as a backport until the swap ([Backports](#backports)) |
| code-server: an extra `WOOW_CONNECTOR_DATA_DIR` environment line (value not recorded) | dropped: a device-local connector folder |
| code-server: the image referenced by digest instead of the local tag (same image ID) | dropped: the installer pins every image by ID |
| Cockpit: the two apps-page files above (`app-settings.js`, `apps.css` from `29befbc91173`) | dropped for the first image: fixed upstream in Cockpit 2026.12.27.1 (`f6f74cd53efb`) |
| Cockpit Pi Web: the 2026-11-13 LAN and VPN gateway units above (the pinned Cockpit treats them as legacy) | dropped: retired upstream; each device installs its own Pi entrance with the pinned `deploy.py` |

## Backports

One upstream fix is applied by the build on top of a locked commit
(`backports` in [provenance.json](provenance.json)):

- **EMQX cleanup line**: `woow-release.py` adds
  `ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance woow-emqx-ngrok`
  right after `[Service]` in `quadlet/emqx.container` of `937ab4b15fb7`, the
  line exactly as Woow_podman_emqx `a0f1eac0f295` (PR #18) has it. Nothing else
  in the unit changes, and a template that already has the line is left as it
  is, so the backport stops doing anything after the swap. Without it a stop
  that never finished (for example at shutdown) leaves the broker's namespace
  joiners behind and every later broker start exits 125.

## Remote access: RustDesk and Tailscale

Delivered devices are maintained through the Cockpit terminal, RustDesk or
Tailscale, and keep no SSH (decided 2026-12-27). The first image installs the
versions the reference machine runs:

| Package | Version | Vendor source | sha256 |
| --- | --- | --- | --- |
| tailscale | 1.104.5 (amd64) | apt repository `https://pkgs.tailscale.com/stable/ubuntu` noble main, `pool/tailscale_1.104.5_amd64.deb` | `1f972f2c3e1343042e62eb203310d12970014d7823a081ef16550a4553b5f876` |
| rustdesk | 1.5.1 (amd64) | GitHub release `rustdesk/rustdesk` 1.5.1, `rustdesk-1.5.1-x86_64.deb` | `b5d682ad90cb7571ecbdbf26eef58d3c4514e726a74ef6d08ce3f0b114ef0bd9` |

Proof: the package database names each version. The vendor's published sha256
(signed apt metadata, GitHub asset digest) equals the downloaded package. The
md5sums list inside each package equals the installed list, and
`dpkg --verify` reports no changed file. The image carries no RustDesk ID or
keys and no Tailscale login; they are created per device.

They are recorded in `provenance.json` (`remote_access`), not in
`platform_packages`: the release platform step runs `apt-get install` for every
platform package, and these two need vendor sources (build-plan steps
`remote-tailscale` and `remote-rustdesk`). The build only accepts apt
repository files that go directly into `/etc/apt/sources.list.d/` or
`/usr/share/keyrings/`.

The build wires no display for RustDesk: it serves the device's own desktop
session. The reference machine runs RustDesk on a shared headless Xvfb
display; whether delivered devices get one too is open (owner), recorded in
`provenance.json` (`remote_access.packages.rustdesk.display`,
`decisions.open`).

## Node.js 20

The image runs the Node.js the reference machine runs (decided 2026-12-27):

| Package | Version | Vendor source | sha256 |
| --- | --- | --- | --- |
| nodejs | 20.20.2-1nodesource1 (amd64) | apt repository `https://deb.nodesource.com/node_20.x` nodistro main, `pool/main/n/nodejs/nodejs_20.20.2-1nodesource1_amd64.deb` | `7bfe593d0ec3b752215aa97f360c994a8259207694ca2f830505621dc9c19cef` |

Proof: the package database of the reference machine names this version (and
no Ubuntu npm, which this package provides). The size and sha256 are the ones
in the repository's `main/binary-amd64/Packages` index; its sha256 is listed in
`dists/nodistro/InRelease`, which verifies with gpgv against the NodeSource key
`6F71F525282841EEDAF851B42F59B5F99B1BE0B4` (`provenance.json`,
`vendor_packages`). Nothing was taken from the reference machine's apt
configuration. The workflow `build-lock-vendor-pins.yml` checks the signature
and the index entry again on a GitHub runner, installs the package there with
the build's own commands and then runs the platform step's apt commands on top
of it, as on an image build (no Ubuntu `nodejs` or `npm`, every lock pin in one
run, held): the package stays installed.

The build step `vendor-nodejs` downloads the package, checks size and sha256,
and installs it with `apt-get` before `release-platform`. The platform step
then leaves Ubuntu's `nodejs` and `npm` out (the package provides `npm` 10.8.2
and conflicts with Ubuntu's). `woow-release.py verify` requires this version
(`vendor_packages`) on an image build, the build machine (build marker) or a
device made from the image (`/etc/woow-image/image.json`), and fails when it
is missing or another version. After a direct `apply` it only reports it.
Without it (a machine not built from `build-plan.json`) the platform step
installs Ubuntu's nodejs 18 as before and says that a `cloudflare` Pi entrance
cannot be installed; `cockpit` refuses that entrance before changing
anything.

For the update path: a device made from the image stays an image build for
good (seal keeps `/etc/woow-image/image.json`), so `verify` keeps requiring
the vendor pin of whatever release it checks. `apply` therefore starts with a
`vendor` step (also runnable alone: `woow-release.py vendor`). On an image
build, and on a machine that has the vendor's own package at an older
version, it installs the release's pin the way the build step `vendor-nodejs`
does: `fetch-verified.py` keeps the pinned `.deb` only when its size and
SHA-256 are the ones `provenance.json` records from the vendor's signed index,
then `apt-get update` refreshes the package lists (the build refreshes them in
its apt step before `vendor-nodejs`; a device's lists are as old as its image)
and `apt-get install` installs that file. What the step does is decided for
each package before its pin is checked, and every file is downloaded before
the lists are refreshed and the first package is installed. On an image build,
where `verify` requires the pin, a pin `apply` cannot install (malformed, or
with its own apt repository) or a newer version (`apply` never downgrades)
stops `apply` with "Nothing was changed"; a failed download or a size or
SHA-256 that differs stops it with nothing changed, and a failed
`apt-get update` with no package changed. After a direct `apply` (Ubuntu's
nodejs, none, a newer version, or a pin `apply` cannot install) the step only
reports, as `verify` does. The job `apply-vendor-update` of
`build-lock-vendor-pins.yml` runs it on a GitHub runner set up like a device
made from the image, with no package lists left, over an earlier NodeSource
20.x build (`provenance.json` `vendor_packages.update_path`). This release's
image installs this pin itself.

The image gets the package only: no NodeSource apt source or key is installed
on devices. Node.js 20 reached its end of life on 2026-04-30 and 20.20.2 is its
last release, so that repository brings no updates; the second image should
move to a supported Node.js line. The native Pi Agent keeps its own Node.js
v22.23.4 (next section).

## Platform packages: netavark and aardvark-dns

Added to `platform_packages` on 2026-12-28, at the versions the reference
machine runs. Podman's container networking uses them: podman needs a
container network stack (through `golang-github-containers-common`, which
recommends netavark), and netavark recommends aardvark-dns, which answers the
container names on each network. The platform finding of the fresh-install
record (PR #13: with netavark 1.4.0 a change of the bridge MAC leaves
containers without name answers for 15 to 32 s; fixed in netavark 1.9.0)
holds for exactly these versions.

| Package | Version | Ubuntu archive | sha256 |
| --- | --- | --- | --- |
| netavark | 1.4.0-4 (amd64) | noble universe, `pool/universe/n/netavark/netavark_1.4.0-4_amd64.deb` | `108681d08b9e81122adc95bc102a797bbd2d622c5071f4b51b6cfe67fa258be1` |
| aardvark-dns | 1.4.0-5 (amd64) | noble universe, `pool/universe/a/aardvark-dns/aardvark-dns_1.4.0-5_amd64.deb` | `658b07957bd126eab07c0227b30fb833d9e1c9f70cdb2ca5dc5c53801324d3ed` |

Proof (`provenance.json`, `platform_packages`): the package database of the
reference machine names both versions; nothing was read from its apt
configuration. The size and sha256 are the ones in the archive's
`universe/binary-amd64/Packages.xz` index, whose sha256 is listed in
`dists/noble/InRelease`, which verifies with gpgv against the Ubuntu archive
key `F6ECB3762474EDA9D21B7022871920D1991BC93C`. The downloaded packages have
these sha256; the md5sums list inside each equals the installed list, and
`dpkg --verify` reports no changed file. Launchpad lists no noble-updates or
noble-security build of either package. The workflow
`build-lock-vendor-pins.yml` checks the signature and both index entries again
on a GitHub runner, then runs the platform step's apt commands there.

The release platform step (`woow-release.py platform`) installs every platform
package at its locked version in one `apt-get install` run, together with the
other Ubuntu packages, and holds them with `apt-mark hold`. Pinned in the same
run, apt never installs another candidate of netavark or aardvark-dns first
(a later pinned run could not replace a newer one: `apt-get -y` refuses a
downgrade). `woow-release.py verify` checks every platform package and the
holds.

## Not in this release

- A separate portable Odoo stack (`portable-db`, `portable-odoo`,
  `portable-mcp`) also runs on the reference machine. The generator's `EXCLUDE`
  rule drops it, together with lab and side stacks (names that start with
  `portable-`, `lab1227-`, `ha3-` or `tri-`, names with `test`, `soak` or
  `rollback` as a word, and `immich`). The product's Odoo is the `odoo18` stack
  of Woow_podman_odoo.
- The image is built from this lock on a fresh build machine. Nothing is copied
  from the reference machine, so its units, containers and files that this lock
  does not list are not part of the image.

## Internal only

The woowtechbot image is a private, locally built image that contains the
Google Antigravity runtime. `external_authorizations` lists
`google-antigravity` and `woowtechbot-internal-only`. Images built from this
lock are for internal use only until Google agrees otherwise. Never publish
them or hand them to customers.

## Native Pi Agent (installed 2026-12-27, v0.2.27)

| Part | Version |
| --- | --- |
| pi-coding-agent | 1.11.0 |
| Pi Web | 0.25.0 |
| Omnigent | 0.23.0 |
| Claude Code | 2.1.346 (the v0.2.27 pin is 2.1.296) |
| Codex | 0.177.4 (the v0.2.27 pin is 0.162.1) |
| Antigravity CLI | 1.5.25 |
| Node.js | v22.23.4 (the native installer's own copy; `/usr/bin/node` is the Node.js 20 above) |

The native installer v0.2.27 keeps its default stages, so its `clis` stage
first installs its own pins and `npm ci` then replaces them: the CLIs are
downloaded twice, at the build and at first boot. Running `install.sh` by
itself puts the older pins back; `woow-release.py verify` and
`verify.py dynamic` report that, and `woow-release.py native` restores the
release versions. Skipping the stage would need an explicit stage list, which
would have to repeat the installer's own choice of its optional Antigravity
stage. `verify.py dynamic` compares the CLI versions recorded in the image
with this release's `provenance.json` and fails when they are missing or
differ.

## What the build machine must still supply

- **Brand**: `woowtech` or `apporo`. The default is still open, so the build
  takes the brand as an input:
  `--brand <name> --brand-lock 2026.12.27-rc1-dual-brand.json`.
- Authorized materials for the 21 private images. `materials.json` for this
  release is written when they are exported. woowtechbot's archive is optional:
  without it the build leaves woowtechbot out and the image is not marked
  INTERNAL-ONLY for it; with it the image is INTERNAL-ONLY.
- Tailscale 1.104.5 and RustDesk 1.5.1, each checked against the sha256 above.
- Node.js 20 (nodejs 20.20.2-1nodesource1), checked against the sha256 above.
- Nothing for the host-local edits: the build does not re-apply them (status
  in [Host-local changes](#host-local-changes)).

First boot may use the network (decided 2026-12-27). Examples: the LAN address,
the production Cockpit brand from GitHub, and downloads when the cache is
incomplete.

## Known phase-2 work

Done in phase 2: `woow-release.py` (`RELEASE`) and both brand profiles use this
lock; `odoo-mcp-admin` gets its own checkout at `b17fa3d7e4b4` (the other eight
admins keep `a63ba8574a8d`); after the native installer the build runs `npm ci`
from the committed lockfiles in [native-clis/](native-clis/) (Claude Code
2.1.346, Codex 0.177.4); `remote-tailscale`, `remote-rustdesk` and
`vendor-nodejs` install the versions above after checking size and sha256; the
Pi entrance follows the upstream `deploy.py` modes, and both modes can be
installed; the five build components (woowtechbot, MCP edge, watchdog, Headscale
ngrok, Apporo ingress) are real steps (`woow-release.py components`, build-plan
steps `component-*`; [golden-image.md](../../docs/golden-image.md#build-components)).
Still open:

- `materials.json` for the private images (woowtechbot is installed only when
  the authorized materials include its image, and then marks the image
  INTERNAL-ONLY).
- The source overlays of `woow-release.py` (`patch_first_boot` with the
  Nextcloud backup overlay, `patch_images` on the component sources, the
  Headscale ngrok render) are checked against the commits this lock pins by
  `distribution/tests/test_pinned_sources.py` (`distribution.yml` fetches them
  and makes those tests required); the smoke checks and the components that
  need private images (the MCP products behind the edge, woowtechbot, the Apporo
  tunnel) run for real only on the first build machine.
- RustDesk's display on delivered devices (see above).

## How to re-check

1. On the reference machine, run the generator read-only into a scratch folder:
   `python3 distribution/image/lock-from-host.py --release 2026.12.27-candidate --output <scratch>/lock.json --report <scratch>/gaps.json --facts-out <scratch>/facts.json --online`.
   `images`, `containers`, `platform_packages`, `mcp_provenance`, `os` and
   `native_pi_version` must equal this lock, except `netavark` and
   `aardvark-dns`, which were added by hand (the generator reads the package
   names of the previous lock, 2026.11.15-rc1). Pass the Pi Web digest with
   `--piweb-sha256` if the release asset digest cannot be read. Keep the
   facts file private: it contains host details.
2. For each source in `provenance.json`, compare the deployed files with the
   pinned commit (`git hash-object` of the file against `git ls-tree` at the
   commit, or the templates with placeholders filled).
3. RustDesk and Tailscale: `dpkg-query -W tailscale rustdesk`, download each
   package from its URL in `provenance.json`, check the sha256, compare the
   md5sums list inside the package (`dpkg-deb --ctrl-tarfile`) with
   `/var/lib/dpkg/info/<package>.md5sums`, and run `dpkg --verify <package>`.
   Node.js 20: `dpkg-query -W nodejs`; then run the workflow
   `build-lock-vendor-pins.yml`, which checks the NodeSource signature, the
   index entry and the package against `provenance.json`. netavark and
   aardvark-dns: `dpkg-query -W netavark aardvark-dns`, the md5sums lists and
   `dpkg --verify` as for RustDesk and Tailscale; the same workflow checks the
   Ubuntu archive signature and both index entries.
4. Run `python3 -m unittest discover -s distribution/tests`.
   `test_release_locks.py` checks the shape of every lock, the provenance
   binding (each MCP container under the build of its revision), the brand
   material binding, the remote-access pins, the pending swaps and host-local
   statuses, and that the new files carry no host details and no Environment
   values. With the golden-image tools of PR #11, also set
   `WOOW_HOST_DENYLIST` in your shell (comma-separated names of the reference
   machine; never commit it) to check the new files for those names too.
