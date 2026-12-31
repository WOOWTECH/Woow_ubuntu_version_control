#!/usr/bin/env python3
"""CI only: df deltas between the marks and the lowest free space between consecutive marks.

    df-summary.py <marks.jsonl> <samples.jsonl>   -> JSON (GiB = 2**30 bytes, as df -h shows)
"""
import json
import sys

G = 2 ** 30
marks = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
samples = [json.loads(l) for l in open(sys.argv[2]) if l.strip()]
samples = [s for s in samples if 'avail' in s]
start = marks[0]['avail']
rows = []
for i, m in enumerate(marks):
    prev_t = marks[i - 1]['t'] if i else (samples[0]['t'] if samples else m['t'])
    window = [s['avail'] for s in samples if prev_t <= s['t'] <= m['t']]
    rows.append({'label': m['label'], 'avail_gib': round(m['avail'] / G, 2),
                 'used_since_start_gib': round((start - m['avail']) / G, 2),
                 'lowest_since_previous_mark_gib': round(min(window) / G, 2) if window else None,
                 'peak_used_since_start_gib': round((start - min(window)) / G, 2) if window else None})
low = min((s['avail'] for s in samples), default=None)
print(json.dumps({'marks': rows, 'samples': len(samples),
                  'lowest_overall_gib': round(low / G, 2) if low else None,
                  'peak_used_overall_gib': round((start - low) / G, 2) if low else None}, indent=1))
