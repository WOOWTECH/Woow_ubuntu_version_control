#!/usr/bin/env bash
# Wave 1 way-back rehearsal on a clean GitHub-hosted runner (CI only; never on a real machine).
#
#   rollback-run.sh <entry of fresh-install/wave1/packages.json>
#
# Models the reference machine: the lock commit and the candidate live in two SEPARATE checkouts
# (as the apply plan clones them), the package-dir pointer names the checkout that installed last.
#   1. install the lock commit from checkout A (same recipe as the fresh-install harness)
#   2. record the lock state (install manifest, file sha256, image IDs, package-dir) and check the
#      offline lock render reproduces it (wave1/render-check.py)
#   3. write data: volume markers, PostgreSQL rows, Headscale user (upgrade-data.py) and app data
#      (appdata.py: n8n owner + workflow, LiteLLM virtual key, Headscale user + registered node)
#   4. upgrade with checkout B's scripts/upgrade.sh (the candidate), check data
#   5. WAY BACK: checkout A's scripts/install.sh (the package's own re-install of the old commit),
#      outage probes running; then: data, lock state (manifest + sha256 + image IDs + package-dir),
#      lock render, health and the lock's smoke
#   6. HALF-WAY FAILURE: upgrade again with a health failure injected after the new units started
#      (LiteLLM: the package's SMOKE_FORCE_FAIL=1; n8n and Headscale: a fail-once line at the top of
#      checkout B's tests/smoke.sh), expect the package's automatic rollback, then the same checks
#   7. (Headscale only) the way back once more, to put the package-dir pointer back
# Every step's output goes to $RUNNER_TEMP/fresh-out/logs (collect.sh masks and prints it).
set -uo pipefail
PKG=${1:?usage: rollback-run.sh <entry>}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
FI=$(cd "$HERE/../fresh-install" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.29-rc1/lock.json
PACKAGES=$FI/wave1/packages.json
OUT=${RUNNER_TEMP:?}/fresh-out
LOGS=$OUT/logs
STEPS=$OUT/steps.jsonl
PRIV=$RUNNER_TEMP/rb1-private # never uploaded
mkdir -p "$LOGS" "$PRIV"
chmod 700 "$PRIV"
: >"$STEPS"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
export DBUS_SESSION_BUS_ADDRESS=${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}
exec 3>&1 # the job console: appdata.py registers ::add-mask:: there before any value exists
failed=0

spec() {
  python3 -I - "$PACKAGES" "$PKG" "$1" <<'EOF'
import json, sys
value = json.load(open(sys.argv[1]))['packages'][sys.argv[2]]
for part in sys.argv[3].split('.'):
    value = value.get(part, '') if isinstance(value, dict) else ''
print(value if isinstance(value, str) else json.dumps(value))
EOF
}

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

env_set() {
  python3 -I - "$@" <<'EOF'
import os, re, sys
path, key, value = sys.argv[1:4]
text = open(path).read()
line = f'{key}={value}'
if re.search(rf'^{re.escape(key)}=', text, re.M):
    text = re.sub(rf'^{re.escape(key)}=.*$', lambda _m: line, text, flags=re.M)
else:
    text = text.rstrip('\n') + '\n' + line + '\n'
mode = os.stat(path).st_mode & 0o777
with open(path, 'w') as f:
    f.write(text)
os.chmod(path, mode)
EOF
}

REPO_NAME=$(spec repo)
CAND=$(spec commit.sha)
LOCKSHA=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["sources"][sys.argv[2]])' "$LOCK" "$REPO_NAME")
[[ $CAND =~ ^[0-9a-f]{40}$ && $LOCKSHA =~ ^[0-9a-f]{40}$ ]] || { echo "cannot resolve the commits" >&2; exit 2; }
case $PKG in
  headscale-upgrade) APP=headscale short=headscale ;;
  litellm-upgrade) APP=litellm short=litellm ;;
  n8n-upgrade) APP=n8n short=n8n ;;
  *) echo "unknown entry $PKG" >&2; exit 2 ;;
esac
A=$HOME/woow-$short-${LOCKSHA:0:12}
B=$HOME/woow-$short-${CAND:0:12}
python3 -I -c 'import json, sys; print(json.dumps({"package": sys.argv[1], "repo": sys.argv[2], "lock": sys.argv[3], "candidate": sys.argv[4], "checkouts": "two separate checkouts (lock, candidate) as on the reference machine"}, indent=2))' \
  "$PKG" "$REPO_NAME" "$LOCKSHA" "$CAND" >"$OUT/package.json"
echo "rollback rehearsal $PKG: $REPO_NAME lock $LOCKSHA <-> candidate $CAND"

fetch() { # fetch <dir> <commit>
  git init -q "$1" &&
    git -C "$1" remote add origin "https://github.com/WOOWTECH/$REPO_NAME.git" &&
    git -C "$1" fetch -q --depth 1 origin "$2" &&
    git -C "$1" checkout -q --detach FETCH_HEAD &&
    [[ $(git -C "$1" rev-parse HEAD) == "$2" ]] &&
    git -C "$1" status --porcelain | { ! grep -q .; }
}
step fetch-lock yes fetch "$A" "$LOCKSHA" || exit 1
step fetch-candidate yes fetch "$B" "$CAND" || exit 1
step seed-images yes python3 -I "$FI/seed-images.py" --lock "$LOCK" --packages "$PACKAGES" --package "$PKG" \
  --out "$OUT/images.json" --log "$LOGS/seed-images-pulls.log" || exit 1

# ---- 1. lock install from checkout A (the fresh-install recipes) --------------------------------
case $APP in
  n8n)
    step lock-install-first-run yes bash "$A/scripts/install.sh" || exit 1
    step lock-env-queue-mode yes env_set "$HOME/.config/n8n/n8n.env" EXECUTIONS_MODE queue || exit 1
    step lock-env-webhook yes env_set "$HOME/.config/n8n/n8n.env" N8N_QUEUE_WEBHOOK_PROCESSOR true || exit 1
    step lock-install yes bash "$A/scripts/install.sh" || exit 1 ;;
  litellm) step lock-install yes bash "$A/scripts/install.sh" --yes || exit 1 ;;
  headscale) step lock-install yes bash "$A/scripts/install.sh" --accept-defaults || exit 1 ;;
esac
step lock-healthy yes python3 -I "$FI/upgrade-data.py" healthy --timeout 420 || exit 1
step lock-state-record yes python3 -I "$HERE/state-check.py" record "$APP" "$A" "$PRIV/lock-state.json" "$OUT/state-lock.json" || exit 1
step lock-render yes python3 -I "$FI/wave1/render-check.py" "$APP" "$A" "$A" "$OUT/render-lock-initial.json" || exit 1

# ---- 2. data ------------------------------------------------------------------------------------
step data-seed yes python3 -I "$FI/upgrade-data.py" seed --state "$OUT/upgrade-data.json" || exit 1
step appdata-seed yes python3 -I "$HERE/appdata.py" seed "$APP" "$OUT/appdata-seed.json" || exit 1

# ---- outage probes ------------------------------------------------------------------------------
P_STOP=$RUNNER_TEMP/rb1-probe.stop
P_PIDS=()
probes_start() { # probes_start <phase>
  local name url
  rm -f "$P_STOP"
  P_PIDS=()
  while read -r name url; do
    python3 -I "$FI/wave1/uptime-probe.py" "$url" "$OUT/downtime-$1-$name.json" "$P_STOP" >"$LOGS/probe-$1-$name.log" 2>&1 &
    P_PIDS+=($!)
  done < <(spec wave1.probes | python3 -I -c 'import json, sys; [print(p["name"], p["url"]) for p in json.load(sys.stdin)]')
  sleep 3
}
probes_stop() {
  sleep 5
  touch "$P_STOP"
  local pid
  for pid in "${P_PIDS[@]}"; do wait "$pid" || true; done
  cat "$LOGS"/probe-"$1"-*.log
}
upgrade_cmd=()
while IFS= read -r word; do upgrade_cmd+=("$word"); done < <(spec upgrade | python3 -I -c 'import json, sys; [print(w) for w in json.load(sys.stdin)]')

checks_lock() { # checks_lock <phase>: everything that must hold when the lock runs again
  local p=$1
  step "$p-lock-smoke" yes bash "$A/tests/smoke.sh"
  step "$p-healthy" yes python3 -I "$FI/upgrade-data.py" healthy --timeout 300
  cp "$OUT/upgrade-data.json" "$PRIV/upgrade-data-$p.json"
  step "$p-data-verify" yes python3 -I "$FI/upgrade-data.py" verify --state "$PRIV/upgrade-data-$p.json" --checkout "$A"
  [[ ! -f $PRIV/upgrade-verify.json ]] || mv "$PRIV/upgrade-verify.json" "$OUT/upgrade-verify-$p.json"
  step "$p-appdata-verify" yes python3 -I "$HERE/appdata.py" verify "$APP" "$OUT/appdata-verify-$p.json"
  step "$p-render-lock" yes python3 -I "$FI/wave1/render-check.py" "$APP" "$A" "$A" "$OUT/render-lock-$p.json"
}

# ---- 3. upgrade from checkout B -----------------------------------------------------------------
probes_start upgrade
step upgrade yes bash -c 'cd "$1" && shift && exec bash "$@"' _ "$B" "${upgrade_cmd[@]}"
probes_stop upgrade
step upgrade-smoke yes bash "$B/tests/smoke.sh"
cp "$OUT/upgrade-data.json" "$PRIV/upgrade-data-upgrade.json"
step upgrade-data-verify yes python3 -I "$FI/upgrade-data.py" verify --state "$PRIV/upgrade-data-upgrade.json" --checkout "$B"
[[ ! -f $PRIV/upgrade-verify.json ]] || mv "$PRIV/upgrade-verify.json" "$OUT/upgrade-verify-upgrade.json"
step upgrade-appdata-verify yes python3 -I "$HERE/appdata.py" verify "$APP" "$OUT/appdata-verify-upgrade.json"
step upgrade-state-vs-lock no python3 -I "$HERE/state-check.py" compare "$APP" "$A" "$PRIV/lock-state.json" "$OUT/state-after-upgrade.json"

# ---- 4. the way back: checkout A's install.sh ---------------------------------------------------
case $APP in
  litellm) back=(scripts/install.sh --no-pull) ;; # keep the lock image (no rebuild under the old tag)
  headscale) back=(scripts/install.sh --accept-defaults) ;;
  n8n) back=(scripts/install.sh) ;;
esac
printf '%s\n' "${back[*]}" >"$OUT/wayback-command.txt"
probes_start wayback
step wayback yes bash -c 'cd "$1" && shift && exec bash "$@"' _ "$A" "${back[@]}"
probes_stop wayback
checks_lock wayback
step wayback-state yes python3 -I "$HERE/state-check.py" compare "$APP" "$A" "$PRIV/lock-state.json" "$OUT/state-after-wayback.json"

# ---- 5. half-way failure: health fails after the new units started -----------------------------
FAIL_MARK=$RUNNER_TEMP/rb1-fail-once.fired
rm -f "$FAIL_MARK"
inject() { # a fail-once line at the top of checkout B's smoke (honest: the new units are running)
  python3 -I - "$B/tests/smoke.sh" <<'EOF'
import sys
path = sys.argv[1]
lines = open(path).read().split('\n')
shim = ('if [ -n "${RB1_FAIL_ONCE:-}" ] && [ ! -e "$RB1_FAIL_ONCE" ]; then : >"$RB1_FAIL_ONCE"; '
        'echo "FAIL rollback1 rehearsal: simulated health failure after the new units started"; exit 1; fi')
lines.insert(1, shim)
open(path, 'w').write('\n'.join(lines))
EOF
}
expect_fail() { # expect_fail <command...>: rc 0 only when the command fails
  if "$@"; then echo 'EXPECTED A FAILURE, the command succeeded'; return 1; fi
  echo 'the command failed as expected'
}
if [[ $APP == litellm ]]; then
  fail_env=(env SMOKE_FORCE_FAIL=1)
  rollback_line='rolled back; the previous version is running again'
else
  step inject-health-failure yes inject || exit 1
  fail_env=(env "RB1_FAIL_ONCE=$FAIL_MARK")
  if [[ $APP == n8n ]]; then rollback_line='rolled back to '; else rollback_line='upgrade failed and was rolled back; the previous version is running again'; fi
fi
probes_start halfway
step halfway-upgrade yes expect_fail "${fail_env[@]}" bash -c 'cd "$1" && shift && exec bash "$@"' _ "$B" "${upgrade_cmd[@]}"
probes_stop halfway
step halfway-rollback-ran yes grep -c -F -- "$rollback_line" "$LOGS/halfway-upgrade.log"
if [[ $APP != litellm ]]; then step halfway-injection-fired yes test -e "$FAIL_MARK"; fi
checks_lock halfway
if [[ $APP == headscale ]]; then
  # upgrade.sh's rollback restores the units but not package-dir (install.sh wrote it at its start):
  # recorded here, then the way back once more puts it back
  step halfway-state no python3 -I "$HERE/state-check.py" compare "$APP" "$A" "$PRIV/lock-state.json" "$OUT/state-after-halfway.json"
  probes_start wayback2
  step wayback2 yes bash -c 'cd "$1" && shift && exec bash "$@"' _ "$A" "${back[@]}"
  probes_stop wayback2
  step wayback2-state yes python3 -I "$HERE/state-check.py" compare "$APP" "$A" "$PRIV/lock-state.json" "$OUT/state-after-wayback2.json"
  step wayback2-appdata-verify yes python3 -I "$HERE/appdata.py" verify "$APP" "$OUT/appdata-verify-wayback2.json"
else
  step halfway-state yes python3 -I "$HERE/state-check.py" compare "$APP" "$A" "$PRIV/lock-state.json" "$OUT/state-after-halfway.json"
fi
step leftovers no bash -c 'podman images --format "{{.Repository}}:{{.Tag}} {{.ID}}" | sort; ls -1 "$HOME/.local/state/woow-quadlet/$1" 2>/dev/null' _ "$APP"

python3 -I - "$STEPS" "$OUT/result.json" "$PKG" "$failed" <<'EOF'
import json, sys
steps = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
bad = [s['step'] for s in steps if s['required'] and s['rc'] != 0]
json.dump({'package': sys.argv[3], 'pass': not bad and sys.argv[4] == '0', 'failed_required_steps': bad,
           'seconds': {s['step']: s['seconds'] for s in steps}}, open(sys.argv[2], 'w'), indent=2)
EOF
if ((failed)); then
  echo "rollback rehearsal $PKG: a required step failed"
  exit 1
fi
echo "rollback rehearsal $PKG: every required step passed"
