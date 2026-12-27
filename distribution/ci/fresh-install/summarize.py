#!/usr/bin/env python3
"""Merge the per-package result.json files of one workflow run into summary.json and a table.

    summarize.py <directory with one sub-directory per downloaded artifact> <run URL>
"""
import json
import os
from pathlib import Path
import sys


def main():
    root, run_url = Path(sys.argv[1]), sys.argv[2]
    rows = []
    for result in sorted(root.glob('*/result.json')):
        data = json.loads(result.read_text())
        meta = data.get('source') or {}
        proof = [s['step'] for s in data.get('steps', []) if s['required'] and s['rc'] == 0]
        rows.append({
            'package': data['package'],
            'repo': meta.get('repo', data.get('repo')),
            'commit': meta.get('commit', ''),
            'ref': meta.get('ref', ''),
            'result': data.get('result'),
            'required_steps_failed': data.get('required_steps_failed', []),
            'problems': data.get('problems', []),
            'passed_steps': proof,
            'steps': data.get('steps', []),
            'containers': data.get('checks', {}).get('containers', {}),
            'http': data.get('checks', {}).get('http', {}),
            'images': data.get('images', {}),
            'runner': data.get('runner', {}),
            'not_covered': data.get('not_covered', []),
            'images_note': data.get('images_note', ''),
        })
    summary = {'run_url': run_url, 'packages': rows,
               'passed': sum(r['result'] == 'pass' for r in rows), 'total': len(rows)}
    (root / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    lines = [f'## Fresh-install runs ({summary["passed"]}/{summary["total"]} passed)', '',
             f'Run: {run_url}', '',
             '| Package | Repository | Commit | Result | Steps that passed | Problems |',
             '| --- | --- | --- | --- | --- | --- |']
    for r in rows:
        lines.append(f"| {r['package']} | {r['repo']} | `{r['commit'][:12]}` | {r['result']} | "
                     f"{', '.join(r['passed_steps'])} | {'; '.join(r['problems'] + ['step failed: ' + s for s in r['required_steps_failed']])[:400]} |")
    text = '\n'.join(lines) + '\n'
    (root / 'summary.md').write_text(text)
    step_summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if step_summary:
        with open(step_summary, 'a') as f:
            f.write(text)
    print(text)


if __name__ == '__main__':
    main()
