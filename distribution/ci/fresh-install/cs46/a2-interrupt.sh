#!/usr/bin/env bash
# CI only (throwaway runner). Case A2 of lead-only-wayback-code-server.md, for real: run the
# target's scripts/upgrade.sh without the release image, press "Ctrl-C" (SIGINT to its process
# group, as a terminal does) shortly after install.sh prints its "building" line, check the
# interrupted state the way-back file describes, then do steps A2.1-A2.5 and check data and the
# connectors folder.
#   a2-interrupt.sh <checkout at the target commit>
set -euo pipefail
SRC=${1:?usage: a2-interrupt.sh <checkout>}
. "$FRESH_HERE/cs46/lib.sh"
RUNLOG=$LOGS/cs46-a2-upgrade.log
t_start=$(date +%s.%N)
# A background job of a non-interactive shell starts with SIGINT ignored, and bash keeps a signal
# that was ignored on entry ignored: reset it to the default and start a new session (= a
# terminal's foreground process group), then exec upgrade.sh in it.
python3 -I -c 'import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); signal.signal(signal.SIGQUIT, signal.SIG_DFL); os.setsid(); os.execvp("bash", ["bash", sys.argv[1]])' \
  "$SRC/scripts/upgrade.sh" >"$RUNLOG" 2>&1 </dev/null &
pid=$!
for _ in $(seq 1 900); do
  grep -q 'building localhost/woow-code-server:4.139.1-15' "$RUNLOG" && break
  kill -0 "$pid" 2>/dev/null || break
  sleep 1
done
grep -q 'building localhost/woow-code-server:4.139.1-15' "$RUNLOG" || { echo 'no building line; upgrade.sh ended first' >&2; cat "$RUNLOG"; exit 1; }
echo "building line seen; letting the build run 45 s before Ctrl-C"
sleep 45
mark during-build
t_int=$(date +%s.%N)
pgid=$(ps -o pgid= "$pid" | tr -d ' ')
[[ $pgid == "$pid" ]] || { echo "upgrade.sh is not in its own process group ($pgid vs $pid)" >&2; exit 1; }
kill -INT -- "-$pgid"
rc=0
wait "$pid" || rc=$?
echo "upgrade.sh exit status after Ctrl-C: $rc"
sed "s|$HOME|~|g" "$RUNLOG" | tail -n 25
sleep 2
echo "== state after the interrupt"
CASE=A2
if grep -q 'rolling back' "$RUNLOG"; then CASE=A; echo 'NOTE: upgrade.sh ran its automatic rollback (case A, not A2)'; fi
st=$(systemctl --user is-active code-server.service || true)
echo "code-server.service: $st (case $CASE)"
echo "$CASE" >"$OUT/cs46-a2-case.txt"
if [[ $CASE == A2 && $st == active ]]; then echo 'code-server is running although no rollback ran' >&2; exit 1; fi
check_before
echo "unit files unchanged (hand-edited unit still installed)"
[[ -e $CFG/package-dir ]] && echo "package-dir: written by install.sh (A2.1 removes it)" || echo "package-dir: not written"
pgrep -f 'podman build' >/dev/null && echo 'a podman build process is still running' || echo 'no podman build process left'
[[ -e $STATE/lock.d ]] && echo "lock.d left behind" || echo "lock.d released"
mark after-interrupt

echo "== A2.1 rm package-dir"
rm -f -- "$CFG/package-dir"
echo "== A2.2 start (no daemon-reload: no unit changed), wait healthy, healthz"
podman image exists "$OLD_REF" && echo "old image present locally (no pull needed)"
systemctl --user start code-server.service
wait_healthy 900
code=$(http_code)
t_ok=$(date +%s.%N)
[[ $code == 200 ]]
python3 -I - "$t_start" "$t_int" "$t_ok" >"$OUT/cs46-a2-timing.json" <<'PY'
import json, sys
s, i, o = map(float, sys.argv[1:4])
print(json.dumps({'upgrade_start_to_ctrl_c_s': round(i - s, 1), 'ctrl_c_to_healthy_s': round(o - i, 1),
                  'upgrade_start_to_healthy_s': round(o - s, 1)}))
PY
cat "$OUT/cs46-a2-timing.json"
echo "== A2.3 hashes, image, connectors, data"
check_before
img=$(image_of)
[[ $img == "$(cat "$OUT/cs46-old-image.txt")" ]] || { echo "image after A2: $img" >&2; exit 1; }
echo "image $img (the old one)"
connector_check
python3 -I "$H/upgrade-data.py" verify --state "$OUT/upgrade-data.json"
echo "== A2.4 extra env file left for the next attempt: $( [[ -e $CFG/woow-code-server-extra.env ]] && echo present || echo absent)"
echo "== A2.5 half-built images: new IDs since the upgrade start, not used by a container"
mark before-a2-5
podman images -a --format '{{.ID}}' | sort -u >"$RUNNER_TEMP/cs46-images-after.txt"
used=$(podman ps -a --format '{{.ImageID}}' | cut -c1-12 | sort -u)
mapfile -t new < <(comm -13 "$OUT/cs46-images-before.txt" "$RUNNER_TEMP/cs46-images-after.txt")
echo "new image IDs: ${#new[@]}"
# An interrupted podman build leaves its working containers (status "Storage", podman ps --external);
# they hold the half-built images. Remove the ones that did not exist before the upgrade first.
podman ps -a --external --format '{{.ID}} {{.Status}}' | awk '$2 == "Storage" {print $1}' | sort -u >"$RUNNER_TEMP/cs46-ext-after.txt"
mapfile -t ext < <(comm -13 "$OUT/cs46-ext-before.txt" "$RUNNER_TEMP/cs46-ext-after.txt")
echo "build working containers left by the interrupted build: ${#ext[@]} (before the upgrade: $(grep -c . "$OUT/cs46-ext-before.txt" || true))"
for id in "${ext[@]}"; do
  if podman rm "$id" >/dev/null 2>&1; then echo "podman rm $id: ok"
  elif podman rm -f "$id" >/dev/null 2>&1; then echo "podman rm $id failed; podman rm -f $id: ok"
  else echo "could not remove build container $id"; fi
done
mark after-a2-5-containers
for pass in 1 2 3 4 5; do # children first: an image with dependent children is refused, try again
  for id in "${new[@]}"; do
    podman image exists "$id" || continue
    if grep -qx "${id:0:12}" <<<"$used"; then echo "keep $id (in use)"; continue; fi
    if podman rmi "$id" >/dev/null 2>&1; then echo "pass $pass: removed $id"; fi
  done
done
left=0
for id in "${new[@]}"; do podman image exists "$id" && left=$((left + 1)); done
echo "new image IDs left: $left"
podman ps -a --external --format '{{.ID}} {{.Status}}' | awk '$2 == "Storage"' | wc -l | sed 's/^/build working containers left: /'
mark after-a2-5
echo "failed user units after 35 s: $(failed_units)"
python3 -I "$H/cs46/store-facts.py" >"$OUT/cs46-store-end.json"
sampler_stop
python3 -I "$H/cs46/df-summary.py" "$MARKS" "$SAMPLES" >"$OUT/cs46-df-summary.json"
cat "$OUT/cs46-df-summary.json"
echo "case A2 rehearsal: every step passed"
