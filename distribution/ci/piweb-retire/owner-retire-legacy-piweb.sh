# shellcheck shell=bash
# owner-retire-legacy-piweb.sh: retire the two legacy Pi Web gateway units (LAN and VPN listeners) of a Cockpit
# host, and optionally move its public Pi Web entrance to the upstream "cloudflare" mode of Woow_cockpit.
#
# Background. Old Cockpit hosts got three system units from Woow_cockpit before 2026-11-17:
#   woowtech-piweb-gateway.service       Pi Web for Cockpit opened over plain HTTP on the LAN address
#   woowtech-piweb-gateway-vpn.service   the same on the VPN (tailnet) address
#   woowtech-piweb-gateway-public.service Pi Web inside Cockpit on the public HTTPS hostname (loopback listener)
# The current upstream (pi-web-integration/deploy.py) knows exactly one mode per host. Its "cloudflare" mode keeps
# only the public unit (same name, same unit file) with a newer gateway program and a Pi Web package that embeds
# Pi only on the public origin; its installer refuses to run while the LAN or VPN unit is active, and leaves
# their retirement to the administrator. This block is that retirement, with backups and checks.
#
# Options (exactly one, no default):
#   check        read only: no root, no sudo, writes nothing (no log, no lock, no temporary files); prints the
#                preconditions and what a real run would change. Exit 0 = a real run would go ahead (or is done).
#   switch       real run, as root: install the upstream cloudflare-mode files (gateway program, Pi Web package,
#                mode record) rendered by deploy.py --output at the pinned commit, restart the public unit, check
#                that it answers, then stop and disable the LAN and VPN units. Any failure before the old units are
#                touched puts the files back and restarts the public unit. The put-back checks every copy and
#                removal and compares each file with its backup copy (content, mode, owner; absent stays absent).
#                The RESULT block then says FAILED (exit 4 put back and verified, exit 5 needs a look: the put-back
#                failed or does not match, or the public gateway does not answer) with the unit states.
#   retire-only  real run, as root: only stop and disable the LAN and VPN units; nothing else changes.
#
# Pasted as one block into the Cockpit terminal (a second sudo account that cannot read the main account's home):
#   sudo bash -s -- switch <<'WOOW_OWNER_STEP'   <this file>   WOOW_OWNER_STEP
# It reads nothing from any home directory. Unit names are the upstream ones; addresses, ports and the public
# origin are read from the installed units at run time. The upstream source is fetched by root from public GitHub
# at the pinned commit into a new root-owned 0700 temporary directory (removed at the end). Preflight refuses
# (exit 3, nothing changed) unless every precondition holds. Before any change, everything it may change is copied
# into a new root-owned 0700 directory under /var/backups/woow-piweb-retire/ with SHA256SUMS, and the copies are
# checked against the originals. A second run reports ALREADY DONE and changes nothing. Unit files are left in
# place (disabled), so nothing is deleted. All output also goes to /var/log/woow-owner-step/<time>.log
# (root:adm 0640). Paste-safe on purpose: ASCII only, no tab characters, no history-expansion sequences.
#
# Exit codes: 0 done or already done; 2 usage or environment; 3 refused (nothing changed);
#             4 failed and put back; 5 failed, needs a look (see the RESULT block).
set -uo pipefail # no -e on purpose: every step checks its own result
umask 077
trap '' HUP # a closed browser tab must not cut the run in half

PIN_COMMIT=6c24bd78f4abce4fdd062e6e697bec2a6aac3e45
PIN_TREE=902bcf94deb8a1aa1659a903dbed33319f508887
PIN_VERSION=2026.12.28.1
REPO_URL=https://github.com/WOOWTECH/Woow_cockpit.git
RAW_BASE=https://raw.githubusercontent.com/WOOWTECH/Woow_cockpit/$PIN_COMMIT
# sha256 of the upstream files at PIN_COMMIT that this block relies on.
SHA_GATEWAY=42690d16bdb13ab7a1d9af2e235c35f3d58e8d911aeb436c69f511275486624d
SHA_PUBLIC_TEMPLATE=99235aabbcf5bfeec735bbf261615adafdde3bf7af44c3cdfa9f38f22dbc1d6c
SHA_DEPLOY=a8570e4cb7565523fed29502bf049088092effe60d2dfeb4e97bb446f7b016f6

PUBLIC_UNIT=woowtech-piweb-gateway-public.service
LEGACY_UNITS=(woowtech-piweb-gateway.service woowtech-piweb-gateway-vpn.service)
GATEWAY_FILE=/usr/local/libexec/woowtech-piweb-gateway.mjs
PLUGIN_DIR=/usr/local/share/cockpit/woowpiweb
PLUGIN_FILES=(index.html style.css app.js manifest.json)
MODE_STATE=/etc/woowtech-cockpit/pi-web-mode.json
BRAND_FILE=/etc/cockpit/branding/brand.json
FRONT_PORT=29091 # the upstream PWA front (pwa-gateway/nginx.conf) that sends /pi-web/ to the public unit
BACKUP_BASE=/var/backups/woow-piweb-retire
LOG_DIR=/var/log/woow-owner-step
LOCK=/run/lock/woow-piweb-retire.lock
EXEC_NEEDLE="argv[]=/usr/bin/node $GATEWAY_FILE ;"

OPTION=${1:-}
case $OPTION in
  check | switch | retire-only) ;;
  *)
    echo 'Usage: owner-retire-legacy-piweb.sh check | switch | retire-only   (exactly one; no default)' >&2
    exit 2
    ;;
esac
if [[ $# -ne 1 ]]; then
  echo 'Exactly one option, nothing else.' >&2
  exit 2
fi
cd / || exit 2
export LC_ALL=C

say() { printf '\n=== %s\n' "$*"; }
sha_of() { sha256sum -- "$1" 2>/dev/null | awk '{ print $1 }'; }
uprop() { systemctl show -p "$2" --value -- "$1" 2>/dev/null; }
# uenv UNIT KEY: one Environment= value of a unit (the values here never contain spaces)
uenv() {
  local kv
  for kv in $(uprop "$1" Environment); do
    if [[ $kv == "$2="* ]]; then
      printf '%s\n' "${kv#"$2"=}"
      return 0
    fi
  done
  return 1
}
# http_status URL HOST [https]: status code of one unauthenticated GET without proxies, or 000
http_status() {
  local extra=()
  if [[ ${3:-} == https ]]; then extra=(-H 'X-Forwarded-Proto: https'); fi
  curl -s -o /dev/null -w '%{http_code}' --max-time 5 --noproxy '*' -H "Host: $2" "${extra[@]}" -- "$1" 2>/dev/null || true
}
# http_body_sha URL HOST [https]: sha256 of the response body (in memory)
http_body_sha() {
  local extra=()
  if [[ ${3:-} == https ]]; then extra=(-H 'X-Forwarded-Proto: https'); fi
  curl -s --max-time 5 --noproxy '*' -H "Host: $2" "${extra[@]}" -- "$1" 2>/dev/null | sha256sum | awk '{ print $1 }'
}
# established ADDR PORT: number of established TCP connections on that local address and port
established() {
  ss -tnH state established "( sport = :$2 )" 2>/dev/null | awk -v a="$1:$2" '$3 == a' | wc -l
}
# listening ADDR PORT: 1 when something listens there
listening() {
  ss -ltnH "( sport = :$2 )" 2>/dev/null | awk -v a="$1:$2" '$4 == a { n++ } END { print (n > 0) ? 1 : 0 }'
}
is_enabled_state() {
  case $1 in enabled | enabled-runtime | linked | linked-runtime | alias | indirect | generated | transient) return 0 ;; esac
  return 1
}

FAILS=()
WARNS=()
fail() { FAILS+=("$*"); printf '  FAIL  %s\n' "$*"; }
okay() { printf '  ok    %s\n' "$*"; }
warn() { WARNS+=("$*"); printf '  warn  %s\n' "$*"; }

ORIGIN='' ORIGIN_HOST='' PUB_BIND='' PUB_PORT='' PUB_401_SHA=''
declare -A L_LOAD L_ACTIVE L_ENABLED L_BIND L_PORT L_FRAGMENT L_DROPINS
NEED=()

# ---- facts and preconditions shared by every option ---------------------------------------------------------------
gather() {
  local u st load active enabled code front_sha n
  say "preconditions (option $OPTION)"
  if command -v systemctl >/dev/null && [[ -d /run/systemd/system ]]; then okay 'systemd is the init system'; else
    fail 'systemd is not running here'; return
  fi
  for u in curl ss sha256sum python3 git; do
    if command -v "$u" >/dev/null; then :; else fail "missing tool: $u"; fi
  done
  # the public unit: the entrance that stays
  load=$(uprop "$PUBLIC_UNIT" LoadState)
  active=$(systemctl is-active -- "$PUBLIC_UNIT" 2>/dev/null)
  enabled=$(systemctl is-enabled -- "$PUBLIC_UNIT" 2>/dev/null)
  if [[ $load == loaded ]]; then okay "$PUBLIC_UNIT is installed"; else fail "$PUBLIC_UNIT is not installed ($load)"; return; fi
  if [[ $active == active ]]; then okay "$PUBLIC_UNIT is active"; else fail "$PUBLIC_UNIT is not active ($active)"; fi
  if is_enabled_state "$enabled"; then okay "$PUBLIC_UNIT is enabled"; else fail "$PUBLIC_UNIT is not enabled ($enabled)"; fi
  if [[ $(uprop "$PUBLIC_UNIT" ExecStart) == *"$EXEC_NEEDLE"* ]]; then okay "$PUBLIC_UNIT runs $GATEWAY_FILE"; else
    fail "$PUBLIC_UNIT does not run /usr/bin/node $GATEWAY_FILE"
  fi
  ORIGIN=$(uenv "$PUBLIC_UNIT" PI_GATEWAY_PUBLIC_ORIGIN) || ORIGIN=''
  PUB_BIND=$(uenv "$PUBLIC_UNIT" PI_GATEWAY_BIND) || PUB_BIND=''
  PUB_PORT=$(uenv "$PUBLIC_UNIT" PI_GATEWAY_PORT) || PUB_PORT=''
  if [[ $ORIGIN =~ ^https://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$ ]]; then
    ORIGIN_HOST=${ORIGIN#https://}
    okay "public origin $ORIGIN (read from the unit)"
  else
    fail "the public unit has no exact HTTPS origin (PI_GATEWAY_PUBLIC_ORIGIN='$ORIGIN')"
  fi
  if [[ $PUB_BIND == 127.0.0.1 && $PUB_PORT =~ ^[0-9]{4,5}$ ]]; then okay "public listener $PUB_BIND:$PUB_PORT"; else
    fail "the public unit does not listen on loopback ($PUB_BIND:$PUB_PORT)"
  fi
  if [[ -n $ORIGIN_HOST && -n $PUB_PORT ]]; then
    code=$(http_status "http://127.0.0.1:$PUB_PORT/" "$ORIGIN_HOST")
    if [[ $code == 401 ]]; then
      PUB_401_SHA=$(http_body_sha "http://127.0.0.1:$PUB_PORT/" "$ORIGIN_HOST")
      okay "the public gateway answers (401 = Cockpit sign-in required, as it should without a session)"
    else
      fail "the public gateway does not answer as expected (HTTP $code, want 401)"
    fi
    code=$(http_status "http://127.0.0.1:$FRONT_PORT/pi-web/" "$ORIGIN_HOST" https)
    front_sha=$(http_body_sha "http://127.0.0.1:$FRONT_PORT/pi-web/" "$ORIGIN_HOST" https)
    if [[ $code == 401 && -n $PUB_401_SHA && $front_sha == "$PUB_401_SHA" ]]; then
      okay "the front on 127.0.0.1:$FRONT_PORT sends /pi-web/ to the public gateway (same 401 answer)"
    else
      fail "the front on 127.0.0.1:$FRONT_PORT does not send /pi-web/ to the public gateway (HTTP $code)"
    fi
  fi
  # the legacy units: what this block retires
  for u in "${LEGACY_UNITS[@]}"; do
    load=$(uprop "$u" LoadState)
    L_LOAD[$u]=$load
    L_ACTIVE[$u]=$(systemctl is-active -- "$u" 2>/dev/null)
    L_ENABLED[$u]=$(systemctl is-enabled -- "$u" 2>/dev/null)
    L_FRAGMENT[$u]=$(uprop "$u" FragmentPath)
    L_DROPINS[$u]=$(uprop "$u" DropInPaths)
    L_BIND[$u]=$(uenv "$u" PI_GATEWAY_BIND) || L_BIND[$u]=''
    L_PORT[$u]=$(uenv "$u" PI_GATEWAY_PORT) || L_PORT[$u]=''
    if [[ $load == not-found ]]; then okay "$u is not installed (nothing to retire)"; continue; fi
    if [[ $load == masked ]]; then okay "$u is masked (nothing to retire)"; continue; fi
    if [[ $load != loaded ]]; then fail "$u load state is $load"; continue; fi
    if [[ $(uprop "$u" ExecStart) == *"$EXEC_NEEDLE"* ]]; then :; else
      fail "$u does not run $GATEWAY_FILE: not the legacy gateway, leaving it alone"; continue
    fi
    if [[ ${L_FRAGMENT[$u]} == "/etc/systemd/system/$u" ]]; then :; else
      fail "$u unit file is ${L_FRAGMENT[$u]}, not /etc/systemd/system/$u"; continue
    fi
    printf '  info  %s: %s, %s, listens %s:%s, drop-ins: %s\n' "$u" "${L_ACTIVE[$u]}" "${L_ENABLED[$u]}" \
      "${L_BIND[$u]}" "${L_PORT[$u]}" "${L_DROPINS[$u]:-none}"
    if [[ ${L_ACTIVE[$u]} == active || ${L_ACTIVE[$u]} == activating || ${L_ACTIVE[$u]} == reloading ]] ||
      is_enabled_state "${L_ENABLED[$u]}"; then
      NEED+=("retire $u")
      if [[ ${L_BIND[$u]} =~ ^[0-9.]+$ && ${L_PORT[$u]} =~ ^[0-9]+$ ]]; then
        n=$(established "${L_BIND[$u]}" "${L_PORT[$u]}")
        if ((n > 0)); then fail "$u has $n open connection(s) right now: someone is using it; try again later"; else
          okay "$u has no open connections right now"
        fi
      fi
    fi
  done
  st=$(df -Pk / /var 2>/dev/null | awk 'NR > 1 && $4 < 204800 { print $6 }' | paste -sd ' ' -)
  if [[ -z $st ]]; then okay 'at least 200 MiB free on / and /var'; else fail "less than 200 MiB free on: $st"; fi
}

# ---- switch only: the upstream files ----------------------------------------------------------------------------
node_ok() {
  local v
  v=$(/usr/bin/node --version 2>/dev/null) || return 1
  v=${v#v}
  [[ ${v%%.*} =~ ^[0-9]+$ ]] && ((${v%%.*} >= 20))
}
# brand_ok: the new gateway program refuses to start on an invalid brand profile, so check it first
brand_ok() {
  python3 -I -c '
import json, re, sys
try:
    raw = open(sys.argv[1], encoding="utf-8").read()
except FileNotFoundError:
    print("absent (the gateway uses its default colors)")
    sys.exit(0)
if len(raw) > 16384:
    sys.exit("too large")
p = json.loads(raw)
if p.get("schema") != 1 or p.get("id") not in ("woowtech", "apporo"):
    sys.exit("schema or id not accepted")
for mode in ("light", "dark"):
    for key in ("primary", "hover", "on_primary"):
        if re.fullmatch(r"#[0-9a-fA-F]{6}", str((p.get("colors") or {}).get(mode, {}).get(key, ""))) is None:
            sys.exit("bad color " + mode + "." + key)
print("valid, brand " + p["id"])
' "$BRAND_FILE"
}
mode_state_ok() {
  python3 -I -c '
import json, os, sys
path = sys.argv[1]
if os.path.islink(path):
    sys.exit("is a symbolic link")
if not os.path.exists(path):
    print("absent")
    sys.exit(0)
d = json.load(open(path))
if not isinstance(d, dict) or d.get("schema") != 1 or d.get("mode") != "cloudflare":
    sys.exit("records another mode: " + str(d.get("mode") if isinstance(d, dict) else d))
print("cloudflare")
' "$MODE_STATE"
}

switch_checks_common() {
  local out
  if node_ok; then okay "/usr/bin/node is $(/usr/bin/node --version) (20 or newer)"; else fail '/usr/bin/node 20 or newer is required'; fi
  if out=$(brand_ok 2>&1); then okay "brand profile $BRAND_FILE: $out"; else fail "brand profile $BRAND_FILE: $out"; fi
  if out=$(mode_state_ok 2>&1); then okay "Pi Web mode record $MODE_STATE: $out"; else fail "Pi Web mode record $MODE_STATE: $out"; fi
  for out in "$GATEWAY_FILE" "$PLUGIN_DIR" "$MODE_STATE" /etc/systemd/system/$PUBLIC_UNIT; do
    if [[ -L $out ]]; then fail "$out is a symbolic link"; fi
  done
}

# check mode: compare with the pinned upstream files in memory, write nothing
check_switch_files() {
  local got
  switch_checks_common
  got=$(curl -fsSL --max-time 30 -- "$RAW_BASE/pi-web-integration/gateway.mjs" 2>/dev/null | sha256sum | awk '{ print $1 }')
  if [[ $got == "$SHA_GATEWAY" ]]; then okay "pinned upstream gateway program reachable ($PIN_VERSION)"; else
    fail 'the pinned upstream source is not reachable on GitHub (a real run fetches it)'
  fi
  if [[ -n $ORIGIN ]]; then
    got=$(curl -fsSL --max-time 30 -- "$RAW_BASE/pi-web-integration/$PUBLIC_UNIT" 2>/dev/null |
      sed "s#__PUBLIC_ORIGIN__#$ORIGIN#" | sha256sum | awk '{ print $1 }')
    if [[ $got == "$(sha_of "/etc/systemd/system/$PUBLIC_UNIT")" ]]; then okay "$PUBLIC_UNIT equals the upstream unit for this origin"; else
      fail "$PUBLIC_UNIT differs from the upstream unit for $ORIGIN: review it first"
    fi
  fi
  if [[ $(sha_of "$GATEWAY_FILE") == "$SHA_GATEWAY" ]]; then okay 'gateway program is already the upstream one'; else
    NEED+=("install $GATEWAY_FILE (upstream $PIN_VERSION) and restart $PUBLIC_UNIT")
  fi
  if grep -q "const allowed=\['',''\]" "$PLUGIN_DIR/app.js" 2>/dev/null &&
    grep -q "frame-src 'self';" "$PLUGIN_DIR/manifest.json" 2>/dev/null; then
    okay 'Pi Web package already embeds Pi only on the public origin'
  else
    NEED+=("install the Pi Web package files rendered for $ORIGIN (app.js, manifest.json; index.html and style.css if they differ)")
  fi
  if [[ $(mode_state_ok 2>/dev/null) == cloudflare ]]; then :; else NEED+=("write $MODE_STATE (mode cloudflare)"); fi
}

WORK='' SRC='' RENDER=''
fetch_and_render() {
  local head tree dirt out f
  say "upstream source: $REPO_URL at $PIN_COMMIT ($PIN_VERSION), into a root-owned 0700 temporary directory"
  WORK=$(mktemp -d /tmp/woow-piweb-retire.XXXXXXXX) || { fail 'mktemp failed'; return; }
  SRC=$WORK/Woow_cockpit
  RENDER=$WORK/render
  if git -c transfer.fsckObjects=true clone --quiet --filter=blob:none --no-checkout -- "$REPO_URL" "$SRC" &&
    git -C "$SRC" -c advice.detachedHead=false checkout --quiet --detach "$PIN_COMMIT"; then :; else
    fail 'git clone or checkout of the pinned commit failed (network?)'; return
  fi
  head=$(git -C "$SRC" rev-parse --verify HEAD 2>/dev/null)
  tree=$(git -C "$SRC" rev-parse --verify 'HEAD^{tree}' 2>/dev/null)
  dirt=$(git -C "$SRC" status --porcelain --ignored 2>&1)
  if [[ $head == "$PIN_COMMIT" && $tree == "$PIN_TREE" && -z $dirt && $(cat "$SRC/VERSION" 2>/dev/null) == "$PIN_VERSION" ]]; then
    okay "source integrity: commit $head, tree $tree, VERSION $PIN_VERSION"
  else
    fail "source integrity: commit $head tree $tree (want $PIN_COMMIT / $PIN_TREE)"; return
  fi
  if [[ $(sha_of "$SRC/pi-web-integration/gateway.mjs") == "$SHA_GATEWAY" &&
    $(sha_of "$SRC/pi-web-integration/$PUBLIC_UNIT") == "$SHA_PUBLIC_TEMPLATE" &&
    $(sha_of "$SRC/pi-web-integration/deploy.py") == "$SHA_DEPLOY" ]]; then okay 'upstream files match the pinned sha256'; else
    fail 'upstream files differ from the pinned sha256'; return
  fi
  # deploy.py --output renders an offline bundle and touches nothing on the host; it keeps the installed brand.
  if out=$(env -u BRAND PYTHONDONTWRITEBYTECODE=1 python3 -I -B "$SRC/pi-web-integration/deploy.py" --mode cloudflare \
    --cockpit-origin "$ORIGIN" --output "$RENDER" 2>&1); then
    okay 'upstream deploy.py rendered the cloudflare-mode files (offline, --output)'
  else
    printf '%s\n' "$out"
    fail 'upstream deploy.py refused to render for this origin'; return
  fi
  for f in "$GATEWAY_FILE" /etc/systemd/system/$PUBLIC_UNIT "$MODE_STATE" "${PLUGIN_FILES[@]/#/$PLUGIN_DIR/}"; do
    if [[ -f $RENDER$f ]]; then :; else fail "render is missing $f"; return; fi
  done
  if cmp -s -- "$RENDER/etc/systemd/system/$PUBLIC_UNIT" "/etc/systemd/system/$PUBLIC_UNIT"; then
    okay "$PUBLIC_UNIT equals the upstream unit for this origin (it stays as it is)"
  else
    fail "$PUBLIC_UNIT differs from the upstream unit for $ORIGIN: review it first"
  fi
  if [[ $(sha_of "$RENDER$GATEWAY_FILE") == "$SHA_GATEWAY" ]]; then :; else fail 'rendered gateway program has an unexpected sha256'; fi
}
SWITCH_FILES=()
plan_switch_files() {
  local f
  for f in "$GATEWAY_FILE" "$MODE_STATE" "${PLUGIN_FILES[@]/#/$PLUGIN_DIR/}"; do
    if cmp -s -- "$RENDER$f" "$f"; then :; else SWITCH_FILES+=("$f"); fi
  done
  for f in "${SWITCH_FILES[@]}"; do NEED+=("install $f"); done
  if [[ " ${SWITCH_FILES[*]} " == *" $GATEWAY_FILE "* ]]; then NEED+=("restart $PUBLIC_UNIT"); fi
}

# ---- backups ------------------------------------------------------------------------------------------------------
BK=''
make_backup() {
  local u p list=() d
  BK=$BACKUP_BASE/$STAMP
  if [[ -L $BACKUP_BASE ]]; then echo "$BACKUP_BASE is a symbolic link"; return 1; fi
  install -d -o root -g root -m 0700 "$BACKUP_BASE" || return 1
  if [[ -e $BK ]]; then echo "$BK exists"; return 1; fi
  install -d -o root -g root -m 0700 "$BK" "$BK/files" "$BK/systemctl" || return 1
  for u in "$PUBLIC_UNIT" "${LEGACY_UNITS[@]}"; do
    list+=("/etc/systemd/system/$u")
    for d in $(uprop "$u" DropInPaths); do list+=("$d"); done
    systemctl cat -- "$u" >"$BK/systemctl/$u.cat.txt" 2>&1
    printf '%s is-active=%s is-enabled=%s\n' "$u" "$(systemctl is-active -- "$u" 2>/dev/null)" \
      "$(systemctl is-enabled -- "$u" 2>/dev/null)" >>"$BK/systemctl/states.txt"
  done
  # each package file is recorded too, so that a put-back removes the ones that were absent before the switch
  if [[ $OPTION == switch ]]; then list+=("$GATEWAY_FILE" "$PLUGIN_DIR" "${PLUGIN_FILES[@]/#/$PLUGIN_DIR/}" "$MODE_STATE"); fi
  for p in "${list[@]}"; do
    if [[ -e $p ]]; then
      cp -a --parents -- "$p" "$BK/files/" || return 1
      printf 'present %s\n' "$p" >>"$BK/MANIFEST"
    else
      printf 'absent %s\n' "$p" >>"$BK/MANIFEST"
    fi
  done
  (cd "$BK" && find files systemctl -type f -print0 | sort -z | xargs -0 -r sha256sum) >"$BK/SHA256SUMS" || return 1
  # check: the sums verify, and every copy equals its original
  (cd "$BK" && sha256sum --quiet -c SHA256SUMS) || return 1
  while read -r st p; do
    if [[ $st == present ]]; then
      if [[ -d $p ]]; then diff -r -q -- "$p" "$BK/files$p" >/dev/null || return 1; else cmp -s -- "$p" "$BK/files$p" || return 1; fi
    fi
  done <"$BK/MANIFEST"
  # the copies keep their own modes (a put-back restores them with cp -a); only the backup directories are closed
  chmod go-rwx "$BK" "$BK/files" "$BK/systemctl"
  printf 'backup %s: %s files, sums checked, copies equal the originals\n' "$BK" "$(wc -l <"$BK/SHA256SUMS")"
}

# put_files_back: put the switch files back from the backup, then compare every one with its backup copy (content,
# mode and owner; a path absent before must be absent again). Returns 1 on any failed copy or removal or mismatch.
put_files_back() {
  local st p f bad=0 dir_absent=0
  for f in "${SWITCH_FILES[@]}"; do rm -f -- "$f.woow-new" || { echo "put-back: could not remove $f.woow-new"; bad=1; }; done
  while read -r st p; do
    case $p in "$GATEWAY_FILE" | "$MODE_STATE" | "$PLUGIN_DIR" | "$PLUGIN_DIR"/*) ;; *) continue ;; esac
    if [[ $st == present ]]; then
      [[ $p == "$PLUGIN_DIR"/* ]] && continue # put back with the directory
      if [[ -d $BK/files$p ]]; then
        cp -a -- "$BK/files$p/." "$p/" || { echo "put-back: copy of $p failed"; bad=1; }
      else
        cp -a -- "$BK/files$p" "$p" || { echo "put-back: copy of $p failed"; bad=1; }
      fi
    elif [[ $p == "$PLUGIN_DIR" ]]; then
      dir_absent=1
    else
      rm -f -- "$p" || { echo "put-back: could not remove $p"; bad=1; }
    fi
  done <"$BK/MANIFEST"
  if ((dir_absent)) && [[ -d $PLUGIN_DIR ]]; then rmdir -- "$PLUGIN_DIR" || { echo "put-back: could not remove $PLUGIN_DIR"; bad=1; }; fi
  while read -r st p; do
    case $p in "$GATEWAY_FILE" | "$MODE_STATE" | "$PLUGIN_DIR" | "$PLUGIN_DIR"/*) ;; *) continue ;; esac
    if [[ $st == present ]]; then
      if [[ -d $BK/files$p ]]; then f=$(diff -r -q -- "$BK/files$p" "$p" 2>&1); else f=$(cmp -- "$BK/files$p" "$p" 2>&1); fi || {
        echo "put-back: $p differs from its backup copy: $f"; bad=1
      }
      if [[ $(stat -c '%a %u %g' -- "$p" 2>&1) == "$(stat -c '%a %u %g' -- "$BK/files$p")" ]]; then :; else
        echo "put-back: $p mode or owner differs from its backup copy"; bad=1
      fi
    elif [[ -e $p || -L $p ]]; then
      echo "put-back: $p was absent before the switch and still exists"; bad=1
    fi
  done <"$BK/MANIFEST"
  if ((bad)); then echo 'put-back: FAILED or does not match the backup'; else echo 'put-back: every file equals its backup copy'; fi
  return $bad
}

wait_public() {
  local code
  for _ in $(seq 1 30); do
    if [[ $(systemctl is-active -- "$PUBLIC_UNIT" 2>/dev/null) == active ]]; then
      code=$(http_status "http://127.0.0.1:$PUB_PORT/" "$ORIGIN_HOST")
      if [[ $code == 401 ]]; then
        code=$(http_status "http://127.0.0.1:$FRONT_PORT/pi-web/" "$ORIGIN_HOST" https)
        if [[ $code == 401 ]]; then return 0; fi
      fi
    fi
    sleep 0.5
  done
  return 1
}

# ---- the run -------------------------------------------------------------------------------------------------------
OUTCOME='not run' CHANGED='none' LEGACY_RESULT='' PUBLIC_RESULT='' SOURCE='not needed' UFW='not read'

retire_legacy() {
  local u bad=0
  for u in "${LEGACY_UNITS[@]}"; do
    [[ ${L_LOAD[$u]} == loaded ]] || continue
    if [[ ${L_ACTIVE[$u]} == active || ${L_ACTIVE[$u]} == activating || ${L_ACTIVE[$u]} == reloading ]] ||
      is_enabled_state "${L_ENABLED[$u]}"; then
      echo "stop and disable $u"
      systemctl disable --now -- "$u" || bad=1
    fi
  done
  return $bad
}

report_units() {
  local u a e l
  LEGACY_RESULT=''
  for u in "${LEGACY_UNITS[@]}"; do
    a=$(systemctl is-active -- "$u" 2>/dev/null)
    e=$(systemctl is-enabled -- "$u" 2>/dev/null)
    l=0
    if [[ ${L_BIND[$u]:-} =~ ^[0-9.]+$ && ${L_PORT[$u]:-} =~ ^[0-9]+$ ]]; then l=$(listening "${L_BIND[$u]}" "${L_PORT[$u]}"); fi
    LEGACY_RESULT+="$u $a/$e (was ${L_ACTIVE[$u]}/${L_ENABLED[$u]}), listening: $([[ $l == 1 ]] && echo yes || echo no); "
  done
  PUBLIC_RESULT="$PUBLIC_UNIT $(systemctl is-active -- "$PUBLIC_UNIT" 2>/dev/null)/$(systemctl is-enabled -- "$PUBLIC_UNIT" 2>/dev/null), gateway $(sha_of "$GATEWAY_FILE" | cut -c1-12), answers $(http_status "http://127.0.0.1:$PUB_PORT/" "$ORIGIN_HOST"), front /pi-web/ answers $(http_status "http://127.0.0.1:$FRONT_PORT/pi-web/" "$ORIGIN_HOST" https)"
}

legacy_retired_ok() {
  local u
  for u in "${LEGACY_UNITS[@]}"; do
    [[ ${L_LOAD[$u]} == loaded ]] || continue
    [[ $(systemctl is-active -- "$u" 2>/dev/null) == active ]] && return 1
    is_enabled_state "$(systemctl is-enabled -- "$u" 2>/dev/null)" && return 1
    if [[ ${L_BIND[$u]} =~ ^[0-9.]+$ && ${L_PORT[$u]} =~ ^[0-9]+$ && $(listening "${L_BIND[$u]}" "${L_PORT[$u]}") == 1 ]]; then return 1; fi
  done
  return 0
}

real_run() {
  local f before_ts after_ts n pb up
  gather
  if [[ $OPTION == switch && ${#FAILS[@]} -eq 0 ]]; then
    switch_checks_common
    if [[ ${#FAILS[@]} -eq 0 ]]; then fetch_and_render; fi
    if [[ ${#FAILS[@]} -eq 0 ]]; then
      SOURCE="Woow_cockpit $PIN_VERSION commit $PIN_COMMIT tree $PIN_TREE"
      plan_switch_files
    fi
  fi
  if command -v ufw >/dev/null; then
    n=0
    for f in "${LEGACY_UNITS[@]}"; do
      if [[ ${L_PORT[$f]:-} =~ ^[0-9]+$ ]]; then n=$((n + $(ufw status 2>/dev/null | grep -c -w -- "${L_PORT[$f]}" || true))); fi
    done
    UFW="$n ufw rule line(s) name the legacy port (left unchanged; a closed port answers nothing)"
  fi
  if [[ ${#FAILS[@]} -gt 0 ]]; then
    OUTCOME="REFUSED: ${FAILS[0]}"
    return 3
  fi
  if [[ ${#NEED[@]} -eq 0 ]]; then
    OUTCOME='ALREADY DONE: nothing to change'
    report_units
    return 0
  fi
  say 'a real run changes:'
  printf '  - %s\n' "${NEED[@]}"
  say "backup into $BACKUP_BASE/$STAMP"
  if make_backup; then :; else
    OUTCOME='REFUSED: the backup could not be made or checked (nothing changed)'
    return 3
  fi
  if [[ $OPTION == switch && ${#SWITCH_FILES[@]} -gt 0 ]]; then
    say 'install the upstream cloudflare-mode files'
    before_ts=$(uprop "$PUBLIC_UNIT" ActiveEnterTimestampMonotonic)
    install -d -o root -g root -m 0755 "$(dirname "$MODE_STATE")" "$PLUGIN_DIR"
    for f in "${SWITCH_FILES[@]}"; do
      install -o root -g root -m 0644 -T -- "$RENDER$f" "$f.woow-new" && mv -fT -- "$f.woow-new" "$f" || {
        if put_files_back; then
          OUTCOME="FAILED AND PUT BACK: could not write $f; the LAN and VPN units were not touched"
          CHANGED='nothing in the end (the switch files were put back from the backup)'
          report_units
          return 4
        fi
        OUTCOME="FAILED: could not write $f, and putting the files back failed or does not match the backup; backup $BK"
        CHANGED='unknown: putting the switch files back failed or does not match the backup (see the put-back lines)'
        report_units
        return 5
      }
      echo "installed $f"
    done
    if [[ " ${SWITCH_FILES[*]} " == *" $GATEWAY_FILE "* ]]; then
      echo "restart $PUBLIC_UNIT"
      systemctl restart -- "$PUBLIC_UNIT"
      after_ts=$(uprop "$PUBLIC_UNIT" ActiveEnterTimestampMonotonic)
      if wait_public && [[ $after_ts != "$before_ts" ]]; then okay "$PUBLIC_UNIT restarted with the upstream gateway and answers"; else
        echo "$PUBLIC_UNIT did not come back; putting the files back"
        pb=0
        put_files_back || pb=1
        systemctl restart -- "$PUBLIC_UNIT"
        up=0
        wait_public && up=1
        if ((pb)); then
          OUTCOME="FAILED: the new gateway did not answer, and putting the files back failed or does not match the backup; backup $BK"
          CHANGED="unknown: putting the switch files back failed or does not match the backup (see the put-back lines); public gateway answers: $( ((up)) && echo yes || echo no)"
          report_units
          return 5
        fi
        if ((up)); then
          OUTCOME='FAILED AND PUT BACK: the new gateway did not answer; the old one runs again; the LAN and VPN units were not touched'
          CHANGED='nothing in the end (the switch files were put back from the backup)'
          report_units
          return 4
        fi
        OUTCOME="FAILED: the new gateway did not answer and the old one does not answer either; backup $BK"
        CHANGED='the switch files were put back from the backup, but the public gateway does not answer'
        report_units
        return 5
      fi
    fi
    CHANGED="${SWITCH_FILES[*]}"
  fi
  say 'retire the legacy LAN and VPN units (stop, disable; unit files stay)'
  retire_legacy || echo 'systemctl reported an error; checking the result'
  if legacy_retired_ok && wait_public; then
    OUTCOME='DONE'
    [[ $CHANGED == none ]] && CHANGED='unit states only'
  else
    OUTCOME="FAILED: the legacy units are not all stopped and disabled, or the public entrance does not answer; backup $BK"
    report_units
    return 5
  fi
  report_units
  return 0
}

check_run() {
  local nc nr=0 x
  gather
  nc=${#FAILS[@]}
  if [[ $OPTION == check ]]; then
    say 'switch option: upstream files (compared in memory)'
    check_switch_files
  fi
  for x in "${NEED[@]}"; do [[ $x == 'retire '* ]] && nr=$((nr + 1)); done
  say 'verdict per option'
  if ((nc > 0)); then
    printf 'retire-only  would REFUSE: %s\n' "${FAILS[0]}"
  elif ((nr == 0)); then
    printf 'retire-only  would report ALREADY DONE\n'
  else
    printf 'retire-only  would go ahead: %s unit(s) to retire\n' "$nr"
  fi
  if ((${#FAILS[@]} > 0)); then
    printf 'switch       would REFUSE: %s\n' "${FAILS[0]}"
  elif ((${#NEED[@]} == 0)); then
    printf 'switch       would report ALREADY DONE\n'
  else
    printf 'switch       would go ahead: %s change(s)\n' "${#NEED[@]}"
  fi
  say 'result of the read-only check'
  if [[ ${#FAILS[@]} -gt 0 ]]; then
    printf 'a real run would REFUSE (nothing would change): %s\n' "${FAILS[0]}"
    return 3
  fi
  if [[ ${#NEED[@]} -eq 0 ]]; then
    echo 'a real run of switch would report ALREADY DONE (nothing to change)'
    return 0
  fi
  echo 'a real run of switch would change (retire-only does only the "retire" lines):'
  printf '  - %s\n' "${NEED[@]}"
  echo "backups would go to $BACKUP_BASE/<time>/, the log to $LOG_DIR/<time>.log"
  return 0
}

if [[ $OPTION == check ]]; then
  echo "owner-retire-legacy-piweb.sh check: read only, writes nothing (pinned Woow_cockpit $PIN_VERSION $PIN_COMMIT)"
  check_run
  exit $?
fi

if [[ $EUID -ne 0 ]]; then
  echo 'Run this block with sudo (sudo bash -s -- <option>), or use the option check without sudo.' >&2
  exit 2
fi
STAMP=$(date +%Y%m%d-%H%M%S)
LOG_GROUP=root
if getent group adm >/dev/null; then LOG_GROUP=adm; fi
if [[ -L $LOG_DIR ]]; then
  echo "$LOG_DIR is a symbolic link; refusing to write the log there." >&2
  exit 2
fi
install -d -o root -g "$LOG_GROUP" -m 0750 "$LOG_DIR" || exit 2
LOG=$LOG_DIR/$STAMP-piweb-retire.log
install -o root -g "$LOG_GROUP" -m 0640 /dev/null "$LOG" || exit 2
cleanup() {
  if [[ -n ${WORK:-} && $WORK == /tmp/woow-piweb-retire.* && -d $WORK && -O $WORK ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT

main() {
  local rc
  echo "owner step: retire legacy Pi Web gateways, option $OPTION; log $LOG"
  exec 9>"$LOCK" || { echo "cannot open $LOCK"; return 2; }
  if flock -n 9; then :; else
    OUTCOME='REFUSED: another run of this block is in progress'
    rc=3
  fi
  if [[ $OUTCOME == 'not run' ]]; then
    real_run
    rc=$?
  fi
  cleanup
  say 'RESULT (paste this block back)'
  printf 'option   %s\n' "$OPTION"
  printf 'outcome  %s\n' "$OUTCOME"
  printf 'source   %s\n' "$SOURCE"
  printf 'changed  %s\n' "$CHANGED"
  printf 'legacy   %s\n' "${LEGACY_RESULT:-not checked}"
  printf 'public   %s\n' "${PUBLIC_RESULT:-not checked}"
  printf 'backup   %s\n' "${BK:-none (nothing changed)}"
  printf 'ufw      %s\n' "$UFW"
  printf 'log      %s\n' "$LOG"
  printf 'rc       %s\n' "$rc"
  case $rc in
    0) printf 'next     nothing else to do; paste this block back\n' ;;
    3) printf 'next     nothing was changed; paste this block back\n' ;;
    4) printf 'next     the switch did not happen and the old version runs again; do not paste the block again; paste this block back\n' ;;
    *) printf 'next     STOP: do not run anything else and do not paste the block again; paste this block back now\n' ;;
  esac
  return "$rc"
}

{ main </dev/null 2>&1 | tee --output-error=warn -a "$LOG"; rc=${PIPESTATUS[0]}; cleanup; exit "$rc"; }
