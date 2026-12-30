#!/usr/bin/env bash
# CI ONLY (throwaway GitHub-hosted runner; uses sudo, replaces the user manager's private socket).
# Never run this on a real machine.
#
# Moving a hand-installed podman-hc-watchdog to the package way (Woow_podman_hc_watchdog scripts/install.sh):
#   align-test.sh <scenario> <package checkout> <legacy source checkout or -> <results dir>
# scenario: upgrade-pin | upgrade-head  (hand-made layout first, then the package install over it, then the way back)
#           clean-pin   | clean-head    (no watchdog before; clean-head also starts with no container at all)
#
# 1. rootless podman under a systemd user manager (linger), images by digest only;
# 2. a Quadlet stand-in workload whose health check can be made to fail (HealthOnFailure=kill, Restart=always);
# 3. upgrade-*: the hand-made layout (make-legacy.py), enabled and run once by its timer;
# 4. scripts/install.sh --yes (upgrade-*: --extra-store for the hard-coded store) and its checks: files equal the
#    package, replaced files backed up, exactly one watchdog (3 unit files, 1 timer, 1 path, 2 enable links),
#    the timer and path unit not restarted, state kept, the first timer run afterwards succeeds;
# 5. heal: the stand-in's healthcheck timer is stopped (as in the socket incident) and its check fails: the
#    installed service must recreate the timer, run the check first, the failing check kills the container and
#    systemd restarts it; then the November 2026 socket incident (watchdog-heal-test.sh of fresh-install);
# 6. upgrade-*: the way back (files from the install's backup folder) and one more successful run.
# Writes results.json (one entry per check) and log files; exit 1 when a check failed.
set -uo pipefail
scenario=$1 pkg=$(cd "$2" && pwd -P) legacy_src=$3 out=$4
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p "$out"
NAME=podman-hc-watchdog
UNIT_DIR=$HOME/.config/systemd/user
BIN=$HOME/.local/bin/$NAME
STATE=$HOME/.local/state/$NAME
EXTRA_REL=.lab-store/storage
BUSYBOX=docker.io/library/busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028
BUSYBOX_MIRROR=mirror.gcr.io/library/busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028
NGINX=docker.io/nginxinc/nginx-unprivileged@sha256:5aea7cc516b419e3526f47dd1531be31a56a046cfe44754d94f9383e13e2ee99
NGINX_TAG=docker.io/nginxinc/nginx-unprivileged:1.29.3-alpine   # the name watchdog-heal-test.sh runs
case $scenario in upgrade-*) legacy=1 ;; *) legacy=0 ;; esac
[[ $scenario == clean-head ]] && empty_first=1 || empty_first=0

[[ ${GITHUB_ACTIONS:-} == true ]] || { echo 'CI only'; exit 2; }
results=$out/results.jsonl
: >"$results"
fails=0
rec() { # rec <PASS|FAIL> <name> [detail]
  python3 -I -c 'import json,sys; print(json.dumps(dict(result=sys.argv[1], check=sys.argv[2], detail=sys.argv[3])))' \
    "$1" "$2" "${3:-}" >>"$results"
  printf '%s %s%s\n' "$1" "$2" "${3:+ ($3)}"
  [[ $1 == PASS ]] || fails=$((fails + 1))
}
check() { local what=$1; shift; if "$@"; then rec PASS "$what"; else rec FAIL "$what"; fi; }
section() { printf '\n== %s\n' "$*"; }
prop() { systemctl --user show "$1" -p "$2" --value; }
sha() { sha256sum "$1" | cut -c1-64; }
mono() { awk '{printf "%d", $1 * 1000000}' /proc/uptime; }
timer_active() { [[ $(systemctl --user is-active "$1.timer" 2>/dev/null) == active ]]; }
wait_for() { # wait_for <seconds> <command...>
  local n=$1 i; shift
  for ((i = 0; i < n; i++)); do "$@" && return 0; sleep 1; done
  return 1
}
cid_of() { podman inspect -f '{{.Id}}' hc-standin 2>/dev/null; }
healthy() { [[ $(podman inspect -f '{{.State.Health.Status}}' hc-standin 2>/dev/null) == healthy ]]; }
standin_timer() { local c; c=$(cid_of) && timer_active "$c"; }
svc_journal() { journalctl --user -u "$NAME.service" --no-pager -o short-iso 2>/dev/null; }
last_exit() { prop "$NAME.service" ExecMainExitTimestampMonotonic; }
run_service() { # start the installed unit for real and wait for it to finish
  systemctl --user start "$NAME.service"
  wait_for 120 bash -c "[[ \$(systemctl --user show $NAME.service -p ActiveState --value) != activating ]]"
  [[ $(prop "$NAME.service" Result) == success ]]
}
one_watchdog() { # exactly one watchdog: 3 unit files (all in the user unit dir), 1 timer, 1 path, 2 enable links
  local files links timers paths
  files=$(find "$HOME/.config/systemd" "$HOME/.local/share/systemd" /etc/systemd/user /usr/lib/systemd/user \
    -name "*hc-watchdog*" ! -type l 2>/dev/null | sort)
  links=$(find "$HOME/.config/systemd" -name "*hc-watchdog*" -type l 2>/dev/null | sort)
  timers=$(systemctl --user list-units --all --plain --no-legend --type=timer | grep -c 'hc-watchdog')
  paths=$(systemctl --user list-units --all --plain --no-legend --type=path | grep -c 'hc-watchdog')
  printf 'unit files:\n%s\nenable links:\n%s\ntimers %s, path units %s\n' "$files" "$links" "$timers" "$paths"
  [[ $(wc -l <<<"$files") == 3 && $(grep -c "^$UNIT_DIR/$NAME\.\(service\|timer\|path\)$" <<<"$files") == 3 &&
    $(wc -l <<<"$links") == 2 && $timers == 1 && $paths == 1 ]] &&
    [[ $(readlink -f "$UNIT_DIR/timers.target.wants/$NAME.timer") == "$UNIT_DIR/$NAME.timer" &&
      $(readlink -f "$UNIT_DIR/default.target.wants/$NAME.path") == "$UNIT_DIR/$NAME.path" ]] &&
    prop "$NAME.service" ExecStart | grep -qF "$BIN"
}
no_reload_needed() {
  local u
  for u in "$NAME.service" "$NAME.timer" "$NAME.path"; do [[ $(prop "$u" NeedDaemonReload) == no ]] || return 1; done
}

# ---- 1. host -----------------------------------------------------------------------------------------------
section "1. rootless podman host ($scenario)"
user=$(id -un) uid=$(id -u)
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq podman uidmap dbus-user-session >/dev/null || { rec FAIL 'apt-get install podman'; exit 1; }
sudo loginctl enable-linger "$user"
wait_for 60 test -S "/run/user/$uid/systemd/private" || { rec FAIL 'user manager started'; exit 1; }
export XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus
systemctl --user start dbus.socket || true
if ! podman unshare true 2>/dev/null; then
  sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 >/dev/null
fi
podman unshare true || { rec FAIL 'rootless user namespace'; exit 1; }
printf '%s; %s; %s\n' "$(podman --version)" "$(systemctl --version | head -n1)" "$(python3 --version)"
pulled=''
for ref in "$BUSYBOX" "$BUSYBOX_MIRROR"; do
  for _ in 1 2 3; do podman pull -q "$ref" >/dev/null && { pulled=$ref; break 2; }; sleep 5; done
done
[[ -n $pulled ]] || { rec FAIL 'pull busybox by digest'; exit 1; }
for _ in 1 2 3; do podman pull -q "$NGINX" >/dev/null && break; sleep 5; done
podman tag "$NGINX" "$NGINX_TAG" || { rec FAIL 'pull nginx-unprivileged by digest'; exit 1; }
podman rmi -f "$NGINX" >/dev/null 2>&1 || true

# The stand-in workload (Quadlet, as every workload on the reference layout): healthy while ~/hc-standin/ok exists.
mkdir -p "$HOME/hc-standin" "$HOME/.config/containers/systemd"
touch "$HOME/hc-standin/ok"
cat >"$HOME/.config/containers/systemd/hc-standin.container" <<EOF
[Unit]
Description=stand-in workload with a health check that can be made to fail

[Container]
Image=$pulled
ContainerName=hc-standin
Exec=sleep infinity
Network=none
Volume=%h/hc-standin:/flag:z
HealthCmd=test -f /flag/ok
HealthInterval=10s
HealthRetries=1
HealthOnFailure=kill

[Service]
Restart=always
RestartSec=2
EOF
start_standin() {
  systemctl --user daemon-reload
  systemctl --user start hc-standin.service
  check 'stand-in container turns healthy' wait_for 90 healthy
  check 'podman made the stand-in healthcheck timer' wait_for 30 standin_timer
}
if ((empty_first)); then
  check 'empty host: no container' test -z "$(podman ps -aq)"
else
  section '2. stand-in workload'
  start_standin
fi

# ---- 3. the hand-made layout --------------------------------------------------------------------------------
declare -A legacy_sha=()
if ((legacy)); then
  section '3. hand-made watchdog layout'
  python3 -I "$here/make-legacy.py" "$legacy_src" "$out/legacy-files" "$EXTRA_REL" || { rec FAIL 'make-legacy'; exit 1; }
  mkdir -p "$HOME/.local/bin" "$UNIT_DIR" "$HOME/$EXTRA_REL"
  install -m 755 "$out/legacy-files/$NAME" "$BIN"
  # The hand-made units on the reference layout are group-writable (mode 664, umask 002).
  for u in service timer path; do install -m 664 "$out/legacy-files/$NAME.$u" "$UNIT_DIR/$NAME.$u"; done
  for f in "$BIN" "$UNIT_DIR/$NAME.service" "$UNIT_DIR/$NAME.timer" "$UNIT_DIR/$NAME.path"; do legacy_sha[$f]=$(sha "$f"); done
  # History the hand-made build had written (must survive the move).
  mkdir -p "$STATE/incidents/20260101-000000-seed" && chmod 700 "$STATE"
  echo 'seed: an action of the hand-made build' >"$STATE/actions.log"
  echo 'seed incident' >"$STATE/incidents/20260101-000000-seed/summary.txt"
  systemctl --user daemon-reload
  systemctl --user enable --now "$NAME.timer" "$NAME.path"
  check 'hand-made: the timer started its first run (OnActiveSec=1min) and it succeeded' \
    wait_for 150 bash -c "[[ \$(systemctl --user show $NAME.service -p ExecMainExitTimestampMonotonic --value) != 0 && \$(systemctl --user show $NAME.service -p Result --value) == success && -f $STATE/status.json ]]"
  check 'hand-made: exactly one watchdog' one_watchdog
fi

# ---- 4. the package install ---------------------------------------------------------------------------------
section "4. scripts/install.sh at $(git -C "$pkg" rev-parse HEAD)"
timer_enter=$(prop "$NAME.timer" ActiveEnterTimestampMonotonic)
path_enter=$(prop "$NAME.path" ActiveEnterTimestampMonotonic)
args=(--yes)
# shellcheck disable=SC2088 # literal ~/: the watchdog expands it, the stores file stays portable
((legacy)) && args+=(--extra-store "~/$EXTRA_REL")
if ((legacy)); then
  # The plan's step 1: the dry run must list exactly these actions (and change nothing).
  bash "$pkg/scripts/install.sh" --dry-run "${args[@]:1}" >"$out/dry-run.log" 2>&1
  drc=$?
  cat "$out/dry-run.log"
  check 'dry run exits 0' test "$drc" -eq 0
  grep -o '\[dry-run\] .*' "$out/dry-run.log" | sed "s#$HOME#~#g" >"$out/dry-run-actions.txt"
  printf '%s\n' \
    "[dry-run] would update ~/.local/bin/$NAME" \
    "[dry-run] would update ~/.config/systemd/user/$NAME.service" \
    "[dry-run] would chmod 644 ~/.config/systemd/user/$NAME.timer" \
    "[dry-run] would chmod 644 ~/.config/systemd/user/$NAME.path" \
    "[dry-run] would create ~/.config/$NAME/stores (no extra store)" \
    "[dry-run] would add ~/$EXTRA_REL to ~/.config/$NAME/stores" >"$out/dry-run-expected.txt"
  check 'dry run lists exactly the plan step 1 actions (incl. chmod 644 of timer and path)' \
    diff -u "$out/dry-run-expected.txt" "$out/dry-run-actions.txt"
  check 'dry run changed nothing (modes still 664, no stores file)' \
    bash -c "[[ \$(stat -c %a $UNIT_DIR/$NAME.timer $UNIT_DIR/$NAME.path | sort -u) == 664 && ! -e $HOME/.config/$NAME/stores ]]"
fi
before_install=$(mono)
bash "$pkg/scripts/install.sh" "${args[@]}" >"$out/install.log" 2>&1
rc=$?
cat "$out/install.log"
check 'install.sh exits 0' test "$rc" -eq 0
for pair in "bin/$NAME:$BIN" "systemd/$NAME.service:$UNIT_DIR/$NAME.service" "systemd/$NAME.timer:$UNIT_DIR/$NAME.timer" "systemd/$NAME.path:$UNIT_DIR/$NAME.path"; do
  check "installed ${pair%%:*} equals the package" cmp -s "$pkg/${pair%%:*}" "${pair#*:}"
done
check 'modes after the install: program 755, the three units 644' \
  test "$(stat -c %a "$BIN" "$UNIT_DIR/$NAME.service" "$UNIT_DIR/$NAME.timer" "$UNIT_DIR/$NAME.path" | tr '\n' ' ')" = '755 644 644 644 '
sha256sum "$BIN" "$UNIT_DIR/$NAME".* | sed "s#$HOME#~#" | tee "$out/installed-sha256.txt"
check 'exactly one watchdog after the install' one_watchdog
check 'timer and path unit enabled' test "$(systemctl --user is-enabled "$NAME.timer" "$NAME.path" | sort -u)" = enabled
check 'no unit needs a daemon-reload' no_reload_needed
check 'stores file exists' test -f "$HOME/.config/$NAME/stores"
if ((legacy)); then
  bk=$(find "$STATE/backup" -mindepth 1 -maxdepth 1 -type d 2>/dev/null)
  ls -l "$bk" 2>&1
  check 'one backup folder' test "$(wc -l <<<"$bk")" -eq 1 -a -n "$bk"
  check 'backup holds the hand-made program' test "$(sha "$bk/$NAME" 2>/dev/null)" = "${legacy_sha[$BIN]}"
  check 'backup holds the hand-made .service' test "$(sha "$bk/$NAME.service" 2>/dev/null)" = "${legacy_sha[$UNIT_DIR/$NAME.service]}"
  check 'unchanged .timer and .path not backed up (identical bytes)' test ! -e "$bk/$NAME.timer" -a ! -e "$bk/$NAME.path"
  check 'timer not restarted by the install (no gap)' test "$(prop "$NAME.timer" ActiveEnterTimestampMonotonic)" = "$timer_enter"
  check 'path unit not restarted by the install (no gap)' test "$(prop "$NAME.path" ActiveEnterTimestampMonotonic)" = "$path_enter"
  check 'stores file lists the hard-coded extra store' grep -qxF "~/$EXTRA_REL" "$HOME/.config/$NAME/stores"
  check 'state kept: actions.log history' grep -q '^seed: ' "$STATE/actions.log"
  check 'state kept: incident captures' test -f "$STATE/incidents/20260101-000000-seed/summary.txt"
fi
check 'first timer run after the install succeeded' \
  wait_for 200 bash -c "(( \$(systemctl --user show $NAME.service -p ExecMainExitTimestampMonotonic --value) > $before_install )) && [[ \$(systemctl --user show $NAME.service -p Result --value) == success ]]"
cat "$STATE/status.json" 2>/dev/null
check 'status.json without error' python3 -I -c 'import json,sys; s=json.load(open(sys.argv[1])); sys.exit(0 if s.get("socket")=="ok" and "error" not in s else 1)' "$STATE/status.json"

# ---- 5. heal ------------------------------------------------------------------------------------------------
section '5. heal: a lost healthcheck timer and a failing check'
if ((empty_first)); then start_standin; fi
old=$(cid_of)
started=$(podman inspect -f '{{.State.StartedAt.Unix}}' hc-standin)
wait=$((started + 125 - $(date +%s)))
((wait > 0)) && { echo "waiting ${wait}s: the watchdog only counts a timer as missing after 120 s of uptime"; sleep "$wait"; }
systemctl --user stop "$old.timer"
check 'stand-in timer gone after a stop by hand (as in the socket incident)' bash -c "! systemctl --user is-active --quiet $old.timer"
rm -f "$HOME/hc-standin/ok"
mark=$(date '+%Y-%m-%d %H:%M:%S')
check 'the installed service run succeeds' run_service
journalctl --user -u "$NAME.service" --since "$mark" --no-pager -o cat | tee "$out/heal-run.log"
check 'it ran the check first (on failure: kill) and it failed' grep -q 'hc-standin: one healthcheck before its timer (on failure: kill): rc=[1-9]' "$out/heal-run.log"
check 'it recreated the timer' grep -q 'hc-standin: healthcheck timer created' "$out/heal-run.log"
check 'the failing check killed the stand-in and systemd started a new one' \
  wait_for 90 bash -c "c=\$(podman inspect -f '{{.Id}}' hc-standin 2>/dev/null) && [[ -n \$c && \$c != $old ]]"
touch "$HOME/hc-standin/ok"
check 'the new stand-in turns healthy' wait_for 90 healthy
check 'the new stand-in has its healthcheck timer' wait_for 30 standin_timer
echo "stand-in restarts by systemd: $(prop hc-standin.service NRestarts)"
check 'the November 2026 socket incident is healed (fresh-install watchdog-heal-test.sh)' \
  bash "$here/../fresh-install/watchdog-heal-test.sh"
check 'still exactly one watchdog after the heals' one_watchdog

# ---- 6. the way back ----------------------------------------------------------------------------------------
if ((legacy)); then
  section '6. the way back: the files from the install backup'
  cp -p "$bk/$NAME" "$BIN"
  cp -p "$bk/$NAME.service" "$UNIT_DIR/$NAME.service"
  rm -f "$HOME/.config/$NAME/stores" && rmdir "$HOME/.config/$NAME"
  systemctl --user daemon-reload
  ok=1
  for f in "${!legacy_sha[@]}"; do [[ $(sha "$f") == "${legacy_sha[$f]}" ]] || { echo "differs: $f"; ok=0; }; done
  check 'way back: all four files equal the hand-made build again' test "$ok" -eq 1
  check 'way back: program 755 and .service 664 again (cp -p keeps the backup mode)' \
    test "$(stat -c %a "$BIN" "$UNIT_DIR/$NAME.service" | tr '\n' ' ')" = '755 664 '
  check 'way back: timer and path active' systemctl --user is-active --quiet "$NAME.timer" "$NAME.path"
  check 'way back: the hand-made service run succeeds' run_service
  check 'way back: exactly one watchdog' one_watchdog
fi

section 'result'
python3 -I -c '
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
json.dump(dict(scenario=sys.argv[2], package_commit=sys.argv[3], checks=rows,
               passed=sum(r["result"] == "PASS" for r in rows), failed=sum(r["result"] != "PASS" for r in rows)),
          open(sys.argv[4], "w"), indent=1)' "$results" "$scenario" "$(git -C "$pkg" rev-parse HEAD)" "$out/results.json"
svc_journal | grep -v health_status >"$out/watchdog-journal.log" || true
sha256sum "$out"/*.log "$out"/*.json >"$out/SHA256SUMS" 2>/dev/null || true
echo "failed checks: $fails"
((fails == 0))
