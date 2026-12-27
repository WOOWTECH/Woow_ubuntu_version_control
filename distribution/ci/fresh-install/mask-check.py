#!/usr/bin/env python3
"""Checks of mask-experiment.sh (CI only). Prints and writes counts and verdicts, never values.

    mask-check.py <work dir> <exit status of the inner collect.sh> <result json> <config dir>
                  <exit status of the collect.sh run with the failing file scrub>

<work dir>/expected holds the generated values (value-*; value-url and value-urlenv are the
passwords inside the URLs) and the secret texts (secret-*); <work dir>/console.txt is the captured
console output of the inner collect.sh run, whose RUNNER_TEMP was <work dir>/inner;
<work dir>/console-broken.txt that of the run with the failing file scrub (RUNNER_TEMP
<work dir>/inner-broken); <config dir> is the directory whose */*.env files collect.sh reads
($HOME/.config on the runner).
"""
import importlib.util
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('fresh_install_credentials', HERE / 'credentials.py')
cred = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cred)


def main(argv):
    work, inner_rc, result_path, config_dir = Path(argv[1]), int(argv[2]), Path(argv[3]), Path(argv[4])
    broken_rc = int(argv[5])
    expected = work / 'expected'
    values = [p.read_text() for p in sorted(expected.glob('value-*'))]
    secrets = {p.name.removeprefix('secret-'): p.read_text() for p in sorted(expected.glob('secret-*'))}
    must_mask = set(values)
    for text in secrets.values():
        must_mask.update(line.strip() for line in text.splitlines() if len(line.strip()) >= cred.MIN_LENGTH)
    checks = {}

    checks['inner collect.sh exited 0'] = inner_rc == 0

    console = (work / 'console.txt').read_text(errors='replace').splitlines()
    at = next((i for i, line in enumerate(console) if cred.SUMMARY.fullmatch(line)), None)
    before = console[:at] if at is not None else console
    commands = [line for line in before if line.startswith(cred.MASK_PREFIX)]
    checks['a "masked N" line was printed'] = at is not None
    checks['only mask commands before it'] = at is not None and len(commands) == len(before)
    masks = {c[len(cred.MASK_PREFIX):].replace('%25', '%') for c in commands}
    missing = sorted(must_mask - masks)
    checks['every secret line and generated value has its own mask'] = not missing
    url_passwords = {(expected / f'value-{name}').read_text() for name in ('url', 'urlenv')}
    checks['the passwords inside the URLs (secret, env file) have their own masks'] = url_passwords <= masks

    logs = work / 'inner/fresh-out'
    files = [p for p in logs.rglob('*') if p.is_file()]
    leaked = [p.name for p in files if any(v in p.read_text(errors='replace') for v in sorted(must_mask))]
    printer = logs / 'logs/container-fresh-mask-printer.log'
    printed = printer.read_text(errors='replace') if printer.is_file() else ''
    checks['the printing container log was collected and scrubbed'] = printer.is_file() and '***' in printed
    checks['no collected file holds a secret line or a value'] = bool(files) and not leaked

    values_dir = work / 'inner/credential-values'
    collected = cred.collect_values(values_dir, config_dir)
    # The masking code before this fix: one command per value, multi-line values included. The
    # summary has the current form and a matching count, so only the extra lines can stop it.
    old_output = ''.join(cred.MASK_PREFIX + v + '\n' for v in collected)
    old_output += f'masked {len(collected)} generated credential values ({len(collected)} single-line masks)\n'
    out = io.StringIO()
    old_rc = cred.guard(io.BytesIO(old_output.encode()), out)
    shown = [line for line in out.getvalue().splitlines()
             if not line.startswith(cred.MASK_PREFIX) and line.strip() in must_mask]
    checks['negative control: the guard stops the output of the masking code before this fix'] = old_rc == 1 and not shown

    # The run whose file scrub failed: no log printed, none left in the artifact directory.
    broken_console = (work / 'console-broken.txt').read_text(errors='replace').splitlines()
    broken_other = [line for line in broken_console
                    if not line.startswith(cred.MASK_PREFIX) and not cred.SUMMARY.fullmatch(line)]
    broken_out = work / 'inner-broken/fresh-out'
    broken_files = [p for p in broken_out.rglob('*') if p.is_file()]
    checks['failing file scrub: collect.sh failed'] = broken_rc != 0
    checks['failing file scrub: no log printed'] = (
        not any(line.startswith('::group::') for line in broken_console)
        and not any(v in line for line in broken_other for v in must_mask))
    checks['failing file scrub: no log left for the upload'] = (
        not (broken_out / 'logs').exists()
        and not any(v in p.read_text(errors='replace') for p in broken_files for v in must_mask))

    result = {
        'checks': checks,
        'counts': {
            'generated values': len(values), 'secrets': len(secrets),
            'strings that must be masked': len(must_mask), 'mask commands printed': len(commands),
            'missing masks': len(missing), 'collected files': len(files), 'files with a leak': len(leaked),
            'values collected by credentials.py': len(collected),
            'failing-scrub run: console lines besides the masks': len(broken_other),
            'failing-scrub run: files left in the artifact directory': len(broken_files),
        },
        'result': 'pass' if all(checks.values()) else 'fail',
    }
    result_path.write_text(json.dumps(result, indent=2) + '\n')
    for name, ok in checks.items():
        print(f'{"ok  " if ok else "FAIL"} {name}')
    print(json.dumps(result['counts']))
    print(f'mask self-test: {result["result"]}')
    return 0 if result['result'] == 'pass' else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
