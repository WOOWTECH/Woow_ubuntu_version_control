#!/usr/bin/env python3
"""Download one vendor file and keep it only when its size and SHA-256 match.

build.py runs this before it installs the file (a package with apt-get, or an apt
keyring or source list), so a file whose digest differs from provenance.json is
never installed. The download goes to a private partial file that is promoted
only after the check; on a mismatch nothing is left behind. Runs as the service
account, never as root; prints no file contents.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import sys
import urllib.request

CHUNK = 1024 * 1024


def fetch(url, sha256, size, output, opener=urllib.request.urlopen):
    """Return None when output holds exactly the expected bytes, else the reason it does not."""
    if not url.startswith('https://'):
        return 'only https URLs are fetched'
    if not re.fullmatch('[0-9a-f]{64}', sha256) or size <= 0:
        return 'a SHA-256 and a size are required'
    output = Path(output)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = output.with_name(output.name + '.partial')
    partial.unlink(missing_ok=True)
    output.unlink(missing_ok=True)
    digest, received = hashlib.sha256(), 0
    try:
        with opener(url, timeout=120) as response, open(partial, 'xb') as stream:
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                received += len(chunk)
                if received > size:
                    break
                digest.update(chunk)
                stream.write(chunk)
    except OSError as error:
        partial.unlink(missing_ok=True)
        return 'download failed: ' + type(error).__name__
    if received != size or digest.hexdigest() != sha256:
        partial.unlink(missing_ok=True)
        return f'size or SHA-256 differs from provenance.json ({received} bytes received); nothing kept'
    os.chmod(partial, 0o644)  # apt reads it as root; the folder stays private
    partial.replace(output)
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--size', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        print('REFUSED: run as the image service account, not root.', file=sys.stderr)
        return 2
    problem = fetch(args.url, args.sha256, args.size, args.output)
    if problem:
        print('REFUSED: ' + args.output.name + ': ' + problem, file=sys.stderr)
        return 1
    print('verified ' + args.output.name + ' (' + str(args.size) + ' bytes, sha256 ' + args.sha256[:12] + ')')
    return 0


if __name__ == '__main__':
    sys.exit(main())
