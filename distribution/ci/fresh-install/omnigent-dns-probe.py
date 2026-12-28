#!/usr/bin/env python3
"""CI only (throwaway runner): name lookups of omnigent-postgres from two containers, side by side.

Runs 2 and 3 showed that new processes in omnigent-server could not resolve omnigent-postgres for
tens of seconds after omnigent-runner started (EAI_AGAIN after about 20 s), while the runner,
started last, reached omnigent-server by name at the same time. This starts one long-lived probe
inside omnigent-server and one inside omnigent-runner as soon as each runs; both resolve the same
name, omnigent-postgres, every 0.5 s (IPv4 only, and any family), each lookup in its own thread,
and record after each lookup the container's ARP entry of its default gateway (where
aardvark-dns answers): MAC address and flags. So the logs show whether the stall is network-wide
or limited to the containers that ran before the runner joined, and whether the gateway's MAC as
the container sees it changes.

    omnigent-dns-probe.py <log directory> <seconds per probe>

Writes dns-probe-<container>.jsonl (one JSON line per lookup: start time UTC, family, duration in
ms, ok, error, gateway MAC and flags) and dns-probe-<container>.log (when the probe started, its
exit status, its stderr). No address is logged. Data, not a check: the package result is decided
by the install step alone.
"""
import datetime
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

PROBE = r'''
import datetime, json, socket, sys, threading, time
target, seconds = sys.argv[1], float(sys.argv[2])
lock = threading.Lock()
def gateway():
    try:
        rows = [l.split() for l in open("/proc/net/route").read().splitlines()[1:]]
        hexgw = next(r[2] for r in rows if r[1] == "00000000")
        ip = socket.inet_ntoa(bytes.fromhex(hexgw)[::-1])
        for l in open("/proc/net/arp").read().splitlines()[1:]:
            f = l.split()
            if f[0] == ip:
                return f[3], f[2]
        return "none", ""
    except Exception as e:
        return "unreadable: " + type(e).__name__, ""
def lookup(start, family, label):
    t0 = time.monotonic()
    try:
        socket.getaddrinfo(target, 5432, family, socket.SOCK_STREAM)
        ok, error = True, ""
    except Exception as e:
        ok, error = False, "%s: %s" % (type(e).__name__, e)
    ms = int((time.monotonic() - t0) * 1000)
    mac, flags = gateway()
    line = json.dumps({"t": start, "family": label, "ms": ms, "ok": ok, "error": error, "gw_mac": mac, "gw_flags": flags})
    with lock:
        print(line, flush=True)
end = time.monotonic() + seconds
while time.monotonic() < end:
    start = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    threading.Thread(target=lookup, args=(start, socket.AF_INET, "inet"), daemon=True).start()
    threading.Thread(target=lookup, args=(start, socket.AF_UNSPEC, "any"), daemon=True).start()
    time.sleep(0.5)
time.sleep(25)
'''


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M:%S.%f')[:-3]


def running(container):
    try:
        p = subprocess.run(['podman', 'inspect', '--format', '{{.State.Running}}', container],
                           capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False
    return p.returncode == 0 and p.stdout.strip() == 'true'


def probe(container, logs, seconds):
    note = logs / f'dns-probe-{container}.log'
    with note.open('w') as meta:
        deadline = time.monotonic() + 300
        while not running(container):
            if time.monotonic() > deadline:
                meta.write(f'{now()} {container} did not run within 300 s; no probe\n')
                return
            time.sleep(0.5)
        meta.write(f'{now()} {container} runs; probe starts\n')
        meta.flush()
        with (logs / f'dns-probe-{container}.jsonl').open('w') as out:
            try:
                p = subprocess.run(['podman', 'exec', container, 'python', '-I', '-u', '-c', PROBE,
                                    'omnigent-postgres', str(seconds)],
                                   stdout=out, stderr=subprocess.PIPE, text=True, timeout=seconds + 120)
                meta.write(f'{now()} probe exit status {p.returncode}\n{p.stderr[-2000:]}\n')
            except subprocess.TimeoutExpired:
                meta.write(f'{now()} probe did not end within {seconds + 120} s\n')


def main():
    logs, seconds = Path(sys.argv[1]), int(sys.argv[2])
    threads = [threading.Thread(target=probe, args=(c, logs, seconds)) for c in ('omnigent-server', 'omnigent-runner')]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


if __name__ == '__main__':
    main()
