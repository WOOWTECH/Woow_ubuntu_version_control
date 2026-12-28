#!/usr/bin/env bash
# Shared helpers for the golden-image VM end-to-end harness.
#
# CI only: these scripts run on a throwaway GitHub-hosted runner (see
# .github/workflows/golden-image-vm-e2e.yml). They boot the build machine and the
# flashed device as QEMU/KVM virtual machines; nothing here runs on a real device.
# Every credential they create (SSH key, password) is generated inside the job.
#
# Folders (set by runner-setup.sh):
#   WORK2  build VM files: cloud image, seed, build disk, its raw copy, the verify work folder
#   WORK   the captured image and the device disks (on another file system, so capture.py
#          finds the free space it asks for next to the image)
#   RESULTS  logs, JSON results and checksums that the job uploads (never disk images)
# shellcheck shell=bash
# The variables below are used by the scripts that source this file.
# shellcheck disable=SC2034

HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$HARNESS_DIR/../../.." && pwd)"
: "${WORK:?WORK must name the large work folder (set by runner-setup.sh)}"
: "${WORK2:?WORK2 must name the second work folder (set by runner-setup.sh)}"
: "${RESULTS:?RESULTS must name the results folder (set by runner-setup.sh)}"
BUILD_DIR="$WORK2/build"
VMSTATE="$WORK2/vm"
GOLDEN_DIR="$WORK/golden"
GOLDEN_IMAGE="$GOLDEN_DIR/woow-golden-ci.img.zst"
DEVICE_FS="$WORK/device.btrfs"
DEVICE_DIR="$WORK/device"
mkdir -p "$RESULTS/logs" "$BUILD_DIR" "$VMSTATE"

# Addresses come from documentation ranges (RFC 5737), so no real network appears in logs.
BUILD_NET=198.51.100.0/24
BUILD_GUEST=198.51.100.15
DEVICE_NET=192.0.2.0/24
BUILD_SSH_PORT=2222
DEVICE_SSH_PROBE_PORT=2223
BUILD_MAC=52:54:00:b1:00:01
DEVICE_MAC=52:54:00:d0:00:01
BUILD_SERIAL=WOOWBUILD0001
DEVICE_SERIAL=WOOWDEVICE0001
VM_CPUS="${VM_CPUS:-4}"
VM_MEM="${VM_MEM:-10240}"
SERVICE_USER=woow
OVMF_CODE=/usr/share/OVMF/OVMF_CODE_4M.fd
OVMF_VARS=/usr/share/OVMF/OVMF_VARS_4M.fd
SSH_DIR="$BUILD_DIR/ci-ssh"
SSH_KEY="$SSH_DIR/id_ed25519"
KNOWN_HOSTS="$SSH_DIR/known_hosts"
SSH_OPTS=(-i "$SSH_KEY" -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ServerAliveInterval=15 -o ServerAliveCountMax=8 -o ConnectTimeout=10 -o BatchMode=yes
          -o LogLevel=ERROR -o IdentitiesOnly=yes)
BUILD_REPO="/home/$SERVICE_USER/Woow_ubuntu_version_control"

log() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { printf '::error::%s\n' "$*"; exit 1; }
group() { printf '::group::%s\n' "$*"; }
endgroup() { printf '::endgroup::\n'; }

# record <file> <key> <json-value>: add one fact to a JSON file in RESULTS
record() {
  python3 -I - "$RESULTS/$1" "$2" "$3" <<'PY'
import json, sys
from pathlib import Path
path, key, value = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
data = json.loads(path.read_text()) if path.exists() else {}
try:
    data[key] = json.loads(value)
except ValueError:
    data[key] = value
path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
PY
}

# save_json <file> <exit-code> <stdout-file> [stderr-file]: keep a tool's JSON output with its exit code
save_json() {
  python3 -I - "$RESULTS/$1" "$2" "$3" "${4:-}" <<'PY'
import json, sys
from pathlib import Path
path, code, source, errors = Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
text = source.read_text(errors='replace') if source.exists() else ''
start = text.find('{')
try:
    data = json.loads(text[start:]) if start >= 0 else None
except ValueError:
    data = None
stderr = Path(errors).read_text(errors='replace')[-3000:] if errors and Path(errors).exists() else None
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps({'exit_code': code, 'output': data, 'stderr_tail': stderr,
                            'unparsed_tail': None if data is not None else text[-2000:]}, indent=2, sort_keys=True) + '\n')
PY
}

# json_get <file> <python-expression over d>: print one value of a JSON file in RESULTS
json_get() {
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(eval(sys.argv[2], {"d": d}))' "$RESULTS/$1" "$2"
}

vm_ssh() { ssh "${SSH_OPTS[@]}" -p "$BUILD_SSH_PORT" "$SERVICE_USER@127.0.0.1" "$@"; }
vm_put() { scp "${SSH_OPTS[@]}" -P "$BUILD_SSH_PORT" -q "$1" "$SERVICE_USER@127.0.0.1:$2"; }

# vm_boot_id: the build VM's current boot id, or nothing when it does not answer
vm_boot_id() { vm_ssh cat /proc/sys/kernel/random/boot_id 2>/dev/null || true; }

vm_running() { [ -f "$VMSTATE/$1.pid" ] && kill -0 "$(cat "$VMSTATE/$1.pid")" 2>/dev/null; }

# wait_ssh [seconds] [old-boot-id]: until the build VM answers on SSH (with a new boot id when given)
wait_ssh() {
  local deadline=$((SECONDS + ${1:-900})) old=${2:-} now
  while true; do
    now=$(vm_boot_id)
    if [ -n "$now" ] && [ "$now" != "$old" ]; then
      return 0
    fi
    if ((SECONDS > deadline)); then
      tail -n 80 "$RESULTS/logs/serial-build.log" 2>/dev/null || true
      die "the build VM did not answer on SSH in time"
    fi
    if ! vm_running build; then
      tail -n 80 "$RESULTS/logs/serial-build.log" 2>/dev/null || true
      die "the build VM stopped while waiting for SSH"
    fi
    sleep 5
  done
}

vm_reboot() {
  local old
  old=$(vm_boot_id)
  vm_ssh sudo systemctl reboot || true
  wait_ssh 900 "$old"
}

# wait_exit <vm-name> <seconds> <serial-log>: wait until the VM powered itself off; 1 on timeout (VM killed).
wait_exit() {
  local name=$1 deadline=$((SECONDS + $2)) serial=$3
  while vm_running "$name"; do
    if ((SECONDS > deadline)); then
      log "timeout: last serial console lines of $name"
      tail -n 120 "$serial" 2>/dev/null || true
      kill "$(cat "$VMSTATE/$name.pid")" 2>/dev/null || true
      sleep 5
      rm -f "$VMSTATE/$name.pid"
      return 1
    fi
    sleep 10
  done
  rm -f "$VMSTATE/$name.pid"
  return 0
}

# start_vm <name> <serial-log> <qemu device arguments...>
start_vm() {
  local name=$1 serial=$2
  shift 2
  [ -f "$VMSTATE/$name-vars.fd" ] || cp "$OVMF_VARS" "$VMSTATE/$name-vars.fd"
  qemu-system-x86_64 -name "$name" -machine q35,accel=kvm -cpu host -smp "$VM_CPUS" -m "$VM_MEM" \
    -drive "if=pflash,format=raw,unit=0,readonly=on,file=$OVMF_CODE" \
    -drive "if=pflash,format=raw,unit=1,file=$VMSTATE/$name-vars.fd" \
    -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0 \
    -display none -serial "file:$serial" -pidfile "$VMSTATE/$name.pid" -daemonize "$@"
}

# vm_helper <file>: copy a guest helper into the build VM (folder ci/ in the service account's home)
vm_helper() {
  vm_ssh "mkdir -p ci"
  vm_put "$HARNESS_DIR/guest/$1" "ci/$1"
}

# free_gib <folder>: free space in GiB (integer)
free_gib() { df --output=avail -B1G "$1" | tail -n 1 | tr -d ' '; }

# loop_attach <file> [losetup options...]: attach with partitions, print the loop device
loop_attach() {
  local file=$1 dev
  shift
  dev=$(sudo losetup -f --show -P "$@" "$file")
  sudo udevadm settle
  printf '%s\n' "$dev"
}
