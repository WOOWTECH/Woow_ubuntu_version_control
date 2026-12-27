#!/usr/bin/env python3
"""Merge the per-package result.json files of one workflow run into summary.json and a table.

    summarize.py <directory with the downloaded artifacts> <run URL> [matrix JSON]

result.json files are found at any depth: download-artifact puts each artifact in its own
sub-directory when the pattern matches several, but unpacks a single match directly into the
directory. With the matrix of the plan job, a job without a result.json is listed as "missing".
Exit 1 when any job did not pass, is missing or has two results, so the summary never reads
greener than the jobs.
"""
import json
import os
from pathlib import Path
import sys


def main():
    root, run_url = Path(sys.argv[1]), sys.argv[2]
    planned = json.loads(sys.argv[3])['include'] if len(sys.argv) > 3 and sys.argv[3] else []
    rows = []
    for result in sorted(root.rglob('result.json')):
        data = json.loads(result.read_text())
        meta = data.get('source') or {}
        proof = [s['step'] for s in data.get('steps', []) if s['required'] and s['rc'] == 0]
        rows.append({
            'package': data['package'],
            'job': data.get('job', data['package']),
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
    seen = {r['job'] for r in rows}
    for job in sorted(seen):
        twice = [r for r in rows if r['job'] == job]
        if len(twice) > 1:
            for r in twice:
                r['result'] = 'duplicate'
                r['problems'] = r['problems'] + ['two result.json files for this job']
    for job in planned:
        if job['name'] not in seen:
            rows.append({'package': job['id'], 'job': job['name'], 'repo': '', 'commit': '', 'ref': '',
                         'result': 'missing', 'required_steps_failed': [], 'problems': ['no result.json'],
                         'passed_steps': [], 'steps': [], 'containers': {}, 'http': {}, 'images': {},
                         'runner': {}, 'not_covered': [], 'images_note': ''})
    summary = {'run_url': run_url, 'packages': rows,
               'passed': sum(r['result'] == 'pass' for r in rows), 'total': len(rows)}
    (root / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    lines = [f'## Fresh-install runs ({summary["passed"]}/{summary["total"]} passed)', '',
             f'Run: {run_url}', '',
             '| Job | Repository | Commit | Result | Required steps that passed | Informational steps (rc) | Problems |',
             '| --- | --- | --- | --- | --- | --- | --- |']
    for r in rows:
        info = ', '.join(f"{s['step']} ({s['rc']})" for s in r['steps'] if not s['required'])
        lines.append(f"| {r['job']} | {r['repo']} | `{r['commit'][:12]}` | {r['result']} | "
                     f"{', '.join(r['passed_steps'])} | {info} | "
                     f"{'; '.join(r['problems'] + ['step failed: ' + s for s in r['required_steps_failed']])[:400]} |")
    text = '\n'.join(lines) + '\n'
    (root / 'summary.md').write_text(text)
    step_summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if step_summary:
        with open(step_summary, 'a') as f:
            f.write(text)
    print(text)
    return 0 if summary['passed'] == summary['total'] else 1


if __name__ == '__main__':
    sys.exit(main())
