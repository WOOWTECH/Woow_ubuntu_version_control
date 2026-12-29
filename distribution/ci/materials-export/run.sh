#!/usr/bin/env bash
# Real run of export-materials.py streaming modes on a throwaway GitHub-hosted Ubuntu 24.04 runner.
# Usage: run.sh <results-dir>
# A small source filesystem (loop device) holds the Podman storage with public stand-in images pinned
# by digest and is filled until it cannot stage the exported set. The set is streamed to a second
# filesystem (--target-dir) and to a second local user over ssh (--ssh-target); the installer's own
# import step accepts both; the source filesystem does not grow; the refusal paths change nothing.
# Writes logs and result.json only. Needs sudo (runner only).
set -Eeuo pipefail
OUT=$1
mkdir -p "$OUT"
DIST=$(cd "$(dirname "$0")/../.." && pwd)
EXPORT="$DIST/installer/export-materials.py"
# Every export runs with TMPDIR on the source filesystem, as on the reference machine where /var/tmp and the
# Podman storage share one disk: if the exporter stopped redirecting podman's spool, the peak checks fail.
EXP=(env TMPDIR=/mnt/src/tmp python3 "$EXPORT")
WORK=$RUNNER_TEMP/materials-export
ME=$(id -un)
mkdir -p "$WORK"
exec > >(tee "$OUT/run.log") 2>&1
trap 'echo "FAILED at line $LINENO: $BASH_COMMAND"' ERR
trap 'sleep 1' EXIT

IMAGES=(
  docker.io/library/alpine@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc
  docker.io/library/busybox@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
  docker.io/library/debian@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c
  docker.io/library/python@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
  docker.io/library/node@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e
)

step() { echo; echo "=== $* ($(date -u +%H:%M:%S))"; }
used() { python3 -c 'import os,sys; s=os.statvfs(sys.argv[1]); print((s.f_blocks-s.f_bfree)*s.f_frsize)' "$1"; }
avail() { python3 -c 'import os,sys; s=os.statvfs(sys.argv[1]); print(s.f_bavail*s.f_frsize)' "$1"; }
# Entries the runner cannot read (lost+found) are skipped; find's exit status is not the point here.
listing() { { find "$1" -printf '%P %s %T@\n' 2>/dev/null || true; } | sort; }
loopfs() { # name size-MiB mountpoint owner
  truncate -s "${2}M" "$WORK/$1.img"
  mkfs.ext4 -q -m 0 -F "$WORK/$1.img"
  sudo mkdir -p "$3"
  sudo mount -o loop "$WORK/$1.img" "$3"
  sudo chown "$4:" "$3"
}
declare -A R
expect_refusal() { # key target-path command...
  local key=$1 path=$2; shift 2
  local before_src before_t rc=0
  before_src=$(used /mnt/src); before_t=$(listing "$path")
  "$@" > "$OUT/$key.log" 2>&1 || rc=$?
  cat "$OUT/$key.log"
  if [ "$rc" -ne 0 ] && grep -q 'Refused' "$OUT/$key.log" && [ "$before_t" = "$(listing "$path")" ] \
     && [ $(( $(used /mnt/src) - before_src )) -le 65536 ]; then R[$key]=pass; else R[$key]="fail rc=$rc"; fi
  echo "$key: ${R[$key]}"
}
declare -A M
# Peak usage of the source filesystem while a command runs (sampled every 50 ms): temporary files count too.
peak_run() { # key command...
  local key=$1; shift
  local before; before=$(used /mnt/src)
  rm -f "$WORK/peak.stop" "$WORK/peak.txt"
  python3 - "$WORK/peak.txt" "$WORK/peak.stop" <<'PY' &
import os, sys, time
out, stop = sys.argv[1:]
def used():
    s = os.statvfs('/mnt/src')
    return (s.f_blocks - s.f_bfree) * s.f_frsize
top = used()
while not os.path.exists(stop):
    top = max(top, used())
    time.sleep(0.05)
open(out, 'w').write(str(max(top, used())))
PY
  local sampler=$! rc=0 t0; t0=$(date +%s)
  sleep 0.3
  "$@" || rc=$?
  touch "$WORK/peak.stop"; wait "$sampler"
  M[${key}_seconds]=$(( $(date +%s) - t0 ))
  M[${key}_source_peak_growth]=$(( $(cat "$WORK/peak.txt") - before ))
  M[${key}_source_end_growth]=$(( $(used /mnt/src) - before ))
  echo "$key: rc=$rc peak growth ${M[${key}_source_peak_growth]} end growth ${M[${key}_source_end_growth]} bytes"
  return "$rc"
}

step "Tools"
command -v zstd >/dev/null || { sudo apt-get update -qq; sudo apt-get install -y -qq zstd; }
podman --version
export PATH="$PATH:/usr/sbin:/sbin"

step "Filesystems: source 1200 MiB, target 1500 MiB, remote 1500 MiB (second user), tiny 24 MiB, spool 1000 MiB"
loopfs src 1200 /mnt/src "$ME"
loopfs dst 1500 /mnt/dst "$ME"
loopfs tiny 24 /mnt/tiny "$ME"
sudo useradd -m -s /bin/bash builder
loopfs remote 1500 /mnt/remote builder
sudo -u builder mkdir /mnt/remote/materials /mnt/remote/work
loopfs spool 1000 /mnt/spool "$ME"
df -h /mnt/src /mnt/dst /mnt/tiny /mnt/remote /mnt/spool

step "Rootless Podman storage on the source filesystem"
podman system reset -f >/dev/null 2>&1 || true
mkdir -p ~/.config/containers "$WORK/runroot"
cat > ~/.config/containers/storage.conf <<EOF
[storage]
driver = "overlay"
graphroot = "/mnt/src/storage"
runroot = "$WORK/runroot"
EOF
GRAPHROOT=$(podman info --format '{{.Store.GraphRoot}}')
echo "graphroot: $GRAPHROOT"
[ "$GRAPHROOT" = /mnt/src/storage ]
for ref in "${IMAGES[@]}"; do podman pull -q --arch amd64 "$ref"; done
podman images --digests

step "Stand-in lock (private_material: true for every image)"
python3 - "$WORK/lock.json" "${IMAGES[@]}" <<'PY'
import json, subprocess, sys
path, refs = sys.argv[1], sys.argv[2:]
DOCKER_ARCHIVE = {'busybox', 'debian'}
images = {}
for ref in refs:
    meta = json.loads(subprocess.check_output(['podman', 'image', 'inspect', ref]))[0]
    ident = meta['Id'].removeprefix('sha256:')
    name = ref.split('/')[-1].split('@')[0]
    fmt = 'docker-archive' if 'docker.distribution' in meta['ManifestType'] else 'oci-archive'
    if name in DOCKER_ARCHIVE:  # the lock's archive_format, as for 14 of the 21 real images
        fmt = 'docker-archive'
    images[ident] = {'id': 'sha256:' + ident, 'reference': ref, 'private_material': True, 'size': meta['Size'],
                     'archive_format': fmt, 'tags': [],
                     'deployment_reference': f'localhost/woow-release/{name}:{ident[:12]}'}
    print(ident[:12], name, fmt, meta['Size'])
json.dump({'schema_version': 1, 'release': '2099.01.01-ci', 'images': images}, open(path, 'w'), indent=2)
print(len(images), 'images, uncompressed', sum(i['size'] for i in images.values()), 'bytes')
PY
SET_RAW=$(python3 -c 'import json,sys; print(sum(i["size"] for i in json.load(open(sys.argv[1]))["images"].values()))' "$WORK/lock.json")

step "Control, before the filler: the peak sampler sees podman's oci-archive spool when TMPDIR is on the source filesystem"
mkdir -p /mnt/src/tmp /mnt/src/same-fs-target
# The largest oci-archive stand-in that fits half the free space, so the spill lasts long enough to be sampled.
OCI_CONTROL=$(python3 -c 'import json,sys; i=json.load(open(sys.argv[1]))["images"]; o=sorted((v["size"],k) for k,v in i.items() if v["archive_format"]=="oci-archive" and v["size"]<int(sys.argv[2])//2); print(o[-1][1] if o else "")' "$WORK/lock.json" "$(avail /mnt/src)")
echo "control oci-archive image: ${OCI_CONTROL:-none}"
[ -n "$OCI_CONTROL" ] || { echo "no oci-archive stand-in fits the control run"; false; }
peak_run control_spill env TMPDIR=/mnt/src/tmp sh -c "podman save --format oci-archive --uncompressed $OCI_CONTROL | wc -c"
if [ "${M[control_spill_source_peak_growth]}" -gt 1048576 ]; then R[control_sampler_detects_spill]=pass; else R[control_sampler_detects_spill]=fail; fi
[ -z "$(ls -A /mnt/src/tmp)" ] || { echo "podman left files in /mnt/src/tmp"; ls -la /mnt/src/tmp; false; }

step "Fill the source filesystem until it cannot stage the set"
FREE=$(avail /mnt/src)
KEEP=$((SET_RAW / 8))
if [ "$FREE" -gt "$KEEP" ]; then fallocate -l $((FREE - KEEP)) /mnt/src/filler; fi
SRC_FREE=$(avail /mnt/src)
SRC_USED0=$(used /mnt/src)
echo "set uncompressed $SET_RAW bytes; source free now $SRC_FREE bytes"

step "Refusals before any export (nothing may change)"
expect_refusal refuse_same_filesystem /mnt/src/same-fs-target \
  "${EXP[@]}" --lock "$WORK/lock.json" --target-dir /mnt/src/same-fs-target
expect_refusal refuse_no_room_dir /mnt/tiny \
  "${EXP[@]}" --lock "$WORK/lock.json" --target-dir /mnt/tiny --margin 1048576
expect_refusal refuse_missing_target /mnt/dst \
  "${EXP[@]}" --lock "$WORK/lock.json" --target-dir /mnt/dst/not-mounted

step "ssh to the second local user"
command -v sshd >/dev/null || { sudo apt-get update -qq; sudo apt-get install -y -qq openssh-server; }
sudo loginctl enable-linger builder
ssh-keygen -q -t ed25519 -N '' -f "$WORK/key"
sudo install -d -m 700 -o builder -g builder /home/builder/.ssh
sudo install -m 600 -o builder -g builder "$WORK/key.pub" /home/builder/.ssh/authorized_keys
# known_hosts from the host key file itself (no polling of ssh-keyscan): the runner image may ship without host keys.
sudo ssh-keygen -A
sudo systemctl restart ssh
HOSTKEY=$(sudo cat /etc/ssh/ssh_host_ed25519_key.pub)
[ -n "$HOSTKEY" ] || { echo "no ed25519 host key"; false; }
echo "127.0.0.1 $HOSTKEY" > "$WORK/known_hosts"
cut -d' ' -f1,2 "$WORK/known_hosts"
for _ in $(seq 1 20); do
  ssh -oBatchMode=yes -oConnectTimeout=3 -oIdentityFile="$WORK/key" -oUserKnownHostsFile="$WORK/known_hosts" -- builder@127.0.0.1 true 2>/dev/null && break
  sleep 1
done
SSHO=(--ssh-option=-oIdentityFile="$WORK/key" --ssh-option=-oUserKnownHostsFile="$WORK/known_hosts" --ssh-option=-oIdentitiesOnly=yes)
ssh -oBatchMode=yes -oIdentityFile="$WORK/key" -oUserKnownHostsFile="$WORK/known_hosts" -- builder@127.0.0.1 id -un \
  || { sudo systemctl status ssh --no-pager || true; ssh-keyscan -t ed25519 127.0.0.1 || true; false; }
expect_refusal refuse_no_room_ssh /mnt/remote/materials \
  "${EXP[@]}" --lock "$WORK/lock.json" --ssh-target builder@127.0.0.1:/mnt/remote/materials "${SSHO[@]}" --margin 2000000000

MARGIN=(--margin 52428800)
expect_refusal refuse_ssh_spool_missing /mnt/remote/materials \
  "${EXP[@]}" --lock "$WORK/lock.json" --ssh-target builder@127.0.0.1:/mnt/remote/materials "${SSHO[@]}" "${MARGIN[@]}"
expect_refusal refuse_ssh_spool_same_filesystem /mnt/remote/materials \
  "${EXP[@]}" --lock "$WORK/lock.json" --ssh-target builder@127.0.0.1:/mnt/remote/materials "${SSHO[@]}" "${MARGIN[@]}" --tmpdir /mnt/src/tmp

step "Export to the second filesystem (--target-dir)"
peak_run export_dir "${EXP[@]}" --lock "$WORK/lock.json" --target-dir /mnt/dst "${MARGIN[@]}" > "$OUT/export-dir.log" 2>&1 \
  || { cat "$OUT/export-dir.log"; false; }
cat "$OUT/export-dir.log"
SRC_USED1=$(used /mnt/src)
ls -l /mnt/dst > "$OUT/dst-listing.txt"

step "Export to the second user over ssh (--ssh-target, podman spool on the spool filesystem)"
peak_run export_ssh "${EXP[@]}" --lock "$WORK/lock.json" --ssh-target builder@127.0.0.1:/mnt/remote/materials "${SSHO[@]}" \
  "${MARGIN[@]}" --tmpdir /mnt/spool > "$OUT/export-ssh.log" 2>&1 || { cat "$OUT/export-ssh.log"; false; }
cat "$OUT/export-ssh.log"
SRC_USED2=$(used /mnt/src)
sudo ls -l /mnt/remote/materials > "$OUT/remote-listing.txt"

step "Checksums on the targets (sha256sum, independent of the exporter)"
check_sums() { # dir runas
  python3 - "$1" > "$WORK/sums.txt" <<'PY'
import json, sys
index = json.load(open(sys.argv[1] + '/materials.json'))
for entry in index['images'].values():
    print(f"{entry['sha256']}  {entry['file']}")
PY
  if [ "$2" = builder ]; then sudo -u builder sh -c "cd $1 && sha256sum -c" < "$WORK/sums.txt"; else (cd "$1" && sha256sum -c "$WORK/sums.txt"); fi
}
if check_sums /mnt/dst "$ME"; then R[sums_dir]=pass; else R[sums_dir]=fail; fi
sudo cat /mnt/remote/materials/materials.json > "$WORK/remote-materials.json"
if check_sums /mnt/remote/materials builder; then R[sums_ssh]=pass; else R[sums_ssh]=fail; fi
# Informational: docker-archive streams are byte-identical between runs; podman's oci-archive tar is not
# (its temporary OCI layout carries fresh file times), so those entries may differ between the two exports.
R[same_index_both_modes]=$(python3 - /mnt/dst/materials.json "$WORK/remote-materials.json" <<'PY'
import json, sys
a, b = (json.load(open(p))['images'] for p in sys.argv[1:])
diff = sorted({a[k]['format'] for k in a if a[k] != b.get(k)} | {b[k]['format'] for k in b if k not in a})
print('identical' if not diff else 'differs: ' + ' '.join(diff))
PY
)
echo "same index in both modes: ${R[same_index_both_modes]}"

step "Re-run: verified archives are skipped, a damaged and a missing one are redone"
"${EXP[@]}" --lock "$WORK/lock.json" --ssh-target builder@127.0.0.1:/mnt/remote/materials "${SSHO[@]}" \
  "${MARGIN[@]}" --tmpdir /mnt/spool | tee "$OUT/rerun-ssh.log"
N=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["images"]))' "$WORK/lock.json")
if [ "$(grep -c 'already on the target, checksum verified' "$OUT/rerun-ssh.log" || true)" = "$N" ]; then R[rerun_ssh_skips]=pass; else R[rerun_ssh_skips]=fail; fi
FIRST=$(python3 -c 'import json,sys; print(sorted(e["file"] for e in json.load(open(sys.argv[1]))["images"].values())[0])' /mnt/dst/materials.json)
SECOND=$(python3 -c 'import json,sys; print(sorted(e["file"] for e in json.load(open(sys.argv[1]))["images"].values())[1])' /mnt/dst/materials.json)
printf 'x' | dd of="/mnt/dst/$FIRST" bs=1 seek=100 conv=notrunc status=none
rm "/mnt/dst/$SECOND"
peak_run rerun_dir "${EXP[@]}" --lock "$WORK/lock.json" --target-dir /mnt/dst "${MARGIN[@]}" > "$OUT/rerun-dir.log" 2>&1 \
  || { cat "$OUT/rerun-dir.log"; false; }
cat "$OUT/rerun-dir.log"
if [ "$(grep -c 'streamed; identity' "$OUT/rerun-dir.log" || true)" = 2 ] && [ "$(grep -c 'already on the target' "$OUT/rerun-dir.log" || true)" = $((N - 2)) ] \
   && check_sums /mnt/dst "$ME"; then R[rerun_dir_repairs]=pass; else R[rerun_dir_repairs]=fail; fi
SRC_USED3=$(used /mnt/src)

step "Refusal: target of another release (nothing may change)"
python3 - "$WORK/lock.json" "$WORK/lock-other.json" <<'PY'
import json, sys
lock = json.load(open(sys.argv[1])); lock['release'] = '2099.02.02-ci'; json.dump(lock, open(sys.argv[2], 'w'))
PY
expect_refusal refuse_other_release /mnt/dst "${EXP[@]}" --lock "$WORK/lock-other.json" --target-dir /mnt/dst "${MARGIN[@]}"

step "The installer's import step accepts both targets (fresh Podman storages)"
mkdir -p "$WORK/accept-storage"
cat > "$WORK/accept-storage.conf" <<EOF
[storage]
driver = "overlay"
graphroot = "$WORK/accept-storage/graph"
runroot = "$WORK/accept-storage/run"
EOF
if CONTAINERS_STORAGE_CONF="$WORK/accept-storage.conf" python3 "$DIST/ci/materials-export/accept.py" "$DIST" "$WORK/lock.json" /mnt/dst "$OUT/accept-dir.json"; then
  R[installer_accepts_dir]=pass; else R[installer_accepts_dir]=fail; fi
sudo cp -r "$DIST" /mnt/remote/work/distribution
sudo cp "$WORK/lock.json" /mnt/remote/work/lock.json
sudo chown -R builder:builder /mnt/remote/work
SSHC=(ssh -oBatchMode=yes -oIdentityFile="$WORK/key" -oUserKnownHostsFile="$WORK/known_hosts" -- builder@127.0.0.1)
# The runner image puts its own user's XDG_* directories into every login environment; the second user's
# rootless Podman gets a clean environment with its own runtime directory (created by linger).
if "${SSHC[@]}" 'for _ in 1 2 3 4 5 6 7 8 9 10; do test -d /run/user/$(id -u) && break; sleep 1; done;' \
     'env -i HOME="$HOME" USER=builder LOGNAME=builder PATH=/usr/local/bin:/usr/bin:/bin XDG_RUNTIME_DIR=/run/user/$(id -u)' \
     python3 /mnt/remote/work/distribution/ci/materials-export/accept.py /mnt/remote/work/distribution \
     /mnt/remote/work/lock.json /mnt/remote/materials /mnt/remote/work/accept-ssh.json; then
  R[installer_accepts_ssh]=pass; else R[installer_accepts_ssh]=fail; fi
sudo cat /mnt/remote/work/accept-ssh.json > "$OUT/accept-ssh.json" || true

step "Result"
python3 - "$OUT/result.json" "$SET_RAW" "$SRC_FREE" "$SRC_USED0" "$SRC_USED1" "$SRC_USED2" "$SRC_USED3" \
  /mnt/dst/materials.json "$WORK/lock.json" "$(declare -p R)" "$(declare -p M)" <<'PY'
import json, re, sys
out, set_raw, src_free, u0, u1, u2, u3, index_path, lock_path, rdecl, mdecl = sys.argv[1:]
pairs = lambda text: dict(re.findall(r'\[([a-z_]+)\]="?([^"\]]*)"?', text))
checks, measured = pairs(rdecl), {k: int(v) for k, v in pairs(mdecl).items()}
index = json.load(open(index_path))
lock = json.load(open(lock_path))
compressed = sum(e['bytes'] for e in index['images'].values())
u = [int(x) for x in (u0, u1, u2, u3)]
tolerance = 1024 * 1024
checks['source_too_small_to_stage'] = 'pass' if int(src_free) < compressed else 'fail'
checks['source_not_grown_dir'] = 'pass' if u[1] - u[0] <= tolerance else 'fail'
checks['source_not_grown_ssh'] = 'pass' if u[2] - u[1] <= tolerance else 'fail'
checks['source_not_grown_reruns'] = 'pass' if u[3] - u[2] <= tolerance else 'fail'
for key in ('export_dir', 'export_ssh', 'rerun_dir'):
    checks[f'source_peak_not_grown_{key}'] = 'pass' if measured.get(f'{key}_source_peak_growth', 1 << 62) <= tolerance else 'fail'
checks['both_archive_formats'] = 'pass' if {e['format'] for e in index['images'].values()} == {'docker-archive', 'oci-archive'} else 'fail'
for key in ('control_sampler_detects_spill', 'refuse_ssh_spool_missing', 'refuse_ssh_spool_same_filesystem'):
    checks.setdefault(key, 'missing')
must = [k for k in checks if k != 'same_index_both_modes']
result = {
    'images': len(index['images']),
    'formats': sorted({v['archive_format'] for v in lock['images'].values()}),
    'archives_by_format': {f: sum(1 for e in index['images'].values() if e['format'] == f) for f in ('docker-archive', 'oci-archive')},
    'set_uncompressed_bytes': int(set_raw), 'set_compressed_bytes': compressed,
    'source_free_bytes_before_export': int(src_free),
    'source_used_delta_bytes': {'dir_export': u[1] - u[0], 'ssh_export': u[2] - u[1], 'reruns': u[3] - u[2]},
    'measured': measured, 'checks': checks, 'passed': all(checks[k] == 'pass' for k in must),
}
json.dump(result, open(out, 'w'), indent=2)
print(json.dumps(result, indent=2))
sys.exit(0 if result['passed'] else 1)
PY
