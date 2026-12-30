# Release lock acceptance, 2026-12-30 (release 2026.12.30-rc1)

[繁體中文](release-lock-2026-12-30.zh-TW.md)

The release lock [2026.12.30-rc1](../../releases/2026.12.30-rc1/README.md) records the reference machine
after wave 1 of 2026-12-30 (Headscale, LiteLLM and n8n upgraded with their packages' upgrade scripts, the
health-check watchdog installed from its package). This record says what was recorded and how, the decision
for each component, the gaps and how each was closed, the CI runs, and what is not covered.

## What was recorded and how

- Tool: the repository's own `distribution/image/lock-from-host.py` at commit
  `c41cf282ab2494d54554a129d9bef1c7bd8c1259` (main when the work started), run on the reference machine
  on 2026-12-30 at 15:12 (+08), right after wave 1, as `provenance.json` records it in `generator.tool`:
  `distribution/image/lock-from-host.py --online --previous-lock distribution/releases/2026.12.29-rc1/lock.json`,
  plus the release name (`--release 2026.12.30-rc1`) and `--output`, `--report` and `--facts-out` paths into a
  scratch folder outside the repository. The facts file contains host details and stays on the machine.
- Read-only: before the run its code was read again. It runs only `podman ps -a` and `podman image inspect`,
  `git rev-parse`, `git status` (without optional locks), `git remote get-url` and `git tag --points-at`
  in the package checkouts, `dpkg-query`, `ip -j addr show` (to refuse host addresses in its output),
  plain file reads, and with `--online` `git ls-remote` and one GitHub API request to public repositories.
  It writes only the files named by `--output`, `--report` and `--facts-out`. No sudo, no pulls, no unit
  or container was touched.
- Its host-detail check passed.
- Also read, read-only: `dpkg-query` for nodejs, tailscale and rustdesk (unchanged); the native Pi artifact
  manifest and the two CLI versions (unchanged); the running image of the `litellm` container
  (`podman ps`, `podman image inspect`); the change times of the unit files (which ones changed since
  2026.12.29-rc1 was recorded); the sha256 of every file the three upgraded packages installed, against the
  expected hashes prepared for wave 1; the watchdog's installed program and units against its commit
  (`cmp`); the Pi Web asset digest through the authenticated GitHub API.

Generator result: 52 containers, 39 images (21 private), 13 sources decided, 7 gaps. Against
2026.12.29-rc1 the generator output differs only in the three moved sources and the litellm image and
container records; images, containers, platform packages, MCP labels, OS, native Pi version and external
authorizations are otherwise identical. The committed `lock.json` is the 2026.12.29-rc1 file with those
changes (the lock keeps the source order of 2026.12.29-rc1); its sha256 is
`79336983e40ca830480358d1ecdbb53370733eb3a0d227de9f96f1bc319d122c`.

## Decision for each component

| Source | Commit in 2026.12.30-rc1 | Decision | Evidence |
| --- | --- | --- | --- |
| Woow_podman_vpn_headscale_package | `de57cc5981714872ed82b4d3c2119d6b32bb9f74` | moves | package pointer and clean pinned checkout (generator); 15 of 15 installed files match the offline render of this commit (htpasswd: unchanged, derived from a secret); same image IDs |
| Woow_podman_litellm | `111dc60f6c5fc38e39710bc0bddec36935867c74` | moves | package pointer and clean pinned checkout (generator); 7 of 7 installed files match the render of this commit; the litellm container runs `a1421c9593f1`, built by the upgrade from this commit; release `package-2026-12-28` is at this commit |
| Woow_podman_n8n | `5ebe1f07fdd72701e9c39d7e02d94695a013a77a` | moves | package pointer and clean pinned checkout (generator); 14 of 14 installed files match the render of this commit; same image IDs |
| Woow_podman_hc_watchdog | `f232c9fe6d15df524cf4c3e938f4fe393cb36f33` | keeps; now what the machine runs | clean pinned checkout (generator); program and service, timer and path units byte-identical (`cmp`), installed 2026-12-30 by the package installer |
| Woow_cockpit | `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45` | keeps | release tag 2026.12.28.1 (generator; tag published 2026-12-30); backup engine VERSION 2026.12.28.1 |
| Woow_podman_emqx, nextcloud, omnigent_package, opendesign, hermes | as in 2026.12.29-rc1 | keep | package pointer or clean pinned checkout (generator) equals the 2026.12.29-rc1 commit |
| Woow_native_os_pi_agent | `0dc491446c116898696684cdb551e685ff593a45` | keeps | version tag v0.2.27 (generator) |
| Woow_cloudflare_tunnel_webgui, Woow_podman__mcp_server | as in 2026.12.29-rc1 | keep | image label (generator) |
| Woow_podman_homeassistant, odoo, code_server_package, woowtechbot, mcp_edge | as in 2026.12.29-rc1 | keep | generator gap; same images, unit files unchanged since 2026.12.29-rc1 |

Every pinned value in `lock.json` and every commit field in `provenance.json` is a bare 40-character SHA;
a test checks this for 2026.12.29-rc1 and 2026.12.30-rc1.

Unit files changed since 2026.12.29-rc1 was recorded (read-only, by change time): `litellm.container` and
`litellm-backup.service`, the seven n8n container units, and `podman-hc-watchdog.service`, all from wave 1.
No other Quadlet or user unit file changed. A legacy Cloudflare web UI unit (not a container and
not part of any lock) was disabled the same day; it does not affect the lock.

## Gaps and how each was closed

1. **Home Assistant, Odoo, code-server, woowtechbot, MCP edge**: no package pointer (as in 2026.12.29-rc1).
   Kept at their 2026.12.29-rc1 commits: image IDs unchanged and no unit file changed since then.
2. **Two MCP admin builds**: unchanged (`mcp_builds`, `second_build`).
3. **Pi Web digest**: the generator's anonymous request to the GitHub API returned no digest this time. The
   digest GitHub publishes for `piweb-0.25.0-linux-x64.tar.gz` of v0.2.27, read with an authenticated
   request, is `7deeedcded8191584122eb9f3c759b986425c94b30cab0a23775b4d02559f264`, the 2026.12.29-rc1 value;
   the lock keeps it.

Closed since 2026.12.29-rc1:

- **Health-check watchdog (gap 4 of the 2026-12-29 record) is resolved.** The reference machine no longer
  runs the build hand-installed on 2026-11-16: wave 1 installed `f232c9fe6d15` with the package's own
  `scripts/install.sh` from a clean checkout named after the commit. The generator now resolves the
  source itself, and the installed program and units are byte-identical to the commit. The list of extra
  image stores is per-device configuration written by the installer and is not part of the lock.
- **Cockpit commit**: the generator no longer takes a branch head; it chooses `6c24bd78f4ab` by the release
  tag `2026.12.28.1`, published at that commit on 2026-12-30.

## Changes that follow from the moves

- One private image replaced: `litellm` runs `localhost/woow-release/litellm:a1421c9593f1`
  (`localhost/woow-litellm:1.104.0-0.3.22-r1`). Materials for this release therefore differ from those of
  2026.12.29-rc1 in that one archive; `materials.json` is still not written (phase 2 blocker, unchanged).
- New brand material lock `2026.12.30-rc1-dual-brand.json` (same Cockpit commit and tree; bound to the new
  lock bytes). The repository has no generator for these files; it was written in the format of
  2026.12.29-rc1 and checked by the installer's own `brand_profile.load_lock` and the lock tests.
- Both brand profiles and the installer (`RELEASE`) use 2026.12.30-rc1; fresh-install CI follows the new
  lock; the golden-image docs, the acceptance checklist row B10 and the feature profile note name it.
- Kept on purpose: the build-lock vendor pin workflow stays on 2026.12.27-rc1 (vendor, platform and native
  pins unchanged), the update path stays on its before state, and the Nextcloud overlay base stays
  `6fb1ed6f3edd` (so a newer checkout still builds 2026.12.29-rc1).
- The PAM first-password exception is dated 2026-12-28 in this provenance (the erratum of the 2026-12-29
  record).

## Releases at the lock pins

Owner rule: every Podman package has a GitHub release at its lock pin. Checked read-only on 2026-12-30:
LiteLLM has `package-2026-12-28` at `111dc60f6c5f` and the watchdog has `package-2026-12-27` at
`f232c9fe6d15`. Headscale `de57cc598171` and n8n `5ebe1f07fdd7` have no release yet; a release script for
them is prepared outside the repository and waits for the owner (no tag or release was created).

## CI runs

Tests that already passed at the same pins are not run again.

| Run | What | Result |
| --- | --- | --- |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52702748906> | Reproducible Ubuntu distribution, head `4f55103` (push): 631 unit tests, among them the pinned-source tests on the new commits (component steps on Headscale `de57cc598171`, the Headscale MCP origin against its settings validator, Nextcloud overlay, patch_first_boot), both brand plans | passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52703216639> | Reproducible Ubuntu distribution, head `4f55103` (pull request) | passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52702768075> | Fresh install, head `4f55103`, manual dispatch with `only=headscale,litellm,n8n`: each package installed at its new commit on a clean runner (LiteLLM and Headscale images built in the job from the same commits) | passed, 3 of 3 (4 of 4 checks each, no problems; n8n in queue mode with the webhook processor) |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52702772479> | Golden image VM end-to-end, head `4f55103`, scope all: harness checks, mutation check, stage 1 and stage 2 (stage 2 builds the image with n8n from the lock and the Headscale ngrok and watchdog components, seals, captures, flashes and boots twice) | passed: mutation check 146 of 146 mutations killed; stage 1 70 pass, 0 fail; stage 2 72 pass, 0 fail (H4 n8n smoke 34 pass, 0 fail on both boots; B12 and H20 watchdog pass; B13 Headscale ngrok gated as required); the rows marked partial or not covered are the CI scope limits, as in 2026.12.29-rc1 |

Earlier green runs at the same pins, not repeated: the packages that did not move keep the fresh-install
results listed in [release-lock-2026-12-29.md](release-lock-2026-12-29.md) and
[fresh-install-2026-12-27.md](fresh-install-2026-12-27.md); build-lock vendor pins
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542479971> (same vendor, platform,
native and CLI pins).

## Not covered

- A clean-machine install and a real N100 image from this lock (golden-image phases 2 to 4).
- The private images and the components that need them (MCP products behind the edge, woowtechbot, the
  Apporo tunnel, the LiteLLM and Headscale images as the reference machine built them): never in public CI.
  CI builds the LiteLLM and Headscale images from the same commits; builds are not byte-reproducible.
- Template comparisons of the unchanged sources (not repeated).
