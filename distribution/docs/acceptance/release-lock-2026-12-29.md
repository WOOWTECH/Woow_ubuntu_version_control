# Release lock acceptance, 2026-12-29 (release 2026.12.29-rc1)

[繁體中文](release-lock-2026-12-29.zh-TW.md)

The release lock [2026.12.29-rc1](../../releases/2026.12.29-rc1/README.md) records the reference machine
after its update of 2026-12-29 (Cockpit add-ons 2026.12.28.1 with the Apporo parallel entrance, EMQX,
Nextcloud). This record says what was recorded and how, the decision for each component, the gaps and how
each was closed, the CI runs, and what is not covered.

> **Erratum (2026-12-30):** the PAM first-password exception (the local `/etc/pam.d/systemd-user` that
> `build.py` writes until the initial password is changed) was decided on **2026-12-28** on the owner's
> behalf, as recommended (accept the exception), with the owner able to change it; it was then recorded in
> this lock on 2026-12-29. The released `provenance.json` of 2026.12.29-rc1 dates the
> decision itself 2026-12-29; a released lock is not changed, so this line corrects the date here.

## What was recorded and how

- Tool: the repository's own `distribution/image/lock-from-host.py` at commit
  `42deff96ddab1fa8b630c432077f15848bc8c9f1` (main when the work started), run on the reference machine
  as `provenance.json` records it in `generator.tool`:
  `distribution/image/lock-from-host.py --online --previous-lock distribution/releases/2026.12.27-rc1/lock.json`.
  That field keeps only the flags that shape the result; the run also passed the required release name
  (`--release 2026.12.29-rc1`) and `--output`, `--report` and `--facts-out` paths into a scratch folder
  outside the repository. The facts file contains host details and stays on the machine.
- Read-only: before the run its code was read. It runs only `podman ps -a` and `podman image inspect`,
  `git rev-parse`, `git status` (without optional locks), `git remote get-url` and `git tag --points-at`
  in the package checkouts, `dpkg-query`, `ip -j addr show` (to refuse host addresses in its output),
  plain file reads, and with `--online` `git ls-remote` and one GitHub API request to public repositories.
  It writes only the files named by `--output`, `--report` and `--facts-out`. No sudo, no pulls, no unit
  or container was touched.
- Its host-detail check passed (no addresses, host or user names, home paths, e-mails or token-shaped
  values in the lock).
- Also read, read-only: `dpkg-query` for nodejs, tailscale and rustdesk; the native Pi artifact manifest
  and the two CLI versions; the git blob ids of the six Cockpit files the update changed; the change
  times of the unit files (which ones changed since 2026.12.27-rc1 was recorded). Root-only files, for
  example the Cockpit installer record, were not read.

Generator result: 52 containers, 39 images (21 private), 12 sources decided, 7 gaps. Images, containers,
platform packages, MCP labels, OS, native Pi version, the Pi Web asset and the external authorizations
are byte-identical to 2026.12.27-rc1. The committed `lock.json` is the 2026.12.27-rc1 file with the
release name and three source commits changed (the generator sorts sources; the lock keeps the source
order of 2026.12.27-rc1).

## Decision for each component

| Source | Commit in 2026.12.29-rc1 | Decision | Evidence |
| --- | --- | --- | --- |
| Woow_cockpit | `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45` | moves (release 2026.12.28.1) | installed from this commit on 2026-12-29; six changed files byte-identical by git blob id; Apporo entrance receipt names it |
| Woow_podman_emqx | `6daacec498ca691c5e672c96cfc531ff158d27c0` | moves | package pointer (generator); the broker unit is this commit's render |
| Woow_podman_nextcloud | `6fb1ed6f3edd8e6bbc292071972f47494881289b` | moves | clean pinned checkout (generator); gateway and office units and gateway.conf are this commit's render |
| Woow_podman_homeassistant | `b0de2182682763294f1f3cf90165c667c68751cf` | keeps (decided) | same image IDs, unit files unchanged |
| Woow_podman_mcp_edge | `988662a51e66468558e99a7db1b56c87d23cdb0a` | keeps | same image ID, unit file unchanged |
| Woow_native_os_pi_agent | `0dc491446c116898696684cdb551e685ff593a45` | keeps | version tag v0.2.27 (generator) |
| Woow_podman_litellm, n8n, omnigent_package, opendesign, vpn_headscale_package, hermes | as in 2026.12.27-rc1 | keep | package pointer (generator) equals the 2026.12.27-rc1 commit |
| Woow_cloudflare_tunnel_webgui, Woow_podman__mcp_server | as in 2026.12.27-rc1 | keep | image label (generator) |
| Woow_podman_odoo, code_server_package, woowtechbot, hc_watchdog | as in 2026.12.27-rc1 | keep | generator gap; same images, units unchanged (hc_watchdog: the reference machine runs a hand-installed build, see gap 4) |

Hermes was read as: the package pointer names a clean checkout whose HEAD is `4fb676c93285`, and the
`hermes-agent` image label names the same commit. Its unit files were not compared again (unchanged since
2026.12.27-rc1).

## Gaps and how each was closed

1. **Cockpit**: the generator chose `2987656fe0dd` (head of `release/2026.12.28.1`, from the installed
   VERSION), because no checkout on the machine names the installed release. The installer ran from
   `6c24bd78f4ab`, the merge of PR #60 into main; both have tree `902bcf94deb8`. Pinned to `6c24bd78f4ab`
   (installer and receipt name it; the brand material lock needs a main commit). The branch commit is kept
   in `provenance.json` as `same_tree_as`.
2. **Home Assistant, Odoo, code-server, woowtechbot, MCP edge**: no package pointer. Home Assistant,
   code-server and woowtechbot have only working clones of other commits, Odoo has no pinned checkout, and
   MCP edge was hand-installed before its repository existed. Kept at their 2026.12.27-rc1 commits: image
   IDs unchanged and no unit file changed since 2026.12.27-rc1. The health-check watchdog has no package pointer either and the lock also keeps
   its 2026.12.27-rc1 commit, but the reference machine does not run that commit: see gap 4.
3. **Two MCP admin builds**: unchanged (`mcp_builds`, `second_build`).
4. **Health-check watchdog (`Woow_podman_hc_watchdog`)**: the lock names `f232c9fe6d15`, but the reference
   machine does not run that commit. It runs a build installed by hand on 2026-11-16, before the repository
   existed (the user units and the program carry that date). Checked read-only on 2026-12-30: the timer and
   path units are byte-identical to `f232c9fe6d15`; the service unit and the program differ (comments, test
   hooks, and a configurable extra-store list where the hand-installed copy hard-codes one extra store), as
   `provenance.json` already says. Open until the next lock, which resolves it either way: install the
   locked commit on the reference machine with the package's own installer, or record in the lock what
   actually runs there.

Format of the records (the draft's acceptance asked for it): every commit value is a bare 40-character SHA,
with explanations in separate fields (`ref`, `evidence`, `same_tree_as`, `later_on_branch`); a test checks
this. No checkout folder names or other host layout are recorded.

## Changes that follow from the moves

- EMQX backport of 2026.12.27-rc1 retired (`backports` empty); the installer step stays and does nothing
  for a unit that has the line.
- `pending_changes` empty; Cockpit and EMQX host-local changes resolved upstream.
- Nextcloud backup overlay rebased onto `6fb1ed6f3edd` (hunk offsets only); its mutation check now
  names the new base.
- Building an older release: the overlay file is shared by every release, and its `Base:` line now
  names `6fb1ed6f3edd`. Building or installing 2026.12.27-rc1 (Nextcloud `19a76095e00f`) therefore needs
  a checkout of this repository at exactly `42deff96ddab`, the last main commit before 2026.12.29-rc1 was
  merged (some older commits cannot build it either); a newer checkout carries the overlay for 2026.12.29-rc1 only.
- New brand material lock `2026.12.29-rc1-dual-brand.json`; both brand profiles and the installer
  (`RELEASE`) use 2026.12.29-rc1.
- Fresh-install CI follows the new lock; `nextcloud-lock` now requires the Office admin console to be
  refused, because the locked commit contains PR #13.
- Kept on 2026.12.27-rc1 on purpose: the build-lock vendor pin workflow (same vendor, platform and native
  pins) and the update path (its before state).

## CI runs

Tests that already passed at the same pins were not run again.

| Run | What | Result |
| --- | --- | --- |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52523211495> | Reproducible Ubuntu distribution, head `8fc0bd8`: 606 unit tests, the pinned-source tests on the new commits (Nextcloud overlay, patch_first_boot, component steps), both brand plans | passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52523284770> | Fresh install, head `8fc0bd8`, `emqx-lock` (EMQX `6daacec498ca`) and `nextcloud-lock` (Nextcloud `6fb1ed6f3edd`) on clean runners | passed, 2 of 2 (EMQX 16 checks passed; Nextcloud smoke passed and the Office admin console refused) |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52523289633> | Golden image VM end-to-end, head `8fc0bd8`: image build with the Cockpit add-ons at `6c24bd78f4ab` (stage 1) and EMQX at `6daacec498ca` (stage 2), seal, capture, flash, first boot | stage 1 and stage 2 passed (image build, seal, capture, flash, first boot, reboot) |
| same run, job mutation-check | mutation check of the change steps | failed: one stale mutation (M69, the overlay base line still named the old Nextcloud commit); fixed in the next commit |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52532109914> | Golden image VM end-to-end again, head `d72267c` (the M69 fix): harness checks, mutation check, stage 1 and stage 2 | passed: mutation check 146 of 146 mutations killed (M69 killed); stage 1 and stage 2 passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52532096981> | Reproducible Ubuntu distribution, head `d72267c` | passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52540243732> | Reproducible Ubuntu distribution, head `7b03480` (iteration 3, this record only; push) | passed (validate, brand plans woowtech and apporo) |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52540254426> | Reproducible Ubuntu distribution, head `7b03480` (iteration 3, this record only; pull request) | passed (validate, brand plans woowtech and apporo) |

After the merge into main (merge of PR #21 at `7eb2c59`, then PR #20 at `2b2300e`):

| Run | What | Result |
| --- | --- | --- |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542479968> | Golden image VM end-to-end, `7eb2c59`: harness checks, mutation check, stage 1 and stage 2 | passed: mutation check 146 of 146 mutations killed; stage 1 and stage 2 passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542480116> | Reproducible Ubuntu distribution, `7eb2c59` | passed |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542479971> | Build lock vendor pins, `7eb2c59`: platform packages, CLI lockfiles, Node.js 20, vendor update, mutation check | passed (mutation check 146 of 146 killed) |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542480065> | Fresh-install runs, `7eb2c59` | passed; its plan selected no package for this push (empty matrix), so no install ran |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52544940266> | Reproducible Ubuntu distribution, `2b2300e` | passed |

Earlier green runs at the same pins, not repeated: build-lock vendor pins
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52392670296> (Node.js 20,
netavark and aardvark-dns, the CLI lockfiles); fresh install of the unchanged packages
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52304164520> and the runs listed in
[fresh-install-2026-12-27.md](fresh-install-2026-12-27.md); update path
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52304164450>.

## Not covered

- A clean-machine install and a real N100 image from this lock (golden-image phases 2 to 4).
- The private images and the components that need them (MCP products behind the edge, woowtechbot, the
  Apporo tunnel): never in public CI.
- The unclean-shutdown leftover test of the EMQX cleanup line on 6daacec498ca (it ran for the
  2026.12.27-rc1 backport; the line is now the package's own).
- The Cockpit installer record (root-only) and template comparisons of the unchanged sources (not
  repeated).
