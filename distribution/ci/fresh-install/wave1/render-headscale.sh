#!/usr/bin/env bash
# Offline host render of the Headscale package (read-only). Mirrors scripts/install.sh section 4
# (render_args, ql_render, hs_render_configs, ngrok-sync.py). Skips ql_dryrun and the entrance
# htpasswd (derived from a podman secret, which this script never reads).
# usage: render-headscale.sh <tree> <outdir>
set -euo pipefail
REPO=$(cd "$1" && pwd -P); WORK=$2
[[ ! -e $WORK ]] || { echo "outdir exists" >&2; exit 2; }
. "$REPO/scripts/lib/quadlet-lib.sh"
. "$REPO/scripts/common.sh"
. "$REPO/scripts/headscale-helpers.sh"
QL_ENV_MODE_CHECK=0
app_env_load
stored_level=$(ql_env_get HEADSCALE_LOG_LEVEL '')
[[ $(hs_log_level "$stored_level") == "$stored_level" ]] || { echo "NOTE: log level would be changed" >&2; QL_ENV[HEADSCALE_LOG_LEVEL]=$(hs_log_level "$stored_level"); }
mkdir -p "$WORK/src" "$WORK/out"
cp -p "$REPO"/quadlet/*.container "$REPO"/quadlet/*.volume "$REPO"/quadlet/*.network "$WORK/src/"
[[ $(ql_env_get HEADSCALE_NGROK_ENABLED false) != true ]] || cp -p "$REPO/quadlet/optional/headscale-ngrok.container" "$WORK/src/"
RENDER_ARGS=()
. "$REPO/scripts/render-args.sh"
render_args "$RENDER_ENV" 2> "$WORK/render-args.stderr"
ql_render "$WORK/src" "$RENDER_ENV" "$REPO/quadlet/render-vars" "$WORK/out" "${RENDER_ARGS[@]}"
hs_render_configs "$RENDER_ENV" "$WORK/out"
install -m 755 "$REPO/scripts/ngrok-sync.py" "$WORK/out/config/ngrok-sync.py"
echo "render_args stderr lines: $(wc -l < "$WORK/render-args.stderr")" >&2
cd "$WORK/out" && find . -type f | sort | xargs sha256sum
