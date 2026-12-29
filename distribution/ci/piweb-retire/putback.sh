# shellcheck shell=bash
# Sourced by run.sh for the option switch-putback (CI runner only): the switch starts for real, but the restarted
# public gateway does not answer. Expect exit 4 with every replaced file put back and the LAN and VPN units never
# touched; then exit 5 when the old gateway does not answer either; then a last run without the fault (DONE).

GW=/usr/local/libexec/woowtech-piweb-gateway.mjs
SWITCHED=("$GW" /etc/woowtech-cockpit/pi-web-mode.json /usr/local/share/cockpit/woowpiweb/index.html
  /usr/local/share/cockpit/woowpiweb/style.css /usr/local/share/cockpit/woowpiweb/app.js
  /usr/local/share/cockpit/woowpiweb/manifest.json)
FRONT_URL=http://127.0.0.1:29091/pi-web/
FRONT_HDR=(-H 'Host: console.example.com' -H 'X-Forwarded-Proto: https')

file_sums() { # file_sums: sha256, mode and owner of every file the switch may replace (and of the package
  # directory), or "absent PATH"
  local f
  for f in "${SWITCHED[@]}"; do
    if sudo test -e "$f"; then printf '%s  %s %s\n' "$(sudo sha256sum "$f" | cut -d' ' -f1)" "$(sudo stat -c '%a:%U:%G' "$f")" "$f"; else echo "absent $f"; fi
  done
  printf 'dir %s %s\n' "$(sudo stat -c '%a:%U:%G' /usr/local/share/cockpit/woowpiweb)" /usr/local/share/cockpit/woowpiweb
}
backup_sums() { # backup_sums DIR: the same list, read from a backup (its copies and its MANIFEST)
  local f
  for f in "${SWITCHED[@]}"; do
    if sudo test -e "$1/files$f"; then printf '%s  %s %s\n' "$(sudo sha256sum "$1/files$f" | cut -d' ' -f1)" "$(sudo stat -c '%a:%U:%G' "$1/files$f")" "$f"
    elif sudo grep -qx "absent $f" "$1/MANIFEST"; then echo "absent $f"
    else echo "not in backup $f"; fi
  done
  printf 'dir %s %s\n' "$(sudo stat -c '%a:%U:%G' "$1/files/usr/local/share/cockpit/woowpiweb")" /usr/local/share/cockpit/woowpiweb
}
legacy_ids() { # legacy_ids: states, main PIDs, start times and restarts of the LAN and VPN units, and their listeners
  local u
  for u in woowtech-piweb-gateway woowtech-piweb-gateway-vpn; do
    printf '%s %s/%s pid=%s since=%s restarts=%s\n' "$u" "$(systemctl is-active $u)" "$(systemctl is-enabled $u)" \
      "$(systemctl show -p MainPID --value $u)" "$(systemctl show -p ActiveEnterTimestampMonotonic --value $u)" \
      "$(systemctl show -p NRestarts --value $u)"
  done
  ss -ltnH | awk '{ print $4 }' | grep -E "^($LAN|$VPN):19094$" | sort
}
snap_nobk() { # snap_nobk FILE: the snapshot without the backup directory listing
  snapshot "$1.full"
  grep -v -E 'woow-piweb-retire|^[0-9]{8}-[0-9]{6}$' "$1.full" >"$1"
}
newest_backup() { sudo find /var/backups/woow-piweb-retire -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1; }
backups() { sudo find /var/backups/woow-piweb-retire -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l; }
reject_rule() { sudo iptables -w -C INPUT -p tcp -d 127.0.0.1 --dport 19095 -j REJECT --reject-with tcp-reset 2>/dev/null; }

say 'fault fixture: the public listener rejects connections while the new gateway program is on disk'
sudo tee /usr/local/sbin/ci-gateway-fault >/dev/null <<'EOF'
#!/bin/bash
# CI fixture: reject connections to the public listener while the gateway program on disk has the sha256 given as
# $1 (the new one), or always while /run/ci-fault-always exists; otherwise remove the rule.
set -u
RULE=(-p tcp -d 127.0.0.1 --dport 19095 -j REJECT --reject-with tcp-reset)
while iptables -w -C INPUT "${RULE[@]}" 2>/dev/null; do iptables -w -D INPUT "${RULE[@]}"; done
sha=$(sha256sum /usr/local/libexec/woowtech-piweb-gateway.mjs | cut -d' ' -f1)
if [[ -e /run/ci-fault-always || $sha == "$1" ]]; then
  iptables -w -I INPUT 1 "${RULE[@]}"
  echo "ci-fault: public listener REJECTED (gateway ${sha:0:12})"
else
  echo "ci-fault: public listener open (gateway ${sha:0:12})"
fi
EOF
sudo chmod 0755 /usr/local/sbin/ci-gateway-fault
printf '[Unit]\nDescription=CI fault fixture for the public Pi Web gateway\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/ci-gateway-fault %s\n' \
  "$NEW_GATEWAY_SHA" | sudo tee /etc/systemd/system/ci-gateway-fault.service >/dev/null
sudo install -d -m 0755 /etc/systemd/system/woowtech-piweb-gateway-public.service.d
printf '[Service]\nExecStartPost=+/usr/bin/systemctl start ci-gateway-fault.service\n' |
  sudo tee /etc/systemd/system/woowtech-piweb-gateway-public.service.d/90-ci-fault.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl restart woowtech-piweb-gateway-public.service
sleep 2
check fixture-open-with-old 'with the old program the fixture leaves the public path open (front 401)' \
  test "$(code "${FRONT_HDR[@]}" "$FRONT_URL")" = 401
check fixture-no-rule-with-old 'no reject rule while the old program runs' bash -c '! sudo iptables -w -C INPUT -p tcp -d 127.0.0.1 --dport 19095 -j REJECT --reject-with tcp-reset 2>/dev/null'
sleep 1

file_sums >"$RES/sums-pre-run.txt"
legacy_ids >"$RES/legacy-pre-run.txt"
snap_nobk "$RES/snap-pb-pre-run.txt"
cat "$RES/sums-pre-run.txt" "$RES/legacy-pre-run.txt"
check pre-run-old-gateway 'before the run the gateway program is the legacy one' grep -q "^$LEGACY_GATEWAY_SHA  [0-7]*:root:root $GW\$" "$RES/sums-pre-run.txt"

verify_put_back() { # verify_put_back TAG OUT BACKUPS: the files, units and backup after a put-back (exit 4 or 5)
  local tag=$1 out=$2 nbk=$3 bk
  bk=$(newest_backup)
  file_sums >"$RES/sums-$tag-after.txt"
  backup_sums "$bk" >"$RES/sums-$tag-backup.txt"
  legacy_ids >"$RES/legacy-$tag-after.txt"
  snap_nobk "$RES/snap-pb-$tag-after.txt"
  check "$tag-files-equal-pre-run" 'every replaced file is back byte for byte with its mode and owner (equal to the pre-run snapshot; mode record absent again)' \
    cmp -s "$RES/sums-pre-run.txt" "$RES/sums-$tag-after.txt"
  check "$tag-files-equal-backup" 'the files now equal their copies in the backup (sha256, mode, owner)' \
    cmp -s "$RES/sums-$tag-backup.txt" "$RES/sums-$tag-after.txt"
  check "$tag-gateway-old" 'the gateway program on disk is the legacy one' grep -q "^$LEGACY_GATEWAY_SHA  [0-7]*:root:root $GW\$" "$RES/sums-$tag-after.txt"
  check "$tag-snapshot" 'unit files, unit states and listeners equal the pre-run snapshot (backup listing aside)' \
    cmp -s "$RES/snap-pb-pre-run.txt" "$RES/snap-pb-$tag-after.txt"
  check "$tag-legacy-untouched" 'LAN and VPN units never touched: active/enabled, same main PID, start time and restarts, listening' \
    cmp -s "$RES/legacy-pre-run.txt" "$RES/legacy-$tag-after.txt"
  check "$tag-lan-answers" 'LAN entrance still answers 401' test "$(code "http://$LAN:19094/")" = 401
  check "$tag-vpn-answers" 'VPN entrance still answers 401' test "$(code "http://$VPN:19094/")" = 401
  check "$tag-public-unit" 'public unit active and enabled' \
    bash -c 'test "$(systemctl is-active woowtech-piweb-gateway-public)/$(systemctl is-enabled woowtech-piweb-gateway-public)" = active/enabled'
  check "$tag-backups" "$nbk backup director(y/ies)" test "$(backups)" = "$nbk"
  check "$tag-backup-mode" 'newest backup root:root 0700' test "$(sudo stat -c '%a %U %G' "$bk")" = '700 root root'
  check "$tag-backup-sums" 'newest backup SHA256SUMS verifies' sudo bash -c "cd '$bk' && sha256sum --quiet -c SHA256SUMS"
  check "$tag-backup-old-gateway" 'newest backup holds the legacy gateway program' \
    grep -q "^$LEGACY_GATEWAY_SHA  [0-7]*:root:root $GW\$" "$RES/sums-$tag-backup.txt"
  check "$tag-backup-dropin" 'newest backup holds the public unit drop-in' \
    sudo test -f "$bk/files/etc/systemd/system/woowtech-piweb-gateway-public.service.d/90-ci-fault.conf"
  check "$tag-new-program-ran" 'the new program was installed and the public unit restarted with it (fixture rejected it)' \
    grep -q "public listener REJECTED (gateway ${NEW_GATEWAY_SHA:0:12})" "$RES/fault-$tag.txt"
  check "$tag-said-putting-back" 'the run said it put the files back' grep -q 'did not come back; putting the files back' "$out"
  check "$tag-not-success" 'RESULT cannot be read as success (no DONE, no ALREADY DONE, no ok line "restarted with the upstream gateway")' \
    bash -c "! grep -q -E '^outcome  (DONE|ALREADY DONE)|^  ok    .*restarted with the upstream gateway and answers' '$out'"
  check "$tag-result-legacy" 'RESULT legacy line: both units active/enabled and listening' \
    bash -c "grep '^legacy   ' '$out' | grep -q 'woowtech-piweb-gateway.service active/enabled (was active/enabled), listening: yes' &&
      grep '^legacy   ' '$out' | grep -q 'woowtech-piweb-gateway-vpn.service active/enabled (was active/enabled), listening: yes'"
  check "$tag-result-backup" 'RESULT names the backup' grep -q "^backup   $bk\$" "$out"
  check "$tag-sudo-prompt" 'the paste met a real sudo password prompt (typed once, not in the transcript)' sudo_prompted "$out"
  check "$tag-tmp-cleaned" 'temporary source directory removed' bash -c '! ls -d /tmp/woow-piweb-retire.* >/dev/null 2>&1'
}

run_pb() { # run_pb TAG: paste the switch block, keep the fixture journal of this run; prints the exit status
  local since rc
  since=$(date '+%Y-%m-%d %H:%M:%S')
  rc=$(paste_block switch "$RES/run-$1.txt")
  sudo journalctl -u ci-gateway-fault --since "$since" --no-pager -o cat >"$RES/fault-$1.txt" 2>&1
  cat "$RES/run-$1.txt" >&2
  cat "$RES/fault-$1.txt" >&2
  echo "$rc"
}

say 'put-back A: the new gateway does not answer after its restart (expect exit 4)'
rc=$(run_pb putback-1)
check putback-1-rc 'exit 4 (failed and put back)' test "$rc" = 4
check putback-1-outcome 'RESULT says FAILED AND PUT BACK, the old one runs again, LAN and VPN not touched' \
  grep -q '^outcome  FAILED AND PUT BACK: the new gateway did not answer; the old one runs again; the LAN and VPN units were not touched$' "$RES/run-putback-1.txt"
check putback-1-changed 'RESULT changed line: nothing in the end' grep -q '^changed  nothing in the end' "$RES/run-putback-1.txt"
check putback-1-next 'RESULT next line: the old version runs again, do not paste again, paste this back' \
  grep -q '^next     the switch did not happen and the old version runs again; do not paste the block again; paste this block back$' "$RES/run-putback-1.txt"
check putback-1-rc-line 'RESULT rc line 4' grep -q '^rc       4$' "$RES/run-putback-1.txt"
check putback-1-public-line 'RESULT public line: old gateway, answers 401, front 401' \
  grep -q "^public   woowtech-piweb-gateway-public.service active/enabled, gateway ${LEGACY_GATEWAY_SHA:0:12}, answers 401, front /pi-web/ answers 401\$" "$RES/run-putback-1.txt"
check putback-1-old-back 'the old program was started again (fixture opened the listener for it)' \
  bash -c "grep 'ci-fault: ' '$RES/fault-putback-1.txt' | tail -n 1 | grep -q 'public listener open (gateway ${LEGACY_GATEWAY_SHA:0:12})'"
check putback-1-no-rule 'no reject rule left' bash -c '! sudo iptables -w -C INPUT -p tcp -d 127.0.0.1 --dport 19095 -j REJECT --reject-with tcp-reset 2>/dev/null'
check putback-1-front 'front /pi-web/ answers 401 without a session' test "$(code "${FRONT_HDR[@]}" "$FRONT_URL")" = 401
curl -s --max-time 5 --noproxy '*' "${FRONT_HDR[@]}" -H "$COOKIE_HDR" "$FRONT_URL" >"$WORK/pi-page-pb1.html"
check putback-1-front-auth 'front /pi-web/ serves Pi with a Cockpit session (old program)' grep -q 'pi stand-in' "$WORK/pi-page-pb1.html"
check putback-1-public-port 'public listener answers 401' test "$(code -H 'Host: console.example.com' http://127.0.0.1:19095/)" = 401
verify_put_back putback-1 "$RES/run-putback-1.txt" 1

say 'put-back B: the same block pasted again while the fault is still there (expect exit 4 again, nothing lost)'
rc=$(run_pb putback-2)
record putback-2-behaviour pass "second paste with the fault still present: exit $rc, outcome: $(grep '^outcome  ' "$RES/run-putback-2.txt" | cut -c10-)"
check putback-2-rc 'exit 4 again (it tries once more and puts back again)' test "$rc" = 4
check putback-2-outcome 'RESULT says FAILED AND PUT BACK' grep -q '^outcome  FAILED AND PUT BACK: the new gateway did not answer' "$RES/run-putback-2.txt"
verify_put_back putback-2 "$RES/run-putback-2.txt" 2
check putback-2-first-backup-intact 'the first backup still verifies' \
  sudo bash -c "cd \"\$(find /var/backups/woow-piweb-retire -mindepth 1 -maxdepth 1 -type d | sort | head -n 1)\" && sha256sum --quiet -c SHA256SUMS"

say 'put-back C: the old gateway does not answer either (expect exit 5 and STOP)'
sudo touch /run/ci-fault-always
rc=$(run_pb putback-fails)
check putback-fails-rc 'exit 5 (needs a look)' test "$rc" = 5
check putback-fails-outcome 'RESULT says FAILED: neither the new nor the old gateway answers' \
  grep -q '^outcome  FAILED: the new gateway did not answer and the old one does not answer either; backup /var/backups/woow-piweb-retire/' "$RES/run-putback-fails.txt"
check putback-fails-next 'RESULT next line tells the owner to STOP and paste it back' \
  grep -q '^next     STOP: do not run anything else and do not paste the block again; paste this block back now$' "$RES/run-putback-fails.txt"
check putback-fails-rc-line 'RESULT rc line 5' grep -q '^rc       5$' "$RES/run-putback-fails.txt"
check putback-fails-changed 'RESULT changed line: put back, but the public gateway does not answer' \
  grep -q '^changed  the switch files were put back from the backup, but the public gateway does not answer$' "$RES/run-putback-fails.txt"
check putback-fails-public-line 'RESULT public line shows the old gateway not answering (000)' \
  grep -q "^public   woowtech-piweb-gateway-public.service active/enabled, gateway ${LEGACY_GATEWAY_SHA:0:12}, answers 000" "$RES/run-putback-fails.txt"
check putback-fails-refused 'public listener really refuses (curl exit 7)' refused http://127.0.0.1:19095/
verify_put_back putback-fails "$RES/run-putback-fails.txt" 3

say 'recovery as the lead would do it: the cause goes away, restart the public unit'
sudo rm -f /run/ci-fault-always
sudo systemctl restart woowtech-piweb-gateway-public.service
sleep 2
check recovery-front 'front /pi-web/ answers 401 again (old program)' test "$(code "${FRONT_HDR[@]}" "$FRONT_URL")" = 401
legacy_ids >"$RES/legacy-recovery.txt"
check recovery-legacy-same 'LAN and VPN units still untouched after the recovery' cmp -s "$RES/legacy-pre-run.txt" "$RES/legacy-recovery.txt"

say 'last run: fixture removed, the switch must finish (DONE)'
sudo rm -f /etc/systemd/system/woowtech-piweb-gateway-public.service.d/90-ci-fault.conf
sudo rmdir /etc/systemd/system/woowtech-piweb-gateway-public.service.d
sudo systemctl daemon-reload
sudo /usr/local/sbin/ci-gateway-fault none >/dev/null
check final-no-rule 'no reject rule before the last run' bash -c '! sudo iptables -w -C INPUT -p tcp -d 127.0.0.1 --dport 19095 -j REJECT --reject-with tcp-reset 2>/dev/null'
rc=$(paste_block switch "$RES/run-final.txt")
cat "$RES/run-final.txt"
check final-rc 'exit 0' test "$rc" = 0
check final-outcome 'RESULT says DONE' grep -q '^outcome  DONE$' "$RES/run-final.txt"
check final-next 'RESULT says nothing else to do' grep -q '^next     nothing else to do' "$RES/run-final.txt"
check final-gateway-new 'gateway program is the upstream one' \
  test "$(sudo sha256sum "$GW" | cut -d' ' -f1)" = "$NEW_GATEWAY_SHA"
for u in woowtech-piweb-gateway woowtech-piweb-gateway-vpn; do
  check "final-$u" "$u inactive/disabled" test "$(systemctl is-active $u)/$(systemctl is-enabled $u)" = inactive/disabled
done
check final-lan-refused 'LAN entrance closed (curl exit 7)' refused "http://$LAN:19094/"
check final-vpn-refused 'VPN entrance closed (curl exit 7)' refused "http://$VPN:19094/"
curl -s --max-time 5 --noproxy '*' "${FRONT_HDR[@]}" -H "$COOKIE_HDR" "$FRONT_URL" >"$WORK/pi-page-final.html"
check final-front-auth 'front /pi-web/ serves Pi with a session (new program)' grep -q 'pi stand-in' "$WORK/pi-page-final.html"
check final-backups 'four backup directories (two put-backs, the failed put-back, the last run), all verify' \
  sudo bash -c 'n=0; for d in /var/backups/woow-piweb-retire/*/; do (cd "$d" && sha256sum --quiet -c SHA256SUMS) || exit 1; n=$((n + 1)); done; test "$n" = 4'
rc=$(paste_block switch "$RES/run-final-2.txt")
tail -n 14 "$RES/run-final-2.txt"
check final-rerun 'a further run says ALREADY DONE (exit 0)' \
  bash -c "test '$rc' = 0 && grep -q '^outcome  ALREADY DONE' '$RES/run-final-2.txt'"
