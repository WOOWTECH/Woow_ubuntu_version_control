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

# ---- Odoo in TENANT-CLOUD mode (the mode the reference machine runs), public stand-in images ----------
# The env file is the repository's tenant-cloud profile with the two image lines emptied (so the package's
# own digest-pinned public Odoo 18 and pgvector images stand in for the private PaaS images), database
# odoo, a throwaway admin login. The locked commit cannot finish a FRESH tenant install by itself (its
# bootstrap never marks the new database for adoption, so its own image gate refuses it); the documented
# gate option --adopt-fresh is run once in between, then the locked install.sh again. After that the host
# state matches a long-running tenant host: gate marker = running image, database manager closed,
# dbfilter ^odoo$, gateway on. Then data, then the candidate's upgrade.sh from a second checkout path.
QDIR=$HOME/.config/containers/systemd
ODOO_TENANT_UNITS='odoo.container odoo-db.container odoo-db-data.volume odoo-gateway.container odoo-web-data.volume odoo.network'
odoo_tenant_env() {
  mkdir -p "$HOME/.config/odoo18" && chmod 700 "$HOME/.config/odoo18" &&
    (umask 077 && cp "$FROM_SRC/config/profiles/tenant-cloud.profile" "$HOME/.config/odoo18/odoo18.env") &&
    env_set "$HOME/.config/odoo18/odoo18.env" WOOW_ODOO_IMAGE '' &&
    env_set "$HOME/.config/odoo18/odoo18.env" WOOW_ODOO_DB_IMAGE '' &&
    env_set "$HOME/.config/odoo18/odoo18.env" WOOW_ODOO_DEFAULT_DB odoo &&
    env_set "$HOME/.config/odoo18/odoo18.env" WOOW_ODOO_ADMIN_LOGIN ci-admin@example.invalid &&
    grep -E '^WOOW_ODOO_(TENANT_CLOUD|LIST_DB|DB_FILTER|DEFAULT_DB|GATEWAY_ENABLED|IMAGE|DB_IMAGE)=' "$HOME/.config/odoo18/odoo18.env"
}
odoo_tenant_adopt() {
  local img
  img=$(sed -n 's/^ODOO_IMAGE=//p' "$FROM_SRC/scripts/common.sh")
  bash "$FROM_SRC/scripts/upgrade-gate.sh" --image "$img" --adopt-fresh
}
odoo_tenant_units_sha() { (cd "$QDIR" && sha256sum $ODOO_TENANT_UNITS); }
odoo_tenant_render_check() { # <tree> <label>: offline render (odoo-render.sh) must equal the installed units
  local w=$RUNNER_TEMP/odoo-render-$2
  bash "$HERE/odoo-render.sh" "$1" "$w" "$1" >"$OUT/odoo-render-$2.sha256" || return 1
  awk -v d="$QDIR" '{print $1"  "d"/"substr($2,3)}' "$OUT/odoo-render-$2.sha256" | sha256sum -c - || return 1
  grep -E '^(addons_path|log_level|list_db|dbfilter|db_name) ' "$w/conf/odoo.conf.shape" | tee "$OUT/odoo-conf-shape-$2.txt"
}
odoo_tenant_seed() {
  podman exec -i odoo18-web odoo shell -c /etc/odoo/odoo.conf -d odoo --no-http --log-level=warn <<PY | tee "$OUT/odoo-seed.txt"
partners = env['res.partner'].create([{'name': 'wave-partner-%03d' % i, 'comment': 'kept-$FROM_SHA'} for i in range(200)])
att = env['ir.attachment'].create({'name': 'wave.txt', 'raw': b'kept-$FROM_SHA\n' * 2000, 'res_model': 'res.partner', 'res_id': partners[0].id})
env.cr.commit()
print('SEED partners=%d attachment=%s store=%s' % (len(partners), att.checksum, att.store_fname))
PY
  grep -q '^SEED partners=200 ' "$OUT/odoo-seed.txt" &&
    podman inspect --format '{{.Image}}' odoo18-web odoo18-db >"$OUT/odoo-images-before.txt" &&
    podman exec odoo18-db psql -X -U odoo -d odoo -Atqc "SELECT value FROM ir_config_parameter WHERE key='woow_paas_platform.upgrade_done'" | tee "$OUT/odoo-gate-marker-before.txt" &&
    odoo_tenant_units_sha | tee "$OUT/odoo-units-before.sha256"
}
odoo_tenant_verify() {
  local fail=0 store sum
  read -r _ _ sum store < <(sed -n 's/^SEED partners=\([0-9]*\) attachment=\([0-9a-f]*\) store=\(.*\)$/x \1 \2 \3/p' "$OUT/odoo-seed.txt")
  expect '200 partners kept' bash -c "[[ \$(podman exec odoo18-db psql -X -U odoo -d odoo -Atqc \"SELECT count(*) FROM res_partner WHERE name LIKE 'wave-partner-%' AND comment LIKE '%kept-$FROM_SHA%'\") == 200 ]]" || fail=1
  expect 'attachment row kept' bash -c "[[ \$(podman exec odoo18-db psql -X -U odoo -d odoo -Atqc \"SELECT count(*) FROM ir_attachment WHERE checksum = '$sum'\") -ge 1 ]]" || fail=1
  expect 'attachment file in the filestore' podman exec odoo18-web test -s "/var/lib/odoo/filestore/odoo/$store" || fail=1
  podman inspect --format '{{.Image}}' odoo18-web odoo18-db >"$OUT/odoo-images-after.txt"
  expect 'same Odoo and database images' cmp -s "$OUT/odoo-images-before.txt" "$OUT/odoo-images-after.txt" || fail=1
  podman exec odoo18-db psql -X -U odoo -d odoo -Atqc "SELECT value FROM ir_config_parameter WHERE key='woow_paas_platform.upgrade_done'" >"$OUT/odoo-gate-marker-after.txt"
  expect 'gate marker unchanged' cmp -s "$OUT/odoo-gate-marker-before.txt" "$OUT/odoo-gate-marker-after.txt" || fail=1
  expect 'container time zone TZ=UTC' bash -c "podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' odoo18-web | grep -qx 'TZ=UTC'" || fail=1
  expect 'no public add-ons mount in tenant mode' bash -c "! podman inspect --format '{{range .Mounts}}{{println .Destination}}{{end}}' odoo18-web | grep -qx /opt/woow/public-addons" || fail=1
  odoo_tenant_units_sha >"$OUT/odoo-units-after.sha256"
  diff "$OUT/odoo-units-before.sha256" "$OUT/odoo-units-after.sha256" | sed -n 's/^> [0-9a-f]*  //p' | sort >"$OUT/odoo-units-changed.txt"
  cat "$OUT/odoo-units-changed.txt"
  expect 'exactly odoo.container changed' bash -c "[[ \$(paste -sd' ' '$OUT/odoo-units-changed.txt') == odoo.container ]]" || fail=1
  expect 'ExecStartPre points at the new checkout' grep -q "^ExecStartPre=.*$(basename "$SRC")/scripts/upgrade-gate.sh " "$QDIR/odoo.container" || fail=1
  expect 'package-dir = new checkout' bash -c "[[ \$(cat '$HOME/.config/odoo18/package-dir') == '$SRC' ]]" || fail=1
  expect 'placeholder secret odoo18-smtp-password created' podman secret exists odoo18-smtp-password || fail=1
  expect 'database manager still closed (list_db False, dbfilter ^odoo$ in env)' bash -c "grep -qxF 'WOOW_ODOO_LIST_DB=False' '$HOME/.config/odoo18/odoo18.env' && grep -qxF 'WOOW_ODOO_DB_FILTER=^odoo\$' '$HOME/.config/odoo18/odoo18.env'" || fail=1
  expect 'no pending restart left' bash -c "[[ ! -s '$HOME/.local/state/woow-quadlet/odoo18/pending-restart' ]]" || fail=1
  for u in odoo-db.service odoo.service odoo-gateway.service; do expect "$u active" unit_active "$u" || fail=1; done
  expect 'Odoo health' http_ok http://127.0.0.1:18069/web/health || fail=1
  expect 'gateway health' http_ok http://127.0.0.1:18080/nginx-health || fail=1
  expect 'login page through the gateway (settles within 90 s)' odoo_tenant_gateway_settle after-upgrade || fail=1
  ls -l "$HOME/.local/share/woow-backups/odoo18/" | tee "$OUT/odoo-backups.txt"
  du -sb "$HOME/.local/share/woow-backups/odoo18" | tee -a "$OUT/odoo-backups.txt"
  return "$fail"
}
odoo_tenant_gateway_settle() { # <label>: poll /web/login through the gateway every 0.5 s (max 90 s) until
  # 6 answers in a row are the login page; the status sequence goes to odoo-gateway-settle-<label>.json
  python3 -I - "$OUT/odoo-gateway-settle-$1.json" <<'PY'
import json, sys, time, urllib.request, urllib.error
seq, ok_run, t0 = [], 0, time.time()
while time.time() - t0 < 90 and ok_run < 6:
    try:
        with urllib.request.urlopen('http://127.0.0.1:18080/web/login', timeout=5) as r:
            code, body = r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        code, body = e.code, ''
    except Exception:
        code, body = 0, ''
    good = code == 200 and 'name="password"' in body
    ok_run = ok_run + 1 if good else 0
    seq.append([round(time.time() - t0, 1), code])
    time.sleep(0.5)
bad = [s for s in seq if s[1] != 200]
res = {'settled': ok_run >= 6, 'seconds': round(time.time() - t0, 1), 'non_200': bad[:40], 'samples': len(seq)}
json.dump(res, open(sys.argv[1], 'w'), indent=1)
print(json.dumps(res)[:400])
sys.exit(0 if res['settled'] else 1)
PY
  podman exec odoo18-gateway nslookup odoo18-web 2>&1 | tail -n 4 || true
  podman inspect --format '{{.Name}} {{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' odoo18-web
}
odoo_tenant_wayback() { # the lead-only way back A: install.sh of the locked checkout, drop package-dir
  bash "$FROM_SRC/scripts/install.sh" && rm -f "$HOME/.config/odoo18/package-dir"
}
odoo_tenant_wayback_verify() {
  local fail=0
  odoo_tenant_units_sha >"$OUT/odoo-units-wayback.sha256"
  expect 'units back to the lock state' cmp -s "$OUT/odoo-units-before.sha256" "$OUT/odoo-units-wayback.sha256" || fail=1
  expect '200 partners still there' bash -c "[[ \$(podman exec odoo18-db psql -X -U odoo -d odoo -Atqc \"SELECT count(*) FROM res_partner WHERE name LIKE 'wave-partner-%'\") == 200 ]]" || fail=1
  expect 'gate marker unchanged' bash -c "podman exec odoo18-db psql -X -U odoo -d odoo -Atqc \"SELECT value FROM ir_config_parameter WHERE key='woow_paas_platform.upgrade_done'\" | cmp -s - '$OUT/odoo-gate-marker-before.txt'" || fail=1
  for u in odoo-db.service odoo.service odoo-gateway.service; do expect "$u active" unit_active "$u" || fail=1; done
  expect 'Odoo health' http_ok http://127.0.0.1:18069/web/health || fail=1
  expect 'login page through the gateway (settles within 90 s)' odoo_tenant_gateway_settle after-wayback || fail=1
  return "$fail"
}
odoo_tenant_probe2_start() {
  rm -f "$PROBE_STOP"
  python3 -I "$HERE/uptime-probe.py" http://127.0.0.1:18069/web/health "$OUT/downtime-odoo-web.json" "$PROBE_STOP" >"$LOGS/probe-odoo-web.log" 2>&1 &
  PROBE_PID=$!
  python3 -I "$HERE/uptime-probe.py" http://127.0.0.1:18080/web/login "$OUT/downtime-odoo-gateway-login.json" "$PROBE_STOP" >"$LOGS/probe-odoo-gateway.log" 2>&1 &
  PROBE_PID2=$!
}
odoo_tenant_probe2_stop() {
  touch "$PROBE_STOP"
  wait "$PROBE_PID" "$PROBE_PID2"
  cat "$LOGS/probe-odoo-web.log" "$LOGS/probe-odoo-gateway.log"
}
recipe_upgrade-odoo-tenant() {
  step tenant-env yes odoo_tenant_env || return
  step install-from-first no bash "$FROM_SRC/scripts/install.sh"
  step adopt-fresh-gate yes odoo_tenant_adopt || return
  step install-from yes bash "$FROM_SRC/scripts/install.sh" || return
  step smoke-from yes bash "$FROM_SRC/tests/smoke.sh" || return
  step render-check-from yes odoo_tenant_render_check "$FROM_SRC" lock || return
  step seed-data yes odoo_tenant_seed || return
  odoo_tenant_probe2_start
  step upgrade yes bash "$SRC/scripts/upgrade.sh"
  local rc=$?
  odoo_tenant_probe2_stop
  cp "$OUT/downtime-odoo-web.json" "$OUT/downtime-upgrade-odoo-web.json"; cp "$OUT/downtime-odoo-gateway-login.json" "$OUT/downtime-upgrade-odoo-gateway-login.json"
  step upgrade-journal no bash -c "journalctl --user -u odoo.service -u odoo-gateway.service --since '-15min' --no-pager | grep -E 'systemd\\[[0-9]+\\]: (Start|Stop)' || true"
  ((rc == 0)) || return
  step render-check-target yes odoo_tenant_render_check "$SRC" target || return
  step verify-data yes odoo_tenant_verify || return
  # the lead-only way back A, rehearsed on the same runner (outage measured the same way)
  sleep 5
  odoo_tenant_probe2_start
  step wayback yes odoo_tenant_wayback
  rc=$?
  touch "$PROBE_STOP"; wait "$PROBE_PID" "$PROBE_PID2"
  mv "$OUT/downtime-odoo-web.json" "$OUT/downtime-wayback-odoo-web.json"
  mv "$OUT/downtime-odoo-gateway-login.json" "$OUT/downtime-wayback-odoo-gateway-login.json"
  cat "$OUT"/downtime-wayback-*.json
  ((rc == 0)) || return
  # run 52744846702: the locked smoke started 1 s after the way back hit the gateway's short 502 window
  # (seen after every odoo.service restart, both commits); wait for the gateway first, keep the sequence
  step verify-wayback yes odoo_tenant_wayback_verify || return
  step smoke-wayback yes bash "$FROM_SRC/tests/smoke.sh"
}
