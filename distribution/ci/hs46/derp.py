#!/usr/bin/env python3
"""DERP map helpers for the hs46 rehearsal (CI only).

  derp.py summary <raw /debug/derp JSON> <out.json>
      Normalise headscale's /debug/derp answer. Its JSON (hscontrol/state/debug.go, v0.29.4) has
      configured, total_regions and regions{id: {region_id, region_name, nodes[{name, hostname,
      derp_port, stun_port}]}}. It does NOT carry region codes or node addresses, so those are
      compared from the file (see 'pinned'). Fails when the map is not configured, has fewer than
      10 regions, a region key differs from its region_id, or a compared text field is empty in
      every region (a check that could never fail).
  derp.py pinned <summary.json> <derp.yaml>
      The map headscale serves must equal the pinned file on every field /debug/derp exposes
      (region ids, region names, node names, host names, DERP and STUN ports).
"""
import json
import sys


def summary(raw_path: str, out_path: str) -> int:
    d = json.load(open(raw_path))
    if not d.get('configured'):
        print('DERP map not configured')
        return 1
    regs = d.get('regions') or {}
    out, bad = [], []
    for k, r in regs.items():
        if r.get('region_id') != int(k):
            bad.append(f'region key {k} != region_id {r.get("region_id")}')
        nodes = r.get('nodes') or []
        out.append({'id': int(k), 'name': r.get('region_name'),
                    'nodes': sorted([{'name': n.get('name'), 'hostname': n.get('hostname'),
                                      'derp_port': n.get('derp_port'), 'stun_port': n.get('stun_port', 0)}
                                     for n in nodes], key=lambda n: n['name'] or '')})
    out.sort(key=lambda r: r['id'])
    nodes = [n for r in out for n in r['nodes']]
    for field, values in (('region_name', [r['name'] for r in out]),
                          ('node name', [n['name'] for n in nodes]),
                          ('node hostname', [n['hostname'] for n in nodes])):
        if not any(values):
            bad.append(f'{field} is empty in every region')
    if d.get('total_regions') != len(out):
        bad.append(f'total_regions {d.get("total_regions")} != {len(out)}')
    json.dump(out, open(out_path, 'w'), indent=1, sort_keys=True)
    print(f'regions served: {len(out)}, nodes: {len(nodes)}, regions with a name: '
          f'{sum(1 for r in out if r["name"])}, nodes with name and hostname: '
          f'{sum(1 for n in nodes if n["name"] and n["hostname"])}, non-zero DERP ports: '
          f'{sum(1 for n in nodes if n["derp_port"])}')
    for b in bad:
        print('FAIL:', b)
    return 0 if len(out) >= 10 and not bad else 1


def pinned(summary_path: str, yaml_path: str) -> int:
    import yaml  # PyYAML is on the GitHub-hosted Ubuntu image
    served = json.load(open(summary_path))
    doc = yaml.safe_load(open(yaml_path))
    want = []
    for k, r in (doc.get('regions') or {}).items():
        want.append({'id': int(k), 'name': r.get('regionname'),
                     'nodes': sorted([{'name': n.get('name'), 'hostname': n.get('hostname'),
                                       'derp_port': n.get('derpport', 0), 'stun_port': n.get('stunport', 0)}
                                      for n in r.get('nodes') or []], key=lambda n: n['name'] or '')})
    want.sort(key=lambda r: r['id'])
    if served == want:
        print(f'served map == pinned file on every exposed field: {len(want)} regions, '
              f'{sum(len(r["nodes"]) for r in want)} nodes')
        return 0
    diff = [r['id'] for r, s in zip(want, served) if r != s] if len(want) == len(served) else 'region count'
    print(f'served map differs from the pinned file: {diff}')
    return 1


if __name__ == '__main__':
    cmd = sys.argv[1]
    sys.exit(summary(*sys.argv[2:4]) if cmd == 'summary' else pinned(*sys.argv[2:4]))
