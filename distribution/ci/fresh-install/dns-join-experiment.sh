#!/usr/bin/env bash
# CI only (throwaway runner): does name resolution inside a Podman network stall when another
# container joins the network? Minimal reproduction for the omnigent first-install failure, with
# public images only (by the digests the lock records) and no package code.
#
#   dns-join-experiment.sh
#
# A probe container resolves the name of a peer container ("peer") every 0.5 s, each lookup in its
# own thread, and logs start time, duration and result. Phases: 40 s in which nothing joins
# (control), then three times: a container joins with --userns keep-id (as omnigent-runner does),
# 45 s; a container joins without keep-id, 45 s. dns-join-analyze.py writes dns-join.json and a
# table. The result is data, not a pass/fail check: the job fails only when the experiment
# itself could not run (a pull, a container start or the analysis failed, or a phase has no
# lookups).
set -euo pipefail
shopt -s inherit_errexit
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.29-rc1/lock.json
OUT=${RUNNER_TEMP:?}/fresh-out
WORK=$RUNNER_TEMP/dnsx # the probe writes here (bind mount); not part of the artifact
mkdir -p "$OUT/logs" "$WORK"
events=$OUT/logs/dns-join-events.jsonl
: >"$events"
now() { date -u +%H:%M:%S.%3N; }
event() { printf '{"t": "%s", "event": "%s"}\n' "$(now)" "$1" | tee -a "$events"; }
pull() { # pull <lock container>: pull its public image by the locked digest; the ID must match
  local reference ident got
  read -r reference ident < <(python3 -I - "$LOCK" "$1" <<'EOF'
import json, sys
lock = json.load(open(sys.argv[1]))
ident = lock['containers'][sys.argv[2]]['image_id']
record = lock['images'][ident]
if record['private_material']:
    raise SystemExit(sys.argv[2] + ': private image, not pulled')
print(record['reference'], ident)
EOF
  )
  got=$(podman pull -q --arch=amd64 "$reference" | tail -n1)
  got=${got#sha256:}
  [[ $got == "$ident" ]] || { echo "$1: pulled ${got:0:12}, the lock records ${ident:0:12}" >&2; return 1; }
  echo "$1: ${ident:0:12} (matches the lock)" >&2
  echo "$reference"
}
small=$(pull woow-mcp-edge)   # nginx-unprivileged (Alpine)
large=$(pull omnigent-server) # Debian, Python 3: the image omnigent-server runs

podman network create dnsx >/dev/null
podman network inspect dnsx --format 'network dnsx: driver={{.Driver}} dns_enabled={{.DNSEnabled}}'
podman run -d --name peer --network dnsx "$small" >/dev/null
# The probe: one lookup of "peer" every 0.5 s until the stop file appears, each lookup in its own
# thread (a lookup that hangs does not delay the next one). One JSON line per lookup:
# {"t": start (UTC), "ms": duration, "ok": bool, "error": "" or the exception}.
podman run -d --name probe --network dnsx --user 0:0 -v "$WORK:/out" --entrypoint python "$large" -u -c '
import datetime, json, os, socket, threading, time
out = open("/out/lookups.jsonl", "a", buffering=1)
lock = threading.Lock()
def lookup(start):
    t0 = time.monotonic()
    try:
        socket.getaddrinfo("peer", 8080, proto=socket.IPPROTO_TCP)
        ok, error = True, ""
    except Exception as e:
        ok, error = False, "%s: %s" % (type(e).__name__, e)
    line = json.dumps({"t": start, "ms": int((time.monotonic() - t0) * 1000), "ok": ok, "error": error})
    with lock:
        out.write(line + "\n")
while not os.path.exists("/out/stop"):
    start = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    threading.Thread(target=lookup, args=(start,), daemon=True).start()
    time.sleep(0.5)
time.sleep(30)
' >/dev/null
sleep 2
# The resolver setup the probe sees: counts and options only (no addresses, no domain names).
podman exec probe python -c '
lines = [l.split() for l in open("/etc/resolv.conf") if l.strip() and not l.startswith("#")]
ns = [l for l in lines if l[0] == "nameserver"]
search = [d for l in lines if l[0] == "search" for d in l[1:]]
opts = [o for l in lines if l[0] == "options" for o in l[1:]]
print("probe resolv.conf: %d nameserver(s); %d search domain(s), dns.podman first: %s; options: %s"
      % (len(ns), len(search), bool(search) and search[0] == "dns.podman", " ".join(opts) or "none"))
' | tee "$OUT/logs/dns-join-resolv.log"

event control-start
sleep 40
for n in 1 2 3; do
  event "keepid-join-$n-start"
  podman run -d --name "joiner-keepid-$n" --network dnsx --userns keep-id:uid=1000,gid=1000 \
    --entrypoint sleep "$large" infinity >/dev/null
  event "keepid-join-$n-started"
  sleep 45
  event "plain-join-$n-start"
  podman run -d --name "joiner-plain-$n" --network dnsx "$small" >/dev/null
  event "plain-join-$n-started"
  sleep 45
done
event end
sleep 30 # lookups started before "end" may take up to ~20 s to give up
touch "$WORK/stop"
timeout 90 podman wait probe >/dev/null
echo "aardvark-dns processes of this user: $(pgrep -u "$(id -u)" -c aardvark-dns || echo 0)"
cp "$WORK/lookups.jsonl" "$OUT/logs/dns-join-lookups.jsonl"
python3 -I "$HERE/dns-join-analyze.py" "$events" "$OUT/logs/dns-join-lookups.jsonl" "$OUT/dns-join.json" \
  | tee "$OUT/logs/dns-join-table.log"
