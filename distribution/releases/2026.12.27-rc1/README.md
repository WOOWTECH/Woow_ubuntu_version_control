# Release 2026.12.27-rc1: first golden-image lock

[繁體中文](README.zh-TW.md)

This is the release lock for the **first golden image**. It records exactly what
the reference machine ran on 2026-12-27, except one side stack that is left out
on purpose (see [Not in this release](#not-in-this-release)). Rule (decided
2026-12-27): the first image uses the reference machine's versions; newer
upstream versions go into the second image.

- 52 containers, 39 images (21 private, built locally), 18 source repositories,
  native Pi Agent v0.2.27, and the RustDesk and Tailscale versions for remote
  access. Same `schema_version` 1 shape as
  [2026.11.15-rc1](../2026.11.15-rc1/lock.json).
- [lock.json](lock.json): the lock.
- [provenance.json](provenance.json): how each source was proven, host-local
  changes, pending changes, native versions and the remote-access packages
  (machine-readable).
- [../../brand-materials/2026.12.27-rc1-dual-brand.json](../../brand-materials/2026.12.27-rc1-dual-brand.json):
  the Cockpit brand material bound to this lock (both brands).

Status: candidate. `distribution/installer/woow-release.py` still installs
2026.11.15-rc1. Switching the installer to this lock is phase 2 (validation on a
clean machine).

## How each source was proven

Images, containers, platform packages, MCP labels and the Pi Web asset come
unchanged from `distribution/image/lock-from-host.py --online` (read-only).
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
  the release commit; the build must copy those two files or accept the
  difference. The Pi Web gateway program on the reference machine is older
  (2026-11-15) than the one the pinned commit ships.
- **Cockpit Pi Web gateway units**: `woowtech-piweb-gateway.service` (LAN),
  `woowtech-piweb-gateway-vpn.service` (VPN) and
  `woowtech-piweb-gateway-public.service` (public) are what the 2026-11-13..15
  installer (`pi-web-integration/install.sh`, `93c975789041`..`98647b082d37`)
  renders from the `pi-web-integration` templates. They differ from the
  templates only in the filled-in Environment values (not recorded). The pinned
  commit keeps the same templates, but its `deploy.py` calls the LAN and VPN
  units legacy listeners and installs the public gateway or a VPN proxy
  container instead.
- **Woow_podman__mcp_server**: 8 admins run images built from `a63ba8574a8d`,
  `odoo-mcp-admin` runs an image built from `b17fa3d7e4b4`. Both are recorded in
  `mcp_provenance`.

## Pending swaps

- **Nextcloud stays on `19a76095e00f`**: that commit is on `maint/image-v1`
  (the commit just before the PR #13 merge), so it stays reachable. It is also
  the head of open draft PR #7, which targets main. Main is 13 commits past
  their common base, with changes the reference machine does not run. **Never
  swap to a merge of PR #7 into main.**
- **Approved pending change, Nextcloud PR #13**: merged into `maint/image-v1`
  as `284266aa33c1` on 2026-12-27, not yet on the reference machine. Swap to it
  when it is deployed there or when the build applies it. This is the only
  planned Nextcloud swap.
- **EMQX PR #18**: the reference machine runs `937ab4b15fb7` plus the cleanup
  line by hand. PR #18 (merged as `a28604d21cd9`) packages that line on a newer
  main with other package changes. The swap waits for an owner decision.
- Merged while this lock was made: Home Assistant #7, MCP edge #1 and
  watchdog #1. The lock already uses their merge commits.

## Host-local changes

The build must reproduce these or accept the difference:

- EMQX: `ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance`.
- code-server: an extra `WOOW_CONNECTOR_DATA_DIR` environment line; the image
  is referenced by digest (same image ID).
- Cockpit: the two apps-page files above.
- Cockpit Pi Web: the 2026-11-13 LAN and VPN gateway units above (the pinned
  Cockpit treats them as legacy).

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
`remote-tailscale` and `remote-rustdesk`).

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
| Node.js | v22.23.4 |

## What the build machine must still supply

- **Brand**: `woowtech` or `apporo`. The default is still open, so the build
  takes the brand as an input:
  `--brand <name> --brand-lock 2026.12.27-rc1-dual-brand.json`.
- Authorized materials for the 21 private images. `materials.json` for this
  release is written when they are exported.
- Tailscale 1.104.5 and RustDesk 1.5.1, each checked against the sha256 above.
- A decision on each host-local change listed above, including the Pi Web
  gateway units.

First boot may use the network (decided 2026-12-27). Examples: the LAN address,
the production Cockpit brand from GitHub, and downloads when the cache is
incomplete.

## Known phase-2 work

- `woow-release.py` is pinned to 2026.11.15-rc1 (`RELEASE`), and so are the
  brand profiles.
- The MCP step installs all nine admins from one checkout. The unsigned path
  requires each image's revision label to equal that checkout, so
  `odoo-mcp-admin` needs its own checkout at `b17fa3d7e4b4`.
- The native installer at v0.2.27 would install Claude Code 2.1.296 and
  Codex 0.162.1. Keep the reference versions.
- `distribution/image/build-plan.json` steps marked `pending-new-lock`.
  `remote-tailscale` and `remote-rustdesk` must install exactly the versions
  and sha256 above.

## How to re-check

1. On the reference machine, run the generator read-only into a scratch folder:
   `python3 distribution/image/lock-from-host.py --release 2026.12.27-candidate --output <scratch>/lock.json --report <scratch>/gaps.json --facts-out <scratch>/facts.json --online`.
   `images`, `containers`, `platform_packages`, `mcp_provenance`, `os` and
   `native_pi_version` must equal this lock. Pass the Pi Web digest with
   `--piweb-sha256` if the release asset digest cannot be read. Keep the
   facts file private: it contains host details.
2. For each source in `provenance.json`, compare the deployed files with the
   pinned commit (`git hash-object` of the file against `git ls-tree` at the
   commit, or the templates with placeholders filled).
3. RustDesk and Tailscale: `dpkg-query -W tailscale rustdesk`, download each
   package from its URL in `provenance.json`, check the sha256, compare the
   md5sums list inside the package (`dpkg-deb --ctrl-tarfile`) with
   `/var/lib/dpkg/info/<package>.md5sums`, and run `dpkg --verify <package>`.
4. Run `python3 -m unittest discover -s distribution/tests`.
   `test_release_locks.py` checks the shape of every lock, the provenance
   binding, the brand material binding, the remote-access pins, and that the
   new files carry no host details and no Environment values.
