# Release 2026.12.30-rc1: golden-image lock after wave 1 of 2026-12-30

[繁體中文](README.zh-TW.md)

This is the release lock for the **first golden image**, recorded again after
wave 1 of the reference machine's updates on 2026-12-30. It replaces
[2026.12.29-rc1](../2026.12.29-rc1/README.md) as the release that
`distribution/installer/woow-release.py`, the image build and both brand
profiles use. 2026.12.29-rc1 and the older locks stay in the repository
unchanged.

- 52 containers; 39 images, 21 private (20 built locally, 1 from a private
  registry); 18 source repositories; native Pi Agent v0.2.27; the same
  `schema_version` 1 shape and the same file layout as 2026.12.29-rc1.
- [lock.json](lock.json): the lock.
- [provenance.json](provenance.json): how each source was proven, what the
  generator could not decide and how each gap was closed, the decisions, and
  the unchanged vendor, platform and native pins (machine-readable).
- [native-clis/](native-clis/): the npm files of Claude Code 2.1.346 and
  Codex 0.177.4, byte-identical to 2026.12.29-rc1.
- [../../brand-materials/2026.12.30-rc1-dual-brand.json](../../brand-materials/2026.12.30-rc1-dual-brand.json):
  the Cockpit brand material bound to this lock (both brands; the same Cockpit
  commit as 2026.12.29-rc1).
- The acceptance record: [release-lock-2026-12-30.md](../../docs/acceptance/release-lock-2026-12-30.md).

Status: candidate. It is not validated on a clean machine yet (phase 2 of the
[golden-image guide](../../docs/golden-image.md#phases-and-status)).

## What changed against 2026.12.29-rc1, and why

The rule stays the same: a lock records exactly what the reference machine
runs. On 2026-12-30 the reference machine got wave 1 (Headscale, then LiteLLM,
then n8n, each with its package's own upgrade script; then the health-check
watchdog from its package). The lock follows it, and nothing else:

| Source | 2026.12.29-rc1 | 2026.12.30-rc1 | Why |
| --- | --- | --- | --- |
| Woow_podman_vpn_headscale_package | `f580cf123a0fdbb56ca7b80c8e24ee3d9b086255` | `de57cc5981714872ed82b4d3c2119d6b32bb9f74` | Upgraded on 2026-12-30. Settings engine 2.0.8 and the domain rules shared with HA and PaaS (PRs #18 and #19). On this machine it renders the same files as before; image IDs unchanged. |
| Woow_podman_litellm | `a8e6d748b2aec0edab33f49190b7dac9e0b951c6` (package-2026-12-25.2) | `111dc60f6c5fc38e39710bc0bddec36935867c74` (package-2026-12-28, 1.104.0-0.3.22-r1) | Upgraded on 2026-12-30. The upgrade built `localhost/woow-litellm:1.104.0-0.3.22-r1` (image ID `a1421c9593f1`), which hides internal host names in error messages (PR #20); settings engine 2.0.8 (PR #18). |
| Woow_podman_n8n | `0c8ac412d0aafeb4a161723ccb03a680b8f936fe` | `5ebe1f07fdd72701e9c39d7e02d94695a013a77a` | Upgraded on 2026-12-30. Health checks that wait for a slow start, clean stops and reboots (PR #16); settings engine 2.0.8 (PR #15). Image IDs unchanged. |

One image changes with them: the `litellm` container runs
`localhost/woow-release/litellm:a1421c9593f1` (private, built locally from
the LiteLLM package at its new commit, like the image it replaces) instead of
`0ca4e364016e`. The lock records it the way 2026.12.29-rc1 records private
images: image ID, manifest digest, size, archive format and the
`localhost/woow-release/...` deployment reference; the generator output for it
is used as it is.

**The health-check watchdog gap of 2026.12.29-rc1 is closed.**
`Woow_podman_hc_watchdog` keeps `f232c9fe6d15df524cf4c3e938f4fe393cb36f33`,
and the reference machine now runs exactly that commit: wave 1 installed it
with the package's own installer, replacing the build hand-installed on
2026-11-16. The installed program and its service, timer and path units are
byte-identical to the commit.

What stays as in 2026.12.29-rc1:

- The other 15 sources keep their commits (Home Assistant keeps
  `b0de2182682763294f1f3cf90165c667c68751cf`, decided). Many of these
  repositories have newer commits, but the reference machine does not run them,
  so they wait for a later lock.
- The other 38 images, the other 51 containers, the platform packages, the MCP
  labels and the Pi Web asset: the generator output equals 2026.12.29-rc1 for
  all of them.
- Node.js 20, Tailscale, RustDesk, the native Pi Agent v0.2.27 and the two CLI
  versions (checked again on 2026-12-30).
- The external authorizations and the internal-only rule for woowtechbot.
- The Nextcloud backup overlay (its base stays `6fb1ed6f3edd`), so this
  checkout can still build 2026.12.29-rc1 as well.
- `backports` and `pending_changes` stay empty.

## How the lock was recorded

The repository's own generator ran on the reference machine, read-only, into a
scratch folder outside the repository:
`python3 distribution/image/lock-from-host.py --release 2026.12.30-rc1 --online --previous-lock distribution/releases/2026.12.29-rc1/lock.json --output <scratch>/lock.json --report <scratch>/gaps.json --facts-out <scratch>/facts.json`
(tool at commit `c41cf282ab2494d54554a129d9bef1c7bd8c1259`). It only lists and
inspects containers and images, reads git commits of the package checkouts
without locks, reads dpkg versions and files, and asks public GitHub for tags
and the Pi Web digest. It changed nothing and ran without sudo.

Result: 52 containers, 39 images, 13 sources decided, 7 gaps. The committed
`lock.json` is the 2026.12.29-rc1 file with the release name, three source
commits and the litellm image and container records changed (the lock keeps
the source order of 2026.12.29-rc1). The gaps and how each was closed are in
`provenance.json` (`generator.gaps`):

- **Five sources without a pointer** (Home Assistant, Odoo, code-server,
  woowtechbot, MCP edge): their images are unchanged and their unit files have
  not changed since 2026.12.29-rc1, so they keep the 2026.12.29-rc1 commits and
  proofs.
- **Two MCP admin builds**: unchanged (`mcp_builds`).
- **Pi Web digest**: the generator's anonymous GitHub request returned no
  digest; the digest GitHub publishes for the asset, read with an
  authenticated request, equals the 2026.12.29-rc1 value.

Closed since 2026.12.29-rc1 (`generator.closed_since_previous`): the Cockpit
commit (the generator now chooses `6c24bd78f4ab` itself, by the release tag
2026.12.28.1 published at that commit on 2026-12-30) and the health-check
watchdog (resolved from its clean pinned checkout; see above).

The three moved packages were checked against what their new commits render:
every unit and configuration file each package installed equals the offline
render of the package's own render code at the new commit with this device's
settings (sha256 compared after the upgrade; Headscale 15 files, LiteLLM 7,
n8n 14).

## Unchanged sections

Remote access (RustDesk and Tailscale), Node.js 20, the platform packages
netavark and aardvark-dns, the native Pi Agent, the excluded side stack and the
internal-only rule are recorded exactly as in 2026.12.29-rc1; the explanations
are in [the README of 2026.12.27-rc1](../2026.12.27-rc1/README.md) and the same
entries are in this release's `provenance.json`.

## Decisions

All decisions of 2026.12.29-rc1 still hold. Added on 2026-12-30: the release
name; Headscale, LiteLLM and n8n move to the commits wave 1 installed; the
health-check watchdog keeps its commit, which the reference machine now runs.
Corrected: the PAM first-password exception was decided on 2026-12-28 (the
2026.12.29-rc1 provenance dates it 2026-12-29). Still open: the default
Cockpit brand (both stay supported; the build takes `--brand`).

## What the build machine must still supply

- **Brand**: `woowtech` or `apporo`:
  `--brand <name> --brand-lock 2026.12.30-rc1-dual-brand.json`.
- Authorized materials for the 21 private images. They are the images of
  2026.12.29-rc1 except LiteLLM (`a1421c9593f1`); `materials.json` for this
  release is written when they are exported.
- Tailscale 1.104.5, RustDesk 1.5.1 and Node.js 20.20.2-1nodesource1, each
  checked against the sha256 in `provenance.json`.

## Not covered

- A clean-machine install and an image built on a real N100 from this lock
  (phases 2 to 4).
- The private images and the components that need them (the MCP products
  behind the edge, woowtechbot, the Apporo tunnel): never in public CI.
- What the CI runs cover is listed in the acceptance record.
