#!/usr/bin/env bash
# CI only (throwaway runner): start one Quadlet container with a healthcheck before the watchdog
# is installed, as on every delivered device (the watchdog watches the applications' containers).
# The image is the locked nginx-unprivileged image, already pulled by digest and tagged by
# seed-images.py; Pull=never makes sure exactly that image runs.
#
#   workload-container.sh
set -euo pipefail
qdir=$HOME/.config/containers/systemd
mkdir -p "$qdir"
cat >"$qdir/fresh-workload.container" <<'EOF'
# fresh-install harness: an application stand-in with a healthcheck for podman-hc-watchdog.
[Unit]
Description=fresh-install harness workload (nginx-unprivileged with a healthcheck)

[Container]
ContainerName=fresh-workload
Image=docker.io/nginxinc/nginx-unprivileged:1.29.3-alpine
Pull=never
HealthCmd=wget -q -O /dev/null http://127.0.0.1:8080/
HealthInterval=15s
HealthStartPeriod=5s

[Service]
Restart=always
EOF
systemctl --user daemon-reload
systemctl --user start fresh-workload.service
for _ in $(seq 1 60); do
  if podman healthcheck run fresh-workload >/dev/null 2>&1; then
    echo "fresh-workload: unit $(systemctl --user is-active fresh-workload.service), healthcheck passes"
    exit 0
  fi
  sleep 2
done
echo 'fresh-workload did not pass its healthcheck within 120 s' >&2
exit 1
