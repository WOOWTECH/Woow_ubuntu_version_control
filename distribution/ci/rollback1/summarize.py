#!/usr/bin/env python3
"""CI only: one table of the way-back rehearsal jobs; exit 1 when a job did not pass or left no result.

    summarize.py <results dir> <entry>...
"""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
rows, ok = {}, True
for pkg in sys.argv[2:]:
    d = root / f'rollback1-{pkg}'
    res = json.loads((d / 'result.json').read_text()) if (d / 'result.json').is_file() else None
    outages = {}
    for f in sorted(d.glob('downtime-*.json')):
        outages[f.stem.removeprefix('downtime-')] = json.loads(f.read_text()).get('total_outage_s')
    rows[pkg] = {'pass': bool(res and res.get('pass')), 'failed': (res or {}).get('failed_required_steps', ['no result']),
                 'seconds': (res or {}).get('seconds', {}), 'outage_s': outages}
    ok &= rows[pkg]['pass']
(root / 'summary.json').write_text(json.dumps(rows, indent=2) + '\n')
for pkg, r in rows.items():
    s = r['seconds']
    print(f"{pkg}: {'PASS' if r['pass'] else 'FAIL ' + ','.join(r['failed'])} | upgrade {s.get('upgrade')} s, "
          f"way back {s.get('wayback')} s, half-way {s.get('halfway-upgrade')} s | outages {r['outage_s']}")
sys.exit(0 if ok else 1)
