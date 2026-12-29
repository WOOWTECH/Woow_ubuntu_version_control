#!/usr/bin/env bash
# CI only (throwaway runner): the wave-b update runs. Install the commit lock.json records through the
# package's documented install path, leave test data, run the candidate's documented update path from a
# second checkout, then check that the data survived and the candidate is what runs. Sourced by
# run-package.sh (uses its step, spec, env and checkout variables); never run it on a real machine.
#
# Variables from run-package.sh: SRC (candidate checkout), FROM_SRC (locked checkout), LOGS, OUT, HERE,
# PKG, SHA (candidate commit), FROM_SHA (locked commit).

PROBE_STOP=$RUNNER_TEMP/wave-probe.stop # kept out of the artifact
probe_start() { # probe_start <url> <name>: outage windows of <url> while the update runs
  rm -f "$PROBE_STOP"
  python3 -I "$HERE/uptime-probe.py" "$1" "$OUT/downtime-$2.json" "$PROBE_STOP" >"$LOGS/probe-$2.log" 2>&1 &
  PROBE_PID=$!
}
probe_stop() {
  touch "$PROBE_STOP"
  wait "$PROBE_PID"
  cat "$LOGS/probe-$1.log"
}
expect() { # expect <label> <command...>: print PASS/FAIL, return the status
  if "${@:2}"; then echo "PASS $1"; else echo "FAIL $1"; return 1; fi
}
http_ok() { curl -fsS -o /dev/null --max-time 10 "$1"; }
unit_active() { [[ $(systemctl --user is-active "$1") == active ]]; }

# ---- LiteLLM: install.sh --yes, then the candidate's scripts/upgrade.sh (backup, image build, restart)
litellm_seed() {
  podman exec litellm-postgres psql -X -v ON_ERROR_STOP=1 -U litellm -d litellm -c \
    "CREATE TABLE wave_marker (v text); INSERT INTO wave_marker VALUES ('kept-$FROM_SHA');" &&
    podman exec litellm-postgres psql -X -Atc "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'" -U litellm -d litellm \
      >"$OUT/litellm-tables-before.txt" &&
    podman inspect --format '{{.ImageName}} {{.Image}}' litellm >"$OUT/litellm-image-before.txt"
}
litellm_verify() {
  local fail=0 tables
  expect 'marker row kept' bash -c "podman exec litellm-postgres psql -X -Atc 'SELECT v FROM wave_marker' -U litellm -d litellm | grep -qx 'kept-$FROM_SHA'" || fail=1
  tables=$(podman exec litellm-postgres psql -X -Atc "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'" -U litellm -d litellm)
  echo "public tables before $(cat "$OUT/litellm-tables-before.txt") after $tables"
  expect 'no table lost' test "$tables" -ge "$(cat "$OUT/litellm-tables-before.txt")" || fail=1
  podman inspect --format '{{.ImageName}} {{.Image}}' litellm | tee "$OUT/litellm-image-after.txt"
  expect 'litellm runs the -r1 image' bash -c "podman inspect --format '{{.ImageName}}' litellm | grep -q ':1.104.0-0.3.22-r1\$'" || fail=1
  expect 'image changed' bash -c "! cmp -s '$OUT/litellm-image-before.txt' '$OUT/litellm-image-after.txt'" || fail=1
  expect 'litellm.service active' unit_active litellm.service || fail=1
  expect 'litellm-postgres.service active' unit_active litellm-postgres.service || fail=1
  expect 'liveliness answers' http_ok http://127.0.0.1:4000/health/liveliness || fail=1
  return "$fail"
}
recipe_upgrade-litellm() {
  step install-from yes bash "$FROM_SRC/scripts/install.sh" --yes || return
  step seed-data yes litellm_seed || return
  probe_start http://127.0.0.1:4000/health/liveliness litellm
  step upgrade yes bash "$SRC/scripts/upgrade.sh"
  local rc=$?
  probe_stop litellm
  ((rc == 0)) || return
  step verify-data yes litellm_verify
}

# ---- Odoo (generic mode, public images): install.sh as the fresh-install entry, then scripts/upgrade.sh
odoo_seed() {
  podman exec odoo18-db psql -X -v ON_ERROR_STOP=1 -U odoo -d postgres -c \
    "CREATE TABLE wave_marker (v text); INSERT INTO wave_marker VALUES ('kept-$FROM_SHA');" &&
    podman exec odoo18-web sh -c "echo kept-$FROM_SHA > /var/lib/odoo/wave-marker" &&
    podman inspect --format '{{.Image}}' odoo18-web odoo18-db >"$OUT/odoo-images-before.txt"
}
odoo_verify() {
  local fail=0
  expect 'marker row kept' bash -c "podman exec odoo18-db psql -X -Atc 'SELECT v FROM wave_marker' -U odoo -d postgres | grep -qx 'kept-$FROM_SHA'" || fail=1
  expect 'web data volume kept' bash -c "podman exec odoo18-web cat /var/lib/odoo/wave-marker | grep -qx 'kept-$FROM_SHA'" || fail=1
  podman inspect --format '{{.Image}}' odoo18-web odoo18-db >"$OUT/odoo-images-after.txt"
  expect 'same Odoo and database images' cmp -s "$OUT/odoo-images-before.txt" "$OUT/odoo-images-after.txt" || fail=1
  expect 'container time zone set (TZ=UTC default)' bash -c "podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' odoo18-web | grep -qx 'TZ=UTC'" || fail=1
  expect 'public add-ons mounted (not empty)' bash -c "podman exec odoo18-web ls /opt/woow/public-addons | grep -q ." || fail=1
  for u in odoo-db.service odoo.service odoo-gateway.service; do expect "$u active" unit_active "$u" || fail=1; done
  expect 'Odoo health' http_ok http://127.0.0.1:18069/web/health || fail=1
  expect 'gateway health' http_ok http://127.0.0.1:18080/nginx-health || fail=1
  return "$fail"
}
recipe_upgrade-odoo() {
  step install-from yes bash "$FROM_SRC/scripts/install.sh" --accept-defaults --set WOOW_ODOO_GATEWAY_ENABLED=True || return
  step seed-data yes odoo_seed || return
  probe_start http://127.0.0.1:18069/web/health odoo
  step upgrade yes bash "$SRC/scripts/upgrade.sh"
  local rc=$?
  probe_stop odoo
  ((rc == 0)) || return
  step verify-data yes odoo_verify
}

# ---- Cloudflare tunnel GUI: install.sh twice (first run writes the env file), then scripts/upgrade.sh
cf_seed() {
  podman exec woow-cf-tunnel sh -c "echo kept-$FROM_SHA > /data/wave-marker" &&
    podman inspect --format '{{.ImageName}}' woow-cf-tunnel >"$OUT/cf-image-before.txt"
}
cf_verify() {
  local fail=0 want
  want=$(cat "$SRC/VERSION")-${SHA:0:12}
  expect 'data volume kept' bash -c "podman exec woow-cf-tunnel cat /data/wave-marker | grep -qx 'kept-$FROM_SHA'" || fail=1
  podman inspect --format '{{.ImageName}}' woow-cf-tunnel | tee "$OUT/cf-image-after.txt"
  expect "runs localhost/woow-cf-tunnel:$want" bash -c "podman inspect --format '{{.ImageName}}' woow-cf-tunnel | grep -q ':$want\$'" || fail=1
  expect 'CF_LOGLEVEL rendered (info)' bash -c "podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' woow-cf-tunnel | grep -qx 'CF_LOGLEVEL=info'" || fail=1
  expect 'woow-cf-tunnel.service active' unit_active woow-cf-tunnel.service || fail=1
  expect 'GUI answers' http_ok http://127.0.0.1:18000/ || fail=1
  return "$fail"
}
recipe_upgrade-cf-tunnel() {
  step install-from-first-run yes bash "$FROM_SRC/scripts/install.sh" || return
  step install-from yes bash "$FROM_SRC/scripts/install.sh" || return
  step seed-data yes cf_seed || return
  probe_start http://127.0.0.1:18000/ cf-tunnel
  step upgrade yes bash "$SRC/scripts/upgrade.sh" --soak 60
  local rc=$?
  probe_stop cf-tunnel
  step upgrade-status no bash "$SRC/scripts/upgrade.sh" status
  ((rc == 0)) || return
  step verify-data yes cf_verify
}

# ---- podman-hc-watchdog: install.sh of the locked commit, then install.sh of the candidate (its update path)
hcw_verify() {
  local fail=0
  expect 'installed watchdog is the candidate' cmp -s "$SRC/bin/podman-hc-watchdog" "$HOME/.local/bin/podman-hc-watchdog" || fail=1
  expect 'a backup of the replaced file exists' bash -c "ls '$HOME'/.local/state/podman-hc-watchdog/backup/*/podman-hc-watchdog >/dev/null" || fail=1
  for u in podman-hc-watchdog.timer podman-hc-watchdog.path; do expect "$u active" unit_active "$u" || fail=1; done
  expect 'one watchdog run succeeds' systemctl --user start podman-hc-watchdog.service || fail=1
  expect 'no failed user unit' bash -c "[[ -z \$(systemctl --user list-units --state=failed --no-legend --plain) ]]" || fail=1
  return "$fail"
}
recipe_upgrade-hc-watchdog() {
  step workload-container yes bash "$HERE/workload-container.sh" || return
  step install-from yes bash "$FROM_SRC/scripts/install.sh" || return
  step upgrade yes bash "$SRC/scripts/install.sh" || return
  step verify-data yes hcw_verify || return
  step heal-test yes bash "$HERE/watchdog-heal-test.sh"
}

# ---- MCP admin (litellm, the one the reference machine runs alone): images of the locked commit, install,
# test data in the admin's volume, images of the candidate, then manage.sh <product> upgrade
mcp_volume_dest() { # the first named volume's mount point in the admin container
  podman inspect --format '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Destination}}{{end}}{{end}}' "$1" | head -n 1
}
mcp_seed() {
  local c=$1 dest
  dest=$(mcp_volume_dest "$c") && [[ -n $dest ]] || { echo "no volume in $c"; return 1; }
  echo "$dest" >"$OUT/mcp-volume.txt"
  podman exec "$c" sh -c "echo kept-$FROM_SHA > '$dest/wave-marker'" &&
    podman inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$c" | tee "$OUT/mcp-revision-before.txt"
}
mcp_verify() {
  local c=$1 port=$2 fail=0 dest
  dest=$(cat "$OUT/mcp-volume.txt")
  expect 'admin volume kept' bash -c "podman exec '$c' cat '$dest/wave-marker' | grep -qx 'kept-$FROM_SHA'" || fail=1
  podman inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$c" | tee "$OUT/mcp-revision-after.txt"
  expect 'admin runs the candidate build' bash -c "podman inspect --format '{{index .Config.Labels \"org.opencontainers.image.revision\"}}' '$c' | grep -qx '$SHA'" || fail=1
  expect "$c.service active" unit_active "$c.service" || fail=1
  expect 'healthz' http_ok "http://127.0.0.1:$port/healthz" || fail=1
  return "$fail"
}
recipe_upgrade-mcp() {
  local product port
  read -r product port < <(spec products | python3 -I -c 'import json, sys; p = json.load(sys.stdin)[0]; print(p[0], p[1])')
  step build-images-from yes bash "$FROM_SRC/products/deploy/build-release-images.sh" "$product" || return
  step install-from yes bash "$FROM_SRC/products/deploy/manage.sh" "$product" install --skip-release-signature --port "$port" || return
  step seed-data yes mcp_seed "$product-mcp-admin" || return
  step build-images yes bash "$SRC/products/deploy/build-release-images.sh" "$product" || return
  probe_start "http://127.0.0.1:$port/healthz" "mcp-$product"
  step upgrade yes bash "$SRC/products/deploy/manage.sh" "$product" upgrade --skip-release-signature
  local rc=$?
  probe_stop "mcp-$product"
  ((rc == 0)) || return
  step verify-data yes mcp_verify "$product-mcp-admin" "$port"
}
