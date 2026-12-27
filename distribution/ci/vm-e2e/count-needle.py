#!/usr/bin/env python3
"""Count the occurrences of a needle in a byte stream (standard input) in bounded memory.

The harness pipes the decompressed golden image (the whole disk) through this. grep -c -a
is not usable there: it holds a whole "line" in memory, and a disk image has gigabytes of
zero bytes without a newline, so grep takes all the runner's memory (iteration 1 of the
VM end-to-end run was cancelled that way). This reads fixed-size chunks and carries only
the needle length minus one byte from one chunk to the next.

The needle comes from the environment variable NEEDLE, never from the command line, and is
never printed. Prints the count; exit 2 when NEEDLE is missing or empty.
"""
import os
import sys

CHUNK = 8 * 1024 * 1024


def count(stream, needle, chunk=CHUNK):
    if not needle:
        raise ValueError('empty needle')
    keep = len(needle) - 1
    carried = b''
    total = 0
    while True:
        block = stream.read(chunk)
        if not block:
            return total
        data = carried + block
        total += data.count(needle)
        # A match needs len(needle) bytes, so the carried bytes can never hold a whole match
        # again: nothing is counted twice, and a match across the boundary is counted once.
        carried = data[-keep:] if keep else b''


def main(environ=None, stdin=None, stdout=None):
    environ = os.environ if environ is None else environ
    needle = environ.get('NEEDLE', '').encode()
    if not needle:
        print('NEEDLE is not set', file=sys.stderr)
        return 2
    stream = stdin if stdin is not None else sys.stdin.buffer
    print(count(stream, needle), file=stdout or sys.stdout)
    return 0


if __name__ == '__main__':
    sys.exit(main())
