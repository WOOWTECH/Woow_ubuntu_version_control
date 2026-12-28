#!/usr/bin/env python3
"""Run the package's Cockpit settings entry point (scripts/settings.py get) as the owner.

Read-only. Passes when the answer is ok, reports the installed package, and the engine version
equals the vendored engine's ENGINE_VERSION. Prints only those fields: never the values (the
answer can carry settings, including masked password fields).
"""
import json
from pathlib import Path
import re
import subprocess
import sys


def main():
    src = Path(sys.argv[1])
    declared = re.search(r"^ENGINE_VERSION = '([0-9.]+)'", (src / 'scripts/lib/woow_app_settings.py').read_text(), re.M)
    proc = subprocess.run(['/usr/bin/python3', '-I', str(src / 'scripts/settings.py'), 'get'],
                          capture_output=True, text=True, timeout=120)
    try:
        answer = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print(f'settings.py get: rc={proc.returncode}, no JSON answer')
        return 1
    summary = {
        'rc': proc.returncode,
        'ok': answer.get('ok'),
        'engine': answer.get('engine'),
        'engine_declared': declared[1] if declared else None,
        'app': answer.get('app'),
        'installed': answer.get('installed'),
        'fields': len(answer.get('fields') or []),
        'problems': sorted((answer.get('problems') or {}).keys()),
    }
    print(json.dumps(summary, indent=2))
    good = proc.returncode == 0 and answer.get('ok') is True and summary['engine'] == summary['engine_declared'] \
        and bool(answer.get('installed')) and not summary['problems']
    return 0 if good else 1


if __name__ == '__main__':
    sys.exit(main())
