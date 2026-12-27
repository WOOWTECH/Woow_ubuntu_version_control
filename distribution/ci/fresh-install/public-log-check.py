#!/usr/bin/env python3
"""Check public job logs of a fresh-install run: from the start of the collect step to its line
"masked N generated credential values ...", the log must show nothing. GitHub hides the
'::add-mask::' commands themselves, so any line there is output that was printed before the
masks existed (in run 52105140803 these were the second and later lines of multi-line secrets).

    public-log-check.py <job log | -> [<label>]
    public-log-check.py --dir <directory with one <job name>.log per job>

Prints one line per log with counts only, never log content. Exit 1 when a log shows a line in
that range, has no collect step, or the collect step never reached its "masked N" line.
"""
import re
import sys
from pathlib import Path

STAMP = re.compile(r'^﻿?[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z ?')
COLLECT = re.compile(r'^##\[group\]Run bash distribution/ci/fresh-install/collect\.sh( |$)')
NEXT_STEP = re.compile(r'^##\[group\]Run ')
MASKED = re.compile(r'^masked ([0-9]+) generated credential values( \(([0-9]+) single-line masks\))?$')


def check(lines):
    """(ok, detail) for one job log given as a list of lines."""
    texts = [STAMP.sub('', line.rstrip('\r\n'), count=1) for line in lines]
    starts = [i for i, text in enumerate(texts) if COLLECT.match(text)]
    if not starts:
        return False, 'no collect step in this log'
    details = []
    for start in starts:
        end = next((i for i in range(start + 1, len(texts)) if texts[i] == '##[endgroup]'), None)
        if end is None:
            return False, 'the collect step header never ended'
        shown = 0
        for text in texts[end + 1:]:
            match = MASKED.match(text)
            if match:
                break
            if NEXT_STEP.match(text):
                match = None
                break
            shown += 1
        else:
            match = None
        if match is None:
            return False, f'no "masked N" line after the start of the collect step ({shown} line(s) shown, not printed here)'
        if shown:
            return False, f'{shown} line(s) shown between the start of the collect step and "masked {match[1]}" (not printed here)'
        masks = f', {match[3]} single-line masks' if match[3] else ''
        details.append(f'nothing shown before "masked {match[1]}"{masks}')
    return True, '; '.join(details)


def main(argv):
    if len(argv) == 3 and argv[1] == '--dir':
        logs = sorted(Path(argv[2]).glob('*.log'))
        if not logs:
            print(f'no job logs in {argv[2]}')
            return 1
        items = [(path.stem, path.read_text(encoding='utf-8', errors='replace').splitlines(True)) for path in logs]
    elif len(argv) in (2, 3):
        source = sys.stdin if argv[1] == '-' else open(argv[1], encoding='utf-8', errors='replace')
        items = [(argv[2] if len(argv) == 3 else argv[1], source.readlines())]
    else:
        sys.stderr.write(__doc__)
        return 2
    failed = 0
    for label, lines in items:
        ok, detail = check(lines)
        failed += not ok
        print(f'{"ok  " if ok else "FAIL"} {label}: {detail}')
    if len(items) > 1:
        print(f'{len(items) - failed} of {len(items)} job log(s) passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
