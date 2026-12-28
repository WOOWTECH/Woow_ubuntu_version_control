"""Tests of the update-path harness pieces for the package candidates run (CI tools; stdlib only)."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / 'ci' / 'update-path'


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dryrun_gate = load('update_path_dryrun_gate', 'dryrun_gate.py')
emqxcheck = load('update_path_emqxcheck', 'emqxcheck.py')
bridgewatch = load('update_path_bridgewatch', 'bridgewatch.py')
candidates = load('update_path_candidates', 'candidates.py')
aggregate = load('update_path_aggregate', 'aggregate.py')
mqttlite = load('update_path_mqttlite', 'mqttlite.py')

EMQX_COMMON_LOG = """install.sh: podman 4.9.3 (>= 4.9)
install.sh: systemd private socket is live (healthcheck timers can be created)
install.sh: linger already enabled for runner
install.sh: WARNING: /srv/ci/.config/emqx/emqx.env lacks keys that emqx.env.example defines: WOOW_EMQX_HA_DISCOVERY_USER (copy them from /srv/ci/woow-emqx-x/config/emqx.env.example)
install.sh: container woow-emqx is already managed by emqx.service
install.sh: container woow-emqx-entrance is already managed by emqx-entrance.service
install.sh: dry-run ok: 5 Quadlet file(s), 5 unit(s) verified
install.sh: secret woow-emqx-dashboard-password exists (kept)
install.sh: secret woow-emqx-node-cookie exists (kept)
install.sh: secret woow-emqx-mqtt-password exists (kept)
install.sh: secret woow-emqx-mqtt-bootstrap exists and matches its source
install.sh: [dry-run] would create the placeholder secret woow-emqx-ngrok-authtoken
install.sh: [dry-run] would write /srv/ci/.config/containers/systemd/emqx.container
"""
EMQX_CANDIDATE_LOG = EMQX_COMMON_LOG + """install.sh: [dry-run] would write /srv/ci/.config/emqx/listener-gate.sh
install.sh: changed: emqx.container config/listener-gate.sh
install.sh: dry-run complete; nothing was changed
"""
EMQX_MAIN_LOG = EMQX_COMMON_LOG + """install.sh: changed: emqx.container
install.sh: dry-run complete; nothing was changed
"""
NC_COMMON_LOG = """install.sh: podman 4.9.3 (>= 4.9.3)
install.sh: systemd private socket is live (healthcheck timers can be created)
install.sh: linger already enabled for runner
install.sh: container nextcloud-db is already managed by nextcloud-db.service
install.sh: container nextcloud-redis is already managed by nextcloud-redis.service
install.sh: container nextcloud-app is already managed by nextcloud-app.service
install.sh: container nextcloud-office is already managed by nextcloud-office.service
install.sh: container nextcloud-gateway is already managed by nextcloud-gateway.service
install.sh: dry-run ok: 6 Quadlet file(s), 9 unit(s) verified
install.sh: secret nextcloud-db-password exists (kept)
install.sh: secret nextcloud-admin-password exists (kept)
install.sh: secret nextcloud-office-password exists (kept)
"""
NC_CANDIDATE_LOG = NC_COMMON_LOG + """install.sh: [dry-run] would write /srv/ci/.config/containers/systemd/nextcloud-gateway.container
install.sh: [dry-run] would write /srv/ci/.config/containers/systemd/nextcloud-office.container
install.sh: changed: nextcloud-gateway.container nextcloud-office.container
install.sh: [dry-run] would install /srv/ci/.config/nextcloud/gateway.conf
install.sh: dry-run complete; nothing was changed
"""
NC_OLD_LOG = NC_COMMON_LOG + """install.sh: [dry-run] would write /srv/ci/.config/containers/systemd/nextcloud-office.container
install.sh: changed: nextcloud-office.container
install.sh: [dry-run] would install /srv/ci/.config/nextcloud/gateway.conf
install.sh: dry-run complete; nothing was changed
"""


class DryRunGateTest(unittest.TestCase):
    def test_the_predicted_candidate_lines_pass(self):
        self.assertTrue(dryrun_gate.gate('emqx-before-upgrade', EMQX_CANDIDATE_LOG)['ok'])
        self.assertTrue(dryrun_gate.gate('nextcloud-before-install', NC_CANDIDATE_LOG)['ok'])

    def test_the_lines_of_the_earlier_targets_no_longer_pass(self):
        emqx = dryrun_gate.gate('emqx-before-upgrade', EMQX_MAIN_LOG)
        self.assertFalse(emqx['ok'])
        self.assertTrue(any('listener-gate' in m for m in emqx['missing']))
        nc = dryrun_gate.gate('nextcloud-before-install', NC_OLD_LOG)
        self.assertFalse(nc['ok'])
        self.assertTrue(any('nextcloud-gateway' in m for m in nc['missing']))

    def test_either_order_of_the_changed_files(self):
        swapped = EMQX_CANDIDATE_LOG.replace('changed: emqx.container config/listener-gate.sh',
                                             'changed: config/listener-gate.sh emqx.container')
        self.assertTrue(dryrun_gate.gate('emqx-before-upgrade', swapped)['ok'])

    def test_a_restart_or_an_extra_line_stops(self):
        extra = EMQX_CANDIDATE_LOG + 'install.sh: [dry-run] would restart emqx.service (settings or secrets changed)\n'
        result = dryrun_gate.gate('emqx-before-upgrade', extra)
        self.assertFalse(result['ok'])
        self.assertTrue(result['forbidden'])


GATE_LINES = """1766880000.100000 runner emqx[100]: listener-gate: waiting until authentication and authorization of woow-emqx are ready, then opening its MQTT listeners (at most 300 s)
1766880003.300000 runner emqx[100]: listener-gate: authentication and authorization are ready: opened the MQTT listeners of woow-emqx 3.2 s after the start: ssl:default tcp:default ws:default wss:default
"""


class EmqxCheckTest(unittest.TestCase):
    def test_gate_opened_once_per_start(self):
        report = emqxcheck.gate_report(GATE_LINES.splitlines())
        self.assertTrue(report['ok'])
        self.assertEqual(report['opened'], 1)
        self.assertEqual(report['open_after_s'], [3.2])

    def test_gate_start_without_open_or_with_error_fails(self):
        lines = GATE_LINES.splitlines()
        self.assertFalse(emqxcheck.gate_report(lines + [lines[0]])['ok'])
        error = '1766880009.0 runner emqx[101]: listener-gate: ERROR: woow-emqx booted with its MQTT listeners on'
        self.assertFalse(emqxcheck.gate_report(lines + [error])['ok'])
        self.assertFalse(emqxcheck.gate_report([])['ok'])

    def test_gate_counts(self):
        lines = GATE_LINES.splitlines() * 3
        self.assertTrue(emqxcheck.gate_report(lines, expect=3)['ok'])
        self.assertFalse(emqxcheck.gate_report(lines, expect=2)['ok'])
        self.assertTrue(emqxcheck.gate_report(lines, at_least=3)['ok'])
        self.assertFalse(emqxcheck.gate_report(lines, at_least=4)['ok'])

    def test_gate_without_tcp_default_fails(self):
        lines = [GATE_LINES.splitlines()[0], GATE_LINES.splitlines()[1].replace(' tcp:default', '')]
        self.assertFalse(emqxcheck.gate_report(lines)['ok'])

    def test_hooks_answer(self):
        good = ("{woow_hooks,true,false,true,false,true,undefined,opened,\n    ['ssl:default','tcp:default',\n"
                "     'ws:default']}\n")
        report = emqxcheck.hooks_report(good)
        self.assertTrue(report['ok'], report)
        self.assertIn('tcp:default', report['running_listeners'])
        self.assertFalse(emqxcheck.hooks_report(good.replace('true,false,true,false', 'true,true,true,false'))['ok'])
        self.assertFalse(emqxcheck.hooks_report(good.replace('undefined', '{ok,[broker]}'))['ok'])
        self.assertFalse(emqxcheck.hooks_report(good.replace('opened', 'false'))['ok'])
        self.assertFalse(emqxcheck.hooks_report('Error: node not responding')['ok'])

    def test_bad_logins(self):
        rows = [{'t': 10.0, 'kind': 'wrong-password', 'result': 'refused', 'code': 5},
                {'t': 11.0, 'kind': 'anonymous', 'result': 'error', 'code': None},
                {'t': 12.0, 'kind': 'unknown-user', 'result': 'refused', 'code': 4}]
        report = emqxcheck.badlogin_report(rows)
        self.assertTrue(report['ok'])
        self.assertEqual((report['attempts'], report['refused'], report['errors']), (3, 2, 1))
        accepted = rows + [{'t': 13.0, 'kind': 'anonymous', 'result': 'accepted', 'code': 0}]
        self.assertFalse(emqxcheck.badlogin_report(accepted)['ok'])
        self.assertTrue(emqxcheck.badlogin_report(accepted, end=12.5)['ok'])
        self.assertFalse(emqxcheck.badlogin_report(rows, start=11.0, end=11.5)['ok'])  # nothing refused: not measured

    def test_count_in_counts_lines(self):
        self.assertEqual(emqxcheck.count_in('a secretvalue b\nnone\nsecretvalue', 'secretvalue'), 2)

    def test_pw_report_zero_counts_pass(self):
        secrets = [('mqtt', 'mqttsecret-0123456789'), ('dashboard', 'dashsecret-0123456789')]
        report = emqxcheck.pw_report(secrets, 2, {'journal': 'a\nb\n', 'container_log': 'c'})
        self.assertTrue(report['ok'])
        leak = emqxcheck.pw_report(secrets, 2, {'journal': 'x password => <<"mqttsecret-0123456789">>\nb'})
        self.assertFalse(leak['ok'])
        self.assertEqual(leak['counts']['journal']['mqtt'], 1)
        self.assertFalse(emqxcheck.pw_report(secrets, 2, {'journal': ''})['ok'])  # nothing read: nothing measured
        self.assertFalse(emqxcheck.pw_report(secrets[:1], 2, {'journal': 'a'})['ok'])  # a secret file was unusable

    def test_pw_report_positive_control(self):
        secrets = [('mqtt', 'mqttsecret-0123456789'), ('dashboard', 'dashsecret-0123456789')]
        leak = {'journal': 'one\nx password => <<"mqttsecret-0123456789">>\ny mqttsecret-0123456789\n'}
        report = emqxcheck.pw_report(secrets, 2, leak, expect_found='mqtt')
        self.assertTrue(report['ok'])
        self.assertEqual(report['found'], 2)
        none = emqxcheck.pw_report(secrets, 2, {'journal': 'one\ntwo\n'}, expect_found='mqtt')
        self.assertFalse(none['ok'])
        self.assertEqual(none['found'], 0)
        self.assertFalse(emqxcheck.pw_report(secrets, 2, leak, expect_found='other')['ok'])

    def test_gaps(self):
        row = {'step': 'step2', 'probes': {'mqtt-connect': {'measured': True, 'max_outage_s': 3.5},
                                           'emqx-dashboard': {'measured': True, 'max_outage_s': 4.0}},
               'mqtt_steady_client': {'max_disconnected_s': 2.9, 'reconnects': 1}}
        out = emqxcheck.gaps_report([row], ['step2', 'missing'])['restarts']
        self.assertEqual(out[0]['connect_outage_s'], 3.5)
        self.assertFalse(out[1]['measured'])


class BridgeWatchTest(unittest.TestCase):
    PORTS = [[5, 'veth0', '7a:00:00:00:00:05'], [6, 'veth1', '0a:00:00:00:00:06']]
    MAC = '3a:00:00:00:00:01'

    def watched(self, until=10.0, mac=MAC, ports=None, stop=True, skip=()):
        """The watcher's lines: one at 1.0, a heartbeat every second up to `until`, then its stop line."""
        ports = self.PORTS if ports is None else ports
        rows = [{'t': 1.0, 'mac': mac, 'ports': ports}]
        rows += [{'t': float(t), 'mac': mac, 'ports': ports, 'hb': 1}
                 for t in range(2, int(until) + 1) if t not in skip]
        if stop:
            rows.append({'t': until + 0.2, 'stopped': 'stop-file'})
        return rows

    def test_kept(self):
        rows = self.watched()
        for row in rows:  # a port left at 5.0 (a change line), the heartbeats after it show the one port left
            if row['t'] >= 5.0 and 'mac' in row:
                row['ports'] = self.PORTS[:1]
        del rows[4]['hb']  # the line at 5.0 is the change line
        report = bridgewatch.analyze(rows, 2.0, 9.0)
        self.assertTrue(report['ok'], report['why'])
        self.assertEqual(report['mac_at_end'], self.MAC)
        self.assertEqual(report['lowest_port_at_end'], '7a:00:00:00:00:05')
        self.assertTrue(report['unpinned_would_have_moved'])
        self.assertTrue(report['stopped_by_stop_file'])
        self.assertLessEqual(report['max_gap_s'], 1.0)

    def test_moved(self):
        rows = self.watched()
        for row in rows:  # the address moved to the lower port's at 5.0 (a change line), and stayed there
            if row['t'] >= 5.0 and 'mac' in row:
                row['mac'] = '0a:00:00:00:00:06'
        del rows[4]['hb']
        report = bridgewatch.analyze(rows, 2.0, 9.0)
        self.assertFalse(report['ok'])
        self.assertEqual(len(report['changes']), 1)
        self.assertFalse(report['unpinned_would_have_moved'])

    def test_change_after_the_window_does_not_count_and_no_data_fails(self):
        rows = self.watched(until=20.0)
        for row in rows:
            if row['t'] > 12.0 and 'mac' in row:
                row['mac'] = '0a:00:00:00:00:06'
        self.assertTrue(bridgewatch.analyze(rows, 2.0, 9.0)['ok'])
        self.assertFalse(bridgewatch.analyze([], 2.0, 9.0)['ok'])

    def test_a_watcher_that_died_after_its_first_line_fails(self):
        # the gap the old file format could not show: one line, then nothing (rows only on change, no heartbeat)
        report = bridgewatch.analyze([{'t': 1.0, 'mac': self.MAC, 'ports': self.PORTS}], 2.0, 9.0)
        self.assertFalse(report['ok'])
        self.assertFalse(report['watched_until_ok'])
        self.assertIn('stopped before the window ended', report['why'])

    def test_a_watcher_that_died_inside_the_window_fails(self):
        report = bridgewatch.analyze(self.watched(until=6.0, stop=False), 2.0, 9.0)
        self.assertFalse(report['ok'])
        self.assertEqual(report['watcher_last_line_t'], 6.0)
        self.assertFalse(report['stopped_by_stop_file'])

    def test_a_long_gap_fails_and_the_stop_line_counts(self):
        report = bridgewatch.analyze(self.watched(skip=range(3, 10)), 2.0, 9.0)  # nothing from 2.0 to 10.0
        self.assertFalse(report['ok'])
        self.assertGreater(report['max_gap_s'], bridgewatch.MAX_GAP)
        exact = bridgewatch.analyze(self.watched(until=9.0), 2.0, 9.2)  # only the stop line reaches the window end
        self.assertTrue(exact['ok'], exact['why'])

    def test_pin_order(self):
        pin = 'install.sh: nextcloud-network: bridge podman2 keeps the MAC address 1e:00:00:00:00:01 (netavark < 1.9)'
        restart = 'install.sh: restarting (changed): nextcloud-office.service nextcloud-gateway.service'
        head = ['install.sh: changed: nextcloud-gateway.container nextcloud-office.container']
        good = bridgewatch.pin_order(head + [pin, restart, 'install.sh: status.php: version 35.0.1'])
        self.assertTrue(good['ok'])
        self.assertEqual((good['pin_line_no'], good['first_restart_line_no']), (2, 3))
        self.assertFalse(bridgewatch.pin_order(head + [restart, pin])['ok'])  # the pin came after the restart
        self.assertFalse(bridgewatch.pin_order(head + [restart])['ok'])
        self.assertFalse(bridgewatch.pin_order(head + [pin])['ok'])  # no restart line: nothing shows the order
        started = bridgewatch.pin_order([pin, 'install.sh: starting: nextcloud-gateway.service'])
        self.assertTrue(started['ok'])

    def test_lowest_is_by_bytes(self):
        self.assertLess(bridgewatch.mac_key('0a:ff:00:00:00:00'), bridgewatch.mac_key('7a:00:00:00:00:00'))


class CandidatesTest(unittest.TestCase):
    def entry(self, **paths):
        base = {'scripts': 's1', 'quadlet': 'q1', 'systemd': None, 'config': 'c1', 'Containerfile': None}
        base.update(paths)
        return {'sha': 'a' * 40, 'tree': 't' * 40, 'product_paths': base}

    def test_identical_product_paths(self):
        report = candidates.compare({'emqx': self.entry()}, {'emqx': dict(self.entry(), sha='b' * 40)})
        self.assertTrue(report['ok'])
        self.assertFalse(report['candidates']['emqx']['same_commit'])

    def test_a_changed_product_path(self):
        report = candidates.compare({'emqx': self.entry()}, {'emqx': self.entry(scripts='s2')})
        self.assertFalse(report['ok'])
        self.assertFalse(report['candidates']['emqx']['paths']['scripts']['identical'])

    def test_a_gone_merge_ref_differs(self):
        self.assertFalse(candidates.compare({'emqx': self.entry()}, {})['ok'])

    def test_a_merged_pull_request_with_the_same_tree(self):
        now = dict(self.entry(), sha='c' * 40, state='merged', ref='refs/heads/main')
        report = candidates.compare({'emqx': self.entry()}, {'emqx': now})
        self.assertTrue(report['ok'])
        self.assertTrue(report['candidates']['emqx']['same_tree'])
        self.assertEqual(report['candidates']['emqx']['now_state'], 'merged')


def git(cwd, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t', '-c', 'init.defaultBranch=main', *args],
                   cwd=cwd, check=True, capture_output=True)


@unittest.skipUnless(shutil.which('git'), 'git is not installed')
class ResolveTest(unittest.TestCase):
    """resolve_one against a local repository that stands in for GitHub (refs/pull/<n>/head and /merge)."""

    def make_remote(self, root, merged, merge_ref):
        work = os.path.join(root, 'work')
        os.makedirs(work)
        git(work, 'init', '-q')
        os.makedirs(os.path.join(work, 'scripts'))
        Path(work, 'scripts', 'install.sh').write_text('one\n')
        git(work, 'add', '-A')
        git(work, 'commit', '-q', '-m', 'base')
        git(work, 'checkout', '-q', '-b', 'fix')
        Path(work, 'scripts', 'install.sh').write_text('two\n')
        git(work, 'commit', '-q', '-am', 'fix')
        git(work, 'checkout', '-q', 'main')
        if merged or merge_ref:
            git(work, 'merge', '-q', '--no-ff', '-m', 'merge', 'fix')
        remote = os.path.join(root, 'remote.git')
        git(root, 'clone', '-q', '--bare', work, remote)
        git(remote, 'update-ref', 'refs/pull/7/head', 'refs/heads/fix')
        if merge_ref:
            git(remote, 'update-ref', 'refs/pull/7/merge', 'refs/heads/main')
            git(remote, 'update-ref', 'refs/heads/main', 'refs/heads/main~1')  # the base has not moved on
        return remote

    def resolve(self, merged, merge_ref):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as workdir:
            remote = self.make_remote(root, merged, merge_ref)
            return candidates.resolve_one('app', remote, 7, 'main', workdir)

    def test_open_pull_request_uses_its_merge_ref(self):
        entry = self.resolve(merged=False, merge_ref=True)
        self.assertEqual((entry['state'], entry['ref']), ('open', 'refs/pull/7/merge'))
        self.assertEqual(len(entry['parents']), 2)
        self.assertIsNotNone(entry['product_paths']['scripts'])
        self.assertIsNone(entry['product_paths']['Containerfile'])

    def test_merged_pull_request_uses_the_base_head(self):
        entry = self.resolve(merged=True, merge_ref=False)
        self.assertEqual((entry['state'], entry['ref']), ('merged', 'refs/heads/main'))
        self.assertEqual(entry['sha'], entry['base_head_now'])

    def test_closed_pull_request_is_an_error(self):
        with self.assertRaises(SystemExit):
            self.resolve(merged=False, merge_ref=False)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as out:
        if isinstance(data, str):
            out.write(data)
        else:
            json.dump(data, out)


def downtime_row(step, mqtt=3.0, status=0.5):
    probe = lambda v: {'measured': True, 'max_outage_s': v}  # noqa: E731
    return json.dumps({'step': step, 'step_duration_s': 30.0,
                       'probes': {'mqtt-connect': probe(mqtt), 'emqx-dashboard': probe(4.0),
                                  'nextcloud-status': probe(status), 'collabora-discovery': probe(2.0),
                                  'apporo-entrance': probe(0.0), 'cockpit-main': probe(0.0)},
                       'mqtt_steady_client': {'max_disconnected_s': 2.5, 'reconnects': 1, 'gaps': []}})


def make_sample(root, n, silent=False, failed=0, mac_ok=True):
    d = os.path.join(root, f'update-path-results-{n}')
    write(os.path.join(d, 'summary.json'), {'checks_total': 250, 'checks_passed': 240 - failed,
                                            'checks_failed': failed, 'checks_info': 10,
                                            'failed': [{'phase': 'check3', 'name': 'x', 'detail': ''}] * failed})
    write(os.path.join(d, 'downtime.jsonl'), '\n'.join(downtime_row(s) for s in ('step1', 'step2', 'settings-save',
                                                                                  'step3')) + '\n')
    write(os.path.join(d, 'runner-facts.txt'), 'kernel: 7.0.0-1-azure\n')
    write(os.path.join(d, 'nc-step3.json'), {'install_rc': 1 if silent else 0, 'again_rc': 0 if silent else None,
                                             'silent_stop': silent, 'assign_type_after': '3',
                                             'bridge': {'ok': mac_ok, 'changes': [] if mac_ok else [{'t': 1}],
                                                        'unpinned_would_have_moved': n % 2 == 0}})
    gate = {'ok': True, 'opened': 1, 'gate_starts': 1, 'errors': 0, 'open_after_s': [3.0]}
    write(os.path.join(d, 'emqx-gate-step2.json'), gate)
    write(os.path.join(d, 'emqx-gate-settings-save.json'), gate)
    write(os.path.join(d, 'emqx-hooks-step2.json'), {'ok': True})
    for step in ('step2', 'settings-save', 'final'):
        write(os.path.join(d, f'emqx-pw-{step}.json'), {'counts': {'journal': {'mqtt': 0, 'dashboard': 0}}})
    write(os.path.join(d, 'emqx-badlogins-all.json'), {'attempts': 4000, 'accepted': 0, 'refused': 3900})


def make_repro(root, failed=0, control_found=149):
    d = os.path.join(root, 'repro-emqx-password-log')
    write(os.path.join(d, 'summary.json'), {'checks_total': 30, 'checks_passed': 30 - failed, 'checks_failed': failed,
                                            'failed': [{'phase': 'repro', 'name': 'x', 'detail': ''}] * failed})
    write(os.path.join(d, 'emqx-gate-repro.json'), {'ok': True, 'opened': 6, 'gate_starts': 6, 'errors': 0})
    write(os.path.join(d, 'emqx-pw-repro.json'), {'counts': {'journal': {'mqtt': 0, 'dashboard': 0}}})
    write(os.path.join(d, 'emqx-pw-control.json'), {'ok': control_found > 0, 'found': control_found,
                                                     'counts': {'journal': {'mqtt': control_found, 'dashboard': 0}}})
    write(os.path.join(d, 'emqx-badlogins-repro.json'), {'attempts': 1000, 'accepted': 0, 'refused': 800})
    gap = {'step': 'repro-r1', 'connect_outage_s': 7.0, 'steady_disconnected_s': 7.1, 'steady_reconnects': 1}
    write(os.path.join(d, 'emqx-gaps-repro.json'), {'restarts': [gap]})


class AggregateTest(unittest.TestCase):
    def build(self, silent_sample=None, failed_samples=(), mac_ok=True, repro=True, repro_failed=0, control_found=149,
              samples=6, min_samples=5):
        with tempfile.TemporaryDirectory() as root:
            for n in range(1, samples + 1):
                make_sample(root, n, silent=(n == silent_sample), failed=1 if n in failed_samples else 0, mac_ok=mac_ok)
            if repro:
                make_repro(root, failed=repro_failed, control_found=control_found)
            with contextlib.redirect_stdout(io.StringIO()):
                data = aggregate.build(root, min_samples)
                text = aggregate.markdown(data)
        return data, text

    def test_six_good_samples_pass(self):
        data, text = self.build()
        self.assertTrue(data['ok'])
        self.assertEqual(data['totals']['samples_passed'], 6)
        self.assertEqual(data['totals']['unpinned_would_have_moved'], 3)
        self.assertIn('| 6 |', text)

    def test_a_silent_stop_fails(self):
        data, _ = self.build(silent_sample=3)
        self.assertFalse(data['ok'])
        self.assertEqual(data['totals']['silent_stops'], 1)

    def test_too_few_passed_samples_fail(self):
        data, _ = self.build(failed_samples=(1, 2))
        self.assertFalse(data['ok'])
        self.assertEqual(data['totals']['samples_passed'], 4)

    def test_a_moved_bridge_fails(self):
        data, _ = self.build(mac_ok=False)
        self.assertFalse(data['ok'])

    def test_a_missing_reproduction_artifact_fails(self):
        data, text = self.build(repro=False)
        self.assertFalse(data['ok'])
        self.assertIsNone(data['totals']['repro_passed'])
        self.assertFalse(data['totals']['repro_present'])
        self.assertIn('no results', text)

    def test_a_failed_reproduction_fails(self):
        data, _ = self.build(repro_failed=1)
        self.assertFalse(data['ok'])

    def test_a_positive_control_that_counted_nothing_fails(self):
        data, text = self.build(control_found=0)
        self.assertFalse(data['ok'])
        self.assertEqual(data['totals']['repro_pw_control_found'], 0)
        self.assertIn('positive control', text)

    def test_two_samples_with_min_two(self):
        data, _ = self.build(samples=2, min_samples=2)
        self.assertTrue(data['ok'])
        self.assertEqual(data['totals']['repro_pw_control_found'], 149)
        data, _ = self.build(samples=2, min_samples=2, failed_samples=(2,))
        self.assertFalse(data['ok'])


class BadCredentialsTest(unittest.TestCase):
    WRONG = 'generated-wrong-0123456789'

    def test_only_the_jobs_wrong_password(self):
        # the value the job generated and masked, never one made here (a 5.8.9 broker logs it while it stops)
        for _ in range(5):
            self.assertEqual(mqttlite.bad_credentials('wrong-password', 'woow', self.WRONG), ('woow', self.WRONG))
        self.assertEqual(mqttlite.bad_credentials('anonymous', 'woow', self.WRONG), (None, None))
        user, password = mqttlite.bad_credentials('unknown-user', 'woow', self.WRONG)
        self.assertTrue(user.startswith('woow-ci-nobody-'))
        self.assertEqual(password, self.WRONG)

    def test_the_wrong_password_is_checked(self):
        self.assertEqual(mqttlite.check_wrong_password(self.WRONG, 'real-password-0123456789'), self.WRONG)
        with self.assertRaises(ValueError):
            mqttlite.check_wrong_password(self.WRONG, self.WRONG)
        with self.assertRaises(ValueError):
            mqttlite.check_wrong_password('short', 'real-password-0123456789')

    def test_badprobe_needs_the_wrong_password_file(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            mqttlite.main(['--password-file', '/nonexistent', 'badprobe', '--out', '/nonexistent', '--stop-file', 'x'])


if __name__ == '__main__':
    unittest.main()
