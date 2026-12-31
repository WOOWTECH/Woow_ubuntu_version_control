#!/usr/bin/env python3
"""CI only: sample the free space of / (what df shows as Available) once a second until a stop
file appears; write every sample and the minimum as JSON lines. Data for the disk plan of the
code-server update (peak need = start - minimum), never a check by itself.

    df-sampler.py <out.jsonl> <stop-file>
"""
import json
import os
import sys
import time

out, stop = sys.argv[1:3]
low = None
with open(out, 'a') as f:
    while not os.path.exists(stop):
        st = os.statvfs('/')
        avail = st.f_bavail * st.f_frsize
        now = round(time.time(), 1)
        if low is None or avail < low[1]:
            low = (now, avail)
        f.write(json.dumps({'t': now, 'avail': avail}) + '\n')
        f.flush()
        time.sleep(1)
    f.write(json.dumps({'min_t': low[0] if low else None, 'min_avail': low[1] if low else None, 'done': True}) + '\n')
