# owner-sudo-step.sh: the one owner step of the reference machine's maintenance (rehearsed 2026-12-27), pasted as
# one block into the Cockpit terminal:
#   sudo bash -s <<'WOOW_OWNER_STEP'   <this file>   WOOW_OWNER_STEP
# Cockpit refuses the main account, so that terminal runs as a second sudo account that cannot read the main
# account's home. This step therefore reads nothing from any home directory: everything it runs is fetched by
# root into a new root-owned 0700 temporary directory, which is removed at the end.
#
#   1. Cockpit add-ons, the release pinned below (PIN_VERSION): clone WOOWTECH/Woow_cockpit, check out the full
#      pinned commit, require that git rev-parse HEAD prints that commit (and that the tree and VERSION match),
#      then install only when the installer's own plan is the rehearsed one: these 6 files, no directories, nothing
#      removed, no packages, brand woowtech, and the scheduled-backup timer stopped and started again. Then verify.
#   2. Every parallel brand entrance already installed (the Apporo one) is installed again from the same checkout,
#      with its own Pi Web mode and its own configuration file. This machine still runs Cockpit add-ons 2026.12.12.2
#      and the shared service helper changed since then; Woow_cockpit docs/current-state.md asks a host with the
#      Apporo entrance to run parallel-ingress install again whenever the helper changed. This rewrites and restarts
#      that entrance's frontend container unit and restarts its two Pi gateway units; nothing else restarts.
#   3. apt-mark hold for the 9 platform packages of the release lock, only when each installed version is the
#      locked one.
#   4. ufw status numbered (read only).
#
# All output also goes to /var/log/woow-owner-step/<time>.log (root:adm, 0640). Paste-safe on purpose: ASCII only,
# no tab characters, and no history-expansion sequences. The three PIN_ lines are refreshed by refresh-cockpit-pin.py
# of the update-path harness, and the whole update path runs again on a GitHub-hosted runner before a new block is
# handed out.
set -uo pipefail # no -e on purpose: every part checks its own result, so one skipped part never hides the next
umask 077
trap '' HUP # a closed browser tab must not cut the run in half

PIN_COMMIT=6c24bd78f4abce4fdd062e6e697bec2a6aac3e45
PIN_TREE=902bcf94deb8a1aa1659a903dbed33319f508887
PIN_VERSION=2026.12.28.1
REPO_URL=https://github.com/WOOWTECH/Woow_cockpit.git
EXPECTED_BRAND=woowtech
HELPER_FILE=/usr/local/libexec/woowtech-cockpit-services
TIMER=woowtech-cockpit-backup-schedule.timer
PARALLEL_BASE=/etc/cockpit/parallel-ingress
PARALLEL_CONFIG_DIR=/etc/cockpit/parallel-ingress-config
# What manage.py plan lists for the reference machine (rehearsed). installed.json is the installer's own record.
EXPECTED_CHANGED='usr/local/lib/woowtech-cockpit-backup/VERSION
usr/local/libexec/woowtech-cockpit-services
usr/local/share/cockpit/woowtechapps/README.md
usr/local/share/cockpit/woowtechapps/app-settings.js
usr/local/share/cockpit/woowtechapps/omnigent-settings.js
var/lib/woowtech-cockpit/installed.json'
# The systemctl steps that plan announces for those files: VERSION belongs to the backup package, so the timer
# is stopped while files change and enabled and started again afterwards (no unit file changes: no daemon-reload).
EXPECTED_SYSTEMCTL="stop $TIMER
enable --now $TIMER"
HOLD_PACKAGES=(cockpit cockpit-bridge cockpit-networkmanager cockpit-packagekit cockpit-podman cockpit-storaged
  cockpit-system cockpit-ws podman)
declare -A LOCK_VERSION=(
  [cockpit]='362-1~bpo24.04.1' [cockpit-bridge]='362-1~bpo24.04.1' [cockpit-networkmanager]='362-1~bpo24.04.1'
  [cockpit-packagekit]='362-1~bpo24.04.1' [cockpit-podman]='124-1~bpo24.04.1' [cockpit-storaged]='362-1~bpo24.04.1'
  [cockpit-system]='362-1~bpo24.04.1' [cockpit-ws]='362-1~bpo24.04.1' [podman]='4.9.3+ds1-1ubuntu0.2'
)

if [[ $EUID -ne 0 ]]; then
  echo 'Run this block with sudo (sudo bash -s).' >&2
  exit 2
fi
cd / || exit 2
STAMP=$(date +%Y%m%d-%H%M%S)
LOG_DIR=/var/log/woow-owner-step
LOG_GROUP=root
if getent group adm >/dev/null; then LOG_GROUP=adm; fi
if [[ -L $LOG_DIR ]]; then
  echo "$LOG_DIR is a symbolic link; refusing to write the log there." >&2
  exit 2
fi
install -d -o root -g "$LOG_GROUP" -m 0750 "$LOG_DIR" || exit 2
LOG=$LOG_DIR/$STAMP.log
install -o root -g "$LOG_GROUP" -m 0640 /dev/null "$LOG" || exit 2
WORK=$(mktemp -d /tmp/woow-owner-step.XXXXXXXX) || exit 2
cleanup() {
  if [[ -n ${WORK:-} && $WORK == /tmp/woow-owner-step.* && -d $WORK && -O $WORK ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
SRC=$WORK/Woow_cockpit

say() { printf '\n=== %s  [%s]\n' "$*" "$(date '+%F %T')"; }
run_manage() { (cd "$SRC" && env PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/manage.py "$@"); }
# The parallel installer runs podman as the service owner, and rootless podman must be able to enter the current
# directory; the 0700 checkout is root's, so this one runs from / with the absolute path.
run_parallel() { (cd / && env PYTHONDONTWRITEBYTECODE=1 python3 -B "$SRC/parallel-ingress/manage.py" "$@"); }

# json_field KEY: one field of the JSON object that a manage.py printed (stdin); a list prints sorted, one per line.
json_field() {
  python3 -I -c '
import json, sys
lines = sys.stdin.read().splitlines(keepends=True)
data = {}
for i, line in enumerate(lines):
    if line.rstrip() == "{":
        try:
            data = json.loads("".join(lines[i:]))
            break
        except ValueError:
            pass
value = data.get(sys.argv[1]) if isinstance(data, dict) else None
if isinstance(value, list):
    print("\n".join(sorted(str(x) for x in value)))
elif value is not None:
    print(value)
' "$1"
}

# plan_gate: the plan JSON on stdin -> OK (the rehearsed plan), NOTHING (already installed) or MISMATCH <why>.
# Anything it cannot read is a MISMATCH, so an unexpected plan never leads to an install.
plan_gate() {
  python3 -I -c '
import json, sys
expected = sorted(sys.argv[1].split("\n"))
steps = sys.argv[2].split("\n")
brand = sys.argv[3]
lines = sys.stdin.read().splitlines(keepends=True)
data = None
for i, line in enumerate(lines):
    if line.rstrip() == "{":
        try:
            data = json.loads("".join(lines[i:]))
            break
        except ValueError:
            pass
if not isinstance(data, dict) or not isinstance(data.get("changed"), list):
    print("MISMATCH the plan output could not be read")
elif data.get("remove") != [] or data.get("packages") != [] or data.get("directories") != []:
    print("MISMATCH the plan removes files, creates directories or adds packages")
elif data.get("brand") != brand:
    print("MISMATCH the plan keeps brand %r, not %r" % (data.get("brand"), brand))
elif not data["changed"]:
    print("NOTHING" if data.get("systemctl") == [] else "MISMATCH nothing to change but systemctl steps %r" % data.get("systemctl"))
elif sorted(data["changed"]) != expected:
    print("MISMATCH the plan changes other files: " + " ".join(sorted(data["changed"])))
elif data.get("systemctl") != steps:
    print("MISMATCH the plan runs other systemctl steps: %r" % data.get("systemctl"))
else:
    print("OK")
' "$EXPECTED_CHANGED" "$EXPECTED_SYSTEMCTL" "$EXPECTED_BRAND"
}

# parallel_facts INSTANCE: "<Pi Web mode> <source commit>" of an installed parallel entrance, read from its own
# release record (receipt.json and public/pwa/pi-web-mode.json of the current release).
parallel_facts() {
  python3 -I -c '
import json, os, sys
current = os.path.join(sys.argv[1], sys.argv[2], "current")
try:
    receipt = json.load(open(os.path.join(current, "receipt.json")))
    mode = json.load(open(os.path.join(current, "public", "pwa", "pi-web-mode.json"))).get("mode") or "unknown"
except (OSError, ValueError):
    print("unknown unknown")
    sys.exit(0)
print(mode, receipt.get("source_commit") or "unknown")
' "$PARALLEL_BASE" "$1"
}

# parallel_plan_gate INSTANCE: the parallel plan JSON on stdin -> OK or MISMATCH <why>.
parallel_plan_gate() {
  python3 -I -c '
import json, os, sys
base, name, commit, tree = sys.argv[1:5]
lines = sys.stdin.read().splitlines(keepends=True)
data = None
for i, line in enumerate(lines):
    if line.rstrip() == "{":
        try:
            data = json.loads("".join(lines[i:]))
            break
        except ValueError:
            pass
try:
    recorded = json.load(open(os.path.join(base, name, "current", "receipt.json"))).get("config")
except (OSError, ValueError):
    recorded = None
if not isinstance(data, dict):
    print("MISMATCH the plan output could not be read")
elif data.get("source_commit") != commit or data.get("source_tree") != tree:
    print("MISMATCH the plan source is %s/%s" % (data.get("source_commit"), data.get("source_tree")))
elif data.get("config") != recorded:
    print("MISMATCH the plan configuration differs from what the entrance was installed with")
elif data.get("writes") != os.path.join(base, name):
    print("MISMATCH the plan writes %r" % data.get("writes"))
elif data.get("shared_backend_install") is not False or data.get("public_access_policy_changed") is not False:
    print("MISMATCH the plan changes the shared backend or the public access policy")
else:
    print("OK")
' "$PARALLEL_BASE" "$1" "$PIN_COMMIT" "$PIN_TREE"
}

COCKPIT='not run' BACKUP_ID=none VERIFY='not run' DRIFT='' HEAD_SHA=unknown TREE=unknown SEEN_VERSION=unknown
PARALLEL='not run' HOLDS='not run' COCKPIT_OK=0

cockpit_part() {
  local jobs='' avail plan gate result status n dirt
  # ---- 0. preconditions -----------------------------------------------------------------------------------------
  for n in 1 2 3 4 5 6 7 8 9 10 11 12; do
    jobs=$(systemctl list-units --no-legend --plain --type=service --state=active,activating,deactivating,reloading \
      'woowtech-backup-*' 'woowtech-cockpit-backup-*' 2>/dev/null | awk '{ print $1 }' | paste -sd ' ' -)
    [[ -z $jobs ]] && break
    echo "a backup service is running ($jobs); waiting 5 s ($n/12)"
    sleep 5
  done
  if [[ -n $jobs ]]; then COCKPIT="NOT INSTALLED: a backup or restore job is still running ($jobs)"; return 1; fi
  avail=$(df -Pk / | awk 'NR == 2 { print $4 }')
  if [[ ! $avail =~ ^[0-9]+$ ]] || ((avail < 1048576)); then COCKPIT='NOT INSTALLED: less than 1 GiB free on /'; return 1; fi

  # ---- 1. source: root clones the public repository into the root-owned 0700 directory --------------------------
  say "1/6 source: cloning $REPO_URL at $PIN_COMMIT into a root-owned temporary directory"
  if git -c transfer.fsckObjects=true clone --quiet --no-checkout -- "$REPO_URL" "$SRC"; then :; else
    COCKPIT='NOT INSTALLED: git clone failed (network?)'; return 1
  fi
  if git -C "$SRC" -c advice.detachedHead=false checkout --quiet --detach "$PIN_COMMIT"; then :; else
    COCKPIT='NOT INSTALLED: the pinned commit could not be checked out'; return 1
  fi
  HEAD_SHA=$(git -C "$SRC" rev-parse --verify HEAD 2>/dev/null) || HEAD_SHA=unknown
  if [[ $HEAD_SHA != "$PIN_COMMIT" ]]; then COCKPIT="NOT INSTALLED: the source is at $HEAD_SHA, not $PIN_COMMIT"; return 1; fi
  TREE=$(git -C "$SRC" rev-parse --verify 'HEAD^{tree}' 2>/dev/null) || TREE=unknown
  dirt=$(git -C "$SRC" status --porcelain --ignored 2>&1)
  if [[ $TREE != "$PIN_TREE" || -n $dirt ]]; then
    COCKPIT="NOT INSTALLED: tree $TREE (want $PIN_TREE) or files differ from the commit"; return 1
  fi
  SEEN_VERSION=$(cat -- "$SRC/VERSION" 2>/dev/null) || SEEN_VERSION=unknown
  if [[ $SEEN_VERSION != "$PIN_VERSION" ]]; then COCKPIT="NOT INSTALLED: VERSION is $SEEN_VERSION"; return 1; fi
  echo "integrity OK: commit $HEAD_SHA, tree $TREE, VERSION $SEEN_VERSION (directory owned by root, mode 0700)"

  # ---- 2. the installer's plan must be the rehearsed one --------------------------------------------------------
  say '2/6 plan (changes nothing)'
  plan=$(run_manage plan)
  status=$?
  printf '%s\n' "$plan"
  if ((status != 0)); then COCKPIT='NOT INSTALLED: manage.py plan failed'; return 1; fi
  gate=$(printf '%s\n' "$plan" | plan_gate) || gate='MISMATCH the plan check itself failed'
  echo "plan check: $gate"
  case $gate in
    OK | NOTHING) ;;
    *) COCKPIT="NOT INSTALLED: $gate"; return 1 ;;
  esac

  # ---- 3. install and verify ------------------------------------------------------------------------------------
  say "3/6 install Cockpit add-ons $PIN_VERSION, then verify"
  result=$(run_manage install)
  n=$?
  printf '%s\n' "$result"
  if ((n != 0)); then
    COCKPIT='NOT INSTALLED: manage.py install failed (it put back every file it had written)'; return 1
  fi
  status=$(printf '%s\n' "$result" | json_field status)
  BACKUP_ID=$(printf '%s\n' "$result" | json_field backup_id)
  [[ -n $BACKUP_ID ]] || BACKUP_ID=none
  result=$(run_manage verify)
  printf '%s\n' "$result"
  VERIFY=$(printf '%s\n' "$result" | json_field status)
  DRIFT=$(printf '%s\n' "$result" | json_field drift | paste -sd ' ' -)
  case $status in
    installed | already-current) ;;
    *) COCKPIT="install status ${status:-unreadable}"; return 1 ;;
  esac
  if [[ $VERIFY != verified ]]; then COCKPIT="installed (status $status) but verify says ${VERIFY:-unreadable}"; return 1; fi
  COCKPIT="$status $PIN_VERSION"
  COCKPIT_OK=1
}

parallel_part() {
  local link name facts mode commit config plan gate result status verify_status done_list='' n=0
  say '4/6 parallel brand entrances: install again from the same checkout'
  if ((COCKPIT_OK != 1)); then PARALLEL='SKIPPED: the Cockpit part did not finish'; return 1; fi
  for link in "$PARALLEL_BASE"/*/current; do
    [[ -L $link ]] || continue
    name=${link%/current}
    name=${name##*/}
    n=$((n + 1))
    facts=$(parallel_facts "$name")
    read -r mode commit <<<"$facts"
    config=$PARALLEL_CONFIG_DIR/$name.json
    echo "entrance $name: Pi Web mode $mode, installed from $commit, configuration $config"
    # The new parallel installer accepts only cloudflare; its plan below must show the recorded configuration.
    if [[ $mode != cloudflare ]]; then PARALLEL="NOT REINSTALLED: $name uses Pi Web mode $mode"; return 1; fi
    if [[ ! -f $config || -L $config ]]; then PARALLEL="NOT REINSTALLED: $config is missing"; return 1; fi
    if [[ $commit == "$PIN_COMMIT" ]]; then
      result=$(run_parallel verify --instance "$name")
      printf '%s\n' "$result"
      verify_status=$(printf '%s\n' "$result" | json_field status)
      if [[ $verify_status == verified ]]; then done_list+=" $name:already-current"; continue; fi
    fi
    plan=$(run_parallel plan --pi-web-mode "$mode" --config "$config")
    status=$?
    printf '%s\n' "$plan"
    if ((status != 0)); then PARALLEL="NOT REINSTALLED: parallel plan for $name failed"; return 1; fi
    gate=$(printf '%s\n' "$plan" | parallel_plan_gate "$name") || gate='MISMATCH the plan check itself failed'
    echo "parallel plan check ($name): $gate"
    if [[ $gate != OK ]]; then PARALLEL="NOT REINSTALLED: $name: $gate"; return 1; fi
    result=$(run_parallel install --pi-web-mode "$mode" --config "$config")
    status=$?
    printf '%s\n' "$result"
    if ((status != 0)); then
      PARALLEL="NOT REINSTALLED: parallel install for $name failed (its transaction put the entrance back)"; return 1
    fi
    result=$(run_parallel verify --instance "$name")
    printf '%s\n' "$result"
    verify_status=$(printf '%s\n' "$result" | json_field status)
    commit=$(printf '%s\n' "$result" | json_field source_commit)
    if [[ $verify_status != verified || $commit != "$PIN_COMMIT" ]]; then
      PARALLEL="reinstalled $name but verify says ${verify_status:-unreadable} (source ${commit:-unknown})"; return 1
    fi
    done_list+=" $name:reinstalled"
  done
  if ((n == 0)); then PARALLEL='none installed'; return 0; fi
  PARALLEL="from $PIN_VERSION ($PIN_COMMIT), verify=verified:$done_list"
}

holds_part() {
  local p line st v mismatch='' n
  say '5/6 apt-mark hold: the 9 platform packages of the release lock'
  for p in "${HOLD_PACKAGES[@]}"; do
    line=$(dpkg-query -W -f='${db:Status-Abbrev}|${Version}' "$p" 2>/dev/null) || line='not-installed|none'
    st=${line%%|*} v=${line#*|}
    printf '  %-24s %-4s installed %-24s lock %s\n' "$p" "$st" "$v" "${LOCK_VERSION[$p]}"
    if [[ ($st != 'ii ' && $st != 'hi ') || $v != "${LOCK_VERSION[$p]}" ]]; then mismatch+=" $p"; fi
  done
  if [[ -n $mismatch ]]; then
    HOLDS="SKIPPED: not installed at the locked version:$mismatch"
    return 1
  fi
  HOLDS='FAILED: apt-mark hold did not succeed (another package job kept the lock?)'
  for n in 1 2 3 4 5 6 7 8 9 10 11 12; do
    if apt-mark hold "${HOLD_PACKAGES[@]}"; then HOLDS='held (9 packages)'; return 0; fi
    echo "apt-mark hold failed; another package job may hold the lock; trying again in 10 s ($n/12)"
    sleep 10
  done
  return 1
}

main() {
  local ok=1 holds_now replay timer_state restarted
  say "owner step started; log: $LOG"
  cockpit_part || { ok=0; echo "Cockpit part: $COCKPIT"; }
  parallel_part || { ok=0; echo "parallel entrances: $PARALLEL"; }
  holds_part || ok=0
  holds_now=$(apt-mark showhold | paste -sd ' ' -)
  echo "packages on hold now: ${holds_now:-none}"
  say '6/6 firewall: ufw status numbered'
  ufw status numbered || echo 'ufw status numbered failed'

  if grep -Eq "^BOUND_REPLAY_ENGINES = .*'2\.0\.8'" "$HELPER_FILE"; then replay=yes; else replay=no; fi
  timer_state=$(systemctl is-enabled "$TIMER" 2>&1)/$(systemctl is-active "$TIMER" 2>&1)
  restarted='no service or container'
  if [[ $PARALLEL == *reinstalled* ]]; then restarted='only the parallel entrance: its frontend container and 2 Pi gateways'; fi
  say 'RESULT (paste this block back)'
  printf 'cockpit  %s; backup_id=%s; verify=%s; drift=[%s]\n' "$COCKPIT" "$BACKUP_ID" "$VERIFY" "$DRIFT"
  printf 'source   commit %s; tree %s; VERSION %s\n' "$HEAD_SHA" "$TREE" "$SEEN_VERSION"
  printf 'parallel %s\n' "$PARALLEL"
  printf 'replay   settings engine 2.0.8 bound in the installed helper: %s\n' "$replay"
  printf 'timer    %s: %s\n' "$TIMER" "$timer_state"
  printf 'holds    %s; on hold now: %s\n' "$HOLDS" "${holds_now:-none}"
  printf 'ufw      printed in step 6/6 above\n'
  printf 'restart  %s (sign out of Cockpit, sign in again, force-refresh the page)\n' "$restarted"
  printf 'log      %s\n' "$LOG"
  ((ok == 1))
}

{ main </dev/null 2>&1 | tee --output-error=warn -a "$LOG"; rc=${PIPESTATUS[0]}; cleanup; exit "$rc"; }
