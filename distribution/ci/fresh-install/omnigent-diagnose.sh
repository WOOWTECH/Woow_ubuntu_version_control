#!/usr/bin/env bash
# CI only (throwaway runner): after the omnigent install, record what admin-sync depends on.
# Informational: the job's result comes from the install step and checks.py.
#
#   omnigent-diagnose.sh <Woow_podman_omnigent_package checkout>
#
# Prints package versions, whether the omnigent network has DNS, whether omnigent-postgres
# resolves and a new database connection opens from inside omnigent-server, and the package's
# own read-only scripts/admin-sync.sh status. No secret value is printed: the database URL
# goes to the container on stdin; admin-sync status reports states, not passwords.
set -uo pipefail
src=${1:?usage: omnigent-diagnose.sh <checkout>}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
status=0
echo "== packages"
dpkg-query -W -f='${Package} ${Version}\n' podman netavark aardvark-dns conmon crun
echo "== omnigent network"
podman network inspect omnigent --format 'driver={{.Driver}} dns_enabled={{.DNSEnabled}}' || status=1
echo "== aardvark-dns processes of this user"
pgrep -u "$(id -u)" -a aardvark-dns | sed -E 's/[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/<ip>/g' || echo 'none running'
echo "== probes from inside omnigent-server (5 probes, 1 s apart)"
never=$(mktemp -u) # a stop file that is never created: the watch ends after 10 s
python3 -I "$HERE/omnigent-db-watch.py" /dev/stdout "$never" 10 | grep -v '"watch"' | head -n 5
echo "== scripts/admin-sync.sh status (read-only)"
bash "$src/scripts/admin-sync.sh" status | python3 -I -c '
import json, sys
answer = json.loads(sys.stdin.read() or "{}")
print(json.dumps({k: answer.get(k) for k in ("ok", "code", "error", "username", "exists", "is_admin", "password", "recorded")}))' \
  || status=1
exit "$status"
