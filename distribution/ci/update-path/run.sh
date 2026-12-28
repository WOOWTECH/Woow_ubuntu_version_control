#!/usr/bin/env bash
# distribution/ci/update-path/run.sh: the reference machine's next maintenance step (the Cockpit add-ons release
# pinned in owner-sudo-step.sh, then EMQX, then Nextcloud, one at a time), really run on a throwaway GitHub-hosted
# runner. CI only: it changes the machine it runs on (apt, sudo, systemd --user, podman) and must never run on a real
# device.
#
#   run.sh <phase>
#
# Phases, in the order of .github/workflows/update-path-e2e.yml:
#   prep platform userenv cockpit-before apporo-before emqx-before nextcloud-before office-before testdata
#   probes-start step1 check1 step2 check2 settings-save step3 check3 final
# EMQX and Nextcloud are the package candidates of this run: the commits of two pull request merge refs that the
# workflow's job 'candidates' resolves once (candidates.py; see CANDIDATE_* below), so that every sample tests the
# same commits. Jobs of their own: repro-emqx (the EMQX password-in-log finding: reproduced with the installed
# 937ab4b1, then the EMQX candidate's upgrade and restarts under the same load), measure-nextcloud (retired: it
# measured the Nextcloud app stall of the package before its fix; its last results are those of run 52175936288).
#
# The before state is what the release lock 2026.12.27-rc1 (and its provenance) records for the reference machine.
# The steps are the commands of the written procedure (rehearse apply-plan.md and owner-sudo-step.md), with the
# host paths replaced by job paths. Every check lands in $UPDATE_PATH_WORK/results/checks.jsonl; a phase fails when
# one of its must-pass checks failed. Generated credentials stay in $UPDATE_PATH_WORK/private (never uploaded).
set -euo pipefail
HERE=$(cd -- "${BASH_SOURCE[0]%/*}" && pwd -P)
REPO_ROOT=$(cd -- "$HERE/../../.." && pwd -P)
WORK=${UPDATE_PATH_WORK:?set UPDATE_PATH_WORK to a scratch directory}
RES=$WORK/results
PRIV=$WORK/private
LOCK=$REPO_ROOT/distribution/releases/2026.12.27-rc1/lock.json
OWNER=$(id -un)
# The second sudo account: Cockpit refuses the main account (disallowed-users), so the owner's terminal in Cockpit
# runs as another sudo account that cannot read the main account's home. The owner step runs from that account.
ADMIN=ci-admin
# A documentation-range address on a dummy interface stands in for the reference machine's LAN address
# (EMQX binds its ports to it; Nextcloud's public URL uses it so Collabora's container can call back).
LAN_IP=192.0.2.10
SETTLE=20

# Pins: what the reference machine runs (release lock 2026.12.27-rc1 + provenance) and the procedure's targets.
COCKPIT_BEFORE=457111554ef10b6ded26b2e901394637082fb87f   # release 2026.12.12.2
COCKPIT_HOSTLOCAL=29befbc9117357f179affaa36475e9b4204d6f07 # apps page files copied in by hand (provenance)
COCKPIT_HOSTLOCAL_FILES='app-settings.js apps.css'         # those files (apps-catalog/), byte-identical to that commit
# The release the owner block installs: the same three values as PIN_COMMIT, PIN_TREE and PIN_VERSION in
# owner-sudo-step.sh. refresh-cockpit-pin.py rewrites both (and expected-cockpit-after.sha256) for a newer release.
COCKPIT_AFTER=6c24bd78f4abce4fdd062e6e697bec2a6aac3e45
COCKPIT_AFTER_TREE=902bcf94deb8a1aa1659a903dbed33319f508887
COCKPIT_AFTER_VERSION=2026.12.28.1
COCKPIT_AFTER_RE=${COCKPIT_AFTER_VERSION//./\\.} # the version as a regular expression (dots escaped)
# The Apporo parallel entrance of the reference machine records this source commit: main's merge of release
# 2026.12.12.2, the same tree as COCKPIT_BEFORE. Its configuration keys and ports are the reference machine's; the
# public origin is a placeholder (the entrance only answers on loopback here).
COCKPIT_APPORO=6cb2ca08b58e2d4d27f44c7518c0da51796421b4
APPORO_CONFIG=/etc/cockpit/parallel-ingress-config/apporo.json
NC_APP_IMAGE=localhost/woow-nextcloud:35.0.1-office2
APPORO_URL=http://127.0.0.1:29092
APPORO_IMAGE=docker.io/nginxinc/nginx-unprivileged@sha256:5aea7cc516b419e3526f47dd1531be31a56a046cfe44754d94f9383e13e2ee99
# Node.js for the two Pi gateway units of that entrance (the reference machine runs Node 20.20.2 at /usr/bin/node).
NODE_VERSION=20.20.2
NODE_SHA256=df770b2a6f130ed8627c9782c988fda9669fa23898329a61a871e32f965e007d # official SHASUMS256.txt, linux-x64.tar.xz
EMQX_BEFORE=937ab4b15fb7d33ce89befa988cde3d1db4741b8
NC_BEFORE=19a76095e00f80167453856295c0b26b4f38beae
# maint/image-v1 before the restart fix (the step-3 target of the runs up to 52175936288); only the retired
# measurement phase uses it.
NC_AFTER=284266aa33c1e56ba569f82ee1e0e83afcee1c22
# The package candidates: EMQX = the commit of Woow_podman_emqx refs/pull/24/merge (main + the start gate of the MQTT
# listeners, PR #24), Nextcloud = the commit of Woow_podman_nextcloud refs/pull/17/merge (maint/image-v1 + the wait
# after restarts and the bridge MAC pin, PR #17). Once a pull request is merged its merge ref is gone and the
# candidate is the base branch head (candidates.py; EMQX PR #24 was merged on 2026-12-28: EMQX = main). The workflow
# passes CANDIDATE_<APP>_SHA, _TREE, _PARENTS and _REF from its job 'candidates'; a run by hand resolves them once
# per job (candidates_load).
EMQX_PR=24
NC_PR=17
EMQX_CAND='' EMQX_CAND_TREE='' EMQX_CAND_PARENTS='' NC_CAND='' NC_CAND_TREE='' NC_CAND_PARENTS=''
EMQX_CAND_REF="refs/pull/$EMQX_PR/merge" NC_CAND_REF="refs/pull/$NC_PR/merge"
EMQX_REPO=https://github.com/WOOWTECH/Woow_podman_emqx.git
NC_REPO=https://github.com/WOOWTECH/Woow_podman_nextcloud.git
COCKPIT_REPO=https://github.com/WOOWTECH/Woow_cockpit.git
HELPER=/usr/local/libexec/woowtech-cockpit-services
HOLDS='cockpit cockpit-bridge cockpit-networkmanager cockpit-packagekit cockpit-podman cockpit-storaged cockpit-system cockpit-ws podman'
QDIR=$HOME/.config/containers/systemd
NC_BASE=http://127.0.0.1:18081

say() { printf '\n=== %s\n' "$*"; }
rec() { python3 "$HERE/results.py" --res "$RES" "$@"; }

# check <phase> <name> <command...>: a must-pass check; the command's output is the detail.
check() {
  local phase=$1 name=$2 out rc
  shift 2
  if out=$("$@" 2>&1); then rc=0; else rc=$?; fi
  rec add --phase "$phase" --name "$name" --rc "$rc" --detail "$out"
}
info() { rec add --phase "$1" --name "$2" --level info --detail "$3"; }
gate() { rec gate --phase "$1"; }
fact() { python3 -I - "$RES/facts.json" "$1" "$2" <<'PY'
import json, os, sys
path, key, value = sys.argv[1:4]
data = json.load(open(path)) if os.path.exists(path) else {}
data[key] = value
json.dump(data, open(path, 'w'), indent=1, sort_keys=True)
PY
}
# The job's generated values that are not podman secrets (scrub.py adds every podman secret value of this user by
# itself): masked in the job log (mask) and replaced by *** in the results before upload (final). A file that does
# not exist yet is skipped. mqtt-wrong-password is the bad-login probe's wrong password: EMQX 5.8.9 logs the
# password of a failed login while it stops, so it can reach the collected journal like the real one.
SECRET_FILE_ARGS=(--secret-file "$PRIV/mqtt-password" --secret-file "$PRIV/mqtt-wrong-password"
  --secret-file "$PRIV/nc-ci-user-password" --secret-file "$PRIV/cockpit-login-password")
mask() { python3 "$HERE/scrub.py" mask "${SECRET_FILE_ARGS[@]}"; }
# Every line scrub.py mask prints must be an ::add-mask:: command: a multi-line value printed as one command would
# register only its first line and show the next ones in the log. The commands go to awk here (not to the log);
# only counts are printed.
mask_lines_only() {
  python3 "$HERE/scrub.py" mask "${SECRET_FILE_ARGS[@]}" 2>/dev/null |
    awk '!/^::add-mask::/ { other++ } END { printf "%d line(s), %d of them not an ::add-mask:: command\n", NR, other + 0; exit (other > 0) ? 1 : 0 }'
}
sha_of_commit_file() { git -C "$1" show "$2:$3" | sha256sum | cut -d' ' -f1; } # <checkout> <commit> <path>
entrance_page_is() { # entrance_page_is <base URL> <path> <sha256>: log in through that entrance, fetch, compare
  python3 "$HERE/cockpit_checks.py" entrance-page "$1" "$ADMIN" "$PRIV/cockpit-login-password" "$2" "$3"
}
sudo_json_ok() { # sudo_json_ok <json file read with sudo> <python expression over d>
  json_ok "$(sudo cat "$1")" "$2"
}
mq() { python3 "$HERE/mqttlite.py" --host "$LAN_IP" --port 1883 --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" "$@"; }
mqtt_user() { sed -n 's/^WOOW_EMQX_MQTT_USER=//p' "$HOME/.config/emqx/emqx.env" | tail -n 1; }
helper_call() { python3 "$HERE/cockpit_checks.py" "$@"; }
newtoken() { python3 -I -c 'import secrets; print(secrets.token_urlsafe(18))'; }

# ---- small check functions (each prints what it compared and returns its result) -----------------------------
head_is() {
  local got
  got=$(git -C "$1" rev-parse HEAD)
  printf 'HEAD %s (want %s)\n' "$got" "$2"
  [[ $got == "$2" ]]
}
tree_clean() {
  local dirty
  dirty=$(git -C "$1" status --porcelain)
  printf 'git status --porcelain: %s\n' "${dirty:-<empty>}"
  [[ -z $dirty ]]
}
file_has_line() { # file_has_line <file> <exact line>
  if grep -qxF -- "$2" "$1"; then printf 'found in %s: %s\n' "${1##*/}" "$2"; return 0; fi
  printf 'missing in %s: %s\n' "${1##*/}" "$2"
  return 1
}
file_lacks_line() {
  if grep -qxF -- "$2" "$1"; then printf 'still present in %s: %s\n' "${1##*/}" "$2"; return 1; fi
  printf 'absent from %s: %s\n' "${1##*/}" "$2"
}
log_has() { # log_has <file> <fixed string>
  if grep -qF -- "$2" "$1"; then grep -F -- "$2" "$1" | tail -n 1; return 0; fi
  printf 'not in %s: %s\n' "${1##*/}" "$2"
  return 1
}
full_smoke_summary_ok() { # <upgrade.sh log>: upgrade.sh prints 'upgrade complete' right after the full smoke test
  # passed; the last full summary before that line must say 0 failed. The quick smoke test that upgrade.sh runs
  # after a rollback ends its summary with '(quick)' and does not count.
  awk '
    /^[0-9]+ passed, [0-9]+ failed, [0-9]+ warnings$/ { last = $0 }
    /upgrade complete \(unit snapshot:/ { complete = 1; exit }
    END {
      if (last == "") last = "<none>"
      if (!complete) { print "no upgrade complete line; last full smoke summary: " last; exit 1 }
      print "last full smoke summary before upgrade complete: " last
      if (last ~ /^[0-9]+ passed, 0 failed, [0-9]+ warnings$/) exit 0
      exit 1
    }' "$1"
}
no_fail_lines() { # smoke output: no FAIL line
  local n
  n=$(grep -cE '(^| )FAIL ' "$1" || true)
  printf '%s FAIL line(s) in %s\n' "$n" "${1##*/}"
  grep -E '(^| )FAIL ' "$1" | head -n 10
  [[ $n == 0 ]]
}
expected_after_count() { grep -c . "$HERE/expected-cockpit-after.sha256" || true; }
expected_after_all() { # expected_after_all OK|FAILED: sha256sum -c gives that result for every listed file
  local want=$1 n got out
  n=$(expected_after_count)
  out=$(sha256sum -c "$HERE/expected-cockpit-after.sha256" 2>&1) || true # the count below decides
  printf '%s\n' "$out"
  got=$(grep -c ": $want\$" <<<"$out" || true)
  printf '%s of %s listed files: %s\n' "${got:-0}" "${n:-0}" "$want"
  [[ ${n:-0} -gt 0 && ${got:-0} == "${n:-0}" ]]
}
password_not_in_transcript() { # the typed password is not in the raw terminal transcript (both files must exist)
  local rc=0
  if [[ ! -s $PRIV/cockpit-login-password || ! -s $RES/owner-terminal.log ]]; then
    echo 'the password file or the terminal transcript is missing or empty'
    return 1
  fi
  grep -qF -f "$PRIV/cockpit-login-password" "$RES/owner-terminal.log" || rc=$?
  case $rc in
    0) echo 'found'; return 1 ;;
    1) echo 'not found' ;;
    *) echo "grep failed (exit $rc)"; return 1 ;;
  esac
}
result_block_same() { # result_block_same <terminal transcript> <owner log>: the 9 RESULT lines are in both, identical
  python3 -I - "$1" "$2" <<'PY'
import sys
MARK = '=== RESULT (paste this block back)'
PREFIXES = ('cockpit  ', 'source   ', 'parallel ', 'replay   ', 'timer    ', 'holds    ', 'ufw      ', 'restart  ',
            'log      ')
def block(path):
    try:
        lines = open(path, encoding='utf-8', errors='replace').read().replace('\r', '').split('\n')
    except OSError as error:
        return None, f'{path.rsplit("/", 1)[-1]}: {error.strerror}'
    marks = [i for i, line in enumerate(lines) if line.startswith(MARK)]
    if not marks:
        return None, f'{path.rsplit("/", 1)[-1]}: no RESULT marker'
    got = lines[marks[-1] + 1:marks[-1] + 1 + len(PREFIXES)]
    if len(got) != len(PREFIXES) or not all(line.startswith(p) for line, p in zip(got, PREFIXES)):
        return None, f'{path.rsplit("/", 1)[-1]}: the {len(PREFIXES)} lines after the marker are not the RESULT lines'
    return got, f'{path.rsplit("/", 1)[-1]}: {len(got)} RESULT lines'
terminal, why_terminal = block(sys.argv[1])
log, why_log = block(sys.argv[2])
print(f'{why_terminal}; {why_log}')
if terminal and log:
    diff = [f'{a!r} != {b!r}' for a, b in zip(terminal, log) if a != b]
    print('identical' if not diff else 'different: ' + '; '.join(diff))
    print(terminal[0])
sys.exit(0 if terminal and log and terminal == log else 1)
PY
}
owner_tmp_gone() { # the owner block's root-owned temporary directory was removed
  local out
  if ! out=$(sudo find /tmp -maxdepth 1 -name 'woow-owner-step.*' 2>&1); then
    printf 'find failed: %s\n' "$out"
    return 1
  fi
  if [[ -n $out ]]; then
    printf '%s left\n' "$(grep -c . <<<"$out")"
    return 1
  fi
  echo '0 left'
}
hand_copy_kept() { # hand_copy_kept <line>: the hand-edited unit is kept in the installer state AND the upgrade snapshot
  local d out bad=0
  for d in "$HOME/.local/state/woow-quadlet/emqx" "$HOME/.local/share/woow-backups/emqx"; do
    out=$(grep -rlxF -- "$1" "$d" 2>/dev/null) || true
    if [[ -n $out ]]; then
      printf '%s\n' "$out" | sed "s|^$HOME/||"
    else
      printf 'not found under %s\n' "${d#"$HOME"/}"
      bad=1
    fi
  done
  return "$bad"
}
pins_agree() { # the harness pins are the owner block's (refresh-cockpit-pin.py rewrites both)
  local c t v
  c=$(sed -n 's/^PIN_COMMIT=//p' "$HERE/owner-sudo-step.sh")
  t=$(sed -n 's/^PIN_TREE=//p' "$HERE/owner-sudo-step.sh")
  v=$(sed -n 's/^PIN_VERSION=//p' "$HERE/owner-sudo-step.sh")
  printf 'owner block %s %s %s; harness %s %s %s\n' "${c:0:12}" "${t:0:12}" "$v" "${COCKPIT_AFTER:0:12}" \
    "${COCKPIT_AFTER_TREE:0:12}" "$COCKPIT_AFTER_VERSION"
  [[ $c == "$COCKPIT_AFTER" && $t == "$COCKPIT_AFTER_TREE" && $v == "$COCKPIT_AFTER_VERSION" ]]
}
units_active() {
  local u bad=0
  for u in "$@"; do
    printf '%s %s\n' "$u" "$(systemctl --user is-active "$u")"
    systemctl --user is-active --quiet "$u" || bad=1
  done
  return "$bad"
}
holds_in_place() {
  local now
  now=$(apt-mark showhold | sort | paste -sd ' ' -)
  printf 'on hold: %s\n' "${now:-none}"
  [[ $now == "$HOLDS" ]]
}
holds_status_hi() {
  local p line bad=0
  # shellcheck disable=SC2086 # HOLDS is a fixed list of package names
  for p in $HOLDS; do
    line=$(dpkg-query -W -f='${db:Status-Abbrev}|${Version}' "$p")
    printf '%-24s %s\n' "$p" "$line"
    [[ $line == "hi |$(lock_version "$p")" ]] || bad=1
  done
  return "$bad"
}
lock_version() { python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["platform_packages"][sys.argv[2]])' "$LOCK" "$1"; }
container_image_is_lock() { # container_image_is_lock <container>: its image ID is the one the lock records
  local want got
  want=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["containers"][sys.argv[2]]["image_id"])' "$LOCK" "$1")
  got=$(podman inspect --format '{{.Image}}' "$1")
  printf '%s image %s (lock %s)\n' "$1" "${got:0:12}" "${want:0:12}"
  [[ $got == "$want" ]]
}
wait_healthy() { # wait_healthy <container> <seconds>
  local deadline=$((SECONDS + $2)) state=''
  while ((SECONDS < deadline)); do
    podman healthcheck run "$1" >/dev/null 2>&1 || true # the state below decides
    state=$(podman inspect --format '{{.State.Health.Status}}' "$1" 2>/dev/null || echo missing)
    if [[ $state == healthy ]]; then printf '%s healthy\n' "$1"; return 0; fi
    sleep 3
  done
  printf '%s not healthy after %ss (state %s)\n' "$1" "$2" "$state"
  return 1
}
http_code() { curl -s -o /dev/null -m 15 -w '%{http_code}' "$1" || true; }
gateway_codes() { # gateway_codes <expected codes...>: the six paths of apply-plan step 3
  local paths=(/status.php /hosting/discovery /collabora-admin/ /browser/dist/admin/admin.html /cool/getMetrics /cool/adminws)
  local i code bad=0
  for i in "${!paths[@]}"; do
    code=$(http_code "$NC_BASE${paths[$i]}")
    printf '%-32s %s (want %s)\n' "${paths[$i]}" "$code" "${*:i+1:1}"
    [[ $code == "${*:i+1:1}" ]] || bad=1
  done
  return "$bad"
}
json_ok() { # json_ok <json text> <python expression over d>: e.g. json_ok "$out" "d['ok'] is True"
  python3 -I -c 'import json, sys; d = json.loads(sys.argv[1]); print(json.dumps(d, ensure_ascii=False)[:1500]); sys.exit(0 if eval(sys.argv[2], {"d": d}) else 1)' "$1" "$2"
}
restarts_are() { # restarts_are <before snapshot> <after snapshot> <expected units, space separated> <expected containers>
  local diffjson
  diffjson=$(python3 "$HERE/snapshot.py" diff "$1" "$2")
  json_ok "$diffjson" "sorted(d['restarted_units']) == sorted('$3'.split()) and sorted(d['replaced_containers']) == sorted('$4'.split()) and not d['inactive_user_units_after']"
}
unit_started_at() { systemctl --user show -p ActiveEnterTimestampMonotonic --value "$1"; }
same_value() { printf 'before %s after %s\n' "$1" "$2"; [[ $1 == "$2" ]]; }
nc_file_intact() {
  local sha
  sha=$(cat "$WORK/nc-file.sha256")
  python3 "$HERE/nctest.py" check "$NC_BASE" ci-user1 "$PRIV/nc-ci-user-password" ci-data/ci-file.bin "$sha"
}
retained_intact() { mq retain-get --topic woow/ci/retained --expect-sha256 "$(cat "$WORK/retained.sha256")"; }
emqx_log_level_is() { # emqx_log_level_is <level>: env file, the running container and the Cockpit settings answer
  local env_line cont out
  env_line=$(grep -E '^EMQX_LOG__CONSOLE__LEVEL=' "$HOME/.config/emqx/emqx.env" | tail -n 1)
  cont=$(podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' woow-emqx | grep -E '^EMQX_LOG__CONSOLE__LEVEL=' | tail -n 1)
  out=$(helper_call settings-get "$HELPER" "$OWNER" emqx.service)
  printf 'env file: %s; container: %s; settings page: %s\n' "$env_line" "$cont" "$out"
  [[ $env_line == "EMQX_LOG__CONSOLE__LEVEL=$1" && $cont == "EMQX_LOG__CONSOLE__LEVEL=$1" ]] \
    && json_ok "$out" "d.get('ok') is True and d.get('log_level') == '$1'" >/dev/null
}
probe_baseline_ok() { # probe_baseline_ok <probe file>: the last 10 s have attempts and all succeeded
  python3 -I - "$1" <<'PY'
import json, sys, time
rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
recent = [r for r in rows if r['t'] >= time.time() - 10]
bad = [r for r in recent if not r['ok']]
print(f'{len(recent)} attempts in the last 10 s, {len(bad)} failed' + (f'; last error {bad[-1]["err"]}' if bad else ''))
sys.exit(0 if len(recent) >= 10 and not bad else 1)
PY
}
steady_connected() {
  local out
  out=$(podman exec woow-emqx emqx ctl clients show woow-ci-steady 2>&1 || true)
  printf '%s\n' "$out" | head -n 3
  [[ $out == *'woow-ci-steady'* && $out != *'Not Found'* ]]
}

# ---- the Nextcloud app around install.sh's restart of nextcloud-office and nextcloud-gateway (diagnosis only) ----
NC_PROBE_STOP=/tmp/ncprobe.stop # inside the app container: the probes stop when it exists
ncprobe_start() { # ncprobe_start <seconds>: ncprobe.php inside the app container, one process per mode
  local mode
  podman exec nextcloud-app rm -f "$NC_PROBE_STOP" || true
  for mode in name ip lookup; do
    setsid nohup podman exec -i -u www-data nextcloud-app php -- "$mode" "$1" 1.0 "$NC_PROBE_STOP" \
      <"$HERE/ncprobe.php" >>"$RES/ncprobe-$mode.jsonl" 2>>"$WORK/ncprobe-$mode.err" &
  done
}
ncprobe_stop() { podman exec nextcloud-app touch "$NC_PROBE_STOP" >/dev/null 2>&1 || true; }
ncprobe_lines() { # how many samples each probe mode wrote so far (and the first error lines, if any)
  local mode n
  for mode in name ip lookup; do
    n=$(grep -c . "$RES/ncprobe-$mode.jsonl" 2>/dev/null || true)
    printf '%s: %s line(s)\n' "$mode" "${n:-0}"
  done
  cat "$WORK"/ncprobe-*.err 2>/dev/null | head -n 5 || true
}
nc_logfile() { # Nextcloud's log file inside the app container: the configured one, else the default
  local f
  f=$(podman exec -u www-data nextcloud-app php /var/www/html/occ config:system:get logfile 2>/dev/null | tail -n 1 || true)
  [[ $f == /* ]] || f=/var/www/html/data/nextcloud.log
  printf '%s\n' "$f"
}
nclog_since() { # nclog_since <epoch> <out>: Nextcloud's own log entries since then (a result file, scrubbed in final)
  local f
  f=$(nc_logfile)
  podman exec nextcloud-app tail -n 5000 "$f" 2>/dev/null | python3 "$HERE/ncstall.py" log-since --since "$1" >"$2" || true
}
aardvark_pids() { # the process ids of rootless podman's network name server (it serves container names)
  local p
  p=$(pgrep -u "$(id -u)" -x aardvark-dns | paste -sd, - || true)
  printf '%s\n' "${p:-none}"
}

# ---- the package candidates (pull request merge commits) ---------------------------------------------------------
candidates_load() { # sets EMQX_CAND*, NC_CAND* from the job's environment, else resolves them once per job
  local f=$WORK/candidates.json
  if [[ -n ${CANDIDATE_EMQX_SHA:-} && -n ${CANDIDATE_NC_SHA:-} ]]; then
    EMQX_CAND=$CANDIDATE_EMQX_SHA EMQX_CAND_TREE=${CANDIDATE_EMQX_TREE:?} EMQX_CAND_PARENTS=${CANDIDATE_EMQX_PARENTS:?}
    NC_CAND=$CANDIDATE_NC_SHA NC_CAND_TREE=${CANDIDATE_NC_TREE:?} NC_CAND_PARENTS=${CANDIDATE_NC_PARENTS:?}
    EMQX_CAND_REF=${CANDIDATE_EMQX_REF:-$EMQX_CAND_REF} NC_CAND_REF=${CANDIDATE_NC_REF:-$NC_CAND_REF}
  else
    [[ -s $f ]] || python3 "$HERE/candidates.py" resolve --out "$f" >/dev/null
    read -r EMQX_CAND EMQX_CAND_TREE EMQX_CAND_PARENTS EMQX_CAND_REF NC_CAND NC_CAND_TREE NC_CAND_PARENTS NC_CAND_REF \
      < <(python3 -I -c '
import json, sys
d = json.load(open(sys.argv[1]))
print(" ".join(" ".join((d[n]["sha"], d[n]["tree"], ",".join(d[n]["parents"]), d[n]["ref"])) for n in ("emqx", "nextcloud")))' "$f")
    EMQX_CAND_PARENTS=${EMQX_CAND_PARENTS//,/ } NC_CAND_PARENTS=${NC_CAND_PARENTS//,/ }
  fi
  [[ $EMQX_CAND =~ ^[0-9a-f]{40}$ && $NC_CAND =~ ^[0-9a-f]{40}$ ]] || { echo 'candidates: no commit resolved' >&2; return 1; }
}
candidate_checkout() { # candidate_checkout <label> <repo> <pr> <sha> <tree> <parents> <dir>
  # The merge ref itself when it still names the candidate; else the candidate fetched by its SHA; else (the merge ref
  # moved on and the earlier commit is gone) the same two parents merged again here: the tree must then be the same.
  local label=$1 repo=$2 pr=$3 sha=$4 tree=$5 parents=$6 dir=$7 method p1 p2
  git clone --quiet "$repo" "$dir"
  if git -C "$dir" fetch --quiet origin "+refs/pull/$pr/merge:refs/remotes/candidate/merge" 2>/dev/null &&
    [[ $(git -C "$dir" rev-parse refs/remotes/candidate/merge) == "$sha" ]]; then
    method="refs/pull/$pr/merge"
  elif git -C "$dir" fetch --quiet origin "$sha" 2>/dev/null && [[ $(git -C "$dir" cat-file -t "$sha" 2>/dev/null) == commit ]]; then
    method="fetched by its SHA (refs/pull/$pr/merge does not name it: moved on, or the pull request is merged)"
  else
    method="the same parents merged again (refs/pull/$pr/merge has moved on)"
  fi
  if [[ $method == 'the same parents'* ]]; then
    read -r p1 p2 <<<"$parents"
    git -C "$dir" fetch --quiet origin "$p1" "$p2"
    git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$p1"
    git -C "$dir" -c user.name=ci -c user.email=ci merge --quiet --no-ff --no-edit "$p2"
  else
    git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$sha"
  fi
  python3 -I - "$RES/candidates-used.json" "$label" "$sha" "$tree" "$(git -C "$dir" rev-parse HEAD)" \
    "$(git -C "$dir" rev-parse 'HEAD^{tree}')" "$method" <<'PY'
import json, os, sys
path, label, sha, tree, head, head_tree, method = sys.argv[1:8]
data = json.load(open(path)) if os.path.exists(path) else {}
data[label] = {'candidate': sha, 'candidate_tree': tree, 'head': head, 'head_tree': head_tree, 'method': method}
json.dump(data, open(path, 'w'), indent=1, sort_keys=True)
PY
}
candidate_is() { # candidate_is <label> <dir> <sha> <tree>: HEAD is the candidate, or a merge of its parents with its tree
  local head tree method
  head=$(git -C "$2" rev-parse HEAD) tree=$(git -C "$2" rev-parse 'HEAD^{tree}')
  method=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]]["method"])' "$RES/candidates-used.json" "$1")
  printf 'HEAD %s tree %s (candidate %s tree %s; %s)\n' "$head" "$tree" "$3" "$4" "$method"
  [[ $tree == "$4" && ( $head == "$3" || $method == 'the same parents'* ) ]]
}

# ---- EMQX: the start gate, the hooks, passwords in the logs, bad logins ----------------------------------------
EMQX_DASH_PW_FILE=$PRIV/emqx-dashboard-password
write_emqx_dashboard_password() { # the generated dashboard password into a 0600 file of the job (never printed)
  python3 -I - "$EMQX_DASH_PW_FILE" <<'PY'
import os, subprocess, sys
value = subprocess.run(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}',
                        'woow-emqx-dashboard-password'], check=True, capture_output=True, text=True).stdout.strip()
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, value.encode())
os.close(fd)
PY
}
# One Erlang call: the hooks the start gate waits for (the same calls as config/listener-gate.sh), whether an MQTT
# authenticator exists, boot_modules, the gate's mark and the listeners that run.
read -r -d '' HOOKS_EVAL <<'ERL' || true
Actions = fun(Hook) -> [emqx_hooks:callback_action(Cb) || Cb <- emqx_hooks:lookup(Hook)] end,
Has = fun(Mod, Fun, Acts) -> lists:any(fun({M0, F0, _}) -> M0 =:= Mod andalso F0 =:= Fun; (_) -> false end, Acts) end,
An = Actions('client.authenticate'),
Az = Actions('client.authorize'),
Authenticators = lists:any(fun(Chain) -> element(3, Chain) =/= [] end, ets:tab2list(emqx_authn_chains)),
{woow_hooks, Has(emqx_authn_chains, authenticate, An), Has(emqx_authn_chains, authenticate_deny, An),
 Has(emqx_authz, authorize, Az), Has(emqx_authz, authorize_deny, Az), Authenticators,
 application:get_env(emqx, boot_modules), persistent_term:get(woow_listener_gate, false),
 [Id || {Id, #{running := true}} <- emqx_listeners:list()]}.
ERL
emqx_hooks_ok() { # emqx_hooks_ok <label>: the broker's answer to HOOKS_EVAL, judged by emqxcheck.py hooks
  timeout --kill-after=5 30 podman exec woow-emqx /opt/emqx/bin/emqx eval "$HOOKS_EVAL" >"$RES/emqx-hooks-$1.txt" 2>&1 || true
  python3 "$HERE/emqxcheck.py" hooks --answer "$RES/emqx-hooks-$1.txt" --json "$RES/emqx-hooks-$1.json"
}
emqx_gate_journal() { # emqx_gate_journal <since epoch> <out>: emqx.service's own lines since then (the gate is its ExecStartPost=)
  sudo journalctl --no-pager -o short-unix --since "@$1" SYSLOG_IDENTIFIER=emqx + _SYSTEMD_USER_UNIT=emqx.service \
    2>/dev/null | grep -F 'listener-gate: ' >"$2" || true
}
emqx_pw_none() { # emqx_pw_none <label> [since epoch]: no MQTT or dashboard password in any journal or the container log
  python3 "$HERE/emqxcheck.py" pwcount --secret "mqtt=$PRIV/mqtt-password" --secret "dashboard=$EMQX_DASH_PW_FILE" \
    ${2:+--since "$2"} --container woow-emqx --json "$RES/emqx-pw-$1.json"
}
emqx_step_checks() { # emqx_step_checks <phase> <step>: the EMQX checks of the broker restart(s) in one step window
  local phase=$1 step=$2 t0
  t0=$(cat "$WORK/$step.t0")
  emqx_gate_journal "$t0" "$RES/emqx-gate-$step.log"
  check "$phase" "the start gate opened the MQTT listeners at every broker start of $step, only once authentication and authorization were ready (journal)" \
    python3 "$HERE/emqxcheck.py" gate --journal "$RES/emqx-gate-$step.log" --json "$RES/emqx-gate-$step.json"
  check "$phase" "the authenticate and authorize hooks are in place, their deny hooks gone, the listeners open ($step)" \
    emqx_hooks_ok "$step"
  check "$phase" "no MQTT or dashboard password in any journal since $step started, nor in the broker's container log (counts only)" \
    emqx_pw_none "$step" "$t0"
  check "$phase" "no bad login accepted around $step (the right user with a wrong password, no credentials, an unknown user)" \
    python3 "$HERE/emqxcheck.py" badlogins --res "$RES" --step "$step" --settle "$SETTLE" --json "$RES/emqx-badlogins-$step.json"
  info "$phase" "client gap of the broker restart in $step (MQTT connect probe, steady client)" \
    "$(python3 "$HERE/emqxcheck.py" gaps --res "$RES" --steps "$step" 2>&1)"
}

# ---- the bridge of nextcloud-network (its MAC address must not change in step 3) -------------------------------
nc_bridge_name() { podman network inspect --format '{{.NetworkInterface}}' nextcloud-network 2>/dev/null || true; }
nc_netns_pid() { # nc_netns_pid <bridge>: a process inside the rootless network namespace that holds the bridge
  local pid
  for pid in $(pgrep -u "$(id -u)" -x aardvark-dns || true) $(pgrep -u "$(id -u)" -x rootlessport || true); do
    if sudo nsenter -t "$pid" -n ip link show dev "$1" >/dev/null 2>&1; then
      printf '%s\n' "$pid"
      return 0
    fi
  done
  return 1
}
nc_assign_type() { # nc_assign_type <netns pid> <bridge>: addr_assign_type, 1 = left to the kernel, 3 = set (kept)
  [[ -n $1 && -n $2 ]] || { echo unknown; return 0; }
  # shellcheck disable=SC2016 # expanded by the inner sh
  sudo nsenter -t "$1" -n unshare -m sh -c 'mount -t sysfs sysfs /sys && cat "/sys/class/net/$1/addr_assign_type"' sh "$2" \
    2>/dev/null || echo unknown
}

# ---- phases --------------------------------------------------------------------------------------------------
phase_prep() {
  mkdir -p "$RES" "$PRIV"
  chmod 700 "$PRIV"
  say 'runner facts'
  {
    printf 'os: %s\n' "$(lsb_release -ds)"
    printf 'kernel: %s\n' "$(uname -r)"
    printf 'cpus: %s\n' "$(nproc)"
    free -m | sed -n 2p | awk '{ print "memory_mib: " $2 }'
    df -h / | sed -n 2p | awk '{ print "root_fs: size " $2 ", free " $4 }'
    printf 'systemd: %s\n' "$(systemctl --version | head -n 1)"
    printf 'cgroup fs: %s\n' "$(stat -fc %T /sys/fs/cgroup)"
    printf 'apparmor_restrict_unprivileged_userns: %s\n' "$(sysctl -n kernel.apparmor_restrict_unprivileged_userns 2>/dev/null || echo n/a)"
    printf 'podman preinstalled: %s\n' "$(dpkg-query -W -f='${Version}' podman 2>/dev/null || echo none)"
  } | tee "$RES/runner-facts.txt"
  say 'free disk space (preinstalled toolchains this run does not use)'
  sudo rm -rf /usr/share/dotnet /usr/local/lib/android /opt/ghc /usr/local/.ghcup /opt/hostedtoolcache/CodeQL /usr/share/swift
  df -h /
  say "the second sudo account ($ADMIN) and an owner home it cannot read (mode 0750, as on the reference machine)"
  sudo useradd --create-home --user-group --shell /bin/bash "$ADMIN"
  sudo usermod -aG sudo "$ADMIN"
  printf '%s ALL=(ALL:ALL) NOPASSWD: ALL\n' "$ADMIN" | sudo tee "/etc/sudoers.d/90-$ADMIN" >/dev/null
  sudo chmod 0440 "/etc/sudoers.d/90-$ADMIN"
  sudo visudo -cf "/etc/sudoers.d/90-$ADMIN"
  # The runner image exports XDG_CONFIG_HOME=<owner home>/.config to every login through /etc/environment (pam_env);
  # the reference machine does not. With the owner home at 0750 the second account's Cockpit bridge would read its
  # package overrides there and stop with PermissionError (login 500), so the runner drops that line.
  info prep 'runner /etc/environment variable names (values not shown)' "$(cut -d= -f1 /etc/environment | paste -sd ' ' -)"
  sudo sed -i '/^XDG_CONFIG_HOME=/d' /etc/environment
  sudo chmod 0750 "$HOME"
  check prep "$ADMIN cannot read the owner's home" bash -c \
    "if sudo -u '$ADMIN' -H ls '$HOME' >/dev/null 2>&1; then echo 'readable'; exit 1; fi; sudo -u '$ADMIN' -H ls '$HOME' 2>&1 | sed 's|$HOME|<owner home>|' | head -n 1; exit 0"
  check prep "$ADMIN runs sudo" sudo -u "$ADMIN" -H sudo -n true
  say "a LAN-like address on a dummy interface: $LAN_IP"
  sudo ip link add ci-lan0 type dummy
  sudo ip addr add "$LAN_IP/24" dev ci-lan0
  sudo ip link set ci-lan0 up
  ip -brief addr show ci-lan0
  say 'docker.io pulls try the public mirror.gcr.io first (rate limits); every pull here is by digest and verified'
  sudo mkdir -p /etc/containers/registries.conf.d
  sudo tee /etc/containers/registries.conf.d/50-ci-docker-mirror.conf >/dev/null <<'EOF'
[[registry]]
prefix = "docker.io"
location = "docker.io"
[[registry.mirror]]
location = "mirror.gcr.io"
EOF
  say 'NetworkManager (a dependency of cockpit-networkmanager) must not manage the runner network'
  sudo mkdir -p /etc/NetworkManager/conf.d
  printf '[keyfile]\nunmanaged-devices=*\n' | sudo tee /etc/NetworkManager/conf.d/99-ci-unmanaged.conf >/dev/null
  gate prep
}

apt_has_version() { # apt_has_version <package> <version>
  apt-cache madison "$1" 2>/dev/null | awk -F'|' '{ gsub(/ /, "", $2); print $2 }' | grep -qxF -- "$2"
}

phase_platform() {
  local spec name want got exact=() missing=() node_tar
  mapfile -t spec < <(python3 -I -c 'import json, sys
for name, version in sorted(json.load(open(sys.argv[1]))["platform_packages"].items()):
    print(f"{name}={version}")' "$LOCK")
  say "platform packages from the lock: ${spec[*]}"
  sudo apt-get update -q
  if ! apt_has_version cockpit "$(lock_version cockpit)"; then
    info platform 'noble-backports added (the runner image had no backports pocket)' "$(grep -rh '^Suites' /etc/apt/sources.list.d 2>/dev/null | head -n 3)"
    printf 'Types: deb\nURIs: http://archive.ubuntu.com/ubuntu\nSuites: noble-backports\nComponents: main universe\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n' \
      | sudo tee /etc/apt/sources.list.d/ci-backports.sources >/dev/null
    sudo apt-get update -q
  fi
  # Exact lock versions where apt still offers them; a version apt no longer offers is recorded and the newest one
  # is installed instead (the run then says so). The other packages are what the reference machine also has
  # installed (container stack, engine tools of Cockpit's backup).
  for name in "${spec[@]}"; do
    if apt_has_version "${name%%=*}" "${name#*=}"; then exact+=("$name"); else missing+=("${name%%=*}"); fi
  done
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --allow-downgrades "${exact[@]}" "${missing[@]}" \
    age zstd python3-nacl python3-cryptography dbus-user-session uidmap slirp4netns passt netavark aardvark-dns \
    fuse-overlayfs crun catatonit python3-venv
  for name in "${spec[@]}"; do
    want=${name#*=} name=${name%%=*}
    got=$(dpkg-query -W -f='${Version}' "$name" 2>/dev/null || echo none)
    if [[ " ${missing[*]} " == *" $name "* ]]; then
      info platform "package $name: apt no longer offers the lock version $want; installed $got" "$(apt-cache madison "$name" | head -n 5)"
    else
      check platform "package $name at the lock version $want" same_value "$want" "$got"
    fi
  done
  info platform 'not in the lock (recorded only)' "$(dpkg-query -W -f='${Package} ${Version}\n' netavark aardvark-dns slirp4netns passt uidmap fuse-overlayfs crun catatonit conmon golang-github-containers-common dbus-user-session age zstd python3-nacl python3-cryptography network-manager 2>&1)"
  # Cockpit refuses root and the main account on the reference machine; the owner signs in as the second account.
  printf '# List of users which are not allowed to login to Cockpit\nroot\n%s\n' "$OWNER" | sudo tee /etc/cockpit/disallowed-users >/dev/null
  sudo systemctl enable --now cockpit.socket
  check platform 'cockpit.socket listening' systemctl is-active cockpit.socket
  say "Node.js $NODE_VERSION at /usr/bin/node (the official release archive, checked against its published SHA-256)"
  node_tar=$WORK/node-v$NODE_VERSION-linux-x64.tar.xz
  curl -fsSL --retry 3 -o "$node_tar" "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz"
  check platform 'Node.js archive matches the published SHA-256' bash -c "echo '$NODE_SHA256  $node_tar' | sha256sum -c -"
  gate platform
  sudo tar -xJf "$node_tar" -C /usr/local/lib --no-same-owner
  sudo install -o root -g root -m 0755 "/usr/local/lib/node-v$NODE_VERSION-linux-x64/bin/node" /usr/bin/node
  rm -f "$node_tar"
  check platform "/usr/bin/node is root-owned Node.js $NODE_VERSION" bash -c \
    "test \"\$(stat -c '%U %a' /usr/bin/node)\" = 'root 755' && /usr/bin/node --version | tee /dev/stderr | grep -qx 'v$NODE_VERSION'"
  gate platform
}

phase_userenv() {
  local uid i
  uid=$(id -u)
  if ! grep -q "^$OWNER:" /etc/subuid || ! grep -q "^$OWNER:" /etc/subgid; then
    sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 "$OWNER"
    info userenv 'subordinate ids added' "$(grep "^$OWNER:" /etc/subuid /etc/subgid)"
  fi
  sudo loginctl enable-linger "$OWNER"
  for i in $(seq 1 60); do
    [[ -S /run/user/$uid/systemd/private && -S /run/user/$uid/bus ]] && break
    if ((i == 30)); then
      XDG_RUNTIME_DIR=/run/user/$uid systemctl --user daemon-reload || true # dbus.socket may need a reload
      XDG_RUNTIME_DIR=/run/user/$uid systemctl --user start dbus.socket || true
    fi
    sleep 1
  done
  export XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus
  if [[ -n ${GITHUB_ENV:-} ]]; then
    printf 'XDG_RUNTIME_DIR=%s\nDBUS_SESSION_BUS_ADDRESS=%s\n' "$XDG_RUNTIME_DIR" "$DBUS_SESSION_BUS_ADDRESS" >>"$GITHUB_ENV"
  fi
  check userenv 'user manager runs with linger (private socket and user bus)' \
    test -S "/run/user/$uid/systemd/private" -a -S "/run/user/$uid/bus"
  check userenv 'systemctl --user answers' systemctl --user show -p Version --value
  podman system migrate >/dev/null 2>&1 || true # only matters when subordinate ids were just added
  if ! podman unshare true 2>/dev/null; then
    sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
    info userenv 'apparmor_restrict_unprivileged_userns set to 0' 'rootless podman could not create a user namespace'
  fi
  check userenv 'rootless podman creates a user namespace' podman unshare true
  check userenv 'podman 4.9.3 rootless with netavark' bash -c \
    "podman info --format '{{.Version.Version}} rootless={{.Host.Security.Rootless}} network={{.Host.NetworkBackend}} storage={{.Store.GraphDriverName}} cgroup={{.Host.CgroupsVersion}}' | tee /dev/stderr | grep -q '^4.9.3 rootless=true network=netavark'"
  check userenv 'Quadlet user generator present' test -x /usr/lib/systemd/user-generators/podman-user-generator
  gate userenv
}

phase_cockpit_before() {
  local src=$HOME/woow-cockpit-before-${COCKPIT_BEFORE:0:12} rc f verify
  say "Cockpit add-ons at $COCKPIT_BEFORE (release 2026.12.12.2), as on the reference machine"
  git clone --quiet "$COCKPIT_REPO" "$src"
  git -C "$src" -c advice.detachedHead=false checkout --quiet --detach "$COCKPIT_BEFORE"
  check cockpit-before 'source checkout at the reference commit' head_is "$src" "$COCKPIT_BEFORE"
  # Documented path: scripts/bootstrap-ubuntu.sh installs the packages (done above at the exact lock versions;
  # its --apply would take the newest backports instead), then manage.py install.
  if (cd "$src" && sudo python3 -B scripts/manage.py install --brand woowtech --service-owner "$OWNER") \
    >"$RES/cockpit-before-install.log" 2>&1; then rc=0; else rc=$?; fi
  tail -n 30 "$RES/cockpit-before-install.log"
  check cockpit-before 'manage.py install (2026.12.12.2) succeeded' test "$rc" = 0
  # The reference machine's two hand-copied apps page files (provenance: byte-identical to Woow_cockpit 29befbc9).
  # shellcheck disable=SC2086 # COCKPIT_HOSTLOCAL_FILES is a fixed list of file names
  for f in $COCKPIT_HOSTLOCAL_FILES; do
    git -C "$src" show "$COCKPIT_HOSTLOCAL:apps-catalog/$f" >"$WORK/hostlocal-$f"
    sudo install -o root -g root -m 0644 "$WORK/hostlocal-$f" "/usr/local/share/cockpit/woowtechapps/$f"
  done
  verify=$(cd "$src" && sudo python3 -B scripts/manage.py verify 2>/dev/null || true) # drift exits 1; judged below
  printf '%s\n' "$verify" >"$RES/cockpit-before-verify.json"
  check cockpit-before 'verify reports drift only for the two host-local apps page files' json_ok "$verify" \
    "d['status'] == 'drift' and sorted(d['drift']) == ['usr/local/share/cockpit/woowtechapps/app-settings.js', 'usr/local/share/cockpit/woowtechapps/apps.css']"
  check cockpit-before 'backup engine VERSION is 2026.12.12.2' same_value 2026.12.12.2 "$(cat /usr/local/lib/woowtech-cockpit-backup/VERSION)"
  check cockpit-before 'helper binds replays for engines 2.0.3-2.0.5 only' file_has_line "$HELPER" "BOUND_REPLAY_ENGINES = ('2.0.3', '2.0.4', '2.0.5')"
  check cockpit-before "the $(expected_after_count) files of expected-cockpit-after.sha256 all differ before (as on the reference)" \
    expected_after_all FAILED
  check cockpit-before 'scheduled-backup timer enabled and active' bash -c \
    'test "$(systemctl is-enabled woowtech-cockpit-backup-schedule.timer)/$(systemctl is-active woowtech-cockpit-backup-schedule.timer)" = enabled/active && echo enabled/active'
  check cockpit-before 'no package on hold yet' bash -c 'test -z "$(apt-mark showhold)" && echo none'
  sudo cp -p "$HELPER" "$WORK/old-cockpit-services" # the 2026.12.12.2 helper, for the order check after step 2
  newtoken >"$PRIV/cockpit-login-password"
  mask
  printf '%s:%s\n' "$ADMIN" "$(cat "$PRIV/cockpit-login-password")" | sudo chpasswd
  local ui_out ui_rc=0
  ui_out=$(helper_call ui "$ADMIN" "$PRIV/cockpit-login-password" 2>&1) || ui_rc=$?
  if ((ui_rc != 0)); then # the first login of a new account: show why, then try once more
    printf '%s\n' "$ui_out"
    cockpit_diag first-login
    sleep 10
    ui_rc=0
    ui_out=$(helper_call ui "$ADMIN" "$PRIV/cockpit-login-password" 2>&1) || ui_rc=$?
    ((ui_rc == 0)) || cockpit_diag second-login
  fi
  rec add --phase cockpit-before --name "Cockpit serves the Services, Backup and Apps pages to $ADMIN" \
    --rc "$ui_rc" --detail "$ui_out"
  check cockpit-before 'Cockpit refuses the main account (disallowed-users)' bash -c \
    "grep -qx '$OWNER' /etc/cockpit/disallowed-users && echo 'listed in /etc/cockpit/disallowed-users'"
  gate cockpit-before
}

cockpit_diag() { # cockpit_diag <label>: why a Cockpit login failed (units, the session helper, PAM, the journal)
  {
    printf '## %s\n## units\n' "$1"
    systemctl list-units --all --no-legend --plain 'cockpit*' 2>&1
    printf '## sockets\n'
    systemctl list-sockets --all --no-legend 'cockpit*' 2>&1
    printf '## session helper\n'
    ls -l /usr/lib/cockpit/ 2>&1
    printf '## account (status only)\n'
    getent passwd "$ADMIN"
    sudo passwd -S "$ADMIN"
    id "$ADMIN"
    printf '## pam\n'
    grep -v '^#' /etc/pam.d/cockpit 2>&1 | grep .
    printf '## journal of the last 3 minutes (cockpit, pam, logind, user sessions)\n'
    sudo journalctl --no-pager -o short-iso --since '-3min' 2>&1 | grep -iE 'cockpit|pam|logind|session|bridge|user@' | tail -n 120
  } >"$RES/cockpit-diag-$1.txt" 2>&1
  cat "$RES/cockpit-diag-$1.txt"
}

write_apporo_config() { # the reference machine's entrance configuration, with a placeholder public origin
  python3 -I - "$1" "$OWNER" "$APPORO_IMAGE" <<'PY'
import json, sys
path, owner, image = sys.argv[1:4]
config = {'schema': 1, 'instance': 'apporo', 'brand': 'apporo', 'owner': owner,
          'public_origin': 'https://apporo.example.test', 'listen_port': 29092, 'compatibility_port': None,
          'pi_public_port': 19096, 'pi_local_port': 19097, 'cockpit_port': 9090, 'pi_upstream_port': 30141,
          'node_path': '/usr/bin/node', 'image': image}
with open(path, 'w', encoding='utf-8') as out:
    json.dump(config, out, indent=2)
    out.write('\n')
print(json.dumps({k: v for k, v in config.items() if k != 'owner'}))
PY
}

parallel_manage() { # parallel_manage <checkout> <log> <args...>: sudo parallel-ingress/manage.py from that checkout
  local src=$1 log=$2 rc
  shift 2
  if (cd "$src" && sudo env PYTHONDONTWRITEBYTECODE=1 python3 -B parallel-ingress/manage.py "$@") >"$log" 2>&1; then rc=0; else rc=$?; fi
  cat "$log"
  return "$rc"
}

apporo_units_active() {
  local u bad=0
  for u in cockpit-apporo-pi-public.service cockpit-apporo-pi-local.service; do
    printf '%s %s/%s\n' "$u" "$(systemctl is-enabled "$u" 2>&1)" "$(systemctl is-active "$u" 2>&1)"
    systemctl is-active --quiet "$u" || bad=1
  done
  printf 'apporo-cockpit-pwa.service %s\n' "$(systemctl --user is-active apporo-cockpit-pwa.service 2>&1)"
  systemctl --user is-active --quiet apporo-cockpit-pwa.service || bad=1
  return "$bad"
}

apporo_receipt_commit_is() { # the entrance's own release record names this source commit
  local got
  got=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["source_commit"])' \
    /etc/cockpit/parallel-ingress/apporo/current/receipt.json)
  printf 'current -> %s, source_commit %s (want %s)\n' "$(readlink /etc/cockpit/parallel-ingress/apporo/current)" "$got" "$1"
  [[ $got == "$1" ]]
}

phase_apporo_before() {
  local src=$HOME/woow-cockpit-apporo-${COCKPIT_APPORO:0:12} bundle=$WORK/piweb-bundle f out
  say "Apporo parallel entrance as on the reference machine (installed from $COCKPIT_APPORO)"
  git clone --quiet "$COCKPIT_REPO" "$src"
  git -C "$src" -c advice.detachedHead=false checkout --quiet --detach "$COCKPIT_APPORO"
  check apporo-before 'checkout at the commit the reference entrance records' head_is "$src" "$COCKPIT_APPORO"
  check apporo-before 'that commit has the tree of release 2026.12.12.2 (the common layer)' same_value \
    "$(git -C "$src" rev-parse "$COCKPIT_BEFORE^{tree}")" "$(git -C "$src" rev-parse 'HEAD^{tree}')"
  # parallel-ingress needs the woowpiweb Cockpit package (it renders its own Pi page from the source). The
  # reference machine's copy came from the Pi installer of 2026-11-13, which this Cockpit no longer ships; render it
  # with the pinned deploy.py --output (cloudflare, offline bundle) and copy only the package: the reference
  # machine has no public-gateway mode record either.
  if (cd "$src" && python3 -B pi-web-integration/deploy.py --mode cloudflare --cockpit-origin https://cockpit.example.test \
    --output "$bundle") >"$RES/apporo-piweb-render.json" 2>&1; then :; else cat "$RES/apporo-piweb-render.json"; fi
  sudo install -d -o root -g root -m 0755 /usr/local/share/cockpit/woowpiweb
  for f in "$bundle"/usr/local/share/cockpit/woowpiweb/*; do
    sudo install -o root -g root -m 0644 "$f" /usr/local/share/cockpit/woowpiweb/
  done
  check apporo-before 'woowpiweb package installed (index.html, app.js, style.css, manifest.json)' bash -c \
    'ls /usr/local/share/cockpit/woowpiweb && test -f /usr/local/share/cockpit/woowpiweb/manifest.json'
  check apporo-before 'no Pi Web mode record (as on the reference machine)' bash -c \
    'test ! -e /etc/woowtech-cockpit/pi-web-mode.json && echo absent'
  # The installer needs the owner's Quadlet directory (on the reference machine the other services created it; here
  # the entrance comes before EMQX and Nextcloud).
  mkdir -p "$QDIR"
  out=$(write_apporo_config "$WORK/apporo.json")
  info apporo-before 'entrance configuration (owner omitted)' "$out"
  sudo install -d -o root -g root -m 0755 /etc/cockpit/parallel-ingress-config
  sudo install -o root -g root -m 0600 "$WORK/apporo.json" "$APPORO_CONFIG"
  check apporo-before 'parallel-ingress plan (2026.12.12.2 source)' parallel_manage "$src" "$RES/apporo-before-plan.log" \
    plan --pi-web-mode cloudflare --config "$APPORO_CONFIG"
  gate apporo-before || return 1
  check apporo-before 'parallel-ingress install' parallel_manage "$src" "$RES/apporo-before-install.log" \
    install --pi-web-mode cloudflare --config "$APPORO_CONFIG"
  check apporo-before 'parallel-ingress verify: verified, brand apporo, source 6cb2ca08' bash -c \
    "cd '$src' && sudo env PYTHONDONTWRITEBYTECODE=1 python3 -B parallel-ingress/manage.py verify --instance apporo > '$RES/apporo-before-verify.json' 2>&1; cat '$RES/apporo-before-verify.json'; python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); sys.exit(0 if d[\"status\"] == \"verified\" and d[\"brand\"] == \"apporo\" and d[\"source_commit\"] == sys.argv[2] else 1)' '$RES/apporo-before-verify.json' '$COCKPIT_APPORO'"
  check apporo-before 'Pi gateway units and the frontend unit active' apporo_units_active
  check apporo-before 'apporo-cockpit-pwa runs the image the lock records' container_image_is_lock apporo-cockpit-pwa
  check apporo-before 'the entrance answers on loopback (Cockpit login page through the Apporo frontend)' bash -c \
    "test \"\$(curl -s -o /dev/null -m 15 -w '%{http_code}' '$APPORO_URL/')\" = 200 && echo 200"
  check apporo-before 'the entrance serves its own apps page: app-settings.js of 2026.12.12.2' entrance_page_is \
    "$APPORO_URL" /cockpit/@localhost/woowtechapps/app-settings.js "$(sha_of_commit_file "$src" "$COCKPIT_APPORO" apps-catalog/app-settings.js)"
  check apporo-before 'the entrance record names the source commit' apporo_receipt_commit_is "$COCKPIT_APPORO"
  gate apporo-before
}

phase_emqx_before() {
  local dir=$HOME/woow-emqx-${EMQX_BEFORE:0:12} unit=$QDIR/emqx.container rc
  say "EMQX at $EMQX_BEFORE with the reference machine's LAN bind, then the hand-made ExecStartPre line"
  git clone --quiet "$EMQX_REPO" "$dir"
  git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$EMQX_BEFORE"
  check emqx-before 'checkout at the reference commit' head_is "$dir" "$EMQX_BEFORE"
  if (cd "$dir" && scripts/install.sh --accept-defaults --set "WOOW_EMQX_BIND=$LAN_IP") \
    >"$RES/emqx-before-install.log" 2>&1; then rc=0; else rc=$?; fi
  mask
  check emqx-before 'every line the masking step prints is an ::add-mask:: command (multi-line secrets line by line)' \
    mask_lines_only
  tail -n 40 "$RES/emqx-before-install.log"
  check emqx-before 'install.sh 937ab4b1 with its smoke test succeeded' bash -c \
    "test $rc = 0 && grep -F 'is installed and healthy' '$RES/emqx-before-install.log'"
  gate emqx-before
  cp -p "$unit" "$WORK/emqx.container.as-installed"
  python3 -I - "$unit" "$HERE/emqx-hand-edit.txt" <<'PY'
import sys
unit, edit = sys.argv[1:3]
lines = open(unit).read().split('\n')
at = lines.index('[Service]') + 1
lines[at:at] = open(edit).read().rstrip('\n').split('\n')
open(unit, 'w').write('\n'.join(lines))
PY
  diff -u "$WORK/emqx.container.as-installed" "$unit" >"$RES/emqx-hand-edit.diff" || true # judged below
  check emqx-before 'the hand edit adds exactly the 5 lines after [Service]' python3 -I - "$RES/emqx-hand-edit.diff" "$HERE/emqx-hand-edit.txt" <<'PY'
import sys
diff = open(sys.argv[1]).read().splitlines()
added = [l[1:] for l in diff if l.startswith('+') and not l.startswith('+++')]
removed = [l for l in diff if l.startswith('-') and not l.startswith('---')]
want = open(sys.argv[2]).read().rstrip('\n').split('\n')
print(f'{len(added)} added, {len(removed)} removed')
sys.exit(0 if added == want and not removed else 1)
PY
  systemctl --user daemon-reload
  systemctl --user restart emqx.service
  check emqx-before 'the generated emqx.service carries the hand-made line' bash -c \
    "systemctl --user cat emqx.service | grep -xF 'ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance'"
  check emqx-before 'woow-emqx healthy after the restart with the hand-edited unit' wait_healthy woow-emqx 240
  check emqx-before 'woow-emqx-entrance healthy' wait_healthy woow-emqx-entrance 120
  check emqx-before 'woow-emqx runs the image the lock records' container_image_is_lock woow-emqx
  check emqx-before 'woow-emqx-entrance runs the image the lock records' container_image_is_lock woow-emqx-entrance
  check emqx-before 'no package-dir pointer (937ab4b1 has no settings contract)' bash -c \
    "test ! -e '$HOME/.config/emqx/package-dir' && echo absent"
  gate emqx-before
}

prepull_lock_image() { # prepull_lock_image <container>: pull the lock's public reference, check the ID, add its tags
  python3 -I - "$LOCK" "$1" <<'PY'
import json, subprocess, sys
lock = json.load(open(sys.argv[1]))
ident = lock['containers'][sys.argv[2]]['image_id']
rec = lock['images'][ident]
assert not rec['private_material'], 'private image'
subprocess.run(['podman', 'pull', '--quiet', '--arch=amd64', rec['reference']], check=True, stdout=subprocess.DEVNULL)
got = subprocess.run(['podman', 'image', 'inspect', '--format', '{{.Id}}', rec['reference']], check=True,
                     capture_output=True, text=True).stdout.strip()
print(f'{sys.argv[2]}: pulled {rec["reference"]} -> {got[:12]} (lock {ident[:12]})')
if got != ident:
    sys.exit(1)
for tag in rec['tags']:
    if '@' not in tag:
        subprocess.run(['podman', 'tag', ident, tag], check=True)
        print(f'  tagged {tag}')
PY
}

set_env_key() { # set_env_key <file> <key> <value>
  python3 -I - "$1" "$2" "$3" <<'PY'
import sys
path, key, value = sys.argv[1:4]
lines = open(path).read().split('\n')
hits = [i for i, l in enumerate(lines) if l.startswith(key + '=')]
if hits:
    lines[hits[-1]] = f'{key}={value}'
else:
    lines.insert(len(lines) - 1 if lines and lines[-1] == '' else len(lines), f'{key}={value}')
open(path, 'w').write('\n'.join(lines))
print(f'{key} set')
PY
}

phase_nextcloud_before() {
  local dir=$HOME/woow-nextcloud-${NC_BEFORE:0:12} env=$HOME/.config/nextcloud/nextcloud.env rc c
  say "Nextcloud at $NC_BEFORE (maint/image-v1), as on the reference machine"
  for c in nextcloud-db nextcloud-redis nextcloud-office nextcloud-gateway; do
    check nextcloud-before "public image of $c pulled by the lock's digest" prepull_lock_image "$c"
  done
  gate nextcloud-before
  git clone --quiet "$NC_REPO" "$dir"
  git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$NC_BEFORE"
  check nextcloud-before 'checkout at the reference commit' head_is "$dir" "$NC_BEFORE"
  (cd "$dir" && scripts/install.sh) >"$RES/nextcloud-before-install-1.log" 2>&1
  mask
  cat "$RES/nextcloud-before-install-1.log"
  check nextcloud-before 'first run created nextcloud.env and stopped for review' bash -c \
    "test -f '$env' && grep -F 'then run' '$RES/nextcloud-before-install-1.log'"
  # Per-host settings (the README's review step): the public URL uses the LAN-like address so Collabora's container
  # can reach Nextcloud; the gateway answers on every address like a LAN install.
  set_env_key "$env" HOST_BIND 0.0.0.0
  set_env_key "$env" NEXTCLOUD_PUBLIC_URL "http://$LAN_IP:18081"
  set_env_key "$env" COLLABORA_SERVER_NAME "$LAN_IP:18081"
  set_env_key "$env" NEXTCLOUD_TRUSTED_DOMAINS "localhost 127.0.0.1 $LAN_IP"
  if (cd "$dir" && scripts/install.sh) >"$RES/nextcloud-before-install-2.log" 2>&1; then rc=0; else rc=$?; fi
  mask
  check nextcloud-before 'every line the masking step prints is an ::add-mask:: command (multi-line secrets line by line)' \
    mask_lines_only
  tail -n 60 "$RES/nextcloud-before-install-2.log"
  check nextcloud-before 'install.sh 19a7609 with configure-office and its smoke test succeeded' bash -c \
    "test $rc = 0 && grep -F 'is installed and healthy' '$RES/nextcloud-before-install-2.log'"
  gate nextcloud-before
  for c in nextcloud-db nextcloud-redis nextcloud-office nextcloud-gateway; do
    check nextcloud-before "$c runs the image the lock records" container_image_is_lock "$c"
  done
  info nextcloud-before 'nextcloud-app image (built here from the pinned base; the lock keeps the reference build as private material)' \
    "$(podman inspect --format '{{.ImageName}} {{.Image}}' nextcloud-app)"
  check nextcloud-before 'gateway answers like the reference machine before the update (200 200 302 401 401 403)' \
    gateway_codes 200 200 302 401 401 403
  info nextcloud-before 'richdocuments app version' "$(podman exec -u www-data nextcloud-app php occ app:list --output=json 2>/dev/null | python3 -I -c 'import json, sys; d = json.load(sys.stdin); print({**d.get("enabled", {})}.get("richdocuments"))')"
  gate nextcloud-before
}

office_test() { # office_test <checkout> <label>: the package's own browser test (open an ODT, type, save)
  # Up to 3 attempts, each with a new document: the test reads Collabora's word count the moment the canvas shows,
  # which can still be empty on a fast runner ("ODT content was not loaded"). Every attempt's log is kept.
  local rc n
  for n in 1 2 3; do
    rm -f /tmp/nextcloud-office-editor-missing.png
    if (cd "$1" && "$WORK/pw/bin/python" tests/office_browser.py) >"$RES/office-browser-$2-$n.log" 2>&1; then rc=0; else rc=$?; fi
    printf 'attempt %s: exit %s\n' "$n" "$rc"
    tail -n 6 "$RES/office-browser-$2-$n.log"
    ((rc != 0)) || return 0
    sleep 5
  done
  # What Collabora saw (WOPI access tokens redacted), for the record.
  podman logs --since 10m nextcloud-office 2>&1 | sed -E 's/(access_token(_ttl)?=)[^&" ]+/\1<redacted>/g' \
    | tail -n 300 >"$RES/office-collabora-$2.log" || true
  grep -iE 'wopi|error|fail' "$RES/office-collabora-$2.log" | tail -n 15 || true
  return "$rc"
}

office_edit_test() { # office_edit_test <label>: the harness's own edit-and-save test (waits for Collabora; 2 attempts)
  local rc n
  for n in 1 2; do
    if "$WORK/pw/bin/python" "$HERE/office_edit.py" "$1-$n" >"$RES/office-edit-$1-$n.json" 2>"$RES/office-edit-$1-$n.log"
    then rc=0; else rc=$?; fi
    printf 'attempt %s: exit %s\n' "$n" "$rc"
    cat "$RES/office-edit-$1-$n.json"
    ((rc != 0)) || return 0
    tail -n 5 "$RES/office-edit-$1-$n.log"
    sleep 5
  done
  return "$rc"
}

phase_office_before() {
  local rc
  say 'Playwright (hash-pinned) for the Nextcloud package tests/office_browser.py'
  python3 -m venv "$WORK/pw"
  "$WORK/pw/bin/pip" install --quiet --require-hashes --only-binary=:all: -r "$HERE/requirements-playwright.txt"
  "$WORK/pw/bin/python" -m playwright install --with-deps chromium >"$RES/playwright-install.log" 2>&1
  tail -n 5 "$RES/playwright-install.log"
  local out
  if out=$(office_test "$HOME/woow-nextcloud-${NC_BEFORE:0:12}" before 2>&1); then rc=0; else rc=$?; fi
  printf '%s\n' "$out"
  if ((rc == 0)); then
    touch "$WORK/office-baseline.ok"
    rec add --phase office-before --name 'Office opens, edits and saves an ODT before the update (baseline)' --rc 0 --detail "$out"
  else
    # Not a gate: the update path itself does not depend on it; after the update the same test is then informational.
    info office-before 'Office browser baseline did not pass (the Office test after the update becomes informational)' "$out"
  fi
  if out=$(office_edit_test before 2>&1); then rc=0; else rc=$?; fi
  printf '%s\n' "$out"
  if ((rc == 0)); then
    touch "$WORK/office-edit-baseline.ok"
    rec add --phase office-before --name 'Office edit test (harness): a new ODT opens in Collabora, typed text is saved back to Nextcloud' \
      --rc 0 --detail "$out"
  else
    info office-before 'Office edit test (harness) did not pass before the update (after the update it becomes informational)' "$out"
  fi
  gate office-before
}

write_mqtt_password() { # the broker's generated MQTT password into a 0600 file of the job (never printed)
  python3 -I - "$PRIV/mqtt-password" <<'PY'
import os, subprocess, sys
value = subprocess.run(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}',
                        'woow-emqx-mqtt-password'], check=True, capture_output=True, text=True).stdout.strip()
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, value.encode())
os.close(fd)
PY
}

write_wrong_password() { # the bad-login probe's wrong password: generated once per job (0600), masked at once
  [[ -s $PRIV/mqtt-wrong-password ]] || (umask 077 && newtoken >"$PRIV/mqtt-wrong-password")
  if cmp -s "$PRIV/mqtt-wrong-password" "$PRIV/mqtt-password"; then # never the real one (the probe refuses it too)
    (umask 077 && newtoken >"$PRIV/mqtt-wrong-password")
  fi
  mask
}

phase_testdata() {
  local payload sha
  say 'test data: MQTT retained message and persistent session, Nextcloud user with a file'
  write_mqtt_password
  write_emqx_dashboard_password # counted (never shown) in the logs after each EMQX restart
  payload="retained-$(newtoken)"
  sha=$(printf '%s' "$payload" | sha256sum | cut -d' ' -f1)
  printf '%s\n' "$sha" >"$WORK/retained.sha256"
  check testdata 'MQTT retained message published (QoS 1, retain)' mq retain-set --topic woow/ci/retained --payload "$payload"
  check testdata 'MQTT retained message read back by a new client' retained_intact
  check testdata 'MQTT persistent session created (clean session off, QoS 1 subscription)' \
    mq session-create --client-id woow-ci-persist --topic woow/ci/queue
  check testdata 'MQTT message queued for the offline session' mq session-publish --topic woow/ci/queue --payload Q1-before-step1
  newtoken >"$PRIV/nc-ci-user-password"
  mask
  check testdata 'Nextcloud user ci-user1 created' bash -c \
    "OC_PASS=\$(cat '$PRIV/nc-ci-user-password') podman exec -e OC_PASS -u www-data nextcloud-app php occ user:add --password-from-env --display-name 'CI user' ci-user1"
  head -c 262144 /dev/urandom >"$WORK/ci-file.bin"
  sha256sum "$WORK/ci-file.bin" | cut -d' ' -f1 >"$WORK/nc-file.sha256"
  check testdata 'Nextcloud file uploaded over WebDAV as ci-user1' \
    python3 "$HERE/nctest.py" put "$NC_BASE" ci-user1 "$PRIV/nc-ci-user-password" "$WORK/ci-file.bin" ci-data/ci-file.bin
  check testdata 'Nextcloud file reads back with the same sha256' nc_file_intact
  gate testdata
}

phase_probes_start() {
  local stop=$WORK/probes.stop
  rm -f "$stop"
  say 'downtime probes (MQTT connect loop, steady MQTT client, EMQX dashboard, Nextcloud status.php, Collabora discovery)'
  setsid nohup python3 "$HERE/mqttlite.py" --host "$LAN_IP" --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" \
    --timeout 2 probe --out "$RES/probe-mqtt-connect.jsonl" --stop-file "$stop" --interval 0.25 >"$WORK/probe-mqtt.log" 2>&1 &
  setsid nohup python3 "$HERE/mqttlite.py" --host "$LAN_IP" --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" \
    --timeout 2 steady --out "$RES/probe-mqtt-steady.jsonl" --stop-file "$stop" --interval 0.25 >"$WORK/probe-steady.log" 2>&1 &
  setsid nohup python3 "$HERE/httpprobe.py" --url "http://$LAN_IP:18083/" --out "$RES/probe-emqx-dashboard.jsonl" \
    --stop-file "$stop" --interval 0.25 >"$WORK/probe-dash.log" 2>&1 &
  setsid nohup python3 "$HERE/httpprobe.py" --url "$NC_BASE/status.php" --expect-json installed=true \
    --expect-json maintenance=false --out "$RES/probe-nextcloud-status.jsonl" --stop-file "$stop" --interval 0.25 \
    >"$WORK/probe-status.log" 2>&1 &
  setsid nohup python3 "$HERE/httpprobe.py" --url "$NC_BASE/hosting/discovery" --expect-substring '<wopi-discovery' \
    --out "$RES/probe-collabora-discovery.jsonl" --stop-file "$stop" --interval 0.5 >"$WORK/probe-discovery.log" 2>&1 &
  setsid nohup python3 "$HERE/httpprobe.py" --url "$APPORO_URL/" --expect-substring '<html' \
    --out "$RES/probe-apporo-entrance.jsonl" --stop-file "$stop" --interval 0.25 >"$WORK/probe-apporo.log" 2>&1 &
  setsid nohup python3 "$HERE/httpprobe.py" --url https://127.0.0.1:9090/ --insecure --expect-substring '<html' \
    --out "$RES/probe-cockpit-main.jsonl" --stop-file "$stop" --interval 0.5 >"$WORK/probe-cockpit.log" 2>&1 &
  # Logins the broker must refuse (the right user with a wrong password, no credentials, an unknown user), all the
  # time: an accepted one, for example while the broker starts, is a failure of the EMQX checks. The wrong password
  # is generated once and masked before the probe starts (a stopping 5.8.9 broker logs it).
  write_wrong_password
  setsid nohup python3 "$HERE/mqttlite.py" --host "$LAN_IP" --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" \
    --timeout 2 badprobe --wrong-password-file "$PRIV/mqtt-wrong-password" --out "$RES/probe-mqtt-badlogin.jsonl" \
    --stop-file "$stop" --interval 0.25 >"$WORK/probe-bad.log" 2>&1 &
  sleep 15
  check probes 'MQTT connect probe succeeds before the steps' probe_baseline_ok "$RES/probe-mqtt-connect.jsonl"
  check probes 'EMQX dashboard probe succeeds before the steps' probe_baseline_ok "$RES/probe-emqx-dashboard.jsonl"
  check probes 'Nextcloud status.php probe succeeds before the steps' probe_baseline_ok "$RES/probe-nextcloud-status.jsonl"
  check probes 'Collabora discovery probe succeeds before the steps' probe_baseline_ok "$RES/probe-collabora-discovery.jsonl"
  check probes 'Apporo entrance probe succeeds before the steps' probe_baseline_ok "$RES/probe-apporo-entrance.jsonl"
  check probes 'main Cockpit probe succeeds before the steps' probe_baseline_ok "$RES/probe-cockpit-main.jsonl"
  check probes 'steady MQTT client connected' steady_connected
  check probes 'bad-login probe: every bad login refused before the steps (937ab4b1)' \
    python3 "$HERE/emqxcheck.py" badlogins --res "$RES" --all --json "$RES/emqx-badlogins-baseline.json"
  gate probes
}

paste_safe() { # paste_safe <file>: what a terminal paste could change is absent (tabs, history expansion, ...)
  python3 -I - "$1" <<'PY'
import re, sys
text = open(sys.argv[1], encoding='utf-8').read()
bad = []
for n, line in enumerate(text.split('\n'), 1):
    if '\t' in line:
        bad.append(f'{n}: tab')
    if any(ord(c) > 126 or (ord(c) < 32) for c in line):
        bad.append(f'{n}: non-ASCII or control character')
    if re.search(r'!(?![ =(])', line):
        bad.append(f'{n}: history-expansion sequence')
    if '`' in line:
        bad.append(f'{n}: backquote')
    if line.strip() == 'WOOW_OWNER_STEP':
        bad.append(f'{n}: the heredoc terminator')
print(f'{len(text.splitlines())} lines; ' + ('; '.join(bad) if bad else 'nothing a paste could change'))
sys.exit(1 if bad else 0)
PY
}

sudo_asks_password() { # sudo_asks_password <account>: sudo -n refuses because a password is required
  local out
  if out=$(sudo -u "$1" -H sudo -n true 2>&1); then
    echo 'no password asked'
    return 1
  fi
  printf '%s\n' "$out"
  [[ $out == *'password is required'* ]]
}

phase_step1() {
  local script=$HERE/owner-sudo-step.sh sum rc paste=$WORK/owner-paste.txt
  read -r sum _ <"$HERE/owner-sudo-step.sha256"
  check step1-pre 'the owner block is the reviewed one (sha256 of owner-sudo-step.sh)' bash -c \
    "cd '$HERE' && echo '$sum  owner-sudo-step.sh' | sha256sum -c -"
  check step1-pre 'the owner block is paste-safe' paste_safe "$script"
  check step1-pre "the harness expects the owner block's pin ($COCKPIT_AFTER_VERSION, PIN_COMMIT, PIN_TREE)" pins_agree
  info step1-pre 'refresh-cockpit-pin.py --check at run time (is the pinned release the newest one?)' \
    "$(python3 "$HERE/refresh-cockpit-pin.py" --check 2>&1 || true)"
  check step1-pre "$ADMIN still cannot read the owner's home" bash -c \
    "if sudo -u '$ADMIN' -H test -r '$HOME'; then echo readable; exit 1; fi; echo 'not readable'"
  # From here on the second account's sudo asks for its password (sudo group, as on the reference machine); the
  # terminal types it at the prompt.
  sudo rm -f "/etc/sudoers.d/90-$ADMIN"
  check step1-pre "$ADMIN's sudo now asks for its password" sudo_asks_password "$ADMIN"
  gate step1-pre || return 1
  sudo cat /etc/cockpit/cockpit.conf >"$WORK/cockpit.conf.before-step1"
  # Exactly what the owner pastes: the heredoc around the reviewed block (owner-sudo-step.md).
  { printf '%s\n' "sudo bash -s <<'WOOW_OWNER_STEP'"; cat "$script"; printf '%s\n' 'WOOW_OWNER_STEP'; } >"$paste"
  python3 "$HERE/snapshot.py" take "$WORK/snap-step1-before.json"
  rec marker --step step1 --event start
  say "step 1: the owner block pasted into an interactive shell of $ADMIN (a terminal, like Cockpit's)"
  # The paste reaches the second account's shell only through the terminal (ptypaste.py plays xterm.js: bracketed
  # paste, then Enter); that account reads no file of the owner's home. Its closing `exit $?` carries the status.
  if sudo python3 -I "$HERE/ptypaste.py" --user "$ADMIN" --paste "$paste" --password-file "$PRIV/cockpit-login-password" \
    --timeout 1100 >"$RES/owner-terminal.log" 2>"$WORK/ptypaste.err"; then
    rc=0
  else
    rc=$?
  fi
  cat "$WORK/ptypaste.err"
  cp "$WORK/ptypaste.err" "$RES/owner-terminal-driver.txt"
  rec marker --step step1 --event end
  python3 "$HERE/snapshot.py" take "$WORK/snap-step1-after.json"
  printf '%s\n' "$rc" >"$WORK/step1.rc"
  tr -d '\r' <"$RES/owner-terminal.log" | sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g' >"$RES/owner-terminal.txt" || true
  tail -n 40 "$RES/owner-terminal.txt"
  local log
  log=$(sudo find /var/log/woow-owner-step -maxdepth 1 -name '*.log' -type f 2>/dev/null | sort | tail -n 1)
  if [[ -n $log ]]; then
    printf '%s\n' "$log" >"$WORK/owner-log.path"
    sudo stat -c '%a %U %G' "$log" >"$WORK/owner-log.stat"
    sudo cat "$log" >"$RES/owner-sudo-step.log"
  fi
}

owner_result() { # owner_result <log> <line prefix> <python regex>: one RESULT line matches
  python3 -I - "$@" <<'PY'
import re, sys
log, prefix, pattern = sys.argv[1:4]
text = open(log).read()
block = text.split('=== RESULT (paste this block back)', 1)[-1] if 'RESULT (paste' in text else ''
line = next((l for l in block.splitlines() if l.startswith(prefix)), '')
print(line or f'no "{prefix}" line in the RESULT block')
sys.exit(0 if line and re.fullmatch(pattern, line) else 1)
PY
}

phase_check1() {
  local log=$RES/owner-sudo-step.log backup_id apporo_src=$HOME/woow-cockpit-apporo-${COCKPIT_APPORO:0:12}
  sleep "$SETTLE"
  rec downtime --step step1 --settle "$SETTLE"
  check check1 "the pasted block exited 0 in $ADMIN's terminal" same_value 0 "$(cat "$WORK/step1.rc")"
  check check1 '1 log written to /var/log/woow-owner-step, root:adm mode 640' bash -c \
    "test -s '$log' && cat '$WORK/owner-log.path' && grep -qx '640 root adm' '$WORK/owner-log.stat' && cat '$WORK/owner-log.stat'"
  check check1 "sudo asked for $ADMIN's password once and the terminal typed it" bash -c \
    "grep -F 'sudo asked for the password; typed it once' '$RES/owner-terminal-driver.txt' && grep -F 'sudo password prompts: 1' '$RES/owner-terminal-driver.txt'"
  check check1 'the typed password is not in the terminal transcript (sudo does not echo it)' password_not_in_transcript
  check check1 'the terminal shows the same RESULT block' result_block_same "$RES/owner-terminal.txt" "$log"
  check check1 "RESULT cockpit: installed $COCKPIT_AFTER_VERSION, verified, no drift" owner_result "$log" 'cockpit  ' \
    "cockpit  installed $COCKPIT_AFTER_RE; backup_id=\\S+; verify=verified; drift=\\[\\]"
  check check1 'RESULT source: pinned commit, tree and VERSION' owner_result "$log" 'source   ' \
    "source   commit $COCKPIT_AFTER; tree $COCKPIT_AFTER_TREE; VERSION $COCKPIT_AFTER_RE"
  check check1 'RESULT parallel: the Apporo entrance reinstalled from the same source and verified' owner_result "$log" \
    'parallel ' "parallel from $COCKPIT_AFTER_RE \\($COCKPIT_AFTER\\), verify=verified: apporo:reinstalled"
  check check1 'RESULT replay: engine 2.0.8 bound' owner_result "$log" 'replay   ' '.*: yes'
  check check1 'RESULT timer enabled/active' owner_result "$log" 'timer    ' 'timer    woowtech-cockpit-backup-schedule\.timer: enabled/active'
  check check1 'RESULT holds: 9 packages held' owner_result "$log" 'holds    ' \
    "holds    held \\(9 packages\\); on hold now: $HOLDS"
  check check1 'the plan check passed with the rehearsed plan (6 files, no directories, brand, timer steps)' \
    log_has "$log" 'plan check: OK'
  check check1 'the parallel plan check passed (same source, same configuration)' log_has "$log" 'parallel plan check (apporo): OK'
  check check1 'the temporary source directory is gone' owner_tmp_gone
  check check1 "2 the $(expected_after_count) files of expected-cockpit-after.sha256 match" expected_after_all OK
  check check1 "3 VERSION is $COCKPIT_AFTER_VERSION" same_value "$COCKPIT_AFTER_VERSION" "$(cat /usr/local/lib/woowtech-cockpit-backup/VERSION)"
  check check1 "4 BOUND_REPLAY_ENGINES lists '2.0.8'" bash -c "grep -n '^BOUND_REPLAY_ENGINES' '$HELPER' | tee /dev/stderr | grep -q \"'2.0.8'\""
  backup_id=$(sed -n 's/^cockpit  .*backup_id=\([^;]*\);.*/\1/p' "$log" | tail -n 1)
  check check1 '5 the newest source backup is the run backup_id' same_value "$backup_id" "$(sudo ls /var/backups/woowtech-cockpit-source | tail -n 1)"
  check check1 '6 apt-mark showhold lists exactly the 9 packages' holds_in_place
  check check1 '6 dpkg shows hi with the lock versions' holds_status_hi
  check check1 '7 scheduled-backup timer enabled and active' bash -c \
    'test "$(systemctl is-enabled woowtech-cockpit-backup-schedule.timer)/$(systemctl is-active woowtech-cockpit-backup-schedule.timer)" = enabled/active && echo enabled/active'
  check check1 "8 the installer record: source_version $COCKPIT_AFTER_VERSION, brand woowtech" sudo_json_ok \
    /var/lib/woowtech-cockpit/installed.json "d.get('source_version') == '$COCKPIT_AFTER_VERSION' and d.get('brand') == 'woowtech'"
  check check1 '9 restarted = the prediction: the backup timer (stopped and started) and the Apporo entrance only' \
    restarts_are "$WORK/snap-step1-before.json" "$WORK/snap-step1-after.json" \
    'woowtech-cockpit-backup-schedule.timer cockpit-apporo-pi-public.service cockpit-apporo-pi-local.service apporo-cockpit-pwa.service' \
    'apporo-cockpit-pwa'
  check check1 "10 Cockpit serves the Services, Backup and Apps pages after a new login ($ADMIN)" \
    helper_call ui "$ADMIN" "$PRIV/cockpit-login-password"
  check check1 "Apporo: the entrance record names ${COCKPIT_AFTER:0:8} (a new release is current)" apporo_receipt_commit_is "$COCKPIT_AFTER"
  check check1 'Apporo: the frontend Quadlet equals the release copy (rewritten by the reinstall)' bash -c \
    "cmp '$QDIR/apporo-cockpit-pwa.container' /etc/cockpit/parallel-ingress/apporo/current/quadlet.container && grep -E '^Volume=' '$QDIR/apporo-cockpit-pwa.container'"
  check check1 'Apporo: the recorded backend equals the installed helper' bash -c \
    "python3 -I -c 'import json, sys, hashlib; d = json.load(open(sys.argv[1])); h = hashlib.sha256(open(sys.argv[2], \"rb\").read()).hexdigest(); print(h[:12], d[\"backend_hashes\"][sys.argv[2][1:]][:12]); sys.exit(0 if h == d[\"backend_hashes\"][sys.argv[2][1:]] else 1)' /etc/cockpit/parallel-ingress/apporo/current/receipt.json '$HELPER'"
  check check1 'Apporo: Pi gateway units and the frontend unit active' apporo_units_active
  check check1 'Apporo: verify from a checkout of the same source' bash -c \
    "set -o pipefail; cd '$apporo_src' && git -c advice.detachedHead=false checkout --quiet --detach '$COCKPIT_AFTER' && sudo env PYTHONDONTWRITEBYTECODE=1 python3 -B parallel-ingress/manage.py verify --instance apporo 2>'$RES/apporo-after-verify.err' | tee '$RES/apporo-after-verify.json' | python3 -I -c 'import json, sys; d = json.load(sys.stdin); print(d[\"status\"], d[\"source_commit\"][:12], d[\"brand\"]); sys.exit(0 if d[\"status\"] == \"verified\" and d[\"source_commit\"] == sys.argv[1] else 1)' '$COCKPIT_AFTER' || { tail -n 20 '$RES/apporo-after-verify.err'; exit 1; }"
  check check1 "Apporo: the entrance now serves the new apps page (app-settings.js of $COCKPIT_AFTER_VERSION)" entrance_page_is \
    "$APPORO_URL" /cockpit/@localhost/woowtechapps/app-settings.js "$(sha_of_commit_file "$apporo_src" "$COCKPIT_AFTER" apps-catalog/app-settings.js)"
  # Both entrances must serve the pinned release's omnigent-settings.js (the Omnigent settings page, changed in the
  # recent releases): the main Cockpit from the common layer, the Apporo one from its own release copy.
  check check1 "the main Cockpit serves omnigent-settings.js of $COCKPIT_AFTER_VERSION ($ADMIN logged in)" entrance_page_is \
    https://127.0.0.1:9090 /cockpit/@localhost/woowtechapps/omnigent-settings.js \
    "$(sha_of_commit_file "$apporo_src" "$COCKPIT_AFTER" apps-catalog/omnigent-settings.js)"
  check check1 "Apporo: the entrance serves omnigent-settings.js of $COCKPIT_AFTER_VERSION" entrance_page_is \
    "$APPORO_URL" /cockpit/@localhost/woowtechapps/omnigent-settings.js \
    "$(sha_of_commit_file "$apporo_src" "$COCKPIT_AFTER" apps-catalog/omnigent-settings.js)"
  check check1 'Apporo: the Cockpit Origins line was left as it was (no Cockpit restart needed)' bash -c \
    "sudo grep -E '^Origins' /etc/cockpit/cockpit.conf | sed 's|https://[a-z0-9.-]*|https://<origin>|g'; sudo cmp /etc/cockpit/cockpit.conf '$WORK/cockpit.conf.before-step1'"
  info check1 'EMQX settings in Cockpit before the EMQX update (937ab4b1 has no settings contract)' \
    "$(helper_call settings-get "$HELPER" "$OWNER" emqx.service)"
  check check1 'MQTT retained message intact' retained_intact
  check check1 'MQTT persistent session intact (broker not restarted): queued message delivered' \
    mq session-check --client-id woow-ci-persist --topic woow/ci/queue --expect-payload Q1-before-step1
  check check1 'queue the next message for the session' mq session-publish --topic woow/ci/queue --payload Q2-before-step2
  check check1 'Nextcloud file intact' nc_file_intact
  rec expect --phase check1 --step step1 --probe mqtt-connect --none
  rec expect --phase check1 --step step1 --probe mqtt-steady --none
  rec expect --phase check1 --step step1 --probe emqx-dashboard --none
  rec expect --phase check1 --step step1 --probe nextcloud-status --none
  rec expect --phase check1 --step step1 --probe collabora-discovery --none
  rec expect --phase check1 --step step1 --probe cockpit-main --none
  rec expect --phase check1 --step step1 --probe apporo-entrance --at-most 30
  gate check1
}

phase_step2() {
  local dir rc
  candidates_load
  date +%s.%6N >"$WORK/step2.t0"
  rec marker --step step2 --event start
  python3 "$HERE/snapshot.py" take "$WORK/snap-step2-before.json"
  fact emqx_candidate "$EMQX_CAND_REF $EMQX_CAND tree $EMQX_CAND_TREE parents $EMQX_CAND_PARENTS"
  fact emqx_main_sha "$(git ls-remote "$EMQX_REPO" refs/heads/main | cut -f1)"
  dir=$HOME/woow-emqx-${EMQX_CAND:0:12}
  say "step 2: the EMQX candidate = $EMQX_CAND_REF $EMQX_CAND (tree $EMQX_CAND_TREE)"
  candidate_checkout emqx "$EMQX_REPO" "$EMQX_PR" "$EMQX_CAND" "$EMQX_CAND_TREE" "$EMQX_CAND_PARENTS" "$dir"
  git -C "$dir" log --oneline -4 | tee "$RES/emqx-candidate-log.txt"
  check step2 "the checkout is the EMQX candidate ($EMQX_CAND_REF ${EMQX_CAND:0:12}, tree ${EMQX_CAND_TREE:0:12})" \
    candidate_is emqx "$dir" "$EMQX_CAND" "$EMQX_CAND_TREE"
  check step2 'git status --porcelain is empty' tree_clean "$dir"
  (cd "$dir" && scripts/install.sh --dry-run) >"$RES/emqx-dryrun-before.log" 2>&1 || true # judged by the gate
  cat "$RES/emqx-dryrun-before.log"
  check step2 'the dry run prints exactly the predicted lines (emqx.container and the new gate script change)' \
    python3 "$HERE/dryrun_gate.py" emqx-before-upgrade "$RES/emqx-dryrun-before.log"
  if ! gate step2; then
    rec marker --step step2 --event end
    return 1 # anything else in the dry run: stop
  fi
  if (cd "$dir" && scripts/upgrade.sh) >"$RES/emqx-upgrade.log" 2>&1; then rc=0; else rc=$?; fi
  rec marker --step step2 --event end
  python3 "$HERE/snapshot.py" take "$WORK/snap-step2-after.json"
  mask
  cat "$RES/emqx-upgrade.log"
  printf '%s\n' "$rc" >"$WORK/step2.rc"
}

phase_check2() {
  local dir unit=$QDIR/emqx.container hand='ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance'
  candidates_load
  dir=$HOME/woow-emqx-${EMQX_CAND:0:12}
  sleep "$SETTLE"
  rec downtime --step step2 --settle "$SETTLE"
  check check2 'upgrade.sh exited 0' same_value 0 "$(cat "$WORK/step2.rc")"
  check check2 'upgrade.sh ends with upgrade complete' log_has "$RES/emqx-upgrade.log" 'upgrade complete (unit snapshot:'
  check check2 'smoke test: no FAIL line' no_fail_lines "$RES/emqx-upgrade.log"
  check check2 'full smoke test summary before upgrade complete: 0 failed (the quick one after a rollback does not count)' \
    full_smoke_summary_ok "$RES/emqx-upgrade.log"
  check check2 "the smoke test's A8 passed (no secret in the journal since upgrade.sh started, nor in the container log)" \
    log_has "$RES/emqx-upgrade.log" 'PASS A8 no secret in'
  check check2 'the hand-made line is gone from emqx.container' file_lacks_line "$unit" "$hand"
  check check2 'the packaged cleanup line replaces it' file_has_line "$unit" "$hand woow-emqx-ngrok"
  check check2 'HealthCmd is the curl on 127.0.0.1:18093/status' file_has_line "$unit" \
    'HealthCmd=curl -fsS --max-time 8 -o /dev/null http://127.0.0.1:18093/status'
  check check2 'the hand-edited copy is kept (installer state and the upgrade unit snapshot)' hand_copy_kept "$hand"
  (cd "$dir" && scripts/install.sh --dry-run) >"$RES/emqx-dryrun-after.log" 2>&1 || true # judged by the gate
  check check2 'a second dry run of the same checkout has nothing left to change' \
    python3 "$HERE/dryrun_gate.py" emqx-after-upgrade "$RES/emqx-dryrun-after.log"
  check check2 'emqx.service and emqx-entrance.service active' units_active emqx.service emqx-entrance.service
  check check2 'emqx.service NRestarts=0' same_value 0 "$(systemctl --user show -p NRestarts --value emqx.service)"
  check check2 'woow-emqx healthy (podman healthcheck run)' wait_healthy woow-emqx 60
  check check2 'image digest still sha256:35b46f7a' bash -c \
    "podman image inspect -f '{{.Digest}}' \$(podman inspect -f '{{.Image}}' woow-emqx) | tee /dev/stderr | grep -q '^sha256:35b46f7a'"
  check check2 'woow-emqx still runs the image the lock records' container_image_is_lock woow-emqx
  check check2 'placeholder secret woow-emqx-ngrok-authtoken exists (name only)' bash -c \
    "podman secret ls --format '{{.Name}}' | grep -x woow-emqx-ngrok-authtoken"
  check check2 'package-dir points at the new checkout' same_value "$dir" "$(cat "$HOME/.config/emqx/package-dir")"
  check check2 'the steady MQTT client is connected again' steady_connected
  check check2 'units restarted = the prediction (emqx.service, emqx-entrance.service; nothing else)' \
    restarts_are "$WORK/snap-step2-before.json" "$WORK/snap-step2-after.json" \
    'emqx.service emqx-entrance.service' 'woow-emqx woow-emqx-entrance'
  # The start gate of the candidate (config/listener-gate.sh, run by the unit as ExecStartPost=).
  check check2 'the start gate script is the checkout one (~/.config/emqx/listener-gate.sh)' \
    cmp "$HOME/.config/emqx/listener-gate.sh" "$dir/config/listener-gate.sh"
  check check2 'emqx.container boots the broker without its MQTT listeners (ERL_AFLAGS boot_modules [broker])' \
    bash -c "grep -F 'ERL_AFLAGS=-emqx boot_modules [broker]' '$unit'"
  check check2 'emqx.container opens them with the start gate (ExecStartPost=)' \
    bash -c "grep -F 'ExecStartPost=/usr/bin/bash %h/.config/emqx/listener-gate.sh' '$unit'"
  check check2 'emqx.container stops them first when the broker stops (ExecStop=)' \
    bash -c "grep -F 'ExecStop=-/usr/bin/timeout --kill-after=5 20 /usr/bin/podman exec woow-emqx /opt/emqx/bin/emqx eval' '$unit'"
  emqx_step_checks check2 step2
  local get
  get=$(helper_call settings-get "$HELPER" "$OWNER" emqx.service)
  check check2 "Cockpit $COCKPIT_AFTER_VERSION reads the EMQX settings: engine 2.0.8" json_ok "$get" \
    "d.get('ok') is True and d.get('engine') == '2.0.8' and d.get('schema') == 2"
  check check2 'bound replay: the new helper accepts engine 2.0.8 (a made-up run id is refused as stale-run)' json_ok \
    "$(helper_call settings-apply "$HELPER" "$OWNER" emqx.service '{"id": "20261227-000000-0001"}')" "d.get('code') == 'stale-run'"
  check check2 'order: the 2026.12.12.2 helper refuses the same replay (replay-unsupported)' json_ok \
    "$(helper_call settings-apply "$WORK/old-cockpit-services" "$OWNER" emqx.service '{"id": "20261227-000000-0001"}')" \
    "d.get('code') == 'replay-unsupported'"
  check check2 'the 9 apt holds in place' holds_in_place
  check check2 'MQTT retained message intact (disc storage)' retained_intact
  local session rc=0
  session=$(mq session-check --client-id woow-ci-persist --topic woow/ci/queue --expect-payload Q2-before-step2) || rc=$?
  info check2 'MQTT persistent session across the broker restart (EMQX 5.8.9 keeps sessions in memory; durable sessions are not enabled)' "$session"
  check check2 'MQTT persistent session re-created after the restart' \
    mq session-create --client-id woow-ci-persist --topic woow/ci/queue
  check check2 'Nextcloud file intact' nc_file_intact
  rec expect --phase check2 --step step2 --probe mqtt-connect --at-most 60
  rec expect --phase check2 --step step2 --probe mqtt-steady --at-most 60
  rec expect --phase check2 --step step2 --probe emqx-dashboard --at-most 60
  rec expect --phase check2 --step step2 --probe nextcloud-status --none
  rec expect --phase check2 --step step2 --probe collabora-discovery --none
  rec expect --phase check2 --step step2 --probe cockpit-main --none
  rec expect --phase check2 --step step2 --probe apporo-entrance --none
  gate check2
}

phase_settings_save() {
  local out run_id
  python3 "$HERE/snapshot.py" take "$WORK/snap-settings-before.json"
  date +%s.%6N >"$WORK/settings-save.t0"
  rec marker --step settings-save --event start
  say 'an EMQX setting saved through the Cockpit settings backend (log level warning -> notice)'
  out=$(helper_call settings-apply "$HELPER" "$OWNER" emqx.service '{"set": {"log_level": "notice"}}')
  printf '%s\n' "$out"
  check settings-save 'the Cockpit helper accepted the change and started the background run' json_ok "$out" \
    "d.get('ok') is True and bool(d.get('id'))"
  run_id=$(python3 -I -c 'import json, sys; print(json.loads(sys.argv[1]).get("id") or "")' "$out")
  check settings-save 'the background run succeeded' helper_call wait-apply "$HELPER" "$OWNER" emqx.service "$run_id" 420
  rec marker --step settings-save --event end
  python3 "$HERE/snapshot.py" take "$WORK/snap-settings-after.json"
  sleep "$SETTLE"
  rec downtime --step settings-save --settle "$SETTLE"
  check settings-save 'log level notice in the env file, the running broker and the settings page' emqx_log_level_is notice
  info settings-save 'what restarted for the saved setting' "$(python3 "$HERE/snapshot.py" diff "$WORK/snap-settings-before.json" "$WORK/snap-settings-after.json")"
  check settings-save 'woow-emqx healthy' wait_healthy woow-emqx 120
  emqx_step_checks settings-save settings-save
  check settings-save 'emqx.service NRestarts=0 (no failed start gate)' same_value 0 "$(systemctl --user show -p NRestarts --value emqx.service)"
  check settings-save 'MQTT retained message intact' retained_intact
  check settings-save 'MQTT persistent session re-created for step 3' \
    mq session-create --client-id woow-ci-persist --topic woow/ci/queue
  check settings-save 'queue a message for the session' mq session-publish --topic woow/ci/queue --payload Q4-before-step3
  rec expect --phase settings-save --step settings-save --probe nextcloud-status --none
  rec expect --phase settings-save --step settings-save --probe mqtt-connect --at-most 120
  rec expect --phase settings-save --step settings-save --probe apporo-entrance --none
  gate settings-save
}

phase_step3() {
  local dir rc again='' t0 br ns
  candidates_load
  dir=$HOME/woow-nextcloud-${NC_CAND:0:12}
  check step3-pre 'gateway answers before step 3 (200 200 302 401 401 403)' gateway_codes 200 200 302 401 401 403
  check step3-pre "the app image $NC_APP_IMAGE is in local storage (install.sh calls build-app.sh: a no-op only then)" \
    podman image exists "$NC_APP_IMAGE"
  python3 "$HERE/snapshot.py" take "$WORK/snap-step3-before.json"
  # Probes inside the app container (database and Redis by name, by address, name lookups only) and the process ids
  # of the network name server: they showed the app stall of the earlier runs (the bridge moved its MAC address).
  fact step3_aardvark_dns_before "$(aardvark_pids)"
  ncprobe_start 900
  # The bridge of nextcloud-network: its MAC address, polled inside the rootless network namespace through the step,
  # and whether it is left to the kernel (addr_assign_type 1) or fixed (3) before and after.
  br=$(nc_bridge_name)
  ns=$(nc_netns_pid "$br" || true)
  printf '%s %s\n' "${br:-none}" "${ns:-none}" >"$WORK/step3.bridge"
  nc_assign_type "$ns" "$br" >"$WORK/step3.assign-before"
  rm -f "$WORK/bridgewatch.stop"
  if [[ -n $br && -n $ns ]]; then
    setsid nohup sudo nsenter -t "$ns" -n python3 -I "$HERE/bridgewatch.py" watch --dev "$br" \
      --out "$RES/nc-bridge-step3.jsonl" --stop "$WORK/bridgewatch.stop" --interval 0.1 --heartbeat 1 \
      >"$WORK/bridgewatch.log" 2>&1 &
    sleep 1
  fi
  t0=$(date +%s.%N)
  printf '%s\n' "$t0" >"$WORK/step3.t0"
  rec marker --step step3 --event start
  say "step 3: the Nextcloud candidate = $NC_CAND_REF $NC_CAND (tree $NC_CAND_TREE)"
  fact nextcloud_candidate "$NC_CAND_REF $NC_CAND tree $NC_CAND_TREE parents $NC_CAND_PARENTS"
  candidate_checkout nextcloud "$NC_REPO" "$NC_PR" "$NC_CAND" "$NC_CAND_TREE" "$NC_CAND_PARENTS" "$dir"
  git -C "$dir" log --oneline -4 | tee "$RES/nextcloud-candidate-log.txt"
  check step3 "the checkout is the Nextcloud candidate ($NC_CAND_REF ${NC_CAND:0:12}, tree ${NC_CAND_TREE:0:12})" \
    candidate_is nextcloud "$dir" "$NC_CAND" "$NC_CAND_TREE"
  check step3 'git status --porcelain is empty' tree_clean "$dir"
  (cd "$dir" && scripts/install.sh --dry-run) >"$RES/nextcloud-dryrun-before.log" 2>&1 || true # judged by the gate
  cat "$RES/nextcloud-dryrun-before.log"
  check step3 'the dry run prints exactly the predicted lines (the office and the gateway unit change)' \
    python3 "$HERE/dryrun_gate.py" nextcloud-before-install "$RES/nextcloud-dryrun-before.log"
  if ! gate step3; then
    rec marker --step step3 --event end
    return 1
  fi
  if (cd "$dir" && scripts/install.sh) >"$RES/nextcloud-install.log" 2>&1; then rc=0; else rc=$?; fi
  if [[ $rc != 0 ]]; then
    # The written procedure's safety net (decided: the package fix first, one retry kept): when install.sh stops,
    # run the same install.sh once more: it restarts nothing that already restarted and repeats the idempotent
    # configuration and the smoke test. The first exit code still decides the check 'install.sh exited 0'; the
    # second run is recorded.
    if (cd "$dir" && scripts/install.sh) >"$RES/nextcloud-install-again.log" 2>&1; then again=0; else again=$?; fi
    printf '%s\n' "$again" >"$WORK/step3-again.rc"
  fi
  rec marker --step step3 --event end
  read -r br ns <"$WORK/step3.bridge"
  nc_assign_type "$ns" "$br" >"$WORK/step3.assign-after"
  # Diagnosis only (nothing is repaired here): Nextcloud's own log entries of the step, kept as a result file and
  # scrubbed like every other one (secrets, access tokens); check3 prints a shortened summary.
  nclog_since "$t0" "$RES/nextcloud-log-step3.jsonl"
  fact step3_aardvark_dns_after "$(aardvark_pids)"
  python3 "$HERE/snapshot.py" take "$WORK/snap-step3-after.json"
  mask
  cat "$RES/nextcloud-install.log"
  if [[ -n $again ]]; then
    printf '\n--- the same install.sh run again: exit %s ---\n' "$again"
    cat "$RES/nextcloud-install-again.log"
  fi
  printf '%s\n' "$rc" >"$WORK/step3.rc"
}

phase_check3() {
  local dir app_before app_after last_log=$RES/nextcloud-install.log start end br ns mac
  candidates_load
  dir=$HOME/woow-nextcloud-${NC_CAND:0:12}
  sleep "$SETTLE"
  touch "$WORK/bridgewatch.stop"
  rec downtime --step step3 --settle "$SETTLE"
  sleep 1
  [[ ! -e $RES/nc-bridge-step3.jsonl ]] || sudo chown "$(id -u):$(id -g)" "$RES/nc-bridge-step3.jsonl"
  read -r start end < <(python3 -I -c '
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
s = [r["t"] for r in rows if r.get("step") == "step3" and r["event"] == "start"]
e = [r["t"] for r in rows if r.get("step") == "step3" and r["event"] == "end"]
print(s[0] if s else 0, (e[-1] if e else 0) + float(sys.argv[2]))' "$RES/markers.jsonl" "$SETTLE")
  read -r br ns <"$WORK/step3.bridge"
  # The bridge MAC address (the package fix: install.sh fixes it before it restarts anything, the gateway at its start).
  # The watcher writes a heartbeat line every second and a last line when it sees the stop file: a watcher that
  # stopped before the end of the window (step 3 + the settle time) or left a gap above 5 s fails this check.
  check check3 'the bridge of nextcloud-network kept its MAC address through step 3 (polled every 0.1 s inside the rootless network namespace; the watcher watched the whole window)' \
    python3 "$HERE/bridgewatch.py" analyze --file "$RES/nc-bridge-step3.jsonl" --start "$start" --end "$end" \
    --json "$RES/nc-bridge-step3.json"
  info check3 'bridge address before step 3 (addr_assign_type: 1 = left to the kernel, 3 = fixed)' \
    "bridge ${br:-none}: addr_assign_type $(cat "$WORK/step3.assign-before")"
  check check3 'the bridge address is fixed after step 3 (addr_assign_type 3)' same_value 3 "$(cat "$WORK/step3.assign-after")"
  check check3 "install.sh fixed the bridge address before it restarted anything (its 'keeps the MAC address' line comes before its first restart line)" \
    python3 "$HERE/bridgewatch.py" pin-order --log "$RES/nextcloud-install.log"
  mac=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1])).get("mac_at_start") or "none")' "$RES/nc-bridge-step3.json" 2>/dev/null || echo none)
  check check3 "the gateway's start (ExecStartPre=) fixed the same address ($mac)" bash -c \
    "sudo journalctl --no-pager -o cat --since '@$(cut -c1-17 "$WORK/step3.t0")' SYSLOG_IDENTIFIER=nextcloud-gateway | grep -F 'keeps the MAC address $mac'"
  check check3 'nextcloud-gateway.container carries the bridge MAC pin (ExecStartPre=)' \
    bash -c "grep -F 'pin-bridge-mac' '$QDIR/nextcloud-gateway.container'"
  info check3 'the Nextcloud app around the restart: status.php through the gateway, database and Redis from inside the app container, Nextcloud log' \
    "$(python3 "$HERE/ncstall.py" window --res "$RES" --step step3 --settle "$SETTLE" \
      --log "$RES/nextcloud-log-step3.jsonl" --json "$RES/nextcloud-step3-stall.json" 2>&1 || true)"
  info check3 'aardvark-dns (rootless podman name server) process ids before and after step 3' \
    "$(python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); print("before", d.get("step3_aardvark_dns_before"), "after", d.get("step3_aardvark_dns_after"))' "$RES/facts.json" 2>&1 || true)"
  check check3 'install.sh exited 0' same_value 0 "$(cat "$WORK/step3.rc")"
  if [[ -f $WORK/step3-again.rc ]]; then
    last_log=$RES/nextcloud-install-again.log
    info check3 "install.sh stopped (exit $(cat "$WORK/step3.rc")); the same install.sh run again: exit $(cat "$WORK/step3-again.rc")" \
      "$(tail -n 6 "$last_log")"
  fi
  check check3 'the last install.sh run ends healthy (smoke passed)' log_has "$last_log" 'is installed and healthy'
  check check3 'smoke test: no FAIL line' no_fail_lines "$last_log"
  check check3 'install.sh ran build-app.sh, which built nothing because the app image was cached' bash -c \
    "grep -F '$NC_APP_IMAGE is cached' '$RES/nextcloud-install.log' && ! grep -F 'building $NC_APP_IMAGE' '$RES/nextcloud-install.log'"
  check check3 'nextcloud-office.container pins hexify_embedded_urls=false' bash -c \
    "grep -F -- '--o:hexify_embedded_urls=false' '$QDIR/nextcloud-office.container'"
  check check3 'gateway.conf is the one of the candidate' cmp "$HOME/.config/nextcloud/gateway.conf" "$dir/config/gateway.conf"
  (cd "$dir" && scripts/install.sh --dry-run) >"$RES/nextcloud-dryrun-after.log" 2>&1 || true # judged by the gate
  check check3 'a second dry run of the same checkout has nothing left to change' \
    python3 "$HERE/dryrun_gate.py" nextcloud-after-install "$RES/nextcloud-dryrun-after.log"
  check check3 'nextcloud-app, -office and -gateway active' units_active nextcloud-app.service nextcloud-office.service nextcloud-gateway.service
  app_before=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["user_units"]["nextcloud-app.service"]["ActiveEnterTimestampMonotonic"])' "$WORK/snap-step3-before.json")
  app_after=$(unit_started_at nextcloud-app.service)
  check check3 'nextcloud-app not restarted (ActiveEnterTimestamp unchanged)' same_value "$app_before" "$app_after"
  check check3 'units restarted = the prediction (nextcloud-office, nextcloud-gateway; not app, db, redis, cron)' \
    restarts_are "$WORK/snap-step3-before.json" "$WORK/snap-step3-after.json" \
    'nextcloud-office.service nextcloud-gateway.service' 'nextcloud-office nextcloud-gateway'
  check check3 'podman healthcheck run nextcloud-gateway passes' wait_healthy nextcloud-gateway 60
  check check3 'gateway after the update: 200 200 404 404 404 404' gateway_codes 200 200 404 404 404 404
  if [[ -f $WORK/office-baseline.ok ]]; then
    check check3 'Office opens, edits and saves an ODT after the update' office_test "$dir" after
  else
    local rc=0 out
    out=$(office_test "$dir" after 2>&1) || rc=$?
    info check3 "Office browser test after the update (rc $rc; the baseline did not pass, so informational)" "$out"
  fi
  if [[ -f $WORK/office-edit-baseline.ok ]]; then
    check check3 'Office edit test (harness) after the update: a new ODT opens, typed text is saved back' office_edit_test after
  else
    local erc=0 eout
    eout=$(office_edit_test after 2>&1) || erc=$?
    info check3 "Office edit test (harness) after the update (rc $erc; its baseline did not pass, so informational)" "$eout"
  fi
  check check3 'Nextcloud file intact' nc_file_intact
  check check3 'Nextcloud user ci-user1 still exists' podman exec -u www-data nextcloud-app php occ user:info ci-user1
  check check3 'MQTT retained message intact' retained_intact
  check check3 'MQTT persistent session intact (broker not restarted): queued message delivered' \
    mq session-check --client-id woow-ci-persist --topic woow/ci/queue --expect-payload Q4-before-step3
  check check3 'the EMQX setting saved through Cockpit is still in effect' emqx_log_level_is notice
  check check3 'the 9 apt holds in place' holds_in_place
  rec expect --phase check3 --step step3 --probe mqtt-connect --none
  rec expect --phase check3 --step step3 --probe mqtt-steady --none
  rec expect --phase check3 --step step3 --probe emqx-dashboard --none
  rec expect --phase check3 --step step3 --probe nextcloud-status --at-most 60
  rec expect --phase check3 --step step3 --probe collabora-discovery --at-most 120
  rec expect --phase check3 --step step3 --probe cockpit-main --none
  rec expect --phase check3 --step step3 --probe apporo-entrance --none
  ncprobe_stop
  nc_step3_record
  info check3 'step 3 in numbers (install.sh exit, silent stop, occ retries, the wait after the restart, bridge)' \
    "$(cat "$RES/nc-step3.json" 2>&1)"
  check check3 'install.sh did not stop without a message (silent stop)' json_ok "$(cat "$RES/nc-step3.json" 2>/dev/null || echo '{}')" \
    "d.get('silent_stop') is False"
  # The EMQX checks over the whole run (the broker was not restarted in step 3).
  check check3 'no bad login accepted during the whole run (from the probes start to here)' \
    python3 "$HERE/emqxcheck.py" badlogins --res "$RES" --all --json "$RES/emqx-badlogins-all.json"
  check check3 'no MQTT or dashboard password anywhere in the journal of the whole run, nor in the container log (counts only)' \
    emqx_pw_none final
  gate check3
}

nc_step3_record() { # nc-step3.json: install.sh's exit codes, a silent stop, occ retries, the wait, the bridge facts
  python3 -I - "$RES" "$WORK" <<'PY'
import json, os, re, sys
res, work = sys.argv[1:3]
def read(path, default=None):
    try:
        return open(path, encoding='utf-8', errors='replace').read().strip()
    except OSError:
        return default
log = read(os.path.join(res, 'nextcloud-install.log'), '')
rc = read(os.path.join(work, 'step3.rc'))
again = read(os.path.join(work, 'step3-again.rc'))
errors = [l for l in log.splitlines() if ': ERROR: ' in l]
waited = [l for l in log.splitlines() if 'occ status runs (two checks in a row' in l]
bridge = None
try:
    bridge = json.load(open(os.path.join(res, 'nc-bridge-step3.json')))
except (OSError, ValueError):
    pass
rc_i = int(rc) if rc and rc.lstrip('-').isdigit() else None
record = {'install_rc': rc_i, 'again_rc': int(again) if again and again.lstrip('-').isdigit() else None,
          'silent_stop': rc_i is None or (rc_i != 0 and not errors), 'error_lines': [l[:300] for l in errors[:5]],
          'occ_retries': sum(1 for l in log.splitlines() if 'trying again for up to' in l),
          'occ_succeeded_after_retry': sum(1 for l in log.splitlines() if re.search(r'succeeded at attempt \d+', l)),
          'waited_for_the_app': [l.split('install.sh: ', 1)[-1][:200] for l in waited],
          'pinned_by_install_sh': any('keeps the MAC address' in l for l in log.splitlines()),
          'assign_type_before': read(os.path.join(work, 'step3.assign-before')),
          'assign_type_after': read(os.path.join(work, 'step3.assign-after')), 'bridge': bridge}
json.dump(record, open(os.path.join(res, 'nc-step3.json'), 'w'), indent=1, sort_keys=True)
PY
}

# ---- reproduction of the EMQX finding of run 52127384081 (a job of its own) ----------------------------------
mqtt_pw_counts() { # how often the MQTT password appears in the emqx.service journal and in the container log
  local j l
  j=$(journalctl --user -u emqx.service -o cat --no-pager 2>/dev/null | grep -cF -f "$PRIV/mqtt-password" || true)
  l=$(podman logs --tail 2000 woow-emqx 2>&1 | grep -cF -f "$PRIV/mqtt-password" || true)
  printf 'journal %s, container log %s\n' "${j:-0}" "${l:-0}"
}
mqtt_pw_absent() { local c; c=$(mqtt_pw_counts); printf '%s\n' "$c"; [[ $c == 'journal 0, container log 0' ]]; }
mqtt_pw_present() { local c; c=$(mqtt_pw_counts); printf '%s\n' "$c"; [[ $c != 'journal 0, container log 0' ]]; }
mqtt_pw_lines_masked() { # the journal lines that hold the password, with the password replaced by ***
  journalctl --user -u emqx.service -o cat --no-pager 2>/dev/null | python3 -I -c '
import sys
secret = open(sys.argv[1]).read().strip()
hits = [line.replace(secret, "***") for line in sys.stdin if secret in line]
for line in hits[:2]:
    print(line.rstrip()[:1500])
print(f"{len(hits)} line(s)")' "$PRIV/mqtt-password"
}

repro_clients_start() { # 8 clients that connect as fast as they can (the first one is the connect probe of the downtime
  # analysis), a steady client and the bad-login probe; all stop when $WORK/repro.stop exists
  local i out
  rm -f "$WORK/repro.stop"
  for i in 1 2 3 4 5 6 7 8; do
    out=$RES/repro-$1-connect-$i.jsonl
    ((i > 1)) || out=$RES/probe-mqtt-connect.jsonl
    setsid nohup python3 "$HERE/mqttlite.py" --host "$LAN_IP" --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" \
      --timeout 2 probe --out "$out" --stop-file "$WORK/repro.stop" --interval 0.01 >/dev/null 2>&1 &
  done
  setsid nohup python3 "$HERE/mqttlite.py" --host "$LAN_IP" --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" \
    --timeout 2 steady --out "$RES/probe-mqtt-steady.jsonl" --stop-file "$WORK/repro.stop" --interval 0.25 >/dev/null 2>&1 &
  setsid nohup python3 "$HERE/mqttlite.py" --host "$LAN_IP" --user "$(mqtt_user)" --password-file "$PRIV/mqtt-password" \
    --timeout 2 badprobe --wrong-password-file "$PRIV/mqtt-wrong-password" --out "$RES/probe-mqtt-badlogin.jsonl" \
    --stop-file "$WORK/repro.stop" --interval 0.1 >/dev/null 2>&1 &
  sleep 3
}
repro_clients_stop() { touch "$WORK/repro.stop"; sleep 3; }

phase_repro_emqx() {
  local old=$HOME/woow-emqx-${EMQX_BEFORE:0:12} new n=0 found=0 i rc t0 tc0 tc1 steps='repro-upgrade'
  candidates_load
  say 'reproduction: MQTT clients keep connecting (as real devices do) while emqx.service restarts'
  write_mqtt_password
  write_emqx_dashboard_password
  write_wrong_password # masks every generated value, the bad-login probe's wrong password included
  check repro 'before: the MQTT password is neither in the emqx.service journal nor in the container log' mqtt_pw_absent
  # 1. The finding, as a positive control: the installed 937ab4b1 (EMQX 5.8.9 without the listener stop) logs a
  # connecting client's password when it stops.
  repro_clients_start control
  tc0=$(date +%s.%6N)
  rec marker --step repro-control --event start
  while ((n < 5)); do
    n=$((n + 1))
    say "restart $n of emqx.service (the restart install.sh and upgrade.sh do) while 8 clients connect"
    systemctl --user restart emqx.service
    wait_healthy woow-emqx 180 || true
    if mqtt_pw_present >/dev/null; then found=$n; break; fi
  done
  rec marker --step repro-control --event end
  tc1=$(date +%s.%6N)
  repro_clients_stop
  fact repro_restarts_until_leak "$found"
  check repro "control: EMQX 937ab4b1 wrote a connecting client's password to its log during a restart (restart $n of at most 5)" mqtt_pw_present
  # The count every sample relies on (emqxcheck.py pwcount: 0 means no password in any journal) must see this leak:
  # run over the control's window only, it must count the MQTT password at least once.
  check repro "control: emqxcheck.py pwcount over the control's restarts counts the MQTT password above 0 (positive control of the count the samples use)" \
    python3 "$HERE/emqxcheck.py" pwcount --secret "mqtt=$PRIV/mqtt-password" --secret "dashboard=$EMQX_DASH_PW_FILE" \
    --since "$tc0" --until "$tc1" --expect-found mqtt --json "$RES/emqx-pw-control.json"
  info repro 'control: the logged line, the password replaced by ***' "$(mqtt_pw_lines_masked)"
  (cd "$old" && tests/smoke.sh) >"$RES/repro-smoke-937ab4b.log" 2>&1 || true
  check repro "control: the installed package's own smoke test (937ab4b1) now fails on A8" \
    log_has "$RES/repro-smoke-937ab4b.log" 'FAIL A8 the MQTT password appears'
  info repro 'control: bad logins during the restarts of 937ab4b1 (its listeners open while the broker boots, before authentication is ready)' \
    "$(python3 "$HERE/emqxcheck.py" badlogins --res "$RES" --step repro-control --settle 0 --json "$RES/emqx-badlogins-control.json" 2>&1)"
  # 2. The EMQX candidate on that machine (the password of the control stays in the journal), under the same load:
  # upgrade.sh, then 5 restarts. Nothing may log a password, every start must open the listeners only through the
  # start gate, and no bad login may get in.
  new=$HOME/woow-emqx-${EMQX_CAND:0:12}
  fact emqx_candidate "$EMQX_CAND_REF $EMQX_CAND tree $EMQX_CAND_TREE parents $EMQX_CAND_PARENTS"
  candidate_checkout emqx "$EMQX_REPO" "$EMQX_PR" "$EMQX_CAND" "$EMQX_CAND_TREE" "$EMQX_CAND_PARENTS" "$new"
  check repro "the checkout is the EMQX candidate ($EMQX_CAND_REF ${EMQX_CAND:0:12}, tree ${EMQX_CAND_TREE:0:12})" \
    candidate_is emqx "$new" "$EMQX_CAND" "$EMQX_CAND_TREE"
  repro_clients_start candidate
  t0=$(date +%s.%6N)
  printf '%s\n' "$t0" >"$WORK/repro-candidate.t0"
  rec marker --step repro-candidate --event start
  rec marker --step repro-upgrade --event start
  if (cd "$new" && scripts/upgrade.sh) >"$RES/repro-upgrade.log" 2>&1; then rc=0; else rc=$?; fi
  rec marker --step repro-upgrade --event end
  mask
  check repro "upgrade.sh of the EMQX candidate succeeds there while the 8 clients keep connecting (exit $rc)" bash -c \
    "test $rc = 0 && grep -F 'upgrade complete (unit snapshot:' '$RES/repro-upgrade.log'"
  check repro 'its full smoke test: 0 failed (the A8 of the candidate counts the broker run since upgrade.sh started)' \
    full_smoke_summary_ok "$RES/repro-upgrade.log"
  info repro "the candidate's A8 lines (the control's password is reported as one of an earlier broker run, not counted)" \
    "$(grep -E '^(PASS|WARN|FAIL) A8' "$RES/repro-upgrade.log" 2>&1)"
  sleep 10
  for i in 1 2 3 4 5; do
    say "restart $i of 5 of emqx.service with the candidate while 8 clients connect"
    rec marker --step "repro-r$i" --event start
    systemctl --user restart emqx.service || true # returns once the start gate opened the listeners (ExecStartPost=)
    wait_healthy woow-emqx 180 || true
    rec marker --step "repro-r$i" --event end
    steps="$steps,repro-r$i"
    sleep 10
  done
  rec marker --step repro-candidate --event end
  repro_clients_stop
  for i in ${steps//,/ }; do rec downtime --step "$i" --settle 10 >/dev/null; done
  emqx_gate_journal "$t0" "$RES/emqx-gate-repro.log"
  check repro 'the start gate opened the MQTT listeners at all 6 broker starts (the upgrade and 5 restarts), only once authentication and authorization were ready' \
    python3 "$HERE/emqxcheck.py" gate --journal "$RES/emqx-gate-repro.log" --at-least 6 --json "$RES/emqx-gate-repro.json"
  check repro 'the authenticate and authorize hooks are in place, their deny hooks gone, the listeners open' emqx_hooks_ok repro
  check repro "no MQTT or dashboard password in any journal since the candidate's upgrade started, nor in the container log (counts only)" \
    emqx_pw_none repro "$t0"
  check repro "no bad login accepted since the candidate's upgrade started (the right user with a wrong password, no credentials, an unknown user)" \
    python3 "$HERE/emqxcheck.py" badlogins --res "$RES" --step repro-candidate --settle 0 --json "$RES/emqx-badlogins-repro.json"
  check repro 'emqx.service NRestarts=0 (no failed start gate)' same_value 0 "$(systemctl --user show -p NRestarts --value emqx.service)"
  info repro 'client gap per broker start (the upgrade, then 5 restarts): MQTT connect probe and steady client' \
    "$(python3 "$HERE/emqxcheck.py" gaps --res "$RES" --steps "$steps" --json "$RES/emqx-gaps-repro.json" 2>&1)"
  (cd "$new" && tests/smoke.sh) >"$RES/repro-smoke-candidate.log" 2>&1 || true
  check repro "the candidate's smoke test at the end: 0 failed" bash -c \
    "grep -E '^[0-9]+ passed, 0 failed, [0-9]+ warnings$' '$RES/repro-smoke-candidate.log'"
  check repro 'the broker is healthy at the end' wait_healthy woow-emqx 120
  gate repro
}

# ---- measurement of the Nextcloud app stall of runs 52161599630 and 52164090132 (a job of its own) ------------
# Right after install.sh restarted nextcloud-office and nextcloud-gateway, the app stopped answering for 38 s and
# 20 s, and in the first run install.sh exited 1 without a message (an occ call in that window failed). Here the
# same before state (Nextcloud 19a76095), then install.sh NC_MEASURE_RUNS times, alternately at 284266aa (= step 3)
# and back at 19a76095: the scripts are the same in both commits and each run restarts the same two units, so each
# run is a sample of step 3's window. An install.sh that stops is run once more, as the owner would.
NC_MEASURE_RUNS=16
NC_MEASURE_PAUSE=37 # seconds between runs (not a multiple of the app's 30 s health check interval)
NC_FORCED_FREEZE=30 # forced stop: seconds the network's name server is stopped, from install.sh's status line on

nc_resolver_settings() { # the app container's resolver settings: search list (first entry), options, name server count
  podman exec nextcloud-app sh -c 'awk '"'"'/^search/ {print "search: " $2 " (+" NF-2 " more)"} /^options/ {print}'"'"' /etc/resolv.conf; echo "nameserver lines: $(grep -c "^nameserver" /etc/resolv.conf)"' 2>&1 || true
}
nc_logfile_state() { # whether Nextcloud's log file exists and how many lines it has (nothing of its content)
  local f
  f=$(nc_logfile)
  podman exec nextcloud-app sh -c 'if [ -f "$1" ]; then echo "$1: $(wc -l <"$1") line(s)"; else echo "$1: no such file"; fi' sh "$f" 2>&1 || true
}
nc_forced_watch() { # nc_forced_watch <install log> <pid>: stop the name server once install.sh printed its status line
  local log=$1 pid=$2 i found=''
  for i in $(seq 1 1800); do # up to about 90 s
    if grep -q '^install.sh: status.php: version' "$log" 2>/dev/null; then found=1; break; fi
    sleep 0.05
  done
  if [[ -z $found ]]; then echo 'no status line' >"$WORK/forced-freeze.t"; return 0; fi
  kill -STOP "$pid" || return 0
  date +%s.%N >"$WORK/forced-freeze.t"
  # what an occ call says while the names do not resolve (install.sh sends this output to /dev/null)
  (sleep 1; timeout 60 podman exec -u www-data nextcloud-app php /var/www/html/occ status >"$WORK/forced-occ-status.txt" 2>&1) &
  sleep "$NC_FORCED_FREEZE"
  kill -CONT "$pid" || true
  date +%s.%N >"$WORK/forced-thaw.t"
  wait || true
}
nc_forced_stop() { # the stop of run 52161599630 on purpose, then the same install.sh once more
  local dir=$HOME/woow-nextcloud-${NC_AFTER:0:12} pid rc arc watcher phrases t0 when
  pid=$(aardvark_pids)
  pid=${pid%%,*}
  if [[ $pid == none ]]; then
    info measure 'forced stop: skipped, no aardvark-dns process found' "$pid"
    return 0
  fi
  say "forced: the names in the app container do not resolve for ${NC_FORCED_FREEZE}s right after install.sh's status check"
  rm -f "$WORK/forced-freeze.t" "$WORK/forced-thaw.t" "$WORK/forced-occ-status.txt"
  t0=$(date +%s.%N)
  rec marker --step ncforced --event start
  nc_forced_watch "$RES/measure-forced.log" "$pid" &
  watcher=$!
  if (cd "$dir" && scripts/install.sh) >"$RES/measure-forced.log" 2>&1; then rc=0; else rc=$?; fi
  wait "$watcher" || true
  kill -CONT "$pid" 2>/dev/null || true
  sleep 30
  if (cd "$dir" && scripts/install.sh) >"$RES/measure-forced-again.log" 2>&1; then arc=0; else arc=$?; fi
  rec marker --step ncforced --event end
  when=$(awk -v t0="$t0" 'NR == 1 { if ($1 ~ /^[0-9.]+$/) printf "+%.1f s after install.sh started", $1 - t0; else print }' \
    "$WORK/forced-freeze.t" 2>/dev/null || true)
  phrases=$(grep -ohE 'could not translate host name "[a-z-]+" to address: [A-Za-z ]+|getaddrinfo for [a-z-]+ failed: [A-Za-z ]+|Temporary failure in name resolution|Name or service not known' \
    "$WORK/forced-occ-status.txt" 2>/dev/null | sort | uniq -c || true)
  info measure "forced stop: install.sh at ${NC_AFTER:0:12} with the network's name server stopped for ${NC_FORCED_FREEZE}s from its status line on: exit $rc" \
    "$(printf 'name server stopped: %s\nlast lines:\n%s\n' "${when:-not stopped}" "$(tail -n 3 "$RES/measure-forced.log")")"
  info measure 'forced stop: what occ status said while the names did not resolve (matched phrases only)' "${phrases:-no matching phrase}"
  info measure 'forced stop: the Nextcloud app around it (status.php through the gateway, probes inside the app container)' \
    "$(python3 "$HERE/ncstall.py" window --res "$RES" --step ncforced --settle 0 2>&1 || true)"
  if ((rc != 0)); then
    check measure "after the forced stop (exit $rc), the same install.sh run again exits 0" same_value 0 "$arc"
    check measure 'after the forced stop, the same install.sh run again ends healthy (smoke passed)' \
      log_has "$RES/measure-forced-again.log" 'is installed and healthy'
  else
    info measure "forced stop: install.sh did not stop (it got through the stopped name server); run again: exit $arc" \
      "$(tail -n 2 "$RES/measure-forced-again.log")"
  fi
}
phase_measure_nextcloud() {
  local old=$HOME/woow-nextcloud-${NC_BEFORE:0:12} new=$HOME/woow-nextcloud-${NC_AFTER:0:12} stop=$WORK/measure.stop
  local n dir commit label rc arc='' t0 before app_before summary again=()
  say "measurement: $NC_MEASURE_RUNS install.sh runs, each restarting nextcloud-office and nextcloud-gateway"
  mask # the package's generated secrets (registered after nextcloud-before already; install.sh makes no new ones)
  git clone --quiet --branch maint/image-v1 "$NC_REPO" "$new"
  git -C "$new" -c advice.detachedHead=false checkout --quiet --detach "$NC_AFTER"
  check measure "checkout at $NC_AFTER (step 3)" head_is "$new" "$NC_AFTER"
  check measure "checkout at $NC_BEFORE (the installed one)" head_is "$old" "$NC_BEFORE"
  check measure "the app image $NC_APP_IMAGE is in local storage (install.sh builds nothing)" podman image exists "$NC_APP_IMAGE"
  gate measure
  rm -f "$stop"
  setsid nohup python3 "$HERE/httpprobe.py" --url "$NC_BASE/status.php" --expect-json installed=true \
    --expect-json maintenance=false --out "$RES/probe-nextcloud-status.jsonl" --stop-file "$stop" --interval 0.25 \
    >"$WORK/probe-status.log" 2>&1 &
  ncprobe_start 5400
  sleep 15
  check measure 'status.php probe succeeds before the runs' probe_baseline_ok "$RES/probe-nextcloud-status.jsonl"
  info measure 'the probes inside the app container write samples (ncprobe.php)' "$(ncprobe_lines 2>&1)"
  info measure "the app container's resolver settings (search list, options)" "$(nc_resolver_settings)"
  info measure "Nextcloud's log file before the runs (exists? lines)" "$(nc_logfile_state)"
  app_before=$(unit_started_at nextcloud-app.service)
  for n in $(seq 1 "$NC_MEASURE_RUNS"); do
    if ((n % 2)); then dir=$new commit=$NC_AFTER label=forward; else dir=$old commit=$NC_BEFORE label=back; fi
    say "run $n of $NC_MEASURE_RUNS ($label): install.sh at ${commit:0:12}"
    before=$(aardvark_pids)
    t0=$(date +%s.%N)
    rec marker --step "ncrun$n" --event start
    if (cd "$dir" && scripts/install.sh) >"$RES/measure-run$n.log" 2>&1; then rc=0; else rc=$?; fi
    again=()
    if ((rc != 0)); then
      if (cd "$dir" && scripts/install.sh) >"$RES/measure-run$n-again.log" 2>&1; then arc=0; else arc=$?; fi
      again=(--again "$arc" --again-log "$RES/measure-run$n-again.log")
    fi
    rec marker --step "ncrun$n" --event end
    nclog_since "$t0" "$RES/measure-run$n-nextcloud-log.jsonl"
    python3 "$HERE/ncstall.py" record --res "$RES" --run "$n" --direction "$label" --commit "$commit" --rc "$rc" \
      "${again[@]}" --log "$RES/measure-run$n.log" --start "$t0" --aardvark-before "$before" \
      --aardvark-after "$(aardvark_pids)" >/dev/null
    grep -E 'restarting|status.php|installed and healthy|ERROR' "$RES/measure-run$n.log" | tail -n 4 || true
    printf 'run %s: exit %s%s\n' "$n" "$rc" "${arc:+ (run again: exit $arc)}"
    arc=''
    sleep "$NC_MEASURE_PAUSE"
  done
  nc_forced_stop
  info measure "Nextcloud's log file after the runs (exists? lines)" "$(nc_logfile_state)"
  touch "$stop"
  ncprobe_stop
  sleep 3
  summary=$(python3 "$HERE/ncstall.py" runs --res "$RES" --count "$NC_MEASURE_RUNS" --settle 20 \
    --json "$RES/measure-summary.json" 2>&1 || true)
  printf '%s\n' "$summary"
  info measure "measured over $NC_MEASURE_RUNS install.sh runs" "$summary"
  check measure "every run restarted nextcloud-office and nextcloud-gateway (each run is a sample of step 3's window)" \
    json_ok "$(cat "$RES/measure-summary.json" 2>/dev/null || echo '{}')" \
    "d.get('runs') == $NC_MEASURE_RUNS and d.get('samples') == $NC_MEASURE_RUNS"
  if json_ok "$(cat "$RES/measure-summary.json" 2>/dev/null || echo '{}')" "d.get('stopped') == 0" >/dev/null; then
    info measure 'no install.sh run stopped, so none had to be run again' "$(head -n 1 <<<"$summary")"
  else
    check measure 'each install.sh that stopped ended healthy when run once more (smoke passed)' \
      json_ok "$(cat "$RES/measure-summary.json" 2>/dev/null || echo '{}')" "d.get('recovered') == d.get('stopped')"
  fi
  check measure 'nextcloud-app was not restarted during the runs (ActiveEnterTimestamp unchanged)' \
    same_value "$app_before" "$(unit_started_at nextcloud-app.service)"
  check measure 'Nextcloud answers at the end (status.php through the gateway, not in maintenance)' bash -c \
    "curl -fsS -m 10 '$NC_BASE/status.php' | grep -F '\"maintenance\":false'"
  gate measure
}

phase_final() {
  mkdir -p "$RES" "$PRIV"
  touch "$WORK/probes.stop" "$WORK/measure.stop" "$WORK/bridgewatch.stop" "$WORK/repro.stop"
  ncprobe_stop
  sleep 2
  say 'collect (results are scrubbed of every generated credential before upload)'
  {
    podman ps -a --format '{{.Names}} {{.Image}} {{.Status}}' 2>&1
    echo
    podman images --format '{{.ID}} {{.Repository}}:{{.Tag}} {{.Digest}}' 2>&1
  } >"$RES/podman-state.txt" || true
  journalctl --user --no-pager -o short-iso -u 'emqx*' -u 'nextcloud*' -u apporo-cockpit-pwa.service \
    >"$RES/journal-user.log" 2>&1 || true
  sudo journalctl --no-pager -o short-iso -u cockpit.socket -u cockpit.service -u 'woowtech-cockpit-backup-schedule*' \
    -u 'cockpit-apporo-pi-*' >"$RES/journal-system.log" 2>&1 || true
  sudo journalctl --no-pager -o short-iso -t cockpit-session -t cockpit-ws -t cockpit-tls -t cockpit-bridge \
    -t systemd-logind >"$RES/journal-cockpit-auth.log" 2>&1 || true
  # rootless podman's network name server and network tool (container name lookups; see the Nextcloud app stall)
  {
    journalctl --user --no-pager -o short-iso -t aardvark-dns -t netavark 2>&1
    sudo journalctl --no-pager -o short-iso -t aardvark-dns -t netavark 2>&1
  } >"$RES/journal-netavark.log" || true
  cp "$WORK"/snap-*.json "$RES/" 2>/dev/null || true
  python3 "$HERE/scrub.py" files "$RES" "${SECRET_FILE_ARGS[@]}"
  rec summary --run-url "${RUN_URL:-}" --step-summary "${GITHUB_STEP_SUMMARY:-}"
}

main() {
  local phase=${1:?usage: run.sh <phase>}
  mkdir -p "$RES" "$PRIV"
  case $phase in
    prep | platform | userenv | testdata | step1 | check1 | step2 | check2 | step3 | check3 | final) "phase_$phase" ;;
    cockpit-before) phase_cockpit_before ;;
    apporo-before) phase_apporo_before ;;
    emqx-before) phase_emqx_before ;;
    nextcloud-before) phase_nextcloud_before ;;
    office-before) phase_office_before ;;
    probes-start) phase_probes_start ;;
    settings-save) phase_settings_save ;;
    repro-emqx) phase_repro_emqx ;;
    measure-nextcloud) phase_measure_nextcloud ;;
    *) printf 'unknown phase %s\n' "$phase" >&2; exit 2 ;;
  esac
}

main "$@"
