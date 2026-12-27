#!/usr/bin/env python3
"""CI only (throwaway runner): watch, from inside omnigent-server, what scripts/admin-sync.py needs.

While the omnigent package installs, once a second: does the database host name resolve in the
server container, and does a new database connection open? scripts/admin-sync.sh runs a new
Python process in that container right after /health answers, so a short window in which new
processes cannot resolve or reach omnigent-postgres fails the install, while the server (which
keeps its pooled connections) stays healthy. The probe lines make such a window visible.

    omnigent-db-watch.py <log file> <stop file> [max seconds]

One JSON line per probe (UTC time with milliseconds, the same clock as the step logs). The
database URL goes from the podman secret to the container on stdin: never in argv, never
written. Only exception classes and messages are logged (they carry no password); addresses are
counted, not printed. The logs are scrubbed of every secret value before they are printed.
"""
import datetime
import json
import subprocess
import sys
import time
from pathlib import Path

PROBE = r'''
import json, socket, sys
url = sys.stdin.readline().strip()
out = {}
try:
    infos = socket.getaddrinfo("omnigent-postgres", 5432, proto=socket.IPPROTO_TCP)
    out["dns"] = "ok (%d address%s)" % (len({i[4][0] for i in infos}), "" if len({i[4][0] for i in infos}) == 1 else "es")
except Exception as error:
    out["dns"] = "%s: %s" % (type(error).__name__, str(error)[:200])
if url:
    try:
        import psycopg
        from sqlalchemy.engine import make_url
        u = make_url(url)
        with psycopg.connect(host=u.host, port=u.port or 5432, user=u.username, password=u.password,
                             dbname=u.database, connect_timeout=5) as connection:
            connection.execute("select 1")
        out["db"] = "ok"
    except Exception as error:
        out["db"] = "%s: %s" % (type(error).__name__, " ".join(str(error).split())[:300])
else:
    out["db"] = "no database URL secret yet"
print(json.dumps(out))
'''


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M:%S.%f')[:-3]


def run(args, **kwargs):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=30, **kwargs)
    except subprocess.TimeoutExpired:
        return None


def main():
    log, stop = Path(sys.argv[1]), Path(sys.argv[2])
    limit = int(sys.argv[3]) if len(sys.argv) > 3 else 1500
    started = time.monotonic()
    last_state = None
    with log.open('a') as out:
        while not stop.exists() and time.monotonic() - started < limit:
            state = run(['podman', 'inspect', '--format', '{{.State.Running}}', 'omnigent-server'])
            running = state is not None and state.returncode == 0 and state.stdout.strip() == 'true'
            if not running:
                if last_state != 'not running':
                    out.write(json.dumps({'t': now(), 'server': 'not running'}) + '\n')
                    out.flush()
                last_state = 'not running'
                time.sleep(1)
                continue
            last_state = 'running'
            secret = run(['podman', 'secret', 'inspect', '--showsecret', '--format', '{{.SecretData}}',
                          'omnigent-database-url'])
            url = secret.stdout.strip() if secret is not None and secret.returncode == 0 else ''
            probe = run(['podman', 'exec', '-i', 'omnigent-server', 'python', '-I', '-c', PROBE], input=url + '\n')
            url = ''
            record = {'t': now()}
            if probe is None:
                record['probe'] = 'podman exec timed out after 30 s'
            else:
                record['rc'] = probe.returncode
                text = probe.stdout.strip().splitlines()
                try:
                    record.update(json.loads(text[-1]) if text else {'probe': 'no answer'})
                except ValueError:
                    record['probe'] = 'unreadable answer'
                if probe.returncode != 0:
                    record['stderr'] = ' '.join(probe.stderr.split())[-300:]
            out.write(json.dumps(record) + '\n')
            out.flush()
            time.sleep(1)
        out.write(json.dumps({'t': now(), 'watch': 'stopped'}) + '\n')


if __name__ == '__main__':
    main()
