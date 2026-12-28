"""ncstall.py of the update path: what the Nextcloud app did around install.sh's restart of Office and the gateway.

Every test writes made-up probe, marker and log files into a temporary results directory and reads the summary.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / 'ci/update-path/ncstall.py'
spec = importlib.util.spec_from_file_location('update_path_ncstall', TOOL)
ncstall = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ncstall)

T0 = 1798402598.0  # 2026-12-27T20:16:38Z


def iso(epoch):
    import datetime
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')


def read_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


class Base(unittest.TestCase):
    def setUp(self):
        self.res = tempfile.mkdtemp(prefix='ncstall.')
        self.addCleanup(shutil.rmtree, self.res, True)

    def write_jsonl(self, name, rows):
        with open(os.path.join(self.res, name), 'a', encoding='utf-8') as out:
            for row in rows:
                out.write(json.dumps(row) + '\n')

    def markers(self, step, start, end):
        self.write_jsonl('markers.jsonl', [{'step': step, 'event': 'start', 't': start},
                                           {'step': step, 'event': 'end', 't': end}])

    def status(self, start, end, down_from=None, down_to=None):
        rows, t = [], start
        while t <= end:
            ok = not (down_from is not None and down_from <= t < down_to)
            rows.append({'t': round(t, 3), 'ok': ok, 'code': 200 if ok else None, 'ms': 5 if ok else 2000,
                         'err': '' if ok else 'TimeoutError: timed out'})
            t += 0.25 if ok else 2.25
        self.write_jsonl('probe-nextcloud-status.jsonl', rows)

    def probes(self, start, end, slow_name_at=None, slow_ms=20000):
        rows = {'name': [], 'ip': [], 'lookup': []}
        t = start
        while t <= end:
            for service in ('db', 'redis'):
                for mode in rows:
                    ms = 3
                    if mode == 'name' and slow_name_at is not None and slow_name_at <= t < slow_name_at + 1:
                        ms = slow_ms
                    rows[mode].append({'probe': f'{mode}-{service}', 't': round(t, 3), 'ok': True, 'ms': ms, 'err': ''})
            t += 1.0
        for mode, data in rows.items():
            self.write_jsonl(f'ncprobe-{mode}.jsonl', data)

    def run_tool(self, *args, stdin=''):
        out, err = io.StringIO(), io.StringIO()
        old = ncstall.sys.stdin
        ncstall.sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = ncstall.main(list(args))
        finally:
            ncstall.sys.stdin = old
        return code, out.getvalue(), err.getvalue()


class Clean(Base):
    def test_words_stay_tokens_go(self):
        text = ncstall.clean('RedisException: php_network_getaddresses: getaddrinfo for nextcloud-redis failed: '
                             'Temporary failure in name resolution access_token=abc123 reqId aB3dE5fG7hJ9kL1mN2pQ4')
        self.assertIn('php_network_getaddresses', text)
        self.assertIn('access_token=<redacted>', text)
        self.assertIn('<long value>', text)
        self.assertNotIn('aB3dE5fG7hJ9kL1mN2pQ4', text)
        self.assertNotIn('abc123', text)

    def test_long_messages_are_shortened(self):
        self.assertEqual(len(ncstall.clean('x ' * 400, 100)), 100)


class LogSince(Base):
    def test_only_entries_since_the_time_are_kept(self):
        lines = [json.dumps({'time': iso(T0 - 60), 'level': 3, 'message': 'old'}),
                 json.dumps({'time': iso(T0 + 5), 'level': 3, 'message': 'new'}),
                 'not json', json.dumps({'level': 2, 'message': 'no time'}), '']
        code, out, err = self.run_tool('log-since', '--since', str(T0), stdin='\n'.join(lines) + '\n')
        self.assertEqual(code, 0)
        self.assertEqual([json.loads(l)['message'] for l in out.splitlines()], ['new'])
        self.assertIn('1 log entries since then, 2 line(s) without a readable time', err)


class Window(Base):
    def test_a_stall_with_slow_lookups_by_name(self):
        self.markers('step3', T0, T0 + 38)
        self.status(T0 - 10, T0 + 70, down_from=T0 + 7.3, down_to=T0 + 27.3)
        self.probes(T0 - 10, T0 + 70, slow_name_at=T0 + 7)
        log = os.path.join(self.res, 'nextcloud-log-step3.jsonl')
        self.write_jsonl('nextcloud-log-step3.jsonl', [
            {'time': iso(T0 + 27), 'level': 3, 'app': 'remote', 'message': 'getaddrinfo failed',
             'exception': {'Exception': 'RedisException', 'Message': 'php_network_getaddresses: getaddrinfo for '
                           'nextcloud-redis failed: Temporary failure in name resolution'}},
            {'time': iso(T0 + 28), 'level': 1, 'app': 'core', 'message': 'info only'},
            {'time': iso(T0 - 300), 'level': 3, 'app': 'core', 'message': 'before the window'}])
        out_json = os.path.join(self.res, 'w.json')
        code, out, _ = self.run_tool('window', '--res', self.res, '--step', 'step3', '--log', log, '--json', out_json)
        self.assertEqual(code, 0, out)
        head = out.splitlines()[0]
        self.assertIn('status.php through the gateway: longest outage 20.2 s', head)
        self.assertIn('connect by name (lookup, TCP, first answer): 2 bad of', head)
        self.assertIn('connect by address (no lookup): 0 bad of', head)
        self.assertIn('Nextcloud log: 1 warning(s) or worse', head)
        self.assertIn('1x error [remote] getaddrinfo failed <- RedisException: php_network_getaddresses', out)
        report = read_json(out_json)
        self.assertEqual(report['probes']['name-redis']['longest_ms'], 20000)
        self.assertEqual(report['probes']['name-redis']['first_bad_s'], 7.0)
        self.assertEqual(report['log']['entries'], 2)

    def test_missing_files_are_reported_not_fatal(self):
        self.markers('step3', T0, T0 + 30)
        code, out, _ = self.run_tool('window', '--res', self.res, '--step', 'step3')
        self.assertEqual(code, 0, out)
        self.assertIn('longest outage not measured', out)
        self.assertIn('no samples', out)

    def test_no_markers(self):
        code, out, _ = self.run_tool('window', '--res', self.res, '--step', 'step3')
        self.assertEqual(code, 1)


class Runs(Base):
    def install_log(self, name, lines):
        path = os.path.join(self.res, name)
        with open(path, 'w', encoding='utf-8') as out:
            out.write('\n'.join(lines) + '\n')
        return path

    def test_totals_of_the_measurement(self):
        restart = 'install.sh: restarting (changed): nextcloud-office.service nextcloud-gateway.service'
        healthy = 'install.sh: nextcloud is installed and healthy at http://127.0.0.1:18081/'
        stopped = 'install.sh: status.php: version 35.0.1, maintenance false'
        start = T0
        for n, (rc, stall) in enumerate(((0, None), (1, 38.0), (0, 20.0)), 1):
            self.markers(f'ncrun{n}', start, start + 40)
            down = (start + 4, start + 4 + stall) if stall else (None, None)
            self.status(start - 5, start + 60, *down)
            self.probes(start - 5, start + 60, slow_name_at=start + 5 if stall else None)
            first = self.install_log(f'measure-run{n}.log', [restart, stopped] if rc else [restart, stopped, healthy])
            args = ['record', '--res', self.res, '--run', str(n), '--direction', 'forward' if n % 2 else 'back',
                    '--commit', 'a' * 40, '--rc', str(rc), '--log', first, '--start', str(start),
                    '--aardvark-before', '100', '--aardvark-after', '100']
            if rc:
                again = self.install_log(f'measure-run{n}-again.log', ['install.sh: nextcloud: nothing to restart or '
                                                                       'start', stopped, healthy])
                args += ['--again', '0', '--again-log', again]
            code, out, _ = self.run_tool(*args)
            self.assertEqual(code, 0, out)
            start += 100
        out_json = os.path.join(self.res, 'summary.json')
        code, out, _ = self.run_tool('runs', '--res', self.res, '--count', '3', '--json', out_json)
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith('install.sh stopped in 1 of 3 runs (forward 0 of 2, back 1 of 1); run again '
                                       'healthy in 1 of 1; status.php outage over 10 s in 2 of 3'), out)
        self.assertIn('run 2 back', out)
        self.assertIn('last line: install.sh: status.php: version 35.0.1, maintenance false', out)
        totals = read_json(out_json)
        self.assertEqual((totals['runs'], totals['samples'], totals['stopped'], totals['recovered']), (3, 3, 1, 1))
        self.assertEqual(totals['runs_bad_by_name'], 2)
        self.assertEqual(totals['runs_bad_by_address'], 0)
        self.assertFalse(totals['per_run'][0]['aardvark_changed'])

    def test_a_run_that_restarted_nothing_is_not_a_sample(self):
        self.markers('ncrun1', T0, T0 + 20)
        log = self.install_log('measure-run1.log', ['install.sh: nextcloud: nothing to restart or start',
                                                    'install.sh: nextcloud is installed and healthy at x'])
        self.run_tool('record', '--res', self.res, '--run', '1', '--direction', 'forward', '--commit', 'b' * 40,
                      '--rc', '0', '--log', log, '--start', str(T0))
        code, out, _ = self.run_tool('runs', '--res', self.res, '--count', '1', '--json',
                                     os.path.join(self.res, 's.json'))
        self.assertEqual(code, 0, out)
        self.assertIn('not a sample', out)
        self.assertEqual(read_json(os.path.join(self.res, 's.json'))['samples'], 0)


if __name__ == '__main__':
    unittest.main()
