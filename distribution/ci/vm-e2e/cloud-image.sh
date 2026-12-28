#!/usr/bin/env bash
# CI only: download the pinned Ubuntu 24.04 cloud image from a dated release folder,
# check the folder's signed SHA256SUMS and the checksum pinned in the workflow.
set -euo pipefail
# shellcheck source=distribution/ci/vm-e2e/common.sh
. "$(dirname "$0")/common.sh"

: "${CLOUD_IMAGE_URL:?}" "${CLOUD_IMAGE_SHA256:?}"
folder="${CLOUD_IMAGE_URL%/*}"
name="${CLOUD_IMAGE_URL##*/}"
case "$folder" in
  https://cloud-images.ubuntu.com/releases/noble/release-[0-9]*) ;;
  *) die "the cloud image must come from a dated noble release folder on cloud-images.ubuntu.com" ;;
esac
cd "$BUILD_DIR"
curl -fsSL --retry 4 -o SHA256SUMS "$folder/SHA256SUMS"
curl -fsSL --retry 4 -o SHA256SUMS.gpg "$folder/SHA256SUMS.gpg"
# The pinned checksum (in the workflow) is the trust anchor; the folder signature is checked
# too and recorded, and a bad signature fails the job.
keyring=/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg
if [ ! -f "$keyring" ]; then
  echo "::warning::the Ubuntu cloud image keyring is not installed; SHA256SUMS signature not checked"
  record harness.json cloud_image_sums_signature '"not checked (no keyring)"'
elif gpgv --keyring "$keyring" SHA256SUMS.gpg SHA256SUMS; then
  record harness.json cloud_image_sums_signature '"good (ubuntu-cloudimage-keyring)"'
else
  record harness.json cloud_image_sums_signature '"BAD"'
  die "the SHA256SUMS signature of $folder does not verify"
fi
listed=$(awk -v n="*$name" '$2 == n {print $1}' SHA256SUMS)
[ -n "$listed" ] || die "$name is not listed in $folder/SHA256SUMS"
[ "$listed" = "$CLOUD_IMAGE_SHA256" ] || die "SHA256SUMS lists $listed for $name, the workflow pins $CLOUD_IMAGE_SHA256"
curl -fsSL --retry 4 -o cloud.img.partial "$CLOUD_IMAGE_URL"
echo "$CLOUD_IMAGE_SHA256  cloud.img.partial" | sha256sum -c -
mv cloud.img.partial cloud.img
record harness.json cloud_image "{\"url\": \"$CLOUD_IMAGE_URL\", \"sha256\": \"$CLOUD_IMAGE_SHA256\", \"sha256sums_match\": true}"
qemu-img info cloud.img | head -n 8
