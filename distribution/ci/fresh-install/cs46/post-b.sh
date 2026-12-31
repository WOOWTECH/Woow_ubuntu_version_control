#!/usr/bin/env bash
# CI only (throwaway runner). Case B of lead-only-wayback-code-server.md, for real: after a
# successful upgrade to 4.139.1-15 (from the hand-edited unit), go back to the hand-edited
# 4.139.1-8 unit from upgrade.sh's own snapshot (steps B1-B6), check the data and the connectors
# folder, then the optional data restore B7 (restore.sh of a NEW clone at the lock commit, from
# the backup upgrade.sh took). Outage windows and df are measured around every part.
set -euo pipefail
. "$FRESH_HERE/cs46/lib.sh"
RES=$OUT/cs46-wayback-b.json
bash "$H/odcs/cs-after-check.sh"
echo "-- settle (settings merge may restart once), then measure the upgraded state"
sleep 45
wait_healthy 300
echo "upgraded image: $(image_of)"
mark after-upgrade
python3 -I "$H/cs46/store-facts.py" >"$OUT/cs46-store-after-upgrade.json"
bk=$(find "$HOME/backups/woow-code-server" -mindepth 1 -maxdepth 1 -type d | sort | tail -n1)
echo "backup of this upgrade: ${bk/#$HOME/\~} ($(du -sB1M "$bk" | cut -f1) MiB)"
connector_check
podman exec code-server sh -c 'echo written-on-4.139.1-15 > /data/pi-agent/connectors-primary/.cs46-after-upgrade'
echo "marker written on 4.139.1-15 (must survive B1-B6, must be gone after the B7 data restore)"

echo "== B1: the newest snapshot holds the hand-edited unit"
snap=$(find "$STATE/rollback" -mindepth 1 -maxdepth 1 -type d | sort | tail -n1)
n=$(grep -c connectors-primary "$snap/files$UNIT")
[[ $n == 1 ]] || { echo "snapshot unit has $n connectors-primary lines" >&2; exit 1; }
echo "snapshot ${snap##*/}: connectors-primary lines = $n"
podman image exists "$OLD_REF" || { echo "the old image is gone before the way back" >&2; exit 1; }
echo "old image present locally before the way back (the start cannot have pulled it)"
probe_start wayback-b
t0=$(date +%s.%N)
echo "== B2: stop"
systemctl --user stop code-server.service
echo "== B3: snapshot files back, manifest back, pending-restart gone"
while IFS= read -r -d '' f; do
  rel=${f#"$snap/files"}
  mkdir -p -- "${rel%/*}"
  cp -p -- "$f" "$rel"
  echo "restored ${rel/#$HOME/\~}"
done < <(find "$snap/files" -type f -print0)
cp -p -- "$snap/manifest" "$STATE/manifest"
rm -f -- "$STATE/pending-restart"
echo "== B4: package-dir removed"
rm -f -- "$CFG/package-dir"
echo "== B5: daemon-reload, start, wait healthy"
systemctl --user daemon-reload
systemctl --user start code-server.service
wait_healthy 900
code=$(http_code)
t1=$(date +%s.%N)
probe_stop wayback-b
echo "healthz $code; B2..B5 took $(python3 -I -c 'import sys; print(round(float(sys.argv[2]) - float(sys.argv[1]), 1))' "$t0" "$t1") s"
[[ $code == 200 ]]
echo "== B6: before-hashes, image, connectors, data"
check_before
img=$(image_of)
[[ $img == "$(cat "$OUT/cs46-old-image.txt")" ]] || { echo "image after the way back: $img" >&2; exit 1; }
echo "image after the way back: $img (= the old image, no pull: $(podman image inspect --format '{{.Id}}' "$OLD_REF" | cut -c1-12))"
connector_check
got=$(podman exec code-server cat /data/pi-agent/connectors-primary/.cs46-after-upgrade)
[[ $got == written-on-4.139.1-15 ]]
echo "data written on 4.139.1-15 is still there after B1-B6"
python3 -I "$H/upgrade-data.py" verify --state "$OUT/upgrade-data.json"
[[ ! -e $CFG/package-dir ]] && echo "package-dir gone"
echo "extra env left: $( [[ -e $CFG/woow-code-server-extra.env ]] && echo yes || echo no) (ignored by the old unit)"
echo "failed user units after 35 s: $(failed_units)"
mark after-wayback-b

echo "== B7: data restore from the upgrade's backup with restore.sh of a NEW clone at the lock commit"
lock=$HOME/cs46-lock-checkout
git init -q "$lock"
git -C "$lock" remote add origin https://github.com/WOOWTECH/Woow_podman_code_server_package.git
git -C "$lock" fetch -q --depth 1 origin e7dbbea1a184dc61289f89af29d3228d3dae9fe1
git -C "$lock" -c advice.detachedHead=false checkout -q --detach FETCH_HEAD
[[ $(git -C "$lock" rev-parse HEAD) == e7dbbea1a184dc61289f89af29d3228d3dae9fe1 ]]
echo "lock clone at $(git -C "$lock" rev-parse --short=12 HEAD), VERSION $(cat "$lock/VERSION")"
probe_start wayback-b7
t0=$(date +%s.%N)
bash "$lock/scripts/restore.sh" "$bk" --yes
wait_healthy 900
t1=$(date +%s.%N)
probe_stop wayback-b7
echo "restore.sh took $(python3 -I -c 'import sys; print(round(float(sys.argv[2]) - float(sys.argv[1]), 1))' "$t0" "$t1") s"
if podman exec code-server test -e /data/pi-agent/connectors-primary/.cs46-after-upgrade; then
  echo "the 4.139.1-15 marker survived the restore: the data was not restored" >&2; exit 1
fi
echo "data back at the backup's state (the 4.139.1-15 marker is gone)"
connector_check
python3 -I "$H/upgrade-data.py" verify --state "$OUT/upgrade-data.json"
check_before
[[ $(image_of) == "$(cat "$OUT/cs46-old-image.txt")" ]]
echo "failed user units after 35 s: $(failed_units)"
mark after-restore-b7

echo "== disk: what removing the 4.139.1-15 image frees (not in use after the way back)"
newid=$(podman image inspect --format '{{.Id}}' localhost/woow-code-server:4.139.1-15)
podman untag "$newid"
podman rmi "$newid" >/dev/null
echo "removed ${newid:0:12}"
mark after-rmi-new
python3 -I "$H/cs46/store-facts.py" >"$OUT/cs46-store-end.json"
sampler_stop
python3 -I "$H/cs46/df-summary.py" "$MARKS" "$SAMPLES" >"$OUT/cs46-df-summary.json"
cat "$OUT/cs46-df-summary.json"
echo "case B rehearsal: every step passed"
