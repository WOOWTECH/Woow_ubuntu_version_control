#!/usr/bin/env bash
# Offline host render of the n8n package (read-only): sources the package's own
# library and app_render, but replaces ql_dryrun (generator check) by a no-op.
# usage: render-n8n.sh <tree> <outdir>   (outdir must not exist)
set -euo pipefail
REPO=$(cd "$1" && pwd -P); OUT=$2
[[ ! -e $OUT ]] || { echo "outdir exists" >&2; exit 2; }
. "$REPO/scripts/lib/quadlet-lib.sh"
. "$REPO/scripts/app.sh"
ql_dryrun() { return 0; }
QL_ENV_MODE_CHECK=0
ql_env_load "$ENV_FILE"
app_render "$OUT" "$ENV_FILE"
cd "$OUT/out" && find . -type f | sort | xargs sha256sum
