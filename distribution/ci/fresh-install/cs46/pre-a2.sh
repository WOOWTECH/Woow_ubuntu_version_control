#!/usr/bin/env bash
# CI only (throwaway runner). Case A2 rehearsal, before the upgrade: the reference machine's
# state (hand-edited unit live, extra env pre-written), connectors markers, the 7 before-hashes.
# The release image is NOT pulled: install.sh will start building, which is the stop condition
# the plan answers with Ctrl-C (a2-interrupt.sh).
set -euo pipefail
. "$FRESH_HERE/cs46/lib.sh"
sampler_start
mark start-lock-installed
bash "$H/odcs/cs-hand-edit.sh"
save_before
connector_seed
connector_check
image_of >"$OUT/cs46-old-image.txt"
echo "old image in use: $(cat "$OUT/cs46-old-image.txt")"
if podman image exists localhost/woow-code-server:4.139.1-15; then echo 'the release tag must be missing here' >&2; exit 1; fi
podman images -a --format '{{.ID}}' | sort -u >"$OUT/cs46-images-before.txt"
podman ps -a --external --format '{{.ID}} {{.Status}}' | awk '$2 == "Storage" {print $1}' | sort -u >"$OUT/cs46-ext-before.txt"
mark before-upgrade
