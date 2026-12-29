#!/usr/bin/env bash
# CI only (throwaway runner): what happens to name lookups from a running container when the MAC
# address of its network's bridge changes? The bridge carries the gateway address where
# aardvark-dns answers. With netavark before 1.9.0 (Ubuntu 24.04 ships 1.4.0), the kernel gives a
# bridge the lowest MAC of its ports, so a container that joins can change it; netavark 1.9.0
# ("bridge: force static mac on bridge interface", upstream commit 730e1bffb6e0) fixed this because
# existing ARP entries keep the old MAC and packets are lost until they are refreshed. Here the
# change is made on purpose, so the condition does not depend on random MACs.
#
#   bridge-mac-experiment.sh
#
# A probe container (the omnigent-server image) resolves a peer's name every 0.5 s, each lookup
# in its own thread, and logs after each lookup its ARP entry of the gateway (MAC, flags). Twice:
# set the bridge MAC to a value no port has (a1, a2) and wait until the probe's entry shows it;
# then change the bridge MAC (b1, b2) and watch 90 s: the probe's cached MAC now belongs to no
# port, as after a join that lowered the bridge MAC. dns-join-analyze.py reports the stall
# windows per phase. The result is data, not a pass/fail check: the job fails only when the
# experiment could not run (a pull, a container start, a MAC change or the analysis failed, the
# probe's entry never showed the set MAC, or a phase has no lookups).
set -euo pipefail
shopt -s inherit_errexit
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.29-rc1/lock.json
OUT=${RUNNER_TEMP:?}/fresh-out
WORK=$RUNNER_TEMP/bmac # the probe writes here (bind mount); not part of the artifact
mkdir -p "$OUT/logs" "$WORK"
events=$OUT/logs/bridge-mac-events.jsonl
: >"$events"
now() { date -u +%H:%M:%S.%3N; }
event() { # event <name> [what the phase is]
  printf '{"t": "%s", "event": "%s", "what": "%s"}\n' "$(now)" "$1" "${2:-}" | tee -a "$events"
}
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

podman network create bmac >/dev/null
bridge=$(podman network inspect bmac --format '{{.NetworkInterface}}')
[[ $bridge =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "unexpected bridge name for network bmac" >&2; exit 1; }
podman run -d --name peer --network bmac "$small" >/dev/null
podman run -d --name probe --network bmac --user 0:0 -v "$WORK:/out" --entrypoint python "$large" -u -c '
import datetime, json, os, socket, threading, time
out = open("/out/lookups.jsonl", "a", buffering=1)
lock = threading.Lock()
def gateway():
    try:
        rows = [l.split() for l in open("/proc/net/route").read().splitlines()[1:]]
        ip = socket.inet_ntoa(bytes.fromhex(next(r[2] for r in rows if r[1] == "00000000"))[::-1])
        for l in open("/proc/net/arp").read().splitlines()[1:]:
            f = l.split()
            if f[0] == ip:
                return f[3], f[2]
        return "none", ""
    except Exception as e:
        return "unreadable: " + type(e).__name__, ""
def lookup(start):
    t0 = time.monotonic()
    try:
        socket.getaddrinfo("peer", 8080, socket.AF_INET, socket.SOCK_STREAM)
        ok, error = True, ""
    except Exception as e:
        ok, error = False, "%s: %s" % (type(e).__name__, e)
    mac, flags = gateway()
    line = json.dumps({"t": start, "ms": int((time.monotonic() - t0) * 1000), "ok": ok, "error": error,
                       "gw_mac": mac, "gw_flags": flags})
    with lock:
        out.write(line + "\n")
while not os.path.exists("/out/stop"):
    start = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    threading.Thread(target=lookup, args=(start,), daemon=True).start()
    time.sleep(0.5)
time.sleep(30)
' >/dev/null
sleep 3

in_netns() { podman unshare --rootless-netns "$@"; }
bridge_mac() { in_netns ip -o link show dev "$bridge" | sed -n 's|.*link/ether \([0-9a-f:]*\).*|\1|p'; }
probe_mac() { # the gateway MAC in the probe's latest complete lookup line
  tail -n 20 "$WORK/lookups.jsonl" | python3 -I -c '
import json, sys
mac = ""
for line in sys.stdin:
    try:
        mac = json.loads(line)["gw_mac"]
    except (ValueError, KeyError):
        pass
print(mac)'
}
converge() { # converge <mac> <seconds>: wait until the probe's gateway entry shows <mac>
  local start=$SECONDS
  while ((SECONDS - start < $2)); do
    [[ $(probe_mac) == "$1" ]] && return 0
    sleep 1
  done
  return 1
}
first_mac=$(bridge_mac)
notify=$(in_netns cat "/proc/sys/net/ipv4/conf/$bridge/arp_notify")
{
  echo "bridge MAC at the start: $first_mac (the lowest MAC of its two ports)"
  echo "arp_notify on the bridge (1 = gratuitous ARP when its MAC changes): $notify"
  podman exec probe sh -c 'cd /proc/sys/net/ipv4/neigh/eth0 && for f in base_reachable_time_ms delay_first_probe_time ucast_solicit mcast_solicit; do printf "probe neighbour setting %s: " "$f"; cat "$f"; done'
} | tee "$OUT/logs/bridge-mac-facts.log"

event control-start "nothing changes"
sleep 30
for n in 1 2; do
  a=02:00:00:00:00:a$n
  b=02:00:00:00:00:b$n
  event "set-a-$n-start" "bridge MAC set to $a (no port has it); wait until the probe uses it"
  in_netns ip link set dev "$bridge" address "$a"
  [[ $(bridge_mac) == "$a" ]] || { echo "the bridge did not take MAC $a" >&2; exit 1; }
  if ! converge "$a" 180; then
    echo "the probe's gateway entry did not show $a within 180 s: the condition for this cycle was not reached" >&2
    exit 1
  fi
  event "converged-a-$n" "the probe's gateway entry shows $a"
  sleep 10
  event "set-b-$n-start" "bridge MAC changed from $a (the probe's cached MAC, now nobody's) to $b"
  in_netns ip link set dev "$bridge" address "$b"
  [[ $(bridge_mac) == "$b" ]] || { echo "the bridge did not take MAC $b" >&2; exit 1; }
  sleep 90
done
event end
sleep 30 # lookups started before "end" may take up to ~20 s to give up
touch "$WORK/stop"
timeout 90 podman wait probe >/dev/null
cp "$WORK/lookups.jsonl" "$OUT/logs/bridge-mac-lookups.jsonl"
python3 -I "$HERE/dns-join-analyze.py" "$events" "$OUT/logs/bridge-mac-lookups.jsonl" "$OUT/bridge-mac.json" \
  | tee "$OUT/logs/bridge-mac-table.log"
# When did the probe's entry change after each set? (from the lookup lines, in time order)
python3 -I - "$OUT/logs/bridge-mac-lookups.jsonl" <<'EOF' | tee -a "$OUT/logs/bridge-mac-table.log"
import json, sys
last = None
rows = []
for line in open(sys.argv[1]):
    try:
        rows.append(json.loads(line))
    except ValueError:
        pass
for r in sorted(rows, key=lambda r: r['t']):
    cur = (r['gw_mac'], r['gw_flags'])
    if cur != last:
        print(f"probe's gateway entry from the lookup started {r['t']}: {r['gw_mac']} flags {r['gw_flags']}")
        last = cur
EOF
