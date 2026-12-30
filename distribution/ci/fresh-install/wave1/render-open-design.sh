#!/usr/bin/env bash
# Offline host render of the OpenDesign package (read-only). Mirrors scripts/install.sh section 4
# (render_args, ql_render, nginx staging incl. the Agent Connect include) on a FILTERED env copy that
# holds only the non-credential keys; skips ql_dryrun (generator check). Works for the lock (ba19a59)
# and the target (2251818). No podman, no systemctl, no secret reads.
# usage: render-open-design.sh <tree> <outdir>   (outdir must not exist)
set -euo pipefail
REPO=$(cd "$1" && pwd -P); W=$2
[[ ! -e $W ]] || { echo "outdir exists" >&2; exit 2; }
. "$REPO/scripts/lib/quadlet-lib.sh"
. "$REPO/scripts/common.sh"
. "$REPO/scripts/od-helpers.sh"
ql_dryrun() { return 0; }
mkdir -p "$W/src" "$W/out/config"; chmod 700 "$W"
envsrc=$W/filtered.env; umask 077
grep -E '^(WOOW_OD_[A-Z_]+|OD_ALLOWED_ORIGINS|OPENDESIGN_PASEO_ORIGIN|OD_BYOK_RUNTIME)=' "${OD_RENDER_ENV:-$HOME/.config/open-design/open-design.env}" > "$envsrc" || true
QL_ENV_MODE_CHECK=0 ql_env_load "$envsrc"
auth=$(ql_env_get WOOW_OD_AUTH basic)
cp -p "$REPO"/quadlet/*.container "$REPO"/quadlet/*.volume "$REPO"/quadlet/*.network "$W/src/"
RENDER_ARGS=()
. "$REPO/scripts/render-args.sh"
render_args "$envsrc"
ql_render "$W/src" "$envsrc" "$REPO/quadlet/render-vars" "$W/out" "${RENDER_ARGS[@]}"
if declare -F od_stage_nginx >/dev/null; then
  od_stage_nginx "$W/out/config" "$auth" "$(ql_env_get WOOW_OD_PASEO off)"
else
  cp -p "$REPO/config/nginx.conf" "$REPO/config/od-export-bridge.js" "$W/out/config/"
  cp -p "$REPO/config/nginx-auth.$auth.conf" "$W/out/config/nginx-auth.conf"
  od_check_paseo "$(ql_env_get WOOW_OD_PASEO off)" "$auth" "$W/out/config/nginx-paseo.conf"
fi
rm -f "$envsrc"
cd "$W/out" && find . -type f | sort | xargs sha256sum
