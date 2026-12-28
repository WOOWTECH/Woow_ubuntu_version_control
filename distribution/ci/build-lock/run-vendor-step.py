#!/usr/bin/env python3
"""CI only (a throwaway GitHub runner): run one vendor step of build-plan.json for real.

The commands are build.py's own (Build.commands, run by Build.execute with the real runner):
fetch-verified.py downloads the package and keeps it only when size and SHA-256 match
provenance.json, then sudo apt-get installs it and the staged file is removed. The step
must not be blocked. build.py's preflight and build marker are not used: they refuse
any machine that is not a fresh build machine, and this runner is thrown away after the job.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('woow_build_ci', REPO / 'distribution/image/build.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', help='a build-plan.json step of a vendor kind (remote, vendor)')
    parser.add_argument('--i-am-a-throwaway-ci-runner', action='store_true', required=True)
    args = parser.parse_args(argv)
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        print('REFUSED: this runs only inside a GitHub Actions job.', file=sys.stderr)
        return 2
    options = argparse.Namespace(materials=Path('/nonexistent'), address=None, brand=None, dry_run=False,
                                 plan_only=False, only=[args.step], force=None, allow_pending=True, allow_dirty=False,
                                 temporary_sudo=False, min_free_gib=0, step_timeout=1800)
    builder = build.Build(options, marked=lambda: True)
    numbered = [(n, s) for n, s in enumerate(builder.plan['steps'], 1) if s['id'] == args.step]
    if len(numbered) != 1 or numbered[0][1]['kind'] not in build.VENDOR_SECTIONS:
        print(f'REFUSED: {args.step} is not one vendor step of build-plan.json', file=sys.stderr)
        return 2
    number, step = numbered[0]
    if builder.blocked(step):
        print('REFUSED: ' + builder.blocked(step), file=sys.stderr)
        return 1
    commands = [[str(a) for a in c] for c in builder.commands(step)]
    builder.execute(step, number)
    log = next((builder.state / 'logs').glob(f'{number:02d}-{step["id"]}.log'))
    print(log.read_text())
    print(json.dumps({'step': step['id'], 'kind': step['kind'], 'commands': commands, 'done': builder.done(step)},
                     indent=2))
    return 0 if builder.done(step) else 1


if __name__ == '__main__':
    sys.exit(main())
