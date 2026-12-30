#!/usr/bin/env bash
# CI only. After code-server's upgrade from the hand-edited unit (cs-hand-edit.sh): the hand edits
# are gone from the unit, install.sh kept a backup copy of the modified unit, the extra env block
# is unchanged, and the new container reads the connectors folder from it.
set -euo pipefail
logs=${RUNNER_TEMP:?}/fresh-out/logs
unit=$HOME/.config/containers/systemd/code-server.container
extra=$HOME/.config/woow-code-server/woow-code-server-extra.env
grep -q 'overwriting a locally modified file' "$logs/install-upgrade.log"
echo "install.sh reported: overwriting a locally modified file"
if grep -q 'connectors-primary' "$unit"; then echo 'hand edit still in the new unit' >&2; exit 1; fi
grep -qx 'Image=localhost/woow-code-server:4.139.1-15' "$unit"
grep -qx 'EnvironmentFile=%h/.config/woow-code-server/woow-code-server-extra.env' "$unit"
echo "new unit: hand edits gone, EnvironmentFile= present"
grep -qx 'WOOW_CONNECTOR_DATA_DIR=/data/pi-agent/connectors-primary' "$extra"
echo "extra env after upgrade: $(sha256sum "$extra" | cut -c1-12)"
got=$(podman exec code-server printenv WOOW_CONNECTOR_DATA_DIR)
[[ $got == /data/pi-agent/connectors-primary ]]
echo "container on 4.139.1-15 sees WOOW_CONNECTOR_DATA_DIR=$got"
