#!/usr/bin/env bash
# k8s-mcp-admin on a device without cluster credentials (what the release installer accepts):
# the admin must report no configured cluster, its MCP child must settle at not_running, and
# the upstream management smoke (manage.sh k8s smoke) must then pass. Never accepts a configured
# backend failure. Prints no configuration value.
#
#   k8s-no-cluster.sh <Woow_podman__mcp_server checkout> <port>
set -uo pipefail
src=${1:?} port=${2:?}
unconfigured=$(podman exec k8s-mcp-admin cat /data/config.json | python3 -I -c '
import json, sys
c = json.load(sys.stdin).get("connection", {})
print("yes" if not c.get("kubeconfig") and str(c.get("in_cluster", "false")).lower() != "true" else "no")')
echo "cluster configured: $([[ $unconfigured == yes ]] && echo no || echo yes)"
[[ $unconfigured == yes ]] || exit 1
for _ in $(seq 1 30); do
  mcp=$(curl -fsS --max-time 10 "http://127.0.0.1:$port/healthz" | python3 -I -c 'import json, sys; print(json.load(sys.stdin).get("mcp", ""))' 2>/dev/null || true)
  echo "healthz mcp=$mcp"
  if [[ $mcp == not_running ]]; then
    bash "$src/products/deploy/manage.sh" k8s smoke && exit 0
  fi
  sleep 2
done
exit 1
