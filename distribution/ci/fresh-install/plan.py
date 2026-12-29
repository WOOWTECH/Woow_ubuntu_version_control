#!/usr/bin/env python3
"""Print the GitHub Actions matrices: fresh-install jobs (one per package entry and repeat) and
experiments.

What runs: the --only list (workflow_dispatch input), else run-only.txt next to this file (one id
per line, # comments). A package id runs that package; "experiment:<name>" runs
<name>-experiment.sh (see EXPERIMENTS); the single id "none" runs nothing (for a commit that
changes only documentation or the post-run tools). With no list at all, every package runs and
no experiment. Packages that already passed are not re-run: earlier runs keep their result and run
URL in the acceptance record.
"""
import argparse
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPERIMENTS = {'dns-join', 'bridge-mac', 'mask'}  # distribution/ci/fresh-install/<name>-experiment.sh


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--only', default='')
    args = parser.parse_args()
    # FRESH_PACKAGES_FILE: another entry list (wave-candidate runs); default packages.json here.
    packages = json.loads(Path(os.environ.get('FRESH_PACKAGES_FILE') or HERE / 'packages.json').read_text())['packages']
    wanted = [x.strip() for x in args.only.split(',') if x.strip()]
    if not wanted:
        listing = HERE / 'run-only.txt'
        if listing.is_file():
            for line in listing.read_text().splitlines():
                line = line.split('#', 1)[0].strip()
                if line:
                    wanted.append(line)
    if wanted == ['none']:
        print('matrix=' + json.dumps({'include': []}, separators=(',', ':')))
        print('count=0')
        print('experiments=[]')
        return
    experiments = [x.removeprefix('experiment:') for x in wanted if x.startswith('experiment:')]
    ids = [x for x in wanted if not x.startswith('experiment:')]
    unknown = [x for x in ids if x not in packages] + [x for x in experiments if x not in EXPERIMENTS]
    if unknown:
        raise SystemExit('unknown package or experiment ids: ' + ', '.join(unknown))
    if not wanted:
        ids = list(packages)
    include = []
    for i in ids:
        # "repeat": n runs the entry on n separate fresh runners (jobs <id>-1 .. <id>-n), to tell a
        # deterministic failure from an intermittent one.
        repeat = int(packages[i].get('repeat', 1))
        names = [i] if repeat == 1 else [f'{i}-{n}' for n in range(1, repeat + 1)]
        include += [{'id': i, 'name': name, 'disk': packages[i].get('disk', 'normal'),
                     'timeout': int(packages[i].get('timeout', 60))} for name in names]
    print('matrix=' + json.dumps({'include': include}, separators=(',', ':')))
    print('count=' + str(len(include)))
    print('experiments=' + json.dumps(experiments, separators=(',', ':')))


if __name__ == '__main__':
    main()
