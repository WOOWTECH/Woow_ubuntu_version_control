#!/usr/bin/env bash
# Headscale update rehearsal on a clean GitHub-hosted runner (CI only; never on a real machine).
#
#   run.sh
#
# From de57cc598171 (installed) to 34b3f5503d9f (main: PR #20 + PR #21), two SEPARATE checkouts as
# on the reference machine. Reuses the wave 1 helpers (fresh-install, rollback1).
#   1. install de57cc5 from checkout A, record its state, offline render must reproduce it
#   2. data: volume markers + headscale user (upgrade-data.py), user + REGISTERED node (appdata.py),
#      a pre-auth key (informational); the DERP map headscale serves (fetched from the URL)
#   3. reproduction: DNS blocked, restart headscale (de57cc5) -> exit loop (informational)
#   4. upgrade with checkout B's scripts/upgrade.sh, outage probes, df delta; then data, the
#      DERP map served (must equal step 2 on region ids, region names, node names, host names, ports) and the pinned file, offline render of B
#      == installed and changed-vs-A == exactly config.yaml + derp.yaml
#   5. the 04:30 case: DNS blocked, checkout B's scripts/backup.sh (cold: stops and starts the stack);
#      headscale must answer again with no restart loop
#   6. WAY BACK: checkout A's scripts/install.sh --accept-defaults; data, state == step 1 (manifest,
#      sha256 of every file, Quadlet files, image IDs, package-dir), derp.yaml gone, DERP map
#   7. HALF-WAY FAILURE (#20): fail-once line in checkout B's smoke, B's upgrade.sh must roll back;
#      state == step 1 INCLUDING package-dir (required now; with de57cc5 it was not restored)
set -uo pipefail
PKG=headscale-upgrade
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
FI=$(cd "$HERE/../fresh-install" && pwd)
RB=$(cd "$HERE/../rollback1" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.29-rc1/lock.json
PACKAGES=$HERE/packages.json
OUT=${RUNNER_TEMP:?}/fresh-out
LOGS=$OUT/logs
STEPS=$OUT/steps.jsonl
PRIV=$RUNNER_TEMP/hs46-private # never uploaded
mkdir -p "$LOGS" "$PRIV"
chmod 700 "$PRIV"
: >"$STEPS"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
export DBUS_SESSION_BUS_ADDRESS=${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}
exec 3>&1 # the job console: appdata.py registers ::add-mask:: there before any value exists
failed=0
APP=headscale

stamp() {
  python3 -I -u -c '
import sys, datetime
for raw in iter(sys.stdin.buffer.readline, b""):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    sys.stdout.write(now + " " + raw.decode("utf-8", "replace"))
    sys.stdout.flush()'
}

step() { # step <name> <required yes|no> <command...>
  local name=$1 required=$2 start rc
  shift 2
  start=$(date +%s)
  "$@" 2>&1 </dev/null | stamp >"$LOGS/$name.log"
  rc=${PIPESTATUS[0]}
  python3 -I -c 'import json, sys; print(json.dumps({"step": sys.argv[1], "required": sys.argv[2] == "yes", "rc": int(sys.argv[3]), "seconds": int(sys.argv[4]), "command": sys.argv[5]}))' \
    "$name" "$required" "$rc" "$(($(date +%s) - start))" "$*" >>"$STEPS"
  printf 'step %-34s rc=%s (%ss)%s\n' "$name" "$rc" "$(($(date +%s) - start))" "$([[ $required == no ]] && echo ' [informational]')"
  if ((rc != 0)) && [[ $required == yes ]]; then failed=1; fi
  return "$rc"
}

REPO_NAME=Woow_podman_vpn_headscale_package
FROM=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["packages"]["headscale-upgrade"]["from"])' "$PACKAGES")
CAND=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["packages"]["headscale-upgrade"]["commit"]["sha"])' "$PACKAGES")
[[ $CAND =~ ^[0-9a-f]{40}$ && $FROM =~ ^[0-9a-f]{40}$ ]] || { echo "cannot resolve the commits" >&2; exit 2; }
A=$HOME/woow-headscale-${FROM:0:12}
B=$HOME/woow-headscale-${CAND:0:12}
HSCFG=$HOME/.config/headscale/headscale
python3 -I -c 'import json, sys; print(json.dumps({"package": "headscale", "repo": sys.argv[1], "from": sys.argv[2], "candidate": sys.argv[3], "checkouts": "two separate checkouts as on the reference machine"}, indent=2))' \
  "$REPO_NAME" "$FROM" "$CAND" >"$OUT/package.json"
echo "headscale update rehearsal: $REPO_NAME $FROM -> $CAND"

fetch() { # fetch <dir> <commit>
  git init -q "$1" &&
    git -C "$1" remote add origin "https://github.com/WOOWTECH/$REPO_NAME.git" &&
    git -C "$1" fetch -q --depth 1 origin "$2" &&
    git -C "$1" checkout -q --detach FETCH_HEAD &&
    [[ $(git -C "$1" rev-parse HEAD) == "$2" ]] &&
    git -C "$1" status --porcelain | { ! grep -q .; }
}

# ---- helpers: DNS block (host level, as the package's headscale-dns-start workflow), DERP map --
dns_block() { # dns_block on|off
  local cmd proto
  for cmd in iptables ip6tables; do
    for proto in udp tcp; do
      if [[ $1 == on ]]; then
        sudo "$cmd" -I OUTPUT ! -o lo -p "$proto" --dport 53 -j DROP
      else
        while sudo "$cmd" -D OUTPUT ! -o lo -p "$proto" --dport 53 -j DROP 2>/dev/null; do :; done
      fi
    done
  done
  sudo resolvectl flush-caches 2>/dev/null || true
  echo "dns-block $1: $(sudo iptables -S OUTPUT | grep -c 'dport 53') IPv4 rule(s)"
}
dns_probe() { # true when a container on headscale-net resolves the DERP map host
  timeout 20 podman run --rm --pull never --network headscale-net --entrypoint getent \
    localhost/woow-headscale:0.29.4-r1 hosts controlplane.tailscale.com >/dev/null 2>&1
}
derp_summary() { # derp_summary <out.json>: the map served by /debug/derp (see derp.py)
  local pid
  pid=$(podman inspect -f '{{.State.Pid}}' headscale) || return 1
  podman unshare nsenter -t "$pid" -n curl -fsS -m 10 -H 'Accept: application/json' http://127.0.0.1:9090/debug/derp >"${1%.json}.raw.json" || return 1
  python3 -I "$HERE/derp.py" summary "${1%.json}.raw.json" "$1"
}
derp_same() { # derp_same <a.json> <b.json>
  if cmp -s "$1" "$2"; then echo "DERP map served: identical region ids, region names, node names, host names and ports (the fields /debug/derp exposes)"; return 0; fi
  diff "$1" "$2" | head -40
  return 1
}
nrestarts() { systemctl --user show -p NRestarts --value headscale.service; }
wait_health() { # wait_health <seconds>
  local i
  for ((i = 0; i < $1 * 2; i++)); do
    curl -fsS -m 2 -o /dev/null http://127.0.0.1:28080/health && { echo "health 200 after $((i / 2)) s"; return 0; }
    sleep 0.5
  done
  echo "no health within $1 s"; return 1
}
df_used() { df -B1 --output=used / | tail -1 | tr -d ' '; }

step fetch-from yes fetch "$A" "$FROM" || exit 1
step fetch-candidate yes fetch "$B" "$CAND" || exit 1
step tree-ids yes bash -c 'git -C "$1" rev-parse "HEAD^{tree}"; git -C "$2" rev-parse "HEAD^{tree}"' _ "$A" "$B"
step seed-images yes python3 -I "$FI/seed-images.py" --lock "$LOCK" --packages "$PACKAGES" --package "$PKG" \
  --out "$OUT/images.json" --log "$LOGS/seed-images-pulls.log" || exit 1

# ---- 1. install de57cc5 ---------------------------------------------------------------------------
step from-install yes bash "$A/scripts/install.sh" --accept-defaults || exit 1
step from-healthy yes python3 -I "$FI/upgrade-data.py" healthy --timeout 420 || exit 1
step from-state-record yes python3 -I "$RB/state-check.py" record "$APP" "$A" "$PRIV/from-state.json" "$OUT/state-from.json" || exit 1
step from-render yes python3 -I "$FI/wave1/render-check.py" "$APP" "$A" "$A" "$OUT/render-from.json" || exit 1
step from-derp-config yes bash -c 'sed -n "/^derp:/,/^[a-z]/p" "$1/config.yaml"; test ! -e "$1/derp.yaml"' _ "$HSCFG"

# ---- 2. data -------------------------------------------------------------------------------------
step data-seed yes python3 -I "$FI/upgrade-data.py" seed --state "$OUT/upgrade-data.json" || exit 1
step appdata-seed yes python3 -I "$RB/appdata.py" seed "$APP" "$OUT/appdata-seed.json" || exit 1
step preauthkey-seed no python3 -I "$HERE/preauthkey.py" seed "$OUT/preauthkey-seed.json"
step from-derp yes derp_summary "$OUT/derp-from.json" || exit 1

# ---- 3. reproduction on de57cc5 (informational: the package's own CI proves it too) -------------
repro() {
  local before up=0
  dns_probe && echo "probe before the block: DNS answers"
  before=$(nrestarts)
  dns_block on
  if dns_probe; then echo "the DNS block did not take effect"; dns_block off; return 1; fi
  echo "probe during the block: DNS fails"
  systemctl --user restart headscale.service || true
  sleep 35
  echo "NRestarts during 35 s with DNS blocked: $(($(nrestarts) - before))"
  journalctl --user -u headscale.service --since '-40s' --no-pager -o cat | grep -c 'getting DERPMap' | sed 's/^/getting-DERPMap errors: /'
  dns_block off
  wait_health 120 || up=1
  return "$up"
}
step from-dns-down-restart no repro
step from-healthy-again yes python3 -I "$FI/upgrade-data.py" healthy --timeout 300 || exit 1

# ---- outage probes -------------------------------------------------------------------------------
P_STOP=$RUNNER_TEMP/hs46-probe.stop
P_PIDS=()
probes_start() { # probes_start <phase>
  local name url
  rm -f "$P_STOP"
  P_PIDS=()
  while read -r name url; do
    python3 -I "$FI/wave1/uptime-probe.py" "$url" "$OUT/downtime-$1-$name.json" "$P_STOP" >"$LOGS/probe-$1-$name.log" 2>&1 &
    P_PIDS+=($!)
  done < <(python3 -I -c 'import json, sys; [print(p["name"], p["url"]) for p in json.load(open(sys.argv[1]))["packages"]["headscale-upgrade"]["wave1"]["probes"]]' "$PACKAGES")
  sleep 3
}
probes_stop() {
  sleep 5
  touch "$P_STOP"
  local pid
  for pid in "${P_PIDS[@]}"; do wait "$pid" || true; done
  cat "$LOGS"/probe-"$1"-*.log
}
disk() { # disk <label>: df and the sizes of what the upgrade writes
  python3 -I -c 'import json, sys; print(json.dumps({"label": sys.argv[1], "df_used_bytes": int(sys.argv[2])}))' "$1" "$(df_used)" >>"$OUT/disk.jsonl"
}
checks_from() { # checks_from <phase>: everything that must hold when de57cc5 runs again
  local p=$1
  step "$p-from-smoke" yes bash "$A/tests/smoke.sh"
  step "$p-healthy" yes python3 -I "$FI/upgrade-data.py" healthy --timeout 300
  cp "$OUT/upgrade-data.json" "$PRIV/upgrade-data-$p.json"
  step "$p-data-verify" yes python3 -I "$FI/upgrade-data.py" verify --state "$PRIV/upgrade-data-$p.json" --checkout "$A"
  [[ ! -f $PRIV/upgrade-verify.json ]] || mv "$PRIV/upgrade-verify.json" "$OUT/upgrade-verify-$p.json"
  step "$p-appdata-verify" yes python3 -I "$RB/appdata.py" verify "$APP" "$OUT/appdata-verify-$p.json"
  step "$p-preauthkey-verify" no python3 -I "$HERE/preauthkey.py" verify "$OUT/preauthkey-verify-$p.json"
  step "$p-render-from" yes python3 -I "$FI/wave1/render-check.py" "$APP" "$A" "$A" "$OUT/render-from-$p.json"
  step "$p-derp-file-gone" yes test ! -e "$HSCFG/derp.yaml"
  step "$p-derp-served" yes derp_summary "$OUT/derp-$p.json"
  step "$p-derp-same" yes derp_same "$OUT/derp-from.json" "$OUT/derp-$p.json"
  step "$p-state" yes python3 -I "$RB/state-check.py" compare "$APP" "$A" "$PRIV/from-state.json" "$OUT/state-after-$p.json"
}

# ---- 4. upgrade from checkout B -------------------------------------------------------------------
disk before-upgrade
r0=$(nrestarts)
up_since=$(date '+%Y-%m-%d %H:%M:%S')
probes_start upgrade
step upgrade yes bash -c 'cd "$1" && exec bash scripts/upgrade.sh' _ "$B"
probes_stop upgrade
disk after-upgrade
# the cold backup stops the unit, which resets systemd's NRestarts: after the upgrade it must be 0
# (an exit loop after the restart would count up from there); read again 60 s later below
t_up=$(date +%s)
step upgrade-restart-count yes bash -c 'echo "NRestarts before $1, after the upgrade $2"; (($2 == 0))' _ "$r0" "$(nrestarts)"
step upgrade-writes no bash -c 'du -sk "$1" "$HOME/.local/share/woow-backups/headscale" "$HOME/.local/state/woow-quadlet/headscale" 2>/dev/null | sed "s#$HOME#~#"' _ "$B"
step upgrade-changed-line yes grep -E 'changed: ' "$LOGS/upgrade.log"
step upgrade-smoke yes bash "$B/tests/smoke.sh"
cp "$OUT/upgrade-data.json" "$PRIV/upgrade-data-upgrade.json"
step upgrade-data-verify yes python3 -I "$FI/upgrade-data.py" verify --state "$PRIV/upgrade-data-upgrade.json" --checkout "$B"
[[ ! -f $PRIV/upgrade-verify.json ]] || mv "$PRIV/upgrade-verify.json" "$OUT/upgrade-verify-upgrade.json"
step upgrade-appdata-verify yes python3 -I "$RB/appdata.py" verify "$APP" "$OUT/appdata-verify-upgrade.json"
step upgrade-preauthkey-verify no python3 -I "$HERE/preauthkey.py" verify "$OUT/preauthkey-verify-upgrade.json"
step upgrade-render yes python3 -I "$FI/wave1/render-check.py" "$APP" "$B" "$B" "$OUT/render-upgrade.json" \
  --lock-tree "$A" --expect-changed config/headscale/config.yaml,config/headscale/derp.yaml
step upgrade-derp-config yes bash -c 'sed -n "/^derp:/,/^[a-z]/p" "$1/config.yaml"; grep -qx "  urls: \[\]" "$1/config.yaml" && grep -qx "    - /etc/headscale/derp.yaml" "$1/config.yaml" && cmp -s "$1/derp.yaml" "$2/config/templates/headscale/derp.yaml"' _ "$HSCFG" "$B"
step upgrade-derp-served yes derp_summary "$OUT/derp-upgrade.json"
step upgrade-derp-same yes derp_same "$OUT/derp-from.json" "$OUT/derp-upgrade.json"
step upgrade-derp-served-vs-file yes python3 -I "$HERE/derp.py" pinned "$OUT/derp-upgrade.json" "$HSCFG/derp.yaml"
# every field (region codes, addresses, coordinates) of the installed file vs the live map (drift: informational)
step upgrade-derp-file-vs-live no python3 -I "$B/scripts/derp-map-pin.py" --check --pinned "$HSCFG/derp.yaml"
step upgrade-restart-count-60s yes bash -c 'w=$(($1 + 60 - $(date +%s))); ((w > 0)) && sleep "$w"; n=$(systemctl --user show -p NRestarts --value headscale.service); echo "NRestarts 60 s after the upgrade: $n"; (( n == 0 )) || exit 1; if journalctl --user -u headscale.service --since "$2" --no-pager -o cat | grep -q "getting DERPMap"; then echo "getting DERPMap error since the upgrade"; exit 1; fi; echo "no getting DERPMap line since the upgrade"' _ "$t_up" "$up_since"
step upgrade-package-dir yes bash -c 'test "$(cat "$HOME/.config/headscale/package-dir")" = "$1"' _ "$B"
step upgrade-state-vs-from no python3 -I "$RB/state-check.py" compare "$APP" "$A" "$PRIV/from-state.json" "$OUT/state-after-upgrade.json"

# ---- 5. the 04:30 case: cold backup with DNS down -------------------------------------------------
night() {
  local before rc=0
  before=$(nrestarts)
  dns_block on
  if dns_probe; then echo "the DNS block did not take effect"; dns_block off; return 1; fi
  echo "probe during the block: DNS fails"
  bash "$B/scripts/backup.sh" >"$PRIV/night-backup.path" || { echo "backup.sh failed"; rc=1; }
  wait_health 60 || rc=1
  sleep 25
  curl -fsS -m 2 -o /dev/null http://127.0.0.1:28080/health && echo "still healthy 25 s later" || rc=1
  echo "NRestarts before $before, after the backup with DNS blocked: $(nrestarts) (reset by the stop; must be 0)"
  (($(nrestarts) == 0)) || rc=1
  if journalctl --user -u headscale.service --since '-90s' --no-pager -o cat | grep -q 'getting DERPMap'; then echo "getting DERPMap error seen"; rc=1; fi
  dns_block off
  return "$rc"
}
probes_start night
step night-backup-dns-down yes night
probes_stop night
step night-smoke yes bash "$B/tests/smoke.sh"

# ---- 6. the way back: checkout A's install.sh -----------------------------------------------------
printf '%s\n' 'scripts/install.sh --accept-defaults (in the de57cc5 checkout)' >"$OUT/wayback-command.txt"
disk before-wayback
probes_start wayback
step wayback yes bash -c 'cd "$1" && exec bash scripts/install.sh --accept-defaults' _ "$A"
probes_stop wayback
disk after-wayback
step wayback-changed-line no grep -E 'changed: |removed' "$LOGS/wayback.log"
checks_from wayback

# ---- 7. half-way failure: health fails after the new units started (#20) --------------------------
FAIL_MARK=$RUNNER_TEMP/hs46-fail-once.fired
rm -f "$FAIL_MARK"
inject() {
  python3 -I - "$B/tests/smoke.sh" <<'EOF'
import sys
path = sys.argv[1]
lines = open(path).read().split('\n')
shim = ('if [ -n "${HS46_FAIL_ONCE:-}" ] && [ ! -e "$HS46_FAIL_ONCE" ]; then : >"$HS46_FAIL_ONCE"; '
        'echo "FAIL hs46 rehearsal: simulated health failure after the new units started"; exit 1; fi')
lines.insert(1, shim)
open(path, 'w').write('\n'.join(lines))
EOF
}
expect_fail() {
  if "$@"; then echo 'EXPECTED A FAILURE, the command succeeded'; return 1; fi
  echo 'the command failed as expected'
}
step inject-health-failure yes inject || exit 1
probes_start halfway
step halfway-upgrade yes expect_fail env "HS46_FAIL_ONCE=$FAIL_MARK" bash -c 'cd "$1" && exec bash scripts/upgrade.sh' _ "$B"
probes_stop halfway
step halfway-rollback-ran yes grep -c -F -- 'upgrade failed and was rolled back; the previous version is running again' "$LOGS/halfway-upgrade.log"
step halfway-injection-fired yes test -e "$FAIL_MARK"
step halfway-package-dir yes bash -c 'test "$(cat "$HOME/.config/headscale/package-dir")" = "$1"' _ "$A"
checks_from halfway
step leftovers no bash -c 'podman images --format "{{.Repository}}:{{.Tag}} {{.ID}}" | sort; ls -1 "$HOME/.local/state/woow-quadlet/headscale" "$HOME/.local/share/woow-backups/headscale" 2>/dev/null'

python3 -I - "$STEPS" "$OUT/result.json" "$PKG" "$failed" "$OUT/disk.jsonl" <<'EOF'
import json, sys
steps = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
bad = [s['step'] for s in steps if s['required'] and s['rc'] != 0]
disk = {}
try:
    disk = {d['label']: d['df_used_bytes'] for d in map(json.loads, open(sys.argv[5])) if d}
except OSError:
    pass
delta = {}
if 'before-upgrade' in disk and 'after-upgrade' in disk:
    delta['upgrade_df_delta_bytes'] = disk['after-upgrade'] - disk['before-upgrade']
if 'before-wayback' in disk and 'after-wayback' in disk:
    delta['wayback_df_delta_bytes'] = disk['after-wayback'] - disk['before-wayback']
json.dump({'package': sys.argv[3], 'pass': not bad and sys.argv[4] == '0', 'failed_required_steps': bad,
           'seconds': {s['step']: s['seconds'] for s in steps}, 'disk': delta}, open(sys.argv[2], 'w'), indent=2)
EOF
if ((failed)); then
  echo "headscale update rehearsal: a required step failed"
  exit 1
fi
echo "headscale update rehearsal: every required step passed"
