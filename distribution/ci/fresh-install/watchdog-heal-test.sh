#!/usr/bin/env bash
# CI ONLY (throwaway runner): reproduce the November 2026 incident and check that the installed
# podman-hc-watchdog heals it. Never run this on a real machine: it deliberately replaces the
# user manager's private socket.
#
# 1. the timer and path units are active and a new container gets its healthcheck timer;
# 2. break the socket the way the incident did (systemd-analyze --user verify with the live
#    XDG_RUNTIME_DIR); if that does not break it on this runner, leave a dead socket file at the
#    same path (the exact end state of the incident);
# 3. the watchdog must log a daemon-reexec, the socket must accept connections again, and a
#    container started afterwards must get its healthcheck timer.
set -uo pipefail
sock=$XDG_RUNTIME_DIR/systemd/private
state=$HOME/.local/state/podman-hc-watchdog
img=docker.io/nginxinc/nginx-unprivileged:1.29.3-alpine
fail=0
probe() { python3 -I -c 'import socket, sys; s = socket.socket(socket.AF_UNIX); s.settimeout(3); s.connect(sys.argv[1])' "$sock" 2>/dev/null; }
reexecs() { # how many successful daemon-reexec the watchdog has logged (0 before its first action)
  if [[ -f $state/actions.log ]]; then grep -c 'daemon-reexec: ok' "$state/actions.log"; else echo 0; fi
}
has_timer() { # has_timer <container>: podman's transient healthcheck timer <id>.timer is active
  local id
  id=$(podman inspect --format '{{.Id}}' "$1") || return 1
  [[ $(systemctl --user is-active "$id.timer" 2>/dev/null) == active ]]
}
check() { if "${@:2}"; then echo "PASS $1"; else echo "FAIL $1"; fail=1; fi; }
start_probe() {
  podman run -d --name "$1" --health-cmd 'wget -q -O /dev/null http://127.0.0.1:8080/' \
    --health-interval 15s "$img" >/dev/null
}

check 'watchdog timer active' systemctl --user is-active --quiet podman-hc-watchdog.timer
check 'watchdog path unit active' systemctl --user is-active --quiet podman-hc-watchdog.path
check 'watchdog dry run' python3 -I "$HOME/.local/bin/podman-hc-watchdog" --dry-run
start_probe hc-probe-before
sleep 5
check 'healthcheck timer before the break' has_timer hc-probe-before
check 'private socket answers before the break' probe

before=$(reexecs)
how='systemd-analyze --user verify with the live XDG_RUNTIME_DIR'
# The break attempt itself is not a check: only the socket state after it matters.
systemd-analyze --user verify "$HOME/.config/systemd/user/podman-hc-watchdog.service" >/dev/null 2>&1
echo "systemd-analyze exit status $? (break attempt, not a check)"
healed=no
for i in $(seq 1 150); do
  if (($(reexecs) > before)); then healed=yes; break; fi
  if ((i >= 15)) && probe; then break; fi # still answering: this runner's systemd-analyze left it alone
  sleep 1
done
if [[ $healed == no ]]; then
  if probe; then
    echo "systemd-analyze did not replace the socket on this runner; leaving a dead socket file instead"
    how='dead socket file left at the private socket path'
    python3 -I -c '
import os, socket, sys
path = sys.argv[1]
os.unlink(path)
s = socket.socket(socket.AF_UNIX)
s.bind(path)
s.close()' "$sock"
    probe && echo 'unexpected: the dead socket still answers'
    for _ in $(seq 1 150); do
      if (($(reexecs) > before)); then healed=yes; break; fi
      sleep 1
    done
  else
    echo 'the socket is refused and the watchdog did not re-execute the manager within 150 s'
  fi
fi
echo "break: $how"
check 'watchdog logged daemon-reexec: ok' test "$healed" = yes
for _ in $(seq 1 30); do probe && break; sleep 1; done
check 'private socket answers after the heal' probe
ls "$state/incidents" >/dev/null 2>&1 && echo "incident captures: $(ls "$state/incidents" | wc -l)"
start_probe hc-probe-after
sleep 5
check 'healthcheck timer for a container started after the heal' has_timer hc-probe-after
check 'earlier container still has its timer' has_timer hc-probe-before
echo '--- actions.log'
if [[ -f $state/actions.log ]]; then cat "$state/actions.log"; else echo '(none)'; fi
# Cleanup only (not a check); a failure here is printed and does not change the result.
podman rm -f hc-probe-before hc-probe-after >/dev/null 2>&1 || echo 'cleanup: podman rm -f failed'
exit "$fail"
