#!/usr/bin/env bash
# CI only: capture the sealed build disk on the runner with the real tools of this commit.
#
#   the build VM's disk (a sparse raw file, the VM is off) -> loop device (read-only, with partitions)
#   D3  capture.py capture --dry-run, D3b capture.py capture (the loop device, never a runner disk)
#   D1  verify.py static on the root partition mounted read-only, plus the harness's sealed-tree checks
#   D2  capture refuses the disk while it is mounted
#   D4  capture.py verify, D4b independent canary search, sha256 of the image
# Tool output goes to files of the runner user on purpose (sudo runs only the tool).
# shellcheck disable=SC2024
set -euo pipefail
# shellcheck source=distribution/ci/vm-e2e/common.sh
. "$(dirname "$0")/common.sh"

tools="$REPO_DIR/distribution/image"
mnt="$WORK2/sealed-root"

group 'The sealed build disk (raw file of the powered-off build VM) on a read-only loop device'
if [ -f "$VMSTATE/build.pid" ]; then
  die "the build VM still runs"
fi
ls -ls --block-size=M "$BUILD_DIR/build.raw"
loop=$(loop_attach "$BUILD_DIR/build.raw" -r)
echo "$loop" > "$VMSTATE/build-loop"
lsblk -o NAME,SIZE,FSTYPE,PARTTYPE,RO "$loop"
record harness.json build_loop_read_only true
endgroup

mkdir -p "$GOLDEN_DIR"
free=$(free_gib "$GOLDEN_DIR")
min_free=64
if [ "$free" -lt 64 ]; then
  # capture.py asks for 64 GiB next to the image by default (sized for a full image with all
  # applications). This runner has less; the stage-1 image is a few GiB, so the CI run states a
  # smaller value explicitly and records it.
  min_free=24
  echo "::warning::output file system has $free GiB free; capture runs with --min-output-free-gib $min_free"
fi
record harness.json capture_output_free_gib "$free"
record harness.json capture_min_output_free_gib "$min_free"

group 'D3 capture.py capture --dry-run'
code=0
sudo python3 -I "$tools/capture.py" capture --device "$loop" --output "$GOLDEN_IMAGE" --min-output-free-gib "$min_free" --dry-run \
  > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json capture-dry-run.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
cat "$WORK2/out.txt" "$WORK2/err.txt"
[ "$code" = 0 ] || die "capture --dry-run refused the sealed build disk"
endgroup

# The image manifest carries the canary (reversed) so that capture.py verify can search for it again;
# capture.py prints the manifest. Logs and uploaded results get copies without it.
without_canary() {
  python3 -I - "$1" <<'PY'
import re, sys
text = open(sys.argv[1], errors='replace').read()
sys.stdout.write(re.sub(r'("needle_reversed"\s*:\s*)"[^"]*"', r'\1"(not printed)"', text))
PY
}

group 'D3b capture.py capture'
code=0
start=$SECONDS
sudo python3 -I "$tools/capture.py" capture --device "$loop" --output "$GOLDEN_IMAGE" --min-output-free-gib "$min_free" \
  > "$WORK2/out-full.txt" 2> "$WORK2/err.txt" || code=$?
without_canary "$WORK2/out-full.txt" > "$WORK2/out.txt"
rm -f "$WORK2/out-full.txt"
save_json capture.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
record harness.json capture_seconds "$((SECONDS - start))"
cat "$WORK2/out.txt"
tail -n 20 "$WORK2/err.txt"
[ "$code" = 0 ] || die "capture failed"
sudo chown "$(id -u):$(id -g)" "$GOLDEN_DIR"/*
ls -l "$GOLDEN_DIR"
image_sha=$(sha256sum "$GOLDEN_IMAGE" | cut -d ' ' -f 1)
echo "$image_sha" > "$VMSTATE/image.sha256"
record harness.json image_sha256_after_capture "\"$image_sha\""
record harness.json image_bytes "$(stat -c %s "$GOLDEN_IMAGE")"
cp "$GOLDEN_IMAGE.sha256" "$RESULTS/"
manifest="${GOLDEN_IMAGE%.img.zst}.manifest.json"
[ -f "$manifest" ] || manifest=$(ls "$GOLDEN_DIR"/*.manifest.json)
without_canary "$manifest" > "$RESULTS/image-manifest.json"
echo "image sha256: $image_sha"
endgroup

group 'D1 verify.py static on the sealed root (mounted read-only) and the sealed-tree checks'
root_part=$(lsblk -lnpo NAME,FSTYPE "$loop" | awk '$2 == "ext4" {print $1; exit}')
[ -n "$root_part" ] || die "no ext4 partition on the build disk"
sudo mkdir -p "$mnt"
sudo mount -o ro,noload "$root_part" "$mnt"
code=0
sudo python3 -I "$tools/verify.py" static --root "$mnt" > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json verify-static.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
python3 -I -c 'import json,sys; o=json.load(open(sys.argv[1]))["output"] or {}; print("verify static passed:", o.get("passed")); [print(" ", c["status"].upper().ljust(4), c["name"], "-", c.get("detail", "")) for c in o.get("checks", []) if c["status"] != "pass"]' "$RESULTS/verify-static.json"
sudo python3 -I "$HARNESS_DIR/guest/woow-ci-facts.py" sealed-tree --root "$mnt" --throwaway-public-key "$SSH_KEY.pub" \
  > "$RESULTS/sealed-tree.json"
cat "$RESULTS/sealed-tree.json"
endgroup

group 'D2 capture refuses the disk while its root partition is mounted (negative test)'
code=0
sudo python3 -I "$tools/capture.py" capture --device "$loop" --output "$GOLDEN_DIR/must-not-exist.img.zst" --min-output-free-gib 0 --dry-run \
  > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json negative-d2.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
cat "$WORK2/err.txt"
sudo umount "$mnt"
[ ! -e "$GOLDEN_DIR/must-not-exist.img.zst" ] || die "capture wrote an image of a mounted disk"
endgroup

sudo losetup -d "$loop"
rm -f "$BUILD_DIR/build.raw"

group 'D4 capture.py verify (work folder on the other file system)'
mkdir -p "$WORK2/verify"
code=0
start=$SECONDS
python3 -I "$tools/capture.py" verify --image "$GOLDEN_IMAGE" --work-dir "$WORK2/verify" > "$WORK2/out.txt" 2> "$WORK2/err.txt" || code=$?
save_json capture-verify.json "$code" "$WORK2/out.txt" "$WORK2/err.txt"
record harness.json verify_seconds "$((SECONDS - start))"
cat "$WORK2/out.txt"
tail -n 5 "$WORK2/err.txt"
endgroup

group 'D4b independent canary search in the decompressed image'
# The canary comes from the manifest next to the image (not uploaded); it is never printed.
reversed=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["canary"]["needle_reversed"])' "$manifest")
canary=$(printf '%s' "$reversed" | rev)
if [ -z "$canary" ] || [ "$reversed" = '(not printed)' ]; then
  die "no canary in the image manifest"
fi
# count-needle.py reads in bounded memory: grep -a holds a whole line, and the image has
# gigabytes of zero bytes without a newline (that took all the runner's memory once).
if hits=$(zstd -dc -q "$GOLDEN_IMAGE" | NEEDLE="$canary" python3 -I "$HARNESS_DIR/count-needle.py"); then
  record harness.json independent_canary_hits "$hits"
  echo "occurrences of the canary: $hits"
else
  record harness.json independent_canary_hits '"error"'
  echo "::warning::the independent canary search did not finish"
fi
endgroup
