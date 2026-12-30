#!/usr/bin/env bash
# Offline host render of the code-server package (read-only). Mirrors scripts/install.sh section 4
# (render_args when the commit has it, ql_render of quadlet/* + systemd/*; the tailscale sidecar only
# when CODE_SERVER_TAILSCALE=yes) on a copy of the env file (it holds no credentials); skips ql_dryrun.
# Works for the lock (e7dbbea) and the target (23b73a3). No podman, no systemctl, no secret reads.
# usage: render-woow-code-server.sh <tree> <outdir>   (outdir must not exist)
set -euo pipefail
REPO=$(cd "$1" && pwd -P); W=$2
[[ ! -e $W ]] || { echo "outdir exists" >&2; exit 2; }
. "$REPO/scripts/lib/quadlet-lib.sh"
ql_dryrun() { return 0; }
mkdir -p "$W/src" "$W/out"; chmod 700 "$W"
envsrc=$W/copy.env; umask 077
grep -E '^(CODE_SERVER_[A-Z_]+|PI_DEFAULT_PROVIDER|PI_DEFAULT_MODEL)=' "${CS_RENDER_ENV:-$HOME/.config/woow-code-server/woow-code-server.env}" > "$envsrc" || true
QL_ENV_MODE_CHECK=0 ql_env_load "$envsrc"
RENDER_ARGS=()
if [[ -f $REPO/scripts/render-args.sh ]]; then . "$REPO/scripts/render-args.sh"; render_args "$envsrc"; fi
cp -p "$REPO"/quadlet/*.container "$REPO"/quadlet/*.volume "$REPO"/systemd/*.service "$REPO"/systemd/*.timer "$W/src/"
if [[ $(ql_env_get CODE_SERVER_TAILSCALE no) == yes ]]; then cp -p "$REPO"/quadlet/optional/* "$W/src/"; fi
ql_render "$W/src" "$envsrc" "$REPO/quadlet/render-vars" "$W/out" "${RENDER_ARGS[@]}"
if [[ $(ql_env_get CODE_SERVER_TAILSCALE no) == yes ]]; then
  mkdir -p "$W/out/config"
  ql_render "$REPO/config/tailscale-serve.json.in" "$envsrc" "$REPO/quadlet/render-vars" - "${RENDER_ARGS[@]}" >"$W/out/config/tailscale-serve.json"
fi
rm -f "$envsrc"
cd "$W/out" && find . -type f | sort | xargs sha256sum
