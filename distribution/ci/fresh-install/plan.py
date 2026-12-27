#!/usr/bin/env python3
"""Print the GitHub Actions matrix of fresh-install jobs (one per package entry and repeat).

Which entries run: the --only list (workflow_dispatch input), else run-only.txt next to this
file (one id per line, # comments; empty = every entry). Packages that already passed are not
re-run: earlier runs keep their result and run URL in the acceptance record.
"""
import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--only', default='')
    args = parser.parse_args()
    packages = json.loads((HERE / 'packages.json').read_text())['packages']
    wanted = [x.strip() for x in args.only.split(',') if x.strip()]
    if not wanted:
        listing = HERE / 'run-only.txt'
        if listing.is_file():
            for line in listing.read_text().splitlines():
                line = line.split('#', 1)[0].strip()
                if line:
                    wanted.append(line)
    unknown = [x for x in wanted if x not in packages]
    if unknown:
        raise SystemExit('unknown package ids: ' + ', '.join(unknown))
    ids = wanted or list(packages)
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


if __name__ == '__main__':
    main()
