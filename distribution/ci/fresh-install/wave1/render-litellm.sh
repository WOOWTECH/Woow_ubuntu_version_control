#!/usr/bin/env bash
# Offline host render of the LiteLLM package (read-only). Mirrors scripts/install.sh
# sections 2 and 4 (env normalisation, render_args, ql_render, backup.service, render_config)
# on a FILTERED env copy that holds only the non-credential render keys; skips ql_dryrun.
# usage: render-litellm.sh <tree> <outdir> <checkout-path-the-real-run-will-use>
set -euo pipefail
REPO=$(cd "$1" && pwd -P); W=$2; CHECKOUT=$3
[[ ! -e $W ]] || { echo "outdir exists" >&2; exit 2; }
. "$REPO/scripts/lib/quadlet-lib.sh"
. "$REPO/scripts/render-args.sh"
mkdir -p "$W/src" "$W/out/config"; chmod 700 "$W"
envsrc=$W/filtered.env; umask 077
grep -E '^(LITELLM_BIND|LITELLM_PORT|LITELLM_LOG|LITELLM_UI_USERNAME|LITELLM_UI_SESSION_DURATION|LITELLM_SPEND_LOGS_RETENTION|LITELLM_API_DOCS|LITELLM_PASSWORD_BREACH_CHECK)=' "$HOME/.config/litellm/litellm.env" > "$envsrc" || true
setenv() { QL_DRY_RUN=0 ql_env_set "$envsrc" "$1" "$2"; }
old_level=$(sed -n 's/^LITELLM_LOG=//p' "$envsrc" | tail -n 1)
new_level=$(litellm_log_level "$old_level")
if [[ $new_level != "$old_level" ]] || ! grep -q '^LITELLM_LOG=' "$envsrc"; then setenv LITELLM_LOG "$new_level"; echo "NOTE: LITELLM_LOG would be normalised" >&2; fi
grep -q '^LITELLM_UI_USERNAME=' "$envsrc" || { setenv LITELLM_UI_USERNAME admin; echo "NOTE: UI username default added" >&2; }
while IFS= read -r kv; do grep -q "^${kv%%=*}=" "$envsrc" || { setenv "${kv%%=*}" "${kv#*=}"; echo "NOTE: default ${kv%%=*} added" >&2; }; done < <(litellm_setting_defaults)
QL_ENV_MODE_CHECK=0 ql_env_load "$envsrc"
RENDER_ARGS=(); render_args "$envsrc"
cp -p "$REPO"/quadlet/*.container "$REPO"/quadlet/*.volume "$REPO"/quadlet/*.network "$W/src/"
ql_render "$W/src" "$envsrc" "$REPO/quadlet/render-vars" "$W/out" "${RENDER_ARGS[@]}"
cp -p "$REPO/quadlet/litellm-backup.timer" "$W/out/"
printf '[Unit]\nDescription=Backup LiteLLM PostgreSQL\nRequires=litellm-postgres.service\nAfter=litellm-postgres.service\n[Service]\nType=oneshot\nExecStart=%s/scripts/backup.sh --daily\n' "$CHECKOUT" >"$W/out/litellm-backup.service"
render_config "$envsrc" "$W/out/config"
rm -f "$envsrc"
cd "$W/out" && find . -type f | sort | xargs sha256sum
