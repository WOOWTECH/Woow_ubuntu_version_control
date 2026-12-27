#!/usr/bin/env bash
# CI only: the golden-image build machine as a QEMU/KVM virtual machine on the runner.
#
#   build-vm.sh create    throwaway SSH key and password, cloud-init seed, UEFI boot of the cloud image
#   build-vm.sh prepare   make it look like a fresh Ubuntu 24.04 Desktop install (one ext4 root, desktop, NetworkManager)
#   build-vm.sh build     the real tools of this commit: preflight, build.py (CI scope), checks before sealing
#   build-vm.sh seal      seal.py dry run, then seal.py --poweroff, wait until the VM is off
#
# The build access (the job's SSH key, the job's password and the temporary sudo rule)
# exists only for the build: seal removes it, and capture.sh and device.sh check that.
set -euo pipefail
# shellcheck source=distribution/ci/vm-e2e/common.sh
. "$(dirname "$0")/common.sh"

phase=${1:?usage: build-vm.sh create|prepare|build|seal}
SERIAL_LOG="$RESULTS/logs/serial-build.log"
BUILD_DISK_GIB="${BUILD_DISK_GIB:-180}"
VME2E_STAGE="${VME2E_STAGE:-1}"
case "$VME2E_STAGE" in
  1) CI_SCOPE=stage1 ;;
  2) CI_SCOPE=stage2 ;;
  *) die "unknown VME2E_STAGE $VME2E_STAGE" ;;
esac
BUILD_ARGS=(--address "$BUILD_GUEST" --brand woowtech --temporary-sudo --ci-scope "$CI_SCOPE" --ci-throwaway-vm)

boot_build_vm() {
  start_vm build "$SERIAL_LOG" \
    -drive "file=$BUILD_DIR/build.raw,if=none,id=disk0,format=raw,discard=unmap,detect-zeroes=unmap" \
    -device "virtio-blk-pci,drive=disk0,serial=$BUILD_SERIAL,bootindex=1" \
    -drive "file=$BUILD_DIR/seed.img,if=none,id=seed,format=raw,readonly=on" \
    -device virtio-blk-pci,drive=seed \
    -netdev "user,id=n0,net=$BUILD_NET,dhcpstart=$BUILD_GUEST,hostfwd=tcp:127.0.0.1:$BUILD_SSH_PORT-:22" \
    -device "virtio-net-pci,netdev=n0,mac=$BUILD_MAC"
}

create() {
  group 'Throwaway build access (generated in this job)'
  mkdir -p "$SSH_DIR"
  chmod 700 "$SSH_DIR"
  rm -f "$SSH_KEY" "$SSH_KEY.pub" "$KNOWN_HOSTS"
  ssh-keygen -q -t ed25519 -N '' -C vme2e-throwaway-build-key -f "$SSH_KEY"
  password=$(openssl rand -base64 24 | tr -d '\n/+=')
  echo "::add-mask::$password"
  hash=$(printf '%s\n' "$password" | openssl passwd -6 -stdin)
  pubkey=$(cat "$SSH_KEY.pub")
  python3 -I - "$SSH_KEY.pub" > "$RESULTS/throwaway-key.json" <<'PY'
import hashlib, json, sys
blob = open(sys.argv[1], 'rb').read().split()[1]
print(json.dumps({'throwaway_key_blob_sha256': hashlib.sha256(blob).hexdigest()}))
PY
  endgroup

  group 'cloud-init seed: service account woow with the throwaway key and password'
  umask 077
  cat > "$BUILD_DIR/meta-data" <<EOF
instance-id: woow-vme2e-build-${GITHUB_RUN_ID:-local}
local-hostname: woow-build
EOF
  # The service account like the desktop installer makes it (sudo group, password),
  # plus the job's SSH key. The NOPASSWD rule uses the exact name of build.py's
  # temporary rule (/etc/sudoers.d/woow-image-build), which seal.py removes.
  cat > "$BUILD_DIR/user-data" <<EOF
#cloud-config
users:
  - name: $SERVICE_USER
    gecos: WOOW service account
    groups: [adm, cdrom, sudo, dip, plugdev, users]
    shell: /bin/bash
    lock_passwd: false
    passwd: '$hash'
    ssh_authorized_keys:
      - $pubkey
ssh_pwauth: false
write_files:
  - path: /etc/sudoers.d/woow-image-build
    permissions: '0440'
    owner: root:root
    content: |
      $SERVICE_USER ALL=(ALL) NOPASSWD: ALL
growpart:
  mode: auto
  devices: ['/']
resize_rootfs: true
EOF
  cloud-localds "$BUILD_DIR/seed.img" "$BUILD_DIR/user-data" "$BUILD_DIR/meta-data"
  rm -f "$BUILD_DIR/user-data"
  umask 022
  endgroup

  group "Build disk: the cloud image as a sparse raw file grown to $BUILD_DISK_GIB GiB (preflight needs 150 GiB free)"
  qemu-img convert -O raw "$BUILD_DIR/cloud.img" "$BUILD_DIR/build.raw"
  qemu-img resize -q -f raw "$BUILD_DIR/build.raw" "${BUILD_DISK_GIB}G"
  qemu-img info -f raw "$BUILD_DIR/build.raw" | head -n 4
  record harness.json build_disk_gib "$BUILD_DISK_GIB"
  endgroup

  group 'Boot the build VM (UEFI, KVM)'
  boot_build_vm
  wait_ssh 900
  vm_ssh 'cloud-init status --wait >/dev/null 2>&1 || true; cloud-init status --long | head -n 5; uname -r; lsblk -o NAME,SIZE,FSTYPE,PARTTYPE,MOUNTPOINTS'
  endgroup
}

prepare() {
  vm_helper prepare-build-vm.sh
  group 'Disk layout of a desktop install: merge the cloud image /boot partition into the ext4 root'
  vm_ssh 'sudo bash ci/prepare-build-vm.sh layout'
  vm_reboot
  vm_ssh 'sudo bash ci/prepare-build-vm.sh check-layout' | tee "$RESULTS/build-layout.txt"
  endgroup
  group 'Ubuntu Desktop (ubuntu-desktop-minimal), NetworkManager as on a desktop install'
  vm_ssh 'sudo bash ci/prepare-build-vm.sh desktop'
  vm_reboot
  vm_ssh 'sudo bash ci/prepare-build-vm.sh check-desktop' | tee "$RESULTS/build-desktop.txt"
  endgroup
}

# run_saved <results-file> <command...>: run in the VM, keep stdout and the exit code as JSON
run_saved() {
  local file=$1 code=0
  shift
  vm_ssh "$@" > "$BUILD_DIR/out.txt" 2> "$BUILD_DIR/err.txt" || code=$?
  save_json "$file" "$code" "$BUILD_DIR/out.txt"
  tail -n 20 "$BUILD_DIR/err.txt" >&2 || true
  return "$code"
}

show_build_logs() {
  log 'build failed: last lines of the private build logs (throwaway VM; generated values are not printed by the steps)'
  # shellcheck disable=SC2016  # expanded by the shell inside the VM
  vm_ssh 'for f in $(ls -1t ~/.local/state/woow-image/build/logs/*.log 2>/dev/null | head -n 2); do echo "== $f"; tail -n 60 "$f"; done;
          for f in $(ls -1t ~/.local/state/woow-release/*/*.log 2>/dev/null | head -n 2); do echo "== $f"; tail -n 60 "$f"; done' || true
}

build() {
  group 'Reviewed commit: clone this commit inside the build VM'
  vm_ssh "rm -rf '$BUILD_REPO' && git clone -q https://github.com/${GITHUB_REPOSITORY:-WOOWTECH/Woow_ubuntu_version_control}.git '$BUILD_REPO' && git -C '$BUILD_REPO' checkout -q --detach '${GITHUB_SHA:?}' && git -C '$BUILD_REPO' log -1 --format=%H && git -C '$BUILD_REPO' status --porcelain | wc -l"
  endgroup

  group 'Pause automatic apt runs for this boot only (runtime stop, nothing disabled)'
  # shellcheck disable=SC2016  # expanded by the shell inside the VM
  vm_ssh 'sudo systemctl stop apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service unattended-upgrades.service packagekit.service 2>/dev/null || true
          for i in $(seq 1 60); do if ! sudo fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock >/dev/null 2>&1; then break; fi; sleep 5; done; echo apt idle'
  endgroup

  group 'A5 preflight (real tool, default thresholds)'
  run_saved preflight.json "cd '$BUILD_REPO' && python3 distribution/image/preflight.py --json" || true
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); o=d["output"] or {}; print("preflight exit", d["exit_code"], "passed", o.get("passed")); [print(" ", "ok  " if c["ok"] else "FAIL", c["name"], "-", c["detail"]) for c in o.get("checks", [])]' "$RESULTS/preflight.json"
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d["exit_code"] == 0 else 1)' "$RESULTS/preflight.json" \
    || die 'preflight refused the build VM'
  endgroup

  group 'B1 build.py --dry-run (CI scope, refused without --ci-throwaway-vm)'
  code=0
  vm_ssh "cd '$BUILD_REPO' && python3 distribution/image/build.py --dry-run --address '$BUILD_GUEST' --brand woowtech --ci-scope '$CI_SCOPE'" > "$BUILD_DIR/out.txt" 2>&1 || code=$?
  record build-checks.json ci_scope_without_flag "{\"exit_code\": $code, \"refused\": $(grep -q 'REFUSED' "$BUILD_DIR/out.txt" && echo true || echo false)}"
  [ "$code" = 2 ] || die "build.py accepted --ci-scope without --ci-throwaway-vm (exit $code)"
  run_saved build-dry-run.json "cd '$BUILD_REPO' && python3 distribution/image/build.py --dry-run ${BUILD_ARGS[*]}" || die 'build.py --dry-run failed'
  endgroup

  group 'B2 build part 1: preflight, mark, desktop extras, purge, Node.js 20 (vendor), platform, sources'
  # vendor-nodejs before release-platform (plan order), which then leaves Ubuntu's nodejs and npm out
  if ! vm_ssh "cd '$BUILD_REPO' && python3 distribution/image/build.py ${BUILD_ARGS[*]} --only preflight --only mark-build-machine --only desktop-extras --only purge-unneeded-packages --only vendor-nodejs --only release-platform --only release-sources"; then
    show_build_logs
    die 'build part 1 failed'
  fi
  endgroup

  group 'Stage 1 image: the public Cockpit PWA image, pulled by the digest the lock records'
  vm_helper load-public-images.py
  run_saved load-images.json "python3 -I ci/load-public-images.py --repo '$BUILD_REPO' woow-cockpit-pwa" || die 'loading the public image failed'
  cat "$RESULTS/load-images.json"
  endgroup

  group 'B2 build part 2: native Pi Agent, Cockpit, canary, first-boot tools, build record'
  if ! vm_ssh "cd '$BUILD_REPO' && python3 distribution/image/build.py ${BUILD_ARGS[*]}" | tee "$RESULTS/logs/build-part2.txt"; then
    show_build_logs
    die 'build part 2 failed'
  fi
  vm_ssh 'cat ~/.local/state/woow-image/build/record.json' > "$RESULTS/build-record.json"
  endgroup

  group 'Checks before sealing (B5 to B9, F11) and the build facts (hashes only)'
  vm_helper woow-ci-facts.py
  vm_ssh 'sudo python3 -I ci/woow-ci-facts.py facts' > "$RESULTS/build-facts.json"
  vm_ssh 'sudo python3 -I ci/woow-ci-facts.py build-checks' > "$RESULTS/build-checks-vm.json"
  cat "$RESULTS/build-checks-vm.json"
  endgroup
}

seal() {
  group 'Return freed blocks of the build disk to the runner (fstrim, as the weekly fstrim.timer does)'
  vm_ssh 'sudo fstrim -v /' || true
  ls -ls --block-size=M "$BUILD_DIR/build.raw"
  endgroup

  group 'C2 seal.py --dry-run'
  run_saved seal-dry-run.json "cd '$BUILD_REPO' && sudo python3 distribution/image/seal.py --dry-run" || die 'seal dry run failed'
  python3 -I -c 'import json,sys; o=json.load(open(sys.argv[1]))["output"]; print("mode", o.get("mode"), "warnings", o.get("warnings")); print("actions:", ", ".join(sorted(o.get("actions", {}))))' "$RESULTS/seal-dry-run.json"
  endgroup

  group 'C3 seal.py --yes-seal-this-build-machine --poweroff (the last step over SSH)'
  code=0
  # -u: the report reaches this side before the power-off ends the SSH session
  vm_ssh "cd '$BUILD_REPO' && sudo python3 -u distribution/image/seal.py --yes-seal-this-build-machine --poweroff" > "$BUILD_DIR/out.txt" 2> "$BUILD_DIR/err.txt" || code=$?
  save_json seal.json "$code" "$BUILD_DIR/out.txt"
  tail -n 5 "$BUILD_DIR/err.txt" || true
  python3 -I -c 'import json,sys; o=json.load(open(sys.argv[1]))["output"] or {}; print(json.dumps({k: o.get(k) for k in ("mode", "warnings", "canary_recorded", "ssh", "kept")}, indent=1))' "$RESULTS/seal.json"
  if ! wait_exit build 900 "$SERIAL_LOG"; then
    die 'the build VM did not power off after seal'
  fi
  python3 -I -c 'import json,sys; o=json.load(open(sys.argv[1]))["output"] or {}; sys.exit(0 if o.get("mode") == "build-machine" else 1)' "$RESULTS/seal.json" \
    || die 'seal did not report mode build-machine'
  endgroup
}

case "$phase" in
  create) create ;;
  prepare) prepare ;;
  build) build ;;
  seal) seal ;;
  *) die "unknown phase $phase" ;;
esac
