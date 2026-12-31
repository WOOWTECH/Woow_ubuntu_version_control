#!/usr/bin/env bash
# CI only (throwaway runner). Case B rehearsal, before scripts/upgrade.sh: the state the
# reference machine is in (hand-edited unit live, extra env pre-written: odcs/cs-hand-edit.sh),
# a marker in each connectors folder, the 7 before-hashes, then the plan's step 1 (pull the
# release image by digest while code-server runs, tag it) with df measured around it.
set -euo pipefail
. "$FRESH_HERE/cs46/lib.sh"
sampler_start
mark start-lock-installed
bash "$H/odcs/cs-hand-edit.sh"
# the extra env file is step 2 of the plan; the 7 before-hashes do not include it
save_before
connector_seed
connector_check
echo "old image in use: $(image_of)"
echo "$(image_of)" >"$OUT/cs46-old-image.txt"
podman image exists localhost/woow-code-server:4.139.1-15 && { echo 'the release image must not be present yet' >&2; exit 1; }
mark before-pull
t0=$(date +%s)
podman pull -q "$NEW_REF"
podman tag "$NEW_REF" localhost/woow-code-server:4.139.1-15
echo "pull + tag: $(($(date +%s) - t0)) s; image $(podman image inspect --format '{{.Id}}' localhost/woow-code-server:4.139.1-15 | cut -c1-12)"
mark after-pull
python3 -I "$H/cs46/store-facts.py" >"$OUT/cs46-store-after-pull.json"
echo "store facts after the pull written"
