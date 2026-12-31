#!/usr/bin/env bash
# Install one package of the 2026.12.29-rc1 lock on this clean runner through its documented
# install path, at the pinned commit, and run its own smoke checks.
# CI only (throwaway GitHub runner); never run it on a real machine.
#
#   run-package.sh <package id from packages.json>
#
# Console output: one line per step. Each step's full output goes to $RUNNER_TEMP/fresh-out/logs/
# and is printed only after collect.sh has masked every generated credential.
set -uo pipefail
PKG=${1:?usage: run-package.sh <package-id>}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.29-rc1/lock.json
PACKAGES=${FRESH_PACKAGES_FILE:-$HERE/packages.json}  # another entry list: wave-candidate runs
OUT=${RUNNER_TEMP:?}/fresh-out
LOGS=$OUT/logs
STEPS=$OUT/steps.jsonl
SRC_ROOT=$HOME/fresh-src
mkdir -p "$LOGS" "$SRC_ROOT"
: >"$STEPS"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
export DBUS_SESSION_BUS_ADDRESS=${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}
failed=0

spec() { # spec <dotted.key>: one field of this package's entry (JSON for lists/objects)
  python3 -I - "$PACKAGES" "$PKG" "$1" <<'EOF'
import json, sys
value = json.load(open(sys.argv[1]))['packages'][sys.argv[2]]
for part in sys.argv[3].split('.'):
    value = value.get(part, '') if isinstance(value, dict) else ''
print(value if isinstance(value, str) else json.dumps(value))
EOF
}

stamp() { # prefix every line with the UTC time (milliseconds), to line logs up with the watchers
  python3 -I -u -c '
import sys, datetime
for raw in iter(sys.stdin.buffer.readline, b""):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    sys.stdout.write(now + " " + raw.decode("utf-8", "replace"))
    sys.stdout.flush()'
}

step() { # step <name> <required yes|no> <command...>: rc = the command's exit status
  # STEP_PREFIX names the steps of the first install of an upgrade run ("from-"); STEP_FORCE_INFO=1
  # makes them informational: there the required step from-healthy decides.
  local name=${STEP_PREFIX:-}$1 required=$2 start rc
  [[ ${STEP_FORCE_INFO:-0} != 1 ]] || required=no
  shift 2
  start=$(date +%s)
  "$@" 2>&1 </dev/null | stamp >"$LOGS/$name.log"
  rc=${PIPESTATUS[0]}
  python3 -I -c 'import json, sys; print(json.dumps({"step": sys.argv[1], "required": sys.argv[2] == "yes", "rc": int(sys.argv[3]), "seconds": int(sys.argv[4]), "command": sys.argv[5]}))' \
    "$name" "$required" "$rc" "$(($(date +%s) - start))" "$*" >>"$STEPS"
  printf 'step %-28s rc=%s (%ss)%s\n' "$name" "$rc" "$(($(date +%s) - start))" "$([[ $required == no ]] && echo ' [informational]')"
  if ((rc != 0)) && [[ $required == yes ]]; then failed=1; fi
  return "$rc"
}

env_set() { # env_set <file> <key> <value>: what an operator does when reviewing the env file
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

# ---- 1. commit ------------------------------------------------------------------------------
REPO_NAME=$(spec repo)
source_kind=$(spec commit.source)
case $source_kind in
  lock)
    SHA=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["sources"][sys.argv[2]])' "$LOCK" "$REPO_NAME")
    REF="the commit lock.json records" ;;
  fixed)
    SHA=$(spec commit.sha)
    REF=$(spec commit.ref) ;;
  branch-head)
    branch=$(spec commit.branch)
    SHA=$(git ls-remote "https://github.com/WOOWTECH/$REPO_NAME.git" "refs/heads/$branch" | cut -f1)
    REF="$branch head when the job started ($(date -u +%Y-%m-%dT%H:%MZ))" ;;
  *) echo "unknown commit source $source_kind" >&2; exit 2 ;;
esac
[[ $SHA =~ ^[0-9a-f]{40}$ ]] || { echo "could not resolve the commit for $REPO_NAME" >&2; exit 2; }
# "upgrade_from": install this commit first (the lock's, or a fixed one), then move the same
# checkout to the commit above and run the package's documented upgrade ("upgrade" command list).
FROM_SHA=''
case $(spec upgrade_from.source) in
  '') ;;
  lock) FROM_SHA=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["sources"][sys.argv[2]])' "$LOCK" "$REPO_NAME") ;;
  fixed) FROM_SHA=$(spec upgrade_from.sha) ;;
  *) echo "unknown upgrade_from source" >&2; exit 2 ;;
esac
[[ -z $FROM_SHA || $FROM_SHA =~ ^[0-9a-f]{40}$ ]] || { echo "could not resolve the upgrade_from commit for $REPO_NAME" >&2; exit 2; }
SRC=$SRC_ROOT/$REPO_NAME
python3 -I -c 'import json, sys; print(json.dumps({"package": sys.argv[1], "repo": sys.argv[2], "commit": sys.argv[3], "ref": sys.argv[4], "commit_source": sys.argv[5], "upgrade_from": sys.argv[6]}, indent=2))' \
  "$PKG" "$REPO_NAME" "$SHA" "$REF" "$source_kind" "$FROM_SHA" >"$OUT/package.json"
echo "package $PKG: $REPO_NAME at $SHA ($REF)${FROM_SHA:+, upgraded from $FROM_SHA}"

fetch_shallow() { # fetch_shallow [commit]: default $SHA
  local want=${1:-$SHA}
  git init -q "$SRC" &&
    git -C "$SRC" remote add origin "https://github.com/WOOWTECH/$REPO_NAME.git" &&
    git -C "$SRC" fetch -q --depth 1 origin "$want" &&
    git -C "$SRC" checkout -q --detach FETCH_HEAD &&
    [[ $(git -C "$SRC" rev-parse HEAD) == "$want" ]]
}
move_checkout() { # the operator's "git pull": the same checkout moves to the candidate commit
  git -C "$SRC" fetch -q --depth 1 origin "$SHA" &&
    git -C "$SRC" checkout -q --detach FETCH_HEAD &&
    [[ $(git -C "$SRC" rev-parse HEAD) == "$SHA" ]] &&
    git -C "$SRC" status --porcelain | { ! grep -q .; }
}
fetch_full() { # the MCP release gate needs origin/main to prove the commit is merged
  git clone -q --filter=blob:none "https://github.com/WOOWTECH/$REPO_NAME.git" "$SRC" &&
    git -C "$SRC" checkout -q --detach "$SHA" &&
    [[ $(git -C "$SRC" rev-parse HEAD) == "$SHA" ]]
}
if [[ $(spec recipe) == mcp-admins ]]; then
  step fetch-source yes fetch_full || exit 1
elif [[ -n $FROM_SHA ]]; then
  step fetch-source yes fetch_shallow "$FROM_SHA" || exit 1
else
  step fetch-source yes fetch_shallow || exit 1
fi
if [[ -n $(spec backport.line) ]]; then
  # A recorded backport (packages.json "backport"): added to the pinned template before the
  # package's installer renders it, the way the image build applies it.
  step backport yes python3 -I "$HERE/apply-backport.py" apply "$PACKAGES" "$PKG" "$SRC" || exit 1
fi

# ---- 2. images the lock records (public ones, by digest) -------------------------------------
step seed-images yes python3 -I "$HERE/seed-images.py" --lock "$LOCK" --packages "$PACKAGES" --package "$PKG" \
  --out "$OUT/images.json" --log "$LOGS/seed-images-pulls.log"
cat "$LOGS/seed-images.log"
((failed == 0)) || exit 1

# ---- 3. documented install path --------------------------------------------------------------
recipe_n8n() {
  # README: the first run creates ~/.config/n8n/n8n.env and stops; review it; run again.
  step install-first-run yes bash "$SRC/scripts/install.sh" || return
  # The reference machine runs queue mode with a webhook processor (release installer settings).
  step env-queue-mode yes env_set "$HOME/.config/n8n/n8n.env" EXECUTIONS_MODE queue || return
  step env-webhook-processor yes env_set "$HOME/.config/n8n/n8n.env" N8N_QUEUE_WEBHOOK_PROCESSOR true || return
  step install yes bash "$SRC/scripts/install.sh"
}

recipe_emqx() {
  step install yes bash "$SRC/scripts/install.sh" --accept-defaults --without-ngrok || return
  if [[ -f $SRC/scripts/settings.py ]]; then
    step settings-engine yes python3 -I "$HERE/settings-probe.py" "$SRC" || return
  fi
  if [[ -n $(spec backport.line) ]]; then
    step backport-in-unit yes python3 -I "$HERE/apply-backport.py" verify "$PACKAGES" "$PKG" || return
    step leftover-joiner yes bash "$HERE/emqx-leftover-joiner.sh" "$SRC"
  fi
}

recipe_homeassistant() {
  step install-first-run yes bash "$SRC/scripts/install.sh" --with-matter --without-mcp || return
  step env-unprivileged yes env_set "$HOME/.config/homeassistant/homeassistant.env" HA_PRIVILEGED false || return
  step env-timezone yes env_set "$HOME/.config/homeassistant/homeassistant.env" HA_TZ Asia/Taipei || return
  step install yes bash "$SRC/scripts/install.sh" --with-matter --without-mcp
}

recipe_litellm() {
  step install yes bash "$SRC/scripts/install.sh" --yes
}

recipe_hermes() {
  step install yes bash "$SRC/scripts/install.sh" --accept-defaults --no-llm
}

recipe_nextcloud() {
  step install-first-run yes bash "$SRC/scripts/install.sh" || return
  step install yes bash "$SRC/scripts/install.sh" || return
  if [[ $PKG == nextcloud-284266 || $PKG == nextcloud-lock ]]; then  # the lock commit 6fb1ed6f3edd contains PR #13
    step office-admin-console yes python3 -I "$HERE/probe-office-admin.py" --expect refused
  else
    step office-admin-console no python3 -I "$HERE/probe-office-admin.py" --expect record
  fi
}

recipe_odoo() {
  step install yes bash "$SRC/scripts/install.sh" --accept-defaults --set WOOW_ODOO_GATEWAY_ENABLED=True
}

WATCH_STOP=$RUNNER_TEMP/fresh-watch.stop # a marker file, kept out of the artifact
omnigent_watch() { # omnigent_watch <log name>: probe DNS and new DB connections in the background
  rm -f "$WATCH_STOP"
  python3 -I "$HERE/omnigent-db-watch.py" "$LOGS/$1.log" "$WATCH_STOP" 1500 &
  WATCH_PID=$!
}
omnigent_unwatch() {
  touch "$WATCH_STOP"
  wait "$WATCH_PID"
}

recipe_omnigent() {
  local rc probe_pid
  # Diagnostic data for the first-install finding of runs 1 and 2: name lookups of
  # omnigent-postgres from inside omnigent-server and omnigent-runner, side by side, for 180 s
  # from each container's start (omnigent-dns-probe.py). Data only: the install step decides.
  python3 -I "$HERE/omnigent-dns-probe.py" "$LOGS" 180 &
  probe_pid=$!
  omnigent_watch watch-install
  step install yes bash "$SRC/scripts/install.sh" --yes
  rc=$?
  omnigent_unwatch
  step diagnose no bash "$HERE/omnigent-diagnose.sh" "$SRC"
  if ((rc != 0)); then
    # The package's documented recovery: run install.sh again (it converges). Informational: the
    # first run above decides the result; this shows whether a re-run on the same host completes.
    omnigent_watch watch-install-rerun
    step install-rerun no bash "$SRC/scripts/install.sh" --yes
    omnigent_unwatch
  fi
  wait "$probe_pid"
  echo "dns probes: launcher exit status $? (diagnostic data, not a check)"
  return "$rc"
}

recipe_opendesign() {
  step install yes bash "$SRC/scripts/install.sh" --accept-defaults --set WOOW_OD_PASEO=off
}

recipe_opendesign-paseo() {
  # Agent Connect (Paseo) on, as on the reference machine; a documentation-range HTTPS origin.
  step install yes bash "$SRC/scripts/install.sh" --accept-defaults --set WOOW_OD_PASEO=on \
    --set OPENDESIGN_PASEO_ORIGIN=https://agent-connect.example.com \
    --set OD_ALLOWED_ORIGINS=http://127.0.0.1:7456,http://localhost:7456,https://agent-connect.example.com
}

recipe_headscale() {
  step install yes bash "$SRC/scripts/install.sh" --accept-defaults
}

recipe_code-server() {
  step install yes bash "$SRC/scripts/install.sh" --no-build --without-tailscale --yes || return
  # The full smoke (container, ACP, Pi integration, toolchain) beyond the --quick one install runs.
  step smoke-full yes bash "$SRC/tests/smoke.sh"
}

recipe_cf-tunnel() {
  step install-first-run yes bash "$SRC/scripts/install.sh" || return
  step install yes bash "$SRC/scripts/install.sh"
}

recipe_mcp-edge() {
  step install yes bash "$SRC/scripts/install.sh" --yes
}

recipe_hc-watchdog() {
  # Reproduction (informational, expected rc=1): on a host without any container the watchdog
  # refuses to decide ("podman ps -a listed no container"), so install.sh's own smoke fails there.
  step empty-host-dry-run no python3 -I "$SRC/bin/podman-hc-watchdog" --dry-run
  # A delivered device runs the watchdog next to its applications' containers.
  step workload-container yes bash "$HERE/workload-container.sh" || return
  step install yes bash "$SRC/scripts/install.sh" || return
  step heal-test yes bash "$HERE/watchdog-heal-test.sh"
}

recipe_mcp-admins() {
  local pairs product port names=()
  pairs=$(spec products | python3 -I -c 'import json, sys; [print(p, n) for p, n in json.load(sys.stdin)]')
  while read -r product port; do names+=("$product"); done <<<"$pairs"
  step build-images yes bash "$SRC/products/deploy/build-release-images.sh" "${names[@]}" || return
  while read -r product port; do
    local extra=()
    [[ $product == headscale ]] && extra=(--origin "http://127.0.0.1:$port")
    if [[ $product == k8s ]]; then
      # A fresh device has no cluster credentials. Like the release installer, accept only the
      # state "no cluster configured" and then require the upstream management smoke to pass.
      if ! step "install-$product" no bash "$SRC/products/deploy/manage.sh" "$product" install \
        --skip-release-signature --port "$port" "${extra[@]}"; then
        step k8s-no-cluster-smoke yes bash "$HERE/k8s-no-cluster.sh" "$SRC" "$port"
      fi
    else
      step "install-$product" yes bash "$SRC/products/deploy/manage.sh" "$product" install \
        --skip-release-signature --port "$port" "${extra[@]}"
    fi
  done <<<"$pairs"
}

# wave1 entries: outage windows of the entry's URLs while the upgrade runs (data, never a check)
W1_STOP=$RUNNER_TEMP/wave1-probe.stop
W1_PIDS=()
wave1_probes_start() {
  local name url
  rm -f "$W1_STOP"
  while read -r name url; do
    python3 -I "$HERE/wave1/uptime-probe.py" "$url" "$OUT/downtime-$name.json" "$W1_STOP" >"$LOGS/probe-$name.log" 2>&1 &
    W1_PIDS+=($!)
  done < <(spec wave1.probes | python3 -I -c 'import json, sys; [print(p["name"], p["url"]) for p in json.load(sys.stdin)]')
  sleep 3 # a few up samples before the upgrade starts
}
wave1_probes_stop() {
  sleep 5
  touch "$W1_STOP"
  local pid
  for pid in "${W1_PIDS[@]}"; do wait "$pid" || true; done
  cat "$LOGS"/probe-*.log
}

recipe=$(spec recipe)
declare -F "recipe_$recipe" >/dev/null || { echo "packages.json names recipe '$recipe', which run-package.sh does not define" >&2; exit 2; }
if [[ -n $FROM_SHA ]]; then
  # 1. the earlier commit through the same recipe (informational steps), judged by from-healthy
  STEP_PREFIX=from- STEP_FORCE_INFO=1 "recipe_$recipe"
  step from-healthy yes python3 -I "$HERE/upgrade-data.py" healthy --timeout 420 || exit 1
  # wave1 entries (opt-in): the offline host render must reproduce the lock's install manifest
  W1_APP=$(spec wave1.render)
  if [[ -n $W1_APP ]]; then
    W1_LOCK_TREE=$RUNNER_TEMP/wave1-lock-tree
    mkdir -p "$W1_LOCK_TREE" && git -C "$SRC" archive HEAD | tar -x -C "$W1_LOCK_TREE"
    step wave1-render-lock yes python3 -I "$HERE/wave1/render-check.py" "$W1_APP" "$SRC" "$SRC" "$OUT/wave1-render-lock.json" || exit 1
  fi
  # 2. data written before the upgrade: a marker in every volume, a row in every PostgreSQL
  #    container, a Headscale user
  step data-seed yes python3 -I "$HERE/upgrade-data.py" seed --state "$OUT/upgrade-data.json" || exit 1
  # 3. "git pull" to the candidate in the same checkout, then the package's upgrade path
  step move-checkout yes move_checkout || exit 1
  upgrade_cmd=()
  while IFS= read -r word; do upgrade_cmd+=("$word"); done < <(spec upgrade | python3 -I -c 'import json, sys; [print(w) for w in json.load(sys.stdin)]')
  ((${#upgrade_cmd[@]})) || { echo "an upgrade_from entry needs an upgrade command list" >&2; exit 2; }
  export FRESH_HERE=$HERE FRESH_SRC=$SRC FRESH_OUT=$OUT  # for the optional wave1 hooks below
  W1_PRE=$(spec wave1.pre_upgrade)  # optional: a hand edit of a real installation, made before the upgrade
  if [[ -n $W1_PRE ]]; then step wave1-pre-upgrade yes bash "$HERE/$W1_PRE" || exit 1; fi
  [[ -z $W1_APP ]] || wave1_probes_start
  W1_WRAP=$(spec wave1.upgrade_wrapper)  # optional: a CI script that drives the upgrade (e.g. interrupts it)
  if [[ -n $W1_WRAP ]]; then
    step install-upgrade yes bash "$HERE/$W1_WRAP" "$SRC"
  else
    step install-upgrade yes bash "$SRC/${upgrade_cmd[0]}" "${upgrade_cmd[@]:1}"
  fi
  [[ -z $W1_APP ]] || wave1_probes_stop
  # 4. the candidate's own smoke after the upgrade, and the data written in step 2
  #    ("after_upgrade": "skip" when the wrapper went back to the old version on purpose)
  W1_AFTER=$(spec wave1.after_upgrade)
  [[ $W1_AFTER == skip ]] || step smoke-after-upgrade yes bash "$SRC/tests/smoke.sh"
  [[ $W1_AFTER == skip ]] || step data-verify yes python3 -I "$HERE/upgrade-data.py" verify --state "$OUT/upgrade-data.json" --checkout "$SRC"
  if [[ -n $W1_APP && $W1_AFTER != skip ]]; then
    step wave1-render-candidate yes python3 -I "$HERE/wave1/render-check.py" "$W1_APP" "$SRC" "$SRC" \
      "$OUT/wave1-render-candidate.json" --lock-tree "$W1_LOCK_TREE" \
      --expect-changed "$(spec wave1.expect_changed | python3 -I -c 'import json, sys; print(",".join(json.load(sys.stdin)))')"
  fi
  W1_POST=$(spec wave1.post_upgrade)  # optional: checks of that hand edit after the upgrade
  [[ -z $W1_POST ]] || step wave1-post-upgrade yes bash "$HERE/$W1_POST"
else
  "recipe_$recipe"
fi
if ((failed)); then
  echo "package $PKG: a required step failed"
  exit 1
fi
echo "package $PKG: every required step passed"
