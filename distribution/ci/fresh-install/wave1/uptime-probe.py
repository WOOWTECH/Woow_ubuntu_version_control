#!/usr/bin/env python3
"""CI only: poll one URL every 0.5 s until a stop file appears; write the outage windows as JSON.

    uptime-probe.py <url> <out.json> <stop-file>

An answer with any HTTP status below 500 counts as up; a refused connection, a timeout (2 s) or a
5xx counts as down. Data for the wave-b update runs (expected downtime), never a check by itself.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

url, out, stop = sys.argv[1:4]
windows, down_since, samples, up_samples = [], None, 0, 0
t0 = time.time()
while not os.path.exists(stop):
    now = time.time()
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            ok = r.status < 500
    except urllib.error.HTTPError as e:
        ok = e.code < 500
    except Exception:
        ok = False
    samples += 1
    if ok:
        up_samples += 1
        if down_since is not None:
            windows.append({'start_s': round(down_since - t0, 1), 'seconds': round(now - down_since, 1)})
            down_since = None
    elif down_since is None:
        down_since = now
    time.sleep(0.5)
if down_since is not None:
    windows.append({'start_s': round(down_since - t0, 1), 'seconds': round(time.time() - down_since, 1),
                    'open_at_end': True})
json.dump({'url': url, 'samples': samples, 'up_samples': up_samples, 'outages': windows,
           'longest_outage_s': max([w['seconds'] for w in windows], default=0.0),
           'total_outage_s': round(sum(w['seconds'] for w in windows), 1)}, open(out, 'w'), indent=2)
print(f'probe {url}: {len(windows)} outage(s), longest {max([w["seconds"] for w in windows], default=0.0)} s')
