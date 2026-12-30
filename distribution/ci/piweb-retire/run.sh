#!/usr/bin/env bash
# CI harness for owner-retire-legacy-piweb.sh, on a throwaway GitHub-hosted Ubuntu 24.04 runner only.
#
#   bash distribution/ci/piweb-retire/run.sh <switch|retire-only|switch-putback> <results dir>
#
# Builds the before state of an old Cockpit host from public sources only: the three legacy gateway units with the
# same names, the legacy gateway program and Pi Web package from Woow_cockpit 93c97578 (2026-11-13, the version such
# hosts run), the LAN and VPN listeners on documentation addresses (192.0.2.10, 198.51.100.10) added to lo, the
# public unit for https://console.example.com, the upstream PWA front (nginx with pwa-gateway/nginx.conf of the
# pinned release) on 127.0.0.1:29091, and stand-ins for Cockpit (:9090) and Pi (:30141). Then: the read-only check
# as a normal user (no write system calls under strace), refusal paths that must change nothing, the real run
# pasted into an interactive shell of a second sudo account (like the Cockpit terminal), the outcome, the backups,
# the RESULT block, and a second run that must report ALREADY DONE and change nothing.
#
# switch-putback runs the option switch where the restarted public gateway does not answer: a fixture (a drop-in
# on the public unit whose ExecStartPost starts a oneshot unit) adds a firewall rule that rejects connections to the
# public listener whenever the gateway program on disk is the new one, and removes it when the old one is back. The
# owner block must put the old files back and exit 4; with the rule kept for every program it must exit 5 and tell
# the owner to stop. With the new app.js made immutable by the fixture, a put-back copy really fails: it must exit 5
# with STOP and an honest RESULT, and leave the backup intact. A package file removed before the switch must be gone
# after every put-back. The owner block and the pinned upstream files are not changed. Then the fixture is removed
# and a last run must finish the switch (DONE).
set -uo pipefail
MODE=normal
OPTION=${1:?option}
if [[ $OPTION == switch-putback ]]; then
  MODE=putback
  OPTION=switch
fi
RES=${2:?results dir}
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SCRIPT=$HERE/owner-retire-legacy-piweb.sh
PTYPASTE=$HERE/../update-path/ptypaste.py
WORK=$RUNNER_TEMP/piweb-retire
PIN=6c24bd78f4abce4fdd062e6e697bec2a6aac3e45
LEGACY_COMMIT=93c975789041ab7a513053a2be4203eb8b2fde7d
LEGACY_GATEWAY_SHA=9f6331c5f73e1757c846a7a071f5e4bb64e6785153ff0694f5a6d5276e47901b
NEW_GATEWAY_SHA=42690d16bdb13ab7a1d9af2e235c35f3d58e8d911aeb436c69f511275486624d
LAN=192.0.2.10
VPN=198.51.100.10
ORIGIN=https://console.example.com
ADMIN=ci-admin
mkdir -p "$RES" "$WORK"
PRIV=$WORK/priv
mkdir -p -m 0700 "$PRIV"
RESULTS=$RES/results.jsonl
: >"$RESULTS"
FAILED=0

say() { printf '\n##### %s\n' "$*"; }
record() { # record NAME pass|fail DETAIL
  python3 -I -c 'import json,sys; print(json.dumps({"test": sys.argv[1], "status": sys.argv[2], "detail": sys.argv[3]}))' \
    "$1" "$2" "$3" >>"$RESULTS"
  printf '%s %s: %s\n' "$2" "$1" "$3"
  if [[ $2 == fail ]]; then FAILED=1; echo "::error::$1: $3"; fi
}
check() { # check NAME DETAIL command...
  local name=$1 detail=$2
  shift 2
  if "$@"; then record "$name" pass "$detail"; else record "$name" fail "$detail"; fi
}
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 5 --noproxy '*' "$@" || true; }
refused() { # refused URL: the connection is refused (curl exit 7), not just a timeout or an HTTP error
  local rc=0
  curl -s -o /dev/null --max-time 5 --noproxy '*' "$1" || rc=$?
  echo "curl exit $rc for $1"
  test "$rc" = 7
}

snapshot() { # snapshot FILE: everything a run may change, plus unit states and listeners
  {
    sudo sha256sum /etc/systemd/system/woowtech-piweb-gateway*.service /usr/local/libexec/woowtech-piweb-gateway.mjs \
      /usr/local/share/cockpit/woowpiweb/* 2>&1
    sudo sha256sum /etc/woowtech-cockpit/pi-web-mode.json 2>&1 || true
    sudo ls -1 /var/backups/woow-piweb-retire 2>&1 || true
    for u in woowtech-piweb-gateway woowtech-piweb-gateway-vpn woowtech-piweb-gateway-public; do
      printf '%s %s %s\n' "$u" "$(systemctl is-active $u)" "$(systemctl is-enabled $u)"
    done
    ss -ltnH | awk '{ print $4 }' | grep -E ':(19094|19095|29091)$' | sort
  } >"$1"
}

paste_block() { # paste_block OPTION OUT: the block pasted into ci-admin's interactive shell; prints the exit status
  local paste=$WORK/paste-$1.txt rc
  { printf '%s\n' "sudo bash -s -- $1 <<'WOOW_OWNER_STEP'"; cat "$SCRIPT"; printf '%s\n' 'WOOW_OWNER_STEP'; } >"$paste"
  chmod 0644 "$paste"
  sudo python3 -I "$PTYPASTE" --user "$ADMIN" --paste "$paste" --password-file "$PRIV/admin-password" \
    --timeout 600 >"$2.raw" 2>"$2.driver"
  rc=$?
  tr -d '\r' <"$2.raw" | sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g' >"$2"
  rm -f "$2.raw"
  echo "$rc"
}

# ---------------------------------------------------------------------------------------------------------------
say 'static checks of the owner block'
check bash-n 'bash -n' bash -n "$SCRIPT"
if command -v shellcheck >/dev/null; then
  check shellcheck 'shellcheck -S warning' shellcheck -S warning "$SCRIPT"
else
  record shellcheck fail 'shellcheck missing on the runner'
fi
check ascii-only 'no byte outside printable ASCII' bash -c "! LC_ALL=C grep -qP '[^\x20-\x7e]' '$SCRIPT'"
check no-tabs 'no tab characters' bash -c "! grep -qP '\t' '$SCRIPT'"
check no-history-expansion 'every ! is followed by a space, = or (' bash -c "! grep -qP '!(?![ =(]|\$)' '$SCRIPT'"
check sha256-file 'owner-retire-legacy-piweb.sha256 matches' bash -c "cd '$HERE' && sha256sum -c owner-retire-legacy-piweb.sha256"

say 'before state: an old Cockpit host (public sources only)'
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx-light strace >/dev/null 2>&1 ||
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx strace >/dev/null
check nginx-installed 'nginx and strace installed from the Ubuntu archive' test -x /usr/sbin/nginx -a -x /usr/bin/strace
sudo systemctl disable --now nginx >/dev/null 2>&1 || true
if [[ -x /usr/bin/node ]]; then :; else sudo ln -s "$(command -v node)" /usr/bin/node; fi
/usr/bin/node --version
git clone -q --filter=blob:none https://github.com/WOOWTECH/Woow_cockpit.git "$WORK/cockpit"
git -C "$WORK/cockpit" -c advice.detachedHead=false checkout -q "$PIN"
L=$WORK/legacy
mkdir -p "$L"
for f in gateway.mjs woowtech-piweb-gateway.service package/app.js package/manifest.json package/index.html package/style.css; do
  mkdir -p "$L/$(dirname "$f")"
  git -C "$WORK/cockpit" show "$LEGACY_COMMIT:pi-web-integration/$f" >"$L/$f"
done
check legacy-gateway-source 'the legacy gateway program of 93c97578 is the one old hosts run' \
  test "$(sha256sum <"$L/gateway.mjs" | cut -d' ' -f1)" = "$LEGACY_GATEWAY_SHA"
sudo ip addr add "$LAN/32" dev lo
sudo ip addr add "$VPN/32" dev lo
sudo install -D -m 0755 "$L/gateway.mjs" /usr/local/libexec/woowtech-piweb-gateway.mjs
sed "s/__GATEWAY_HOST__/$LAN/g; s/__GATEWAY_PORT__/19094/g" "$L/woowtech-piweb-gateway.service" |
  sudo tee /etc/systemd/system/woowtech-piweb-gateway.service >/dev/null
sed "s/__GATEWAY_HOST__/$VPN/g; s/__GATEWAY_PORT__/19094/g" "$L/woowtech-piweb-gateway.service" |
  sudo tee /etc/systemd/system/woowtech-piweb-gateway-vpn.service >/dev/null
sed "s#__PUBLIC_ORIGIN__#$ORIGIN#" "$WORK/cockpit/pi-web-integration/woowtech-piweb-gateway-public.service" |
  sudo tee /etc/systemd/system/woowtech-piweb-gateway-public.service >/dev/null
sudo install -d -m 0755 /usr/local/share/cockpit/woowpiweb /etc/cockpit/branding /etc/woowtech-cockpit
sed "s/__GATEWAY_HOST__/$LAN/; s/__VPN_HOST__/$VPN/; s/__GATEWAY_PORT__/19094/; s#__PUBLIC_ORIGIN__#$ORIGIN#" "$L/package/app.js" |
  sudo tee /usr/local/share/cockpit/woowpiweb/app.js >/dev/null
sed "s/__GATEWAY_HOST__/$LAN/; s/__GATEWAY_PORT__/19094/; s#__VPN_FRAME_SRC__#http://$VPN:19094#" "$L/package/manifest.json" |
  sudo tee /usr/local/share/cockpit/woowpiweb/manifest.json >/dev/null
sudo install -m 0644 "$L/package/index.html" "$L/package/style.css" /usr/local/share/cockpit/woowpiweb/
sudo install -m 0644 "$WORK/cockpit/brands/woowtech/brand.json" /etc/cockpit/branding/brand.json
# the front: upstream pwa-gateway nginx.conf of the pinned release, as the PWA container runs it
sudo install -d -m 0755 /opt/woow-pwa
sudo install -m 0644 "$WORK/cockpit/pwa-gateway/nginx.conf" /etc/nginx/woow-front.conf
(cd / && sudo python3 -I "$WORK/cockpit/scripts/pi_web_mode.py" --mode cloudflare --record-pwa /etc/nginx/woow-front.conf)
# nginx opens /dev/stdout and /dev/stderr itself (access_log, error_log): that fails on systemd's journal socket, so
# the transient units log to plain files, as the container runtime gives it pipes.
front_up() {
  sudo systemd-run --unit="$1" --property=StandardOutput=append:/run/ci-front.log \
    --property=StandardError=append:/run/ci-front.log /usr/sbin/nginx -c /etc/nginx/woow-front.conf -g 'daemon off;'
}
sudo nginx -t -c /etc/nginx/woow-front.conf 2>&1 | tail -n 3
front_up ci-front
# backends
umask 077
python3 -I -c 'import secrets; print(secrets.token_urlsafe(32))' >"$WORK/cookie"
echo "::add-mask::$(cat "$WORK/cookie")"
umask 022
sudo install -m 0600 "$WORK/cookie" /root/ci-cookie
sudo systemd-run --unit=ci-cockpit python3 -I "$HERE/standins.py" cockpit /root/ci-cookie
sudo systemd-run --unit=ci-pi python3 -I "$HERE/standins.py" pi
sudo systemctl daemon-reload
sudo systemctl enable --now woowtech-piweb-gateway.service woowtech-piweb-gateway-vpn.service woowtech-piweb-gateway-public.service
for _ in $(seq 1 20); do ss -ltnH | grep -q '127.0.0.1:29091 ' && break; sleep 0.5; done
sudo systemctl --no-pager status ci-front 2>&1 | tail -n 8
sudo tail -n 5 /run/ci-front.log
sleep 2
COOKIE_HDR="Cookie: cockpit=$(cat "$WORK/cookie")"
check before-lan 'LAN gateway answers 401 without a session' test "$(code "http://$LAN:19094/")" = 401
check before-vpn 'VPN gateway answers 401 without a session' test "$(code "http://$VPN:19094/")" = 401
check before-lan-auth 'LAN gateway serves Pi with a Cockpit session' test "$(code -H "$COOKIE_HDR" "http://$LAN:19094/")" = 200
check before-front 'front /pi-web/ answers 401 without a session' \
  test "$(code -H 'Host: console.example.com' -H 'X-Forwarded-Proto: https' http://127.0.0.1:29091/pi-web/)" = 401
check before-front-auth 'front /pi-web/ serves Pi with a session (old gateway)' \
  test "$(code -H 'Host: console.example.com' -H 'X-Forwarded-Proto: https' -H "$COOKIE_HDR" http://127.0.0.1:29091/pi-web/)" = 200
snapshot "$RES/snap-0-before.txt"

# second sudo account, like the Cockpit terminal (cannot read the runner's home); sudo asks for its own password,
# a generated one, masked before use and typed by ptypaste.py at the real sudo prompt
sudo useradd --create-home --user-group --shell /bin/bash "$ADMIN"
sudo usermod -aG sudo "$ADMIN"
python3 -I -c 'import secrets; print(secrets.token_urlsafe(18))' >"$PRIV/admin-password"
echo "::add-mask::$(cat "$PRIV/admin-password")"
printf '%s:%s\n' "$ADMIN" "$(cat "$PRIV/admin-password")" | sudo chpasswd
chmod 0700 "$HOME"
check admin-needs-password "$ADMIN may use sudo only with its password (sudo -n fails)" \
  bash -c "! sudo -u '$ADMIN' -H sudo -n true 2>/dev/null"
check admin-cannot-read-home "$ADMIN cannot read the runner's home" bash -c "! sudo -u '$ADMIN' -H ls '$HOME' >/dev/null 2>&1"
sudo_prompted() { # sudo_prompted OUT: the paste met one sudo password prompt, and the password is not in the transcript
  grep -q 'sudo asked for the password; typed it once' "$1.driver" && grep -q 'sudo password prompts: 1$' "$1.driver" &&
    ! grep -qF -f "$PRIV/admin-password" "$1"
}

say 'read-only check as a normal user'
strace -f -qq -o "$WORK/check.strace" -e trace=openat,creat,mkdir,mkdirat,rename,renameat,renameat2,unlink,unlinkat,truncate,link,symlink \
  bash "$SCRIPT" check >"$RES/check-before.txt" 2>&1
rc=$?
cat "$RES/check-before.txt"
check check-before-rc 'check exits 0 (a real run would go ahead)' test "$rc" = 0
check check-before-plan 'check lists both legacy units to retire' \
  bash -c "grep -q 'retire woowtech-piweb-gateway.service' '$RES/check-before.txt' && grep -q 'retire woowtech-piweb-gateway-vpn.service' '$RES/check-before.txt'"
grep -E 'O_WRONLY|O_RDWR|O_CREAT|O_TRUNC|mkdir|rename|unlink|truncate|link\(|symlink' "$WORK/check.strace" |
  grep -v -E '"/dev/(null|tty)' | grep -v -E 'readlink|= -1 E' >"$RES/check-writes.txt" || true
check check-writes-nothing 'no write system call during check (strace)' test ! -s "$RES/check-writes.txt"
snapshot "$RES/snap-1-after-check.txt"
check check-changes-nothing 'snapshot unchanged after check' cmp -s "$RES/snap-0-before.txt" "$RES/snap-1-after-check.txt"
check check-needs-no-root 'check ran as a non-root user' test "$(id -u)" != 0

finish() {
  sudo journalctl -u woowtech-piweb-gateway-public -u woowtech-piweb-gateway -u woowtech-piweb-gateway-vpn \
    -u ci-gateway-fault --no-pager >"$RES/journal-gateways.txt" 2>&1 || true
  sha256sum "$RES"/*.txt >"$RES/SHA256SUMS" 2>/dev/null || true
  python3 -I -c '
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
bad = [r["test"] for r in rows if r["status"] != "pass"]
json.dump({"option": sys.argv[2], "tests": len(rows), "failed": bad}, open(sys.argv[3], "w"), indent=2)
print("tests", len(rows), "failed", bad)
' "$RESULTS" "$1" "$RES/summary.json"
  exit "$FAILED"
}

refusal() { # refusal NAME EXPECT_TEXT: paste the block, expect exit 3, the text, and no change
  local name=$1 want=$2 rc
  snapshot "$RES/snap-$name-before.txt"
  rc=$(paste_block "$OPTION" "$RES/refusal-$name.txt")
  tail -n 15 "$RES/refusal-$name.txt"
  snapshot "$RES/snap-$name-after.txt"
  check "refusal-$name-rc" 'exit 3 (refused)' test "$rc" = 3
  check "refusal-$name-reason" "RESULT says REFUSED: $want" grep -q "outcome  REFUSED: .*$want" "$RES/refusal-$name.txt"
  check "refusal-$name-nothing-changed" 'snapshot unchanged, no backup made' cmp -s "$RES/snap-$name-before.txt" "$RES/snap-$name-after.txt"
  check "refusal-$name-next" 'RESULT tells the owner nothing was changed' grep -q '^next     nothing was changed' "$RES/refusal-$name.txt"
}

if [[ $MODE == putback ]]; then
  # shellcheck source=distribution/ci/piweb-retire/putback.sh
  source "$HERE/putback.sh"
  finish switch-putback
fi

say 'refusal A: someone is using the LAN entrance right now'
curl -s -N --max-time 200 --noproxy '*' -H "$COOKIE_HDR" "http://$LAN:19094/stream" >/dev/null &
held=$!
sleep 3
refusal in-use 'open connection'
kill "$held" 2>/dev/null
wait "$held" 2>/dev/null
sleep 2

say 'refusal B: the public gateway (the replacement) is not running'
sudo systemctl stop woowtech-piweb-gateway-public.service
refusal public-down 'is not active'
sudo systemctl start woowtech-piweb-gateway-public.service
sleep 2

say 'refusal C: the front does not send /pi-web/ to the public gateway'
sudo systemctl stop ci-front
refusal front-down 'front on 127.0.0.1:29091'
front_up ci-front2
sleep 2

if [[ $OPTION == switch ]]; then
  say 'refusal D: the public unit differs from the upstream unit'
  sudo cp -a /etc/systemd/system/woowtech-piweb-gateway-public.service "$WORK/public.orig"
  printf '# local edit\n' | sudo tee -a /etc/systemd/system/woowtech-piweb-gateway-public.service >/dev/null
  refusal unit-differs 'differs from the upstream unit'
  sudo cp -a "$WORK/public.orig" /etc/systemd/system/woowtech-piweb-gateway-public.service
  sudo systemctl daemon-reload
fi

say 'control: the upstream installer refuses this host while the legacy listeners run'
upstream_apply() { (cd / && sudo env -u BRAND python3 -I "$WORK/cockpit/pi-web-integration/deploy.py" --mode cloudflare \
  --cockpit-origin "$ORIGIN" --pwa-config /etc/nginx/woow-front.conf --apply) >"$1" 2>&1; }
snapshot "$RES/snap-upstream-before.txt"
upstream_apply "$RES/upstream-apply-before.txt"
rc=$?
cat "$RES/upstream-apply-before.txt"
check upstream-before-refuses 'upstream deploy.py --apply refuses (legacy listener active)' \
  bash -c "test $rc != 0 && grep -q 'Legacy listener woowtech-piweb-gateway.service is active' '$RES/upstream-apply-before.txt'"
snapshot "$RES/snap-upstream-after.txt"
check upstream-before-nothing-changed 'snapshot unchanged' cmp -s "$RES/snap-upstream-before.txt" "$RES/snap-upstream-after.txt"

say "real run: option $OPTION, pasted as one block by $ADMIN"
snapshot "$RES/snap-2-before-run.txt"
t0=$(date +%s)
rc=$(paste_block "$OPTION" "$RES/run-1.txt")
t1=$(date +%s)
cat "$RES/run-1.txt"
snapshot "$RES/snap-3-after-run.txt"
check run-rc 'exit 0' test "$rc" = 0
check run-outcome 'RESULT says DONE' grep -q '^outcome  DONE$' "$RES/run-1.txt"
check run-sudo-prompt 'the paste met a real sudo password prompt (typed once, not in the transcript)' sudo_prompted "$RES/run-1.txt"
check run-next 'RESULT says nothing else to do' grep -q '^next     nothing else to do' "$RES/run-1.txt"
for line in option outcome source changed legacy public backup ufw log rc next; do
  check "run-result-$line" "RESULT block has the $line line" grep -q "^$line " "$RES/run-1.txt"
done
record run-duration pass "$((t1 - t0)) s from paste to prompt"
for u in woowtech-piweb-gateway woowtech-piweb-gateway-vpn; do
  check "after-$u-inactive" "$u inactive" test "$(systemctl is-active $u)" = inactive
  check "after-$u-disabled" "$u disabled" test "$(systemctl is-enabled $u)" = disabled
  check "after-$u-unit-kept" "$u unit file kept" sudo test -f "/etc/systemd/system/$u.service"
done
check after-lan-closed 'LAN entrance closed (connection refused, curl exit 7)' refused "http://$LAN:19094/"
check after-vpn-closed 'VPN entrance closed (connection refused, curl exit 7)' refused "http://$VPN:19094/"
check after-public-active 'public unit active and enabled' \
  bash -c 'test "$(systemctl is-active woowtech-piweb-gateway-public)" = active && test "$(systemctl is-enabled woowtech-piweb-gateway-public)" = enabled'
check after-front 'front /pi-web/ answers 401 without a session' \
  test "$(code -H 'Host: console.example.com' -H 'X-Forwarded-Proto: https' http://127.0.0.1:29091/pi-web/)" = 401
curl -s --max-time 5 --noproxy '*' -H 'Host: console.example.com' -H 'X-Forwarded-Proto: https' -H "$COOKIE_HDR" \
  http://127.0.0.1:29091/pi-web/ >"$WORK/pi-page.html"
check after-front-auth 'front /pi-web/ serves Pi with a Cockpit session' grep -q 'pi stand-in' "$WORK/pi-page.html"
check after-front-bridge 'the page carries the theme bridge of the gateway' grep -q '__woow_cockpit_theme.js' "$WORK/pi-page.html"
gw=$(sudo sha256sum /usr/local/libexec/woowtech-piweb-gateway.mjs | cut -d' ' -f1)
if [[ $OPTION == switch ]]; then
  check after-gateway-new 'gateway program is the upstream 2026.12.28.1 one' test "$gw" = "$NEW_GATEWAY_SHA"
  check after-plugin-app 'Pi Web package embeds Pi only on the public origin' \
    grep -q "const allowed=\['',''\]" /usr/local/share/cockpit/woowpiweb/app.js
  check after-plugin-csp 'package CSP frame-src self only' grep -q "frame-src 'self';" /usr/local/share/cockpit/woowpiweb/manifest.json
  check after-mode-state 'mode record says cloudflare' grep -q '"mode": "cloudflare"' /etc/woowtech-cockpit/pi-web-mode.json
else
  check after-gateway-kept 'gateway program unchanged (legacy)' test "$gw" = "$LEGACY_GATEWAY_SHA"
  check after-plugin-kept 'Pi Web package unchanged' \
    bash -c "diff <(grep woowpiweb '$RES/snap-2-before-run.txt') <(grep woowpiweb '$RES/snap-3-after-run.txt')"
fi
bk=$(sudo find /var/backups/woow-piweb-retire -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1)
check backup-one 'exactly one backup directory' test "$(sudo find /var/backups/woow-piweb-retire -mindepth 1 -maxdepth 1 -type d | wc -l)" = 1
check backup-mode 'backup directory root:root 0700' test "$(sudo stat -c '%a %U %G' "$bk")" = '700 root root'
check backup-sums 'SHA256SUMS verifies' sudo bash -c "cd '$bk' && sha256sum --quiet -c SHA256SUMS"
for u in woowtech-piweb-gateway woowtech-piweb-gateway-vpn woowtech-piweb-gateway-public; do
  check "backup-has-$u" "backup holds $u unit file and systemctl cat" \
    sudo test -f "$bk/files/etc/systemd/system/$u.service" -a -s "$bk/systemctl/$u.service.cat.txt"
done
check backup-unit-equals 'backed-up LAN unit equals the original before state' \
  bash -c "test \"\$(sudo sha256sum '$bk/files/etc/systemd/system/woowtech-piweb-gateway.service' | cut -d' ' -f1)\" = \"\$(grep '/etc/systemd/system/woowtech-piweb-gateway.service' '$RES/snap-2-before-run.txt' | cut -d' ' -f1)\""
if [[ $OPTION == switch ]]; then
  check backup-has-gateway 'backup holds the old gateway program' \
    test "$(sudo sha256sum "$bk/files/usr/local/libexec/woowtech-piweb-gateway.mjs" | cut -d' ' -f1)" = "$LEGACY_GATEWAY_SHA"
  check backup-has-plugin 'backup holds the old Pi Web package' sudo test -f "$bk/files/usr/local/share/cockpit/woowpiweb/app.js"
  check backup-mode-absent 'backup manifest records the mode file as absent' sudo grep -q '^absent /etc/woowtech-cockpit/pi-web-mode.json' "$bk/MANIFEST"
fi
log=$(sudo find /var/log/woow-owner-step -name '*-piweb-retire.log' -type f | sort | tail -n 1)
check log-mode 'owner log root:adm 0640' test "$(sudo stat -c '%a %U %G' "$log")" = '640 root adm'
check log-has-result 'owner log holds the RESULT block' sudo grep -q 'RESULT (paste this block back)' "$log"
check tmp-cleaned 'temporary source directory removed' bash -c '! ls -d /tmp/woow-piweb-retire.* >/dev/null 2>&1'

say 'second run: must report ALREADY DONE and change nothing'
rc=$(paste_block "$OPTION" "$RES/run-2.txt")
tail -n 14 "$RES/run-2.txt"
snapshot "$RES/snap-4-after-second.txt"
check rerun-rc 'exit 0' test "$rc" = 0
check rerun-outcome 'RESULT says ALREADY DONE' grep -q '^outcome  ALREADY DONE' "$RES/run-2.txt"
check rerun-nothing-changed 'snapshot unchanged, no new backup' cmp -s "$RES/snap-3-after-run.txt" "$RES/snap-4-after-second.txt"

say 'read-only check after the run'
bash "$SCRIPT" check >"$RES/check-after.txt" 2>&1
rc=$?
cat "$RES/check-after.txt"
check check-after-rc 'check exits 0' test "$rc" = 0
check check-after-no-retire 'check lists nothing to retire' bash -c "! grep -q '  - retire ' '$RES/check-after.txt'"
if [[ $OPTION == switch ]]; then
  check check-after-done 'check says ALREADY DONE' grep -q 'ALREADY DONE' "$RES/check-after.txt"
fi

say 'the upstream installer now accepts this host (it re-installs the cloudflare mode itself)'
upstream_apply "$RES/upstream-apply-after.txt"
rc=$?
cat "$RES/upstream-apply-after.txt"
check upstream-after-installs 'upstream deploy.py --apply succeeds after the retirement' \
  bash -c "test $rc = 0 && grep -q '\"action\": \"installed\"' '$RES/upstream-apply-after.txt'"
check upstream-after-front 'front /pi-web/ serves Pi with a session after the upstream install' \
  bash -c "for _ in \$(seq 1 30); do curl -s --max-time 5 --noproxy '*' -H 'Host: console.example.com' -H 'X-Forwarded-Proto: https' -H '$COOKIE_HDR' http://127.0.0.1:29091/pi-web/ | grep -q 'pi stand-in' && exit 0; sleep 0.5; done; exit 1"

finish "$OPTION"
