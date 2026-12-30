#!/usr/bin/env bash
# Offline host render of the Odoo package (read-only). Mirrors scripts/install.sh section 5
# (stage, render_args, ql_render) and odoo_render_conf_secret on a FILTERED env copy that
# holds only WOOW_ODOO_* keys (the env file has no credential keys; app_refuse_env_secrets).
# Skips ql_dryrun, every podman/systemctl call and every secret read: the odoo.conf secret
# is rendered with the fixed placeholders @DBPW@ / @ADMINPW@ (shape only, never a live value).
# usage: render-odoo.sh <tree> <outdir> <checkout-path-the-real-run-will-use>
# (the tenant ExecStartPre line of odoo.container carries the checkout path)
set -euo pipefail
REPO=$(cd "$1" && pwd -P); W=$2; CHECKOUT=${3:?checkout path}
[[ ! -e $W ]] || { echo "outdir exists" >&2; exit 2; }
. "$REPO/scripts/lib/quadlet-lib.sh"
. "$REPO/scripts/common.sh"
. "$REPO/scripts/odoo-helpers.sh"
. "$REPO/scripts/render-args.sh"
mkdir -p "$W/src" "$W/out" "$W/conf"; chmod 700 "$W"
envsrc=$W/filtered.env; umask 077
grep -E '^WOOW_ODOO_[A-Z_]+=' "$HOME/.config/odoo18/odoo18.env" > "$envsrc"
if grep -Eq '^WOOW_ODOO_[A-Z_]*(PASS|PWD|SECRET|TOKEN|KEY)[A-Z_]*=' "$envsrc"; then echo "credential-like key in env; refusing" >&2; rm -f "$envsrc"; exit 3; fi
QL_ENV_MODE_CHECK=0 ql_env_load "$envsrc"
RENDER_ENV=$envsrc
cp -p "$REPO"/quadlet/*.container "$REPO"/quadlet/*.volume "$REPO"/quadlet/*.network "$W/src/"
[[ $(ql_env_get WOOW_ODOO_GATEWAY_ENABLED False) != True ]] || cp -p "$REPO"/quadlet/optional/odoo-gateway.container "$W/src/"
RENDER_ARGS=(); render_args "$envsrc"
unit_repo=$REPO; [[ $REPO != "$HOME/"* ]] || unit_repo="%h/${REPO#"$HOME/"}"
unit_co=$CHECKOUT; [[ $CHECKOUT != "$HOME/"* ]] || unit_co="%h/${CHECKOUT#"$HOME/"}"
for i in "${!RENDER_ARGS[@]}"; do RENDER_ARGS[i]=${RENDER_ARGS[i]//"$unit_repo/scripts/"/"$unit_co/scripts/"}; done
printf '%s\n' "${RENDER_ARGS[@]}" > "$W/render-args.txt"
ql_render "$W/src" "$envsrc" "$REPO/quadlet/render-vars" "$W/out" "${RENDER_ARGS[@]}"
# conf shape: stub the secret reader and the secret writer
app_secret_read() { case $1 in odoo18-postgres-password) echo '@DBPW@';; odoo18-admin-password) echo '@ADMINPW@';; *) return 1;; esac; }
odoo_secret_is_placeholder() { return 0; }
ql_secret_ensure() { [[ $1 == odoo18-odoo-conf ]] && printf '%s\n' "$ODOO_CONF" > "$W/conf/odoo.conf.shape"; QL_SECRET_CHANGED=0; }
odoo_render_conf_secret
rm -f "$envsrc"
cd "$W/out" && find . -type f | sort | xargs sha256sum
