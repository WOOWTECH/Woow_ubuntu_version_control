#!/usr/bin/env python3
"""Paste a block into an interactive bash, the way the owner does it in the Cockpit terminal.

  sudo python3 -I ptypaste.py --user <account> --paste <file> [--timeout <s>] > terminal.log

Run as root (it reads the clipboard text, then drops to <account> for the shell). It starts `bash --norc
--noprofile -i` as <account> in a new pseudo-terminal with that account's own home as working directory, waits
for the prompt, and pastes the text like xterm.js (the Cockpit terminal) does: line ends become carriage returns,
and when the shell turned bracketed paste mode on (readline prints ESC [?2004h) the text is wrapped in the
bracketed paste markers. Then it presses Enter once, waits until the command it started has finished, and types
`exit $?`, so its own exit status is the pasted command's. Nothing is typed while the command runs (sudo's
use_pty would take typed-ahead input). Everything the terminal shows goes to stdout; progress goes to stderr.
"""
import argparse
import errno
import fcntl
import os
import pty
import pwd
import select
import signal
import struct
import sys
import termios
import time

PROMPT = b'ci-terminal$ '


def children(pid):
    found = []
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            with open(f'/proc/{name}/stat', encoding='utf-8', errors='replace') as handle:
                stat = handle.read()
        except OSError:
            continue
        fields = stat.rsplit(')', 1)[-1].split()
        if len(fields) > 1 and fields[1] == str(pid):
            found.append(int(name))
    return found


def foreground(fd):
    """The terminal's foreground process group: the shell's own while it waits at its prompt."""
    try:
        return os.tcgetpgrp(fd)
    except OSError:
        return None


def log(message):
    print(f'[ptypaste {time.strftime("%H:%M:%S")}] {message}', file=sys.stderr, flush=True)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument('--user', required=True)
    parser.add_argument('--paste', required=True)
    parser.add_argument('--timeout', type=float, default=1100.0)
    parser.add_argument('--env', action='append', default=[], help='KEY=VALUE for the shell (tests)')
    args = parser.parse_args(argv)
    account = pwd.getpwnam(args.user)
    if os.geteuid() != 0 and os.geteuid() != account.pw_uid:
        print('run as root (it drops to --user for the shell)', file=sys.stderr)
        return 2
    with open(args.paste, 'rb') as handle:
        text = handle.read()
    pid, fd = pty.fork()
    if pid == 0:  # the shell, as the account, in its own home
        if os.geteuid() == 0:
            os.initgroups(account.pw_name, account.pw_gid)
            os.setgid(account.pw_gid)
            os.setuid(account.pw_uid)
        os.chdir(account.pw_dir)
        env = {'HOME': account.pw_dir, 'USER': account.pw_name, 'LOGNAME': account.pw_name, 'SHELL': '/bin/bash',
               'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin', 'TERM': 'xterm-256color',
               'LANG': 'C.UTF-8', 'PS1': PROMPT.decode()}
        env.update(item.split('=', 1) for item in args.env)
        os.execve('/bin/bash', ['bash', '--norc', '--noprofile', '-i'], env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 200, 0, 0))
    out = sys.stdout.buffer
    deadline = time.time() + args.timeout
    seen = b''
    state = 'wait-prompt'
    pending = b''
    started_at = last_output = time.time()
    while True:
        now = time.time()
        if now > deadline:
            log(f'timeout after {args.timeout:.0f} s in state {state}; stopping the shell')
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
            os.waitpid(pid, 0)
            return 124
        if state == 'wait-prompt' and (PROMPT in seen or now - started_at > 15):
            bracketed = b'\x1b[?2004h' in seen
            pending = text.replace(b'\r\n', b'\n').replace(b'\n', b'\r')
            if bracketed:
                pending = b'\x1b[200~' + pending + b'\x1b[201~'
            pending += b'\r'  # the owner presses Enter after the paste
            log(f'prompt seen; pasting {len(text)} bytes (bracketed paste: {"yes" if bracketed else "no"}), then Enter')
            state = 'pasting'
        elif state == 'pasted':
            if foreground(fd) not in (None, pid) or children(pid):
                log(f'the pasted command runs (children of the shell: {children(pid)})')
                state = 'running'
                started_at = now
            elif now - started_at > 10 and now - last_output > 1.0:
                log('the shell is back at its prompt (the command was short or did not start)')
                state = 'finished'
        elif state == 'running' and foreground(fd) in (None, pid) and not children(pid):
            log(f'the pasted command finished after {now - started_at:.1f} s')
            state = 'finished'
        elif state == 'finished' and now - last_output > 1.0:
            os.write(fd, b'exit $?\r')
            log('typed exit $?')
            state = 'exiting'
        wlist = [fd] if state == 'pasting' and pending else []
        try:
            readable, writable, _ = select.select([fd], wlist, [], 0.2)
        except InterruptedError:
            continue
        if fd in readable:
            try:
                chunk = os.read(fd, 65536)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                chunk = b''
            if not chunk:
                break
            out.write(chunk)
            out.flush()
            seen = (seen + chunk)[-8192:]
            last_output = time.time()
        if fd in writable and pending:
            written = os.write(fd, pending[:512])
            pending = pending[written:]
            if not pending:
                state = 'pasted'
                started_at = time.time()
    _, status = os.waitpid(pid, 0)
    code = os.waitstatus_to_exitcode(status)
    log(f'the shell exited with {code}')
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
