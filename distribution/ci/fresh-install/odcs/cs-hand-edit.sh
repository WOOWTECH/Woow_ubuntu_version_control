#!/usr/bin/env bash
# CI only (throwaway runner). Before code-server's upgrade: put the lock install into the state a
# real hand-edited installation is in, then pre-write the settings page's extra env block, as the
# apply plan does before scripts/upgrade.sh:
#   1. the installed unit pins Image= to the public 4.139.1-8 digest and carries one extra line
#      Environment=WOOW_CONNECTOR_DATA_DIR=/data/pi-agent/connectors-primary (install.sh must
#      report "overwriting a locally modified file" and keep a backup copy);
#   2. ~/.config/woow-code-server/woow-code-server-extra.env holds the same variable in the
#      settings page's block format (the target unit reads it through EnvironmentFile=).
# The hand-edited unit is made live (daemon-reload + restart) so the upgrade starts from it.
set -euo pipefail
unit=$HOME/.config/containers/systemd/code-server.container
extra=$HOME/.config/woow-code-server/woow-code-server-extra.env
ref='ghcr.io/woowtech/woow-code-server-amd64:4.139.1-8@sha256:fe8b6a0f1b90863cb784cc8a4d69ba33783ee7b87d6322bf975a59511905370d'
var='WOOW_CONNECTOR_DATA_DIR=/data/pi-agent/connectors-primary'

grep -qx 'Image=localhost/woow-code-server:4.139.1-8' "$unit"
sed -i -e "s|^Image=localhost/woow-code-server:4.139.1-8\$|Image=$ref|" -e "/^\[Container\]\$/a Environment=$var" "$unit"
grep -qx "Image=$ref" "$unit"
grep -qx "Environment=$var" "$unit"
echo "hand-edited unit: $(sha256sum "$unit" | cut -c1-12)"

systemctl --user daemon-reload
systemctl --user restart code-server.service
for _ in $(seq 1 90); do
  [[ $(podman inspect --format '{{.State.Health.Status}}' code-server 2>/dev/null) == healthy ]] && break
  sleep 2
done
[[ $(podman inspect --format '{{.State.Health.Status}}' code-server) == healthy ]]
got=$(podman exec code-server printenv WOOW_CONNECTOR_DATA_DIR)
[[ $got == /data/pi-agent/connectors-primary ]]
echo "hand-edited unit live, container sees WOOW_CONNECTOR_DATA_DIR=$got"

[[ ! -e $extra ]]
umask 077
cat >"$extra" <<'BLOCK'
# BEGIN woow-app-settings env_vars
# Managed by the app settings page (scripts/settings.py); the whole block is rewritten on each change.
WOOW_CONNECTOR_DATA_DIR=/data/pi-agent/connectors-primary
# END woow-app-settings env_vars
BLOCK
echo "extra env pre-written: $(sha256sum "$extra" | cut -c1-12)"
