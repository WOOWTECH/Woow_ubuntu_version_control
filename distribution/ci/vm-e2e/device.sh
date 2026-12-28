#!/usr/bin/env bash
# CI only: flash the captured image to a new, larger raw disk and boot it as a device VM.
#
#   E1  flash refuses a --confirm-erase that names another disk; nothing is written
#   VM-CI-SCOPE-MARKED  flash refuses the CI-scoped image without --ci-throwaway-vm; nothing is written
#   E2  capture.py flash (real tool, read-back) to a loop device over a new raw file
#   CI copy of the flashed disk (btrfs reflink) + the CI-only check unit + two CI-only stand-ins
#       for account-gated units (F12); the flashed disk and the captured image are never changed
#   boot 1 (UEFI, new MAC, new disk serial, NVMe like an N100): first boot runs while a CI-only unit starts an
#       unattended-upgrades run (F17: the image holds it until first boot is over), the check unit
#       writes its report to a small results disk and powers off; meanwhile the job's throwaway
#       SSH key is tried against the device (must never get in)
#   boot 2: first boot must not run again
#   F14 capture refuses the started disk; the image sha256 is unchanged at the end
# Tool output goes to files of the runner user on purpose (sudo runs only the tool).
# shellcheck disable=SC2024
set -euo pipefail
# shellcheck source=distribution/ci/vm-e2e/common.sh
. "$(dirname "$0")/common.sh"

tools="$REPO_DIR/distribution/image"
DEVICE_DISK_GIB="${DEVICE_DISK_GIB:-200}"
SERIAL_LOG="$RESULTS/logs/serial-device-boot1.log"  # one file per boot: set again by run_boot
results_disk="$WORK2/ci-results.raw"
ci_root="$WORK2/ci-root"

group 'Device disk: a new raw disk of a different size (sparse file on a compressed btrfs) on a loop device'
truncate -s 150G "$DEVICE_FS"
mkfs.btrfs -q -f "$DEVICE_FS"
mkdir -p "$DEVICE_DIR"
sudo mount -o loop,compress-force=zstd:1 "$DEVICE_FS" "$DEVICE_DIR"
sudo chown "$(id -u):$(id -g)" "$DEVICE_DIR"
truncate -s "${DEVICE_DISK_GIB}G" "$DEVICE_DIR/device.raw"
dev=$(loop_attach "$DEVICE_DIR/device.raw")
raw_bytes=$(json_get image-manifest.json 'd["raw_bytes"]')
record harness.json device_disk_bytes "$(stat -c %s "$DEVICE_DIR/device.raw")"
record harness.json image_raw_bytes "$raw_bytes"
echo "device disk $dev: ${DEVICE_DISK_GIB} GiB; image raw size $raw_bytes bytes"
endgroup

group 'E1 flash refuses a --confirm-erase naming another disk (negative test)'
number=${dev#/dev/loop}
other="/dev/loop$((number + 1))"
code=0
# --ci-throwaway-vm: this image is CI-scoped; the refusal tested here is the confirmation's
sudo python3 -I "$tools/capture.py" flash --image "$GOLDEN_IMAGE" --device "$dev" --confirm-erase "$other" \
  --ci-throwaway-vm > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json negative-e1.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
cat "$WORK2/err.txt"
written=$(stat -c %b "$DEVICE_DIR/device.raw")
sudo cmp -s -n $((64 * 1024 * 1024)) "$dev" /dev/zero && zero=true || zero=false
record negative-e1.json nothing_written "{\"allocated_blocks\": $written, \"first_64_mib_zero\": $zero}"
endgroup

group 'VM-CI-SCOPE-MARKED flash refuses the CI-scoped image without --ci-throwaway-vm (negative test)'
code=0
sudo python3 -I "$tools/capture.py" flash --image "$GOLDEN_IMAGE" --device "$dev" --confirm-erase "$dev" \
  > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json negative-flash-ci-scope.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
cat "$WORK2/err.txt"
written=$(stat -c %b "$DEVICE_DIR/device.raw")
sudo cmp -s -n $((64 * 1024 * 1024)) "$dev" /dev/zero && zero=true || zero=false
record negative-flash-ci-scope.json nothing_written "{\"allocated_blocks\": $written, \"first_64_mib_zero\": $zero}"
endgroup

group 'E2 capture.py flash with read-back'
code=0
start=$SECONDS
sudo python3 -I "$tools/capture.py" flash --image "$GOLDEN_IMAGE" --device "$dev" --confirm-erase "$dev" \
  --ci-throwaway-vm > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json flash.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
record harness.json flash_seconds "$((SECONDS - start))"
cat "$WORK2/out.txt"
tail -n 5 "$WORK2/err.txt"
sudo losetup -d "$dev"
[ "$code" = 0 ] || die "flash failed"
sudo btrfs filesystem du -s "$DEVICE_DIR" || true
df -h "$WORK"
endgroup

group 'CI copy of the flashed disk with the CI-only check unit and the account-gate stand-ins'
cp --reflink=always "$DEVICE_DIR/device.raw" "$DEVICE_DIR/device-ci.raw"
ci=$(loop_attach "$DEVICE_DIR/device-ci.raw")
part=$(lsblk -lnpo NAME,FSTYPE "$ci" | awk '$2 == "ext4" {print $1; exit}')
[ -n "$part" ] || die "no ext4 partition on the flashed disk"
sudo mkdir -p "$ci_root"
sudo mount "$part" "$ci_root"
sudo install -D -m 0755 "$HARNESS_DIR/guest/woow-ci-facts.py" "$ci_root/usr/local/lib/woow-ci/woow-ci-facts.py"
sudo install -m 0644 "$HARNESS_DIR/guest/woow-ci-device-check.service" "$ci_root/etc/systemd/system/woow-ci-device-check.service"
sudo mkdir -p "$ci_root/etc/systemd/system/multi-user.target.wants"
sudo ln -sfn ../woow-ci-device-check.service "$ci_root/etc/systemd/system/multi-user.target.wants/woow-ci-device-check.service"
# F17: boot 1 starts an unattended-upgrades run while first boot runs (the image must hold it until first boot is over)
sudo install -m 0644 "$HARNESS_DIR/guest/woow-ci-force-upgrade.service" "$ci_root/etc/systemd/system/woow-ci-force-upgrade.service"
sudo ln -sfn ../woow-ci-force-upgrade.service "$ci_root/etc/systemd/system/multi-user.target.wants/woow-ci-force-upgrade.service"
for dropin in apt-daily.service.d apt-daily-upgrade.service.d; do
  sudo ls -1 "$ci_root/etc/systemd/system/$dropin" || echo "::warning::no upgrade hold drop-in folder /etc/systemd/system/$dropin in the image"
done
# F12: two CI-only stand-ins carry the names of gated units whose packages no scope installs
# (woow-pi-vpn-proxy: user unit, a device's VPN Pi entrance; cockpit-apporo-pi-public: system unit, a public
# Apporo route). Stage 2 installs headscale-ngrok and apporo-cockpit-tunnel for real (account-gated build
# components), so neither name may carry a stand-in: a Quadlet unit would hide it anyway.
# They live in the local vendor unit folders; the system unit is enabled like a package would enable it,
# the user unit for the service account only (its own default.target.wants, as systemctl --user enable
# makes it, owned by the account), so no other user manager starts it. The gate drop-ins that seal.py
# wrote into the image apply to them unchanged.
sudo install -D -m 0644 "$HARNESS_DIR/guest/woow-ci-gate-stand-in.user.service" \
  "$ci_root/usr/local/lib/systemd/user/woow-pi-vpn-proxy.service"
sudo install -D -m 0644 "$HARNESS_DIR/guest/woow-ci-gate-stand-in.system.service" \
  "$ci_root/usr/local/lib/systemd/system/cockpit-apporo-pi-public.service"
user_units="$ci_root/home/$SERVICE_USER/.config/systemd/user"
owner=$(sudo stat -c '%u:%g' "$ci_root/home/$SERVICE_USER")
# the service account's home is private to it: every test inside it runs with sudo
sudo test -d "$user_units" || die "no user unit folder ~/.config/systemd/user of $SERVICE_USER in the image"
sudo test -d "$user_units/default.target.wants" || sudo install -d -o "${owner%:*}" -g "${owner#*:}" -m 0755 "$user_units/default.target.wants"
sudo ln -sfn /usr/local/lib/systemd/user/woow-pi-vpn-proxy.service "$user_units/default.target.wants/woow-pi-vpn-proxy.service"
sudo chown -h "$owner" "$user_units/default.target.wants/woow-pi-vpn-proxy.service"
sudo ln -sfn /usr/local/lib/systemd/system/cockpit-apporo-pi-public.service \
  "$ci_root/etc/systemd/system/multi-user.target.wants/cockpit-apporo-pi-public.service"
for dropin in "home/$SERVICE_USER/.config/systemd/user/woow-pi-vpn-proxy.service.d" \
              etc/systemd/system/cockpit-apporo-pi-public.service.d; do
  sudo ls -1 "$ci_root/$dropin" || echo "::warning::no gate drop-in folder /$dropin in the image"
done
sudo umount "$ci_root"
sudo losetup -d "$ci"
record harness.json ci_hook '{"added_to": "CI copy of the flashed disk only", "files": ["/usr/local/lib/woow-ci/woow-ci-facts.py", "/etc/systemd/system/woow-ci-device-check.service", "/etc/systemd/system/multi-user.target.wants/woow-ci-device-check.service", "/etc/systemd/system/woow-ci-force-upgrade.service", "/etc/systemd/system/multi-user.target.wants/woow-ci-force-upgrade.service", "/usr/local/lib/systemd/user/woow-pi-vpn-proxy.service", "~/.config/systemd/user/default.target.wants/woow-pi-vpn-proxy.service (service account only)", "/usr/local/lib/systemd/system/cockpit-apporo-pi-public.service", "/etc/systemd/system/multi-user.target.wants/cockpit-apporo-pi-public.service"], "gate_stand_ins": {"woow-pi-vpn-proxy.service": "user", "cockpit-apporo-pi-public.service": "system"}}'
truncate -s 512M "$results_disk"
mkfs.ext4 -q -L WOOWCIRES "$results_disk"
endgroup

boot_device() {
  start_vm device "$SERIAL_LOG" \
    -drive "file=$DEVICE_DIR/device-ci.raw,if=none,id=disk0,format=raw" \
    -device "nvme,drive=disk0,serial=$DEVICE_SERIAL,bootindex=1" \
    -drive "file=$results_disk,if=none,id=res,format=raw" \
    -device virtio-blk-pci,drive=res,serial=ciresults \
    -netdev "user,id=n0,net=$DEVICE_NET,hostfwd=tcp:127.0.0.1:$DEVICE_SSH_PROBE_PORT-:22" \
    -device "virtio-net-pci,netdev=n0,mac=$DEVICE_MAC"
}

# ssh_probe <file>: try the job's throwaway key against the device; append the outcome
ssh_probe() {
  local code=0 message
  message=$(ssh -i "$SSH_KEY" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes \
    -o ConnectTimeout=8 -o IdentitiesOnly=yes -p "$DEVICE_SSH_PROBE_PORT" "$SERVICE_USER@127.0.0.1" true 2>&1) || code=$?
  printf '%s\t%s\t%s\n' "$((SECONDS - boot_started))" "$code" "$(printf '%s' "$message" | tr '\n\t' '  ' | cut -c1-160)" >> "$1"
}

# run_boot <n> <seconds>
run_boot() {
  local n=$1 budget=$2 probes="$RESULTS/ssh-probes-boot$1.tsv" next_probe=0
  : > "$probes"
  SERIAL_LOG="$RESULTS/logs/serial-device-boot$n.log"
  boot_started=$SECONDS
  log "device boot $n"
  boot_device
  while vm_running device; do
    if ((SECONDS - boot_started > budget)); then
      break
    fi
    if ((SECONDS >= next_probe)); then
      ssh_probe "$probes"
      next_probe=$((SECONDS + 60))
    fi
    sleep 10
  done
  if ! wait_exit device 5 "$SERIAL_LOG"; then
    record harness.json "boot${n}_timed_out" true
    log "boot $n did not finish within $budget seconds"
    return 1
  fi
  record harness.json "boot${n}_seconds" "$((SECONDS - boot_started))"
  return 0
}

collect_results() {
  local loop
  sudo mkdir -p "$WORK2/ci-results"
  # A writable loop device, mounted read-only: after a boot that was stopped at its time limit the
  # results file system needs its journal replayed, which a read-only device refuses.
  loop=$(sudo losetup -f --show "$results_disk")
  if sudo mount -o ro "$loop" "$WORK2/ci-results"; then
    mkdir -p "$RESULTS/device"
    sudo cp -r "$WORK2/ci-results/." "$RESULTS/device/"
    sudo umount "$WORK2/ci-results"
    sudo chown -R "$(id -u):$(id -g)" "$RESULTS/device"
    rm -rf "$RESULTS/device/lost+found"
    find "$RESULTS/device" -type f | sort
  else
    record harness.json results_disk_unreadable true
    echo "::warning::the results disk could not be mounted"
  fi
  sudo losetup -d "$loop"
}

offline_journal() {
  log 'reading the device journal from its disk (secrets masked)'
  # writable loop device of the CI copy, mounted read-only: the journal of the stopped boot is replayed
  ci=$(loop_attach "$DEVICE_DIR/device-ci.raw")
  part=$(lsblk -lnpo NAME,FSTYPE "$ci" | awk '$2 == "ext4" {print $1; exit}')
  sudo mount -o ro "$part" "$ci_root"
  sudo python3 -I "$HARNESS_DIR/guest/woow-ci-facts.py" offline-journal --root "$ci_root" > "$WORK2/journal.txt" 2>&1 || true
  grep '^::add-mask::' "$WORK2/journal.txt" || true
  grep -v '^::add-mask::' "$WORK2/journal.txt" > "$RESULTS/logs/device-offline-journal.txt" || true
  tail -n 150 "$RESULTS/logs/device-offline-journal.txt"
  sudo umount "$ci_root"
  sudo losetup -d "$ci"
}

group 'Boot 1: first boot of the flashed device (results disk + throwaway-key probes)'
boot1=ok
boot1_budget=3600
[ "${VME2E_STAGE:-1}" = 2 ] && boot1_budget=7200  # stage 2: first boot installs three packages; smoke tests
run_boot 1 "$boot1_budget" || boot1=timeout
collect_results
cat "$RESULTS/device/boot1/progress.txt" 2>/dev/null || true
cut -f 2,3 "$RESULTS/ssh-probes-boot1.tsv" | sort | uniq -c
endgroup
if [ "$boot1" != ok ] || [ ! -f "$RESULTS/device/boot1/device.json" ]; then
  offline_journal
fi

group 'Boot 2: first boot must not run again'
boot2=ok
run_boot 2 3000 || boot2=timeout
collect_results
cat "$RESULTS/device/boot2/progress.txt" 2>/dev/null || true
endgroup
if [ "$boot2" != ok ]; then
  offline_journal
fi

group 'F14 capture refuses the started device disk (dry run and real; negative test)'
ci=$(loop_attach "$DEVICE_DIR/device-ci.raw" -r)
for mode in dry real; do
  extra=()
  [ "$mode" = dry ] && extra=(--dry-run)
  code=0
  sudo python3 -I "$tools/capture.py" capture --device "$ci" --output "$GOLDEN_DIR/f14-must-not-exist.img.zst" \
    --min-output-free-gib 0 "${extra[@]}" > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
  save_json "negative-f14-$mode.json" "$code" "$WORK2/out.txt" "$WORK2/err.txt"
  if [ -e "$GOLDEN_DIR/f14-must-not-exist.img.zst" ]; then
    record "negative-f14-$mode.json" output_written true
  else
    record "negative-f14-$mode.json" output_written false
  fi
  echo "F14 $mode: exit $code"
  cat "$WORK2/err.txt"
done
sudo losetup -d "$ci"
endgroup

group 'The captured image is unchanged'
after=$(sha256sum "$GOLDEN_IMAGE" | cut -d ' ' -f 1)
record harness.json image_sha256_at_end "\"$after\""
before=$(cat "$VMSTATE/image.sha256")
manifest_sha=$(json_get image-manifest.json 'd["compressed_sha256"]')
if [ "$after" = "$before" ] && [ "$after" = "$manifest_sha" ]; then
  record harness.json image_unchanged true
  echo "image sha256 unchanged: $after"
else
  record harness.json image_unchanged false
  echo "::error::the image changed: capture $before, end $after, manifest $manifest_sha"
fi
endgroup
