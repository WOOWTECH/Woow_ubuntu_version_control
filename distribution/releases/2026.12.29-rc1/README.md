# Release 2026.12.29-rc1: golden-image lock after the 2026-12-29 update

[繁體中文](README.zh-TW.md)

This is the release lock for the **first golden image**, recorded again after
the reference machine was updated on 2026-12-29. It replaces
[2026.12.27-rc1](../2026.12.27-rc1/README.md) as the release that
`distribution/installer/woow-release.py`, the image build and both brand
profiles use. 2026.12.27-rc1 stays in the repository unchanged.

- 52 containers; 39 images, 21 private (20 built locally, 1 from a private
  registry); 18 source repositories; native Pi Agent v0.2.27; the same
  `schema_version` 1 shape and the same file layout as 2026.12.27-rc1.
- [lock.json](lock.json): the lock.
- [provenance.json](provenance.json): how each source was proven, what the
  generator could not decide and how each gap was closed, the decisions, and
  the unchanged vendor, platform and native pins (machine-readable).
- [native-clis/](native-clis/): the npm files of Claude Code 2.1.346 and
  Codex 0.177.4, byte-identical to 2026.12.27-rc1.
- [../../brand-materials/2026.12.29-rc1-dual-brand.json](../../brand-materials/2026.12.29-rc1-dual-brand.json):
  the Cockpit brand material bound to this lock (both brands).
- The acceptance record: [release-lock-2026-12-29.md](../../docs/acceptance/release-lock-2026-12-29.md).

Status: candidate. It is not validated on a clean machine yet (phase 2 of the
[golden-image guide](../../docs/golden-image.md#phases-and-status)).

## What changed against 2026.12.27-rc1, and why

The rule stays the same: a lock records exactly what the reference machine
runs. On 2026-12-29 the reference machine got three updates (Cockpit add-ons
first, because the new EMQX settings engine needs Cockpit 2026.12.27.1 or
later). The lock follows them, and nothing else:

| Source | 2026.12.27-rc1 | 2026.12.29-rc1 | Why |
| --- | --- | --- | --- |
| Woow_cockpit | `457111554ef10b6ded26b2e901394637082fb87f` (2026.12.12.2) | `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45` (2026.12.28.1) | The reference machine runs Cockpit add-ons 2026.12.28.1 since 2026-12-29. The Apporo parallel entrance was reinstalled from the same commit. |
| Woow_podman_emqx | `937ab4b15fb7d33ce89befa988cde3d1db4741b8` | `6daacec498ca691c5e672c96cfc531ff158d27c0` | Installed on 2026-12-29. It contains the cleanup line of PR #18 itself, so the recorded backport of 2026.12.27-rc1 is retired. |
| Woow_podman_nextcloud | `19a76095e00f80167453856295c0b26b4f38beae` | `6fb1ed6f3edd8e6bbc292071972f47494881289b` | Installed on 2026-12-29. It contains PR #13: the Office gateway no longer serves the Collabora admin console. |

What stays as in 2026.12.27-rc1:

- The other 15 sources keep their commits. Home Assistant keeps
  `b0de2182682763294f1f3cf90165c667c68751cf` (what the reference machine runs;
  decided). Many of these repositories have newer commits, but the reference
  machine does not run them, so they wait for a later lock.
- Every image ID, every container, the platform packages, the MCP labels and
  the Pi Web asset: the generator output is byte-identical to 2026.12.27-rc1
  for all of them. The update recreated five containers (the EMQX broker and
  its entrance, the Nextcloud gateway and office, the Apporo PWA) from the same
  images.
- Node.js 20, Tailscale, RustDesk, the native Pi Agent v0.2.27 and the two CLI
  versions (checked again on 2026-12-29).
- The external authorizations and the internal-only rule for woowtechbot.

Changes that follow from the three moves:

- **EMQX backport retired.** `backports` in `provenance.json` is empty. The
  installer's cleanup-line step leaves a unit that already has the line
  unchanged, so it does nothing for 6daacec498ca.
- **Cockpit apps page hand copy resolved.** In 2026.12.27-rc1 the reference
  machine carried a hand copy of two apps page files; release 2026.12.28.1
  ships exactly those files, so nothing host-local is left for Cockpit.
- **EMQX hand-added cleanup line gone.** The reference machine's broker unit
  is now the one 6daacec498ca renders.
- **Pending swaps done.** `pending_changes` is empty: the planned EMQX and
  Nextcloud swaps of 2026.12.27-rc1 happened, at the later commits the
  reference machine installed.
- **Nextcloud backup overlay rebased.** `overlays/nextcloud-rootless-backup.patch`
  (the reviewed rootless configuration backup of Nextcloud PR #8) is rebased
  onto 6fb1ed6f3edd; only the line numbers of its two hunks changed.
- **Brand material.** A new material lock
  [2026.12.29-rc1-dual-brand.json](../../brand-materials/2026.12.29-rc1-dual-brand.json)
  names Cockpit 6c24bd78f4ab, and both brand profiles use it.

## How the lock was recorded

The repository's own generator ran on the reference machine, read-only, into a
scratch folder outside the repository:
`python3 distribution/image/lock-from-host.py --release 2026.12.29-rc1 --online --previous-lock distribution/releases/2026.12.27-rc1/lock.json --output <scratch>/lock.json --report <scratch>/gaps.json --facts-out <scratch>/facts.json`
(tool at commit `42deff96ddab1fa8b630c432077f15848bc8c9f1`). It only lists and
inspects containers and images, reads git commits of the package checkouts
without locks, reads dpkg versions and files, and asks public GitHub for tags
and the Pi Web digest. It changed nothing and ran without sudo.

Result: 52 containers, 39 images, 12 sources decided, 7 gaps. The gaps and how
each was closed are in `provenance.json` (`generator.gaps`):

- **Cockpit commit.** The generator took `2987656fe0dd` (head of the branch
  `release/2026.12.28.1`), because no checkout on the machine names the
  installed release (the installer ran from a temporary checkout). The release
  was installed from `6c24bd78f4ab`, the merge of PR #60 into main. Both
  commits have the same tree `902bcf94deb8`, so the files are the same. The
  lock names `6c24bd78f4ab`: the installer and the Apporo entrance receipt
  name it, and the brand material lock needs a commit on main. The six
  installed Cockpit files that changed in the update have the git blob ids of
  this commit. The installer's own record is readable by root only and was not
  read.
- **Six sources without a pointer** (Home Assistant, Odoo, code-server,
  woowtechbot, MCP edge, health-check watchdog): their images are unchanged and
  their unit files have not changed since 2026.12.27-rc1, so they keep the
  2026.12.27-rc1 commits and proofs.
- **Two MCP admin builds**: unchanged (`mcp_builds`).

Hermes: the generator read the package pointer, a clean checkout whose HEAD is
`4fb676c932853d44f76bc1ec671dc0c16ac3901a`, and the same commit in the image
label of `hermes-agent`. The unit files were compared with the templates for
2026.12.27-rc1 and have not changed since; they were not compared again.

## Unchanged sections

Remote access (RustDesk and Tailscale), Node.js 20, the platform packages
netavark and aardvark-dns, the native Pi Agent, the excluded side stack and the
internal-only rule are recorded exactly as in 2026.12.27-rc1; the explanations
are in [its README](../2026.12.27-rc1/README.md) and the same entries are in
this release's `provenance.json`.

## Decisions

All decisions of 2026.12.27-rc1 still hold, except the EMQX backport (retired).
Added on 2026-12-29: the release name; Home Assistant keeps b0de2182682;
Nextcloud records the installed 6fb1ed6f3edd, not the later
documentation-only head of `maint/image-v1`; the first-password PAM exception
is accepted; RustDesk on delivered devices uses a shared display (not wired by
the build yet); the quadlet library stays a vendored copy in each repository.
Still open: the default Cockpit brand (both stay supported; the build takes
`--brand`).

## What the build machine must still supply

- **Brand**: `woowtech` or `apporo`:
  `--brand <name> --brand-lock 2026.12.29-rc1-dual-brand.json`.
- Authorized materials for the 21 private images. They are the same images as
  in 2026.12.27-rc1; `materials.json` for this release is written when they are
  exported.
- Tailscale 1.104.5, RustDesk 1.5.1 and Node.js 20.20.2-1nodesource1, each
  checked against the sha256 in `provenance.json`.

## Not covered

- A clean-machine install and an image built on a real N100 from this lock
  (phases 2 to 4).
- The private images and the components that need them (the MCP products
  behind the edge, woowtechbot, the Apporo tunnel): never in public CI.
- What the CI runs cover is listed in the acceptance record.
