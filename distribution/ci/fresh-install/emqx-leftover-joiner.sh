#!/usr/bin/env bash
# CI only (throwaway runner): the situation the backported EMQX cleanup line (Woow_podman_emqx
# a0f1eac) is for, made on purpose after a clean install, tested both ways on the same runner.
#
# A stop that never finished (for example the user manager killed at shutdown) leaves the broker
# container woow-emqx and its namespace joiner woow-emqx-entrance (Network=container:woow-emqx)
# behind. Podman refuses to replace a container that another one depends on, so the next start of
# emqx.service fails. The line, ExecStartPre=podman rm --ignore --force woow-emqx-entrance
# woow-emqx-ngrok, removes the leftover joiners first.
#
#   1. Stop the stack cleanly, then create both leftovers by hand (created, not running) and show
#      that podman refuses to remove the broker while the joiner depends on it.
#   2. Without the line (a drop-in that empties ExecStartPre=; the line is the unit's only one):
#      the start must fail and the leftovers must still be there.
#   3. With the line (drop-in removed): emqx.service and emqx-entrance.service start as at boot;
#      both containers must run healthy and the package's own smoke (tests/smoke.sh) must pass.
#
#   emqx-leftover-joiner.sh <Woow_podman_emqx checkout>
set -euo pipefail
shopt -s inherit_errexit
src=${1:?usage: emqx-leftover-joiner.sh <Woow_podman_emqx checkout>}
dropin_dir=$HOME/.config/systemd/user/emqx.service.d
dropin=$dropin_dir/zz-fresh-install-no-cleanup.conf

gone() { ! podman container exists woow-emqx && ! podman container exists woow-emqx-entrance; }
healthy() { podman healthcheck run "$1" >/dev/null 2>&1; } # runs the container's own healthcheck
leftovers() {
  podman create --name woow-emqx "$broker_image" >/dev/null
  podman create --name woow-emqx-entrance --network container:woow-emqx "$entrance_image" >/dev/null
  if podman rm woow-emqx >/dev/null 2>&1; then
    echo 'not reproduced: podman removed woow-emqx although woow-emqx-entrance depends on it' >&2
    exit 1
  fi
  echo 'leftovers in place: podman refuses to remove woow-emqx while woow-emqx-entrance depends on it'
}

broker_image=$(podman container inspect --format '{{.ImageName}}' woow-emqx)
entrance_image=$(podman container inspect --format '{{.ImageName}}' woow-emqx-entrance)
echo "images: broker $broker_image, entrance $entrance_image"

# ---- 1. clean stop, then the leftovers ----------------------------------------------------------
systemctl --user stop emqx.service # PartOf=: stops the entrance first
for _ in $(seq 1 90); do gone && break; sleep 1; done
gone || { echo 'the clean stop left containers behind' >&2; exit 1; }
leftovers

# ---- 2. without the line: the start fails -------------------------------------------------------
mkdir -p "$dropin_dir"
printf '[Service]\nExecStartPre=\n' >"$dropin"
systemctl --user daemon-reload
if systemctl --user start emqx.service; then
  echo 'without the line the start succeeded: the leftovers did not block it' >&2
  exit 1
fi
status=$(systemctl --user show emqx.service -p ExecMainStatus --value)
systemctl --user stop emqx.service # ends the Restart=always attempts
podman container exists woow-emqx-entrance || { echo 'without the line the leftover joiner disappeared' >&2; exit 1; }
echo "without the line: emqx.service did not start (main process exit status $status); the leftovers are still there"

# ---- 3. with the line: both units start, healthy, smoke ----------------------------------------
rm "$dropin"
rmdir "$dropin_dir"
systemctl --user daemon-reload
systemctl --user reset-failed emqx.service emqx-entrance.service
if ! podman container exists woow-emqx; then # in case the failed start removed the broker leftover
  podman rm --force --ignore woow-emqx-entrance >/dev/null
  leftovers
fi
systemctl --user start emqx.service emqx-entrance.service
for _ in $(seq 1 60); do
  healthy woow-emqx && healthy woow-emqx-entrance && break
  sleep 5
done
healthy woow-emqx && healthy woow-emqx-entrance || { echo 'with the line the stack did not become healthy in 300 s' >&2; exit 1; }
echo 'with the line: emqx.service and emqx-entrance.service started, both containers healthy'
bash "$src/tests/smoke.sh"
