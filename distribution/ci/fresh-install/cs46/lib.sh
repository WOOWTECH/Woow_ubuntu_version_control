# shellcheck shell=bash
# CI only (throwaway runner). Shared helpers of the cs46 code-server way-back rehearsal.
# Needs FRESH_HERE, FRESH_SRC, FRESH_OUT (exported by run-package.sh).
H=${FRESH_HERE:?}
OUT=${FRESH_OUT:?}
LOGS=$OUT/logs
STATE=$HOME/.local/state/woow-quadlet/woow-code-server
UNIT=$HOME/.config/containers/systemd/code-server.container
CFG=$HOME/.config/woow-code-server
OLD_REF='ghcr.io/woowtech/woow-code-server-amd64@sha256:fe8b6a0f1b90863cb784cc8a4d69ba33783ee7b87d6322bf975a59511905370d'
NEW_REF='ghcr.io/woowtech/woow-code-server-amd64@sha256:2d60e0dc02c7e78d1939f4000439f763ba994ddc0c6e7058a4fd1d6bfd595d16'
BEFORE=$OUT/cs46-before.sha256
MARKS=$OUT/cs46-df-marks.jsonl
SAMPLES=$OUT/cs46-df-samples.jsonl
SAMPLER_STOP=$RUNNER_TEMP/cs46-sampler.stop

mark() { # mark <label>: free space of / now (bytes), with a label, to line up with the samples
  python3 -I -c 'import json, os, sys, time; s = os.statvfs("/"); print(json.dumps({"t": round(time.time(), 1), "label": sys.argv[1], "avail": s.f_bavail * s.f_frsize}))' "$1" | tee -a "$MARKS"
}
sampler_start() {
  rm -f "$SAMPLER_STOP"
  setsid python3 -I "$H/cs46/df-sampler.py" "$SAMPLES" "$SAMPLER_STOP" >"$LOGS/cs46-df-sampler.log" 2>&1 </dev/null &
  echo "df sampler started"
}
sampler_stop() {
  touch "$SAMPLER_STOP"
  for _ in $(seq 1 10); do grep -q '"done"' "$SAMPLES" 2>/dev/null && break; sleep 1; done
  tail -n1 "$SAMPLES"
}
save_before() { # the 7 files the lead checks with sha256sum -c (as on the reference machine)
  sha256sum "$UNIT" "$HOME"/.config/containers/systemd/woow-code-server-{extensions,ide,pi}.volume \
    "$HOME"/.config/systemd/user/code-server-health.{service,timer} "$CFG/woow-code-server.env" >"$BEFORE"
  sed "s|$HOME|~|" "$BEFORE"
}
image_of() { podman inspect --format '{{.Image}}' code-server | sed 's/^sha256://' | cut -c1-12; }
wait_healthy() { # wait_healthy <seconds>
  local i
  for i in $(seq 1 "$1"); do
    [[ $(podman inspect --format '{{.State.Health.Status}}' code-server 2>/dev/null) == healthy ]] && return 0
    sleep 1
  done
  return 1
}
http_code() { curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18443/healthz || true; }
connector_seed() { # one marker file in each connectors folder of the pi-data volume
  podman exec code-server sh -c 'mkdir -p /data/pi-agent/connectors-primary/paseo /data/pi-agent/connectors/paseo &&
    echo primary-cs46 > /data/pi-agent/connectors-primary/paseo/.cs46-marker &&
    echo default-cs46 > /data/pi-agent/connectors/paseo/.cs46-marker'
  echo "connector markers written in connectors-primary/ and connectors/"
}
connector_check() { # both markers still there, unchanged, and the container reads connectors-primary
  local got
  got=$(podman exec code-server cat /data/pi-agent/connectors-primary/paseo/.cs46-marker)
  [[ $got == primary-cs46 ]] || { echo "connectors-primary marker: '$got'" >&2; return 1; }
  got=$(podman exec code-server cat /data/pi-agent/connectors/paseo/.cs46-marker)
  [[ $got == default-cs46 ]] || { echo "connectors marker: '$got'" >&2; return 1; }
  got=$(podman exec code-server printenv WOOW_CONNECTOR_DATA_DIR)
  [[ $got == /data/pi-agent/connectors-primary ]] || { echo "WOOW_CONNECTOR_DATA_DIR='$got'" >&2; return 1; }
  echo "connector markers intact; container reads WOOW_CONNECTOR_DATA_DIR=$got"
}
probe_start() { # probe_start <name>: outage windows of /healthz while a way-back step runs
  PROBE_STOP=$RUNNER_TEMP/cs46-probe-$1.stop
  rm -f "$PROBE_STOP"
  python3 -I "$H/wave1/uptime-probe.py" http://127.0.0.1:18443/healthz "$OUT/downtime-$1.json" "$PROBE_STOP" >"$LOGS/probe-$1.log" 2>&1 </dev/null &
  PROBE_PID=$!
  sleep 3
}
probe_stop() {
  sleep 3
  touch "$PROBE_STOP"
  wait "$PROBE_PID" || true
  cat "$OUT/downtime-$1.json"; echo
}
failed_units() { sleep 35; systemctl --user --failed --no-legend --plain | awk '{print $1}' | sort | tr '\n' ' '; echo; }
check_before() { # sha256sum -c of the 7 files: a unit file that differs fails; the env file only reports
  local out bad
  out=$(sha256sum -c "$BEFORE" 2>&1 || true)
  sed "s|$HOME|~|" <<<"$out"
  bad=$(grep -v ': OK$' <<<"$out" | grep -v 'woow-code-server.env' | grep -v 'WARNING' || true)
  [[ -z $bad ]] || { echo "unit files differ from before" >&2; return 1; }
  grep -q 'woow-code-server.env: OK$' <<<"$out" || echo "NOTE: woow-code-server.env differs from before (reported, not fatal)"
}
