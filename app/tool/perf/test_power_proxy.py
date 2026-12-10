import importlib.util
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f'{name}.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scorer = load('power_proxy_scorer')
cli = load('power_proxy_run')
proxy = load('power_radio_proxy')

CHECKIN = '\n'.join([
    '9,0,i,vers,36,214,AP1A,AP1A',
    '9,0,i,uid,10234,com.friend.ios.dev',
    '9,0,i,uid,10235,com.other.app',
    '9,10234,l,cpu,{user},{system},0',
    '9,10234,l,wl,omi:capture,0,f,0,{wl},p,3,0,bp,0,0,w,0',
    '9,10234,l,wua,*alarm*:omi,{wua}',
    '9,10234,l,fgs,{fgs},1',
    '9,10234,l,nt,100,200,300,400,1,2,3,4,{active},5,0,0',
    '9,10234,l,pwi,uid,{mah},0,0,0',
    '9,10235,l,cpu,99999,99999,0',
])


def checkin(user=0, system=0, wl=0, wua=0, fgs=0, active=0, mah=0.0):
    return CHECKIN.format(user=user, system=system, wl=wl, wua=wua, fgs=fgs, active=active, mah=mah)


def bundle(**overrides):
    value = {'label': 'A1', 'platform': 'android', 'scenario': 'idle-connected', 'duration_s': 600,
             'network_events': [{'t': 0, 'tx_bytes': 600}, {'t': 300, 'rx_bytes': 1200}],
             'cpu': {'source': 'totals', 'user_ms': 6000, 'system_ms': 3000, 'wakeups': 600},
             'ble': {'bridge_crossings': 1200, 'rssi_reads': 10},
             'disk': {'bytes_written': 6_000_000},
             'wake': {'wakelock_ms': 60_000, 'fgs_ms': 600_000, 'audio_session_ms': 0}}
    value.update(overrides)
    return value


class RadioTailTests(unittest.TestCase):
    def test_isolated_bursts_each_pay_a_full_tail(self):
        radio = scorer.radio_budget([{'t': 0}, {'t': 100}, {'t': 200}], 300, tail_seconds=12)
        self.assertEqual(radio['bursts'], 3)
        self.assertEqual(radio['active_s'], 36.0)
        self.assertEqual(radio['duty_cycle'], 0.12)
        self.assertEqual(radio['estimated_mwh'], round(36 * 900 / 3600, 6))

    def test_events_inside_a_tail_merge_into_one_burst(self):
        radio = scorer.radio_budget([{'t': 0}, {'t': 5}, {'t': 10, 'duration_s': 2}], 120, tail_seconds=12)
        self.assertEqual(radio['bursts'], 1)
        self.assertEqual(radio['active_s'], 24.0)  # 0 .. 10 + 2 + 12

    def test_batching_beats_trickle_at_equal_bytes(self):
        trickle = scorer.radio_budget([{'t': t, 'tx_bytes': 100} for t in range(0, 600, 30)], 600)
        batched = scorer.radio_budget([{'t': 0, 'tx_bytes': 2000}], 600)
        self.assertEqual(trickle['tx_bytes_per_min'], batched['tx_bytes_per_min'])
        self.assertLess(batched['duty_cycle'], trickle['duty_cycle'])
        self.assertEqual(trickle['bursts'], 20)

    def test_tail_is_clipped_to_window_and_outside_events_ignored(self):
        radio = scorer.radio_budget([{'t': -5}, {'t': 55}, {'t': 70}], 60, tail_seconds=12)
        self.assertEqual(radio['active_s'], 5.0)
        self.assertEqual(radio['packets_per_min'], 1.0)

    def test_continuous_traffic_saturates_at_one(self):
        radio = scorer.radio_budget([{'t': t} for t in range(0, 60, 5)], 60, tail_seconds=12)
        self.assertEqual(radio['duty_cycle'], 1.0)

    def test_rates_and_packet_counts(self):
        radio = scorer.radio_budget([{'t': 0, 'tx_bytes': 600, 'rx_bytes': 60, 'packets': 4}], 120)
        self.assertEqual(radio['tx_bytes_per_min'], 300.0)
        self.assertEqual(radio['rx_bytes_per_min'], 30.0)
        self.assertEqual(radio['packets_per_min'], 2.0)

    def test_invalid_inputs_fail_closed(self):
        with self.assertRaises(ValueError):
            scorer.radio_budget([{'t': 0}], 0)
        with self.assertRaises(ValueError):
            scorer.radio_budget([{'t': 'soon'}], 10)
        with self.assertRaises(ValueError):
            scorer.radio_budget([{'t': 0, 'tx_bytes': -1}], 10)
        with self.assertRaises(ValueError):
            scorer.read_event_log(['{"t": 1}', 'not json'])
        with self.assertRaises(ValueError):
            scorer.read_event_log(['{"conn": 1}'])

    def test_event_log_round_trip(self):
        events = scorer.read_event_log(['{"t": 0.5, "conn": 1, "tx_bytes": 10}', '', '{"t": 1, "rx_bytes": 5}'])
        self.assertEqual([event['t'] for event in events], [0.5, 1])


class CounterParserTests(unittest.TestCase):
    def test_proc_stat_handles_spaces_and_parens_in_comm(self):
        line = '1234 (omi (ui) thread) S 1 1234 0 0 -1 4194560 1 0 0 0 250 75 0 0 20 0 30 0 100 0 0'
        self.assertEqual(scorer.parse_proc_stat(line, clk_tck=100), (2500.0, 750.0))
        with self.assertRaises(ValueError):
            scorer.parse_proc_stat('1234 omi S 1')

    def test_proc_io_uses_write_bytes(self):
        self.assertEqual(scorer.parse_proc_io('rchar: 10\nwchar: 99\nwrite_bytes: 4096\n'), 4096)
        with self.assertRaises(ValueError):
            scorer.parse_proc_io('rchar: 10\n')

    def test_rusage_delta_applies_timebase_and_rejects_restart(self):
        start = {'ri_user_time': 0, 'ri_system_time': 0, 'ri_pkg_idle_wkups': 1, 'ri_interrupt_wkups': 2,
                 'ri_diskio_byteswritten': 100}
        end = {'ri_user_time': 24_000_000, 'ri_system_time': 12_000_000, 'ri_pkg_idle_wkups': 11,
               'ri_interrupt_wkups': 22, 'ri_diskio_byteswritten': 1100}
        delta = scorer.rusage_delta(start, end, timebase=(125, 3))   # Apple silicon tick = 41.67 ns
        self.assertEqual(delta['user_ms'], 1000.0)
        self.assertEqual(delta['system_ms'], 500.0)
        self.assertEqual(delta['wakeups'], 30)
        self.assertEqual(delta['disk_bytes_written'], 1000)
        with self.assertRaises(ValueError):
            scorer.rusage_delta(end, start)

    def test_batterystats_checkin_selects_uid_and_since_charge_rows(self):
        text = checkin(user=1000, system=500, wl=7000, wua=3, fgs=60000, active=4000, mah=1.5)
        self.assertEqual(scorer.checkin_uid(text, 'com.friend.ios.dev'), '10234')
        parsed = scorer.parse_batterystats_checkin(text, '10234')
        self.assertEqual(parsed['user_ms'], 1000)
        self.assertEqual(parsed['wakelock_ms'], 7000)
        self.assertEqual(parsed['wakeups'], 3)
        self.assertEqual(parsed['mobile_tx_bytes'], 200)
        self.assertEqual(parsed['wifi_tx_bytes'], 400)
        self.assertEqual(parsed['mobile_active_ms'], 4000)
        self.assertEqual(parsed['power_mah'], 1.5)
        with self.assertRaises(ValueError):
            scorer.checkin_uid(text, 'com.friend.ios')

    def test_missing_sections_stay_none_not_zero(self):
        parsed = scorer.parse_batterystats_checkin('9,0,i,uid,10234,com.friend.ios.dev', '10234')
        self.assertIsNone(parsed['user_ms'])
        self.assertEqual(scorer.counter_delta({'a': None}, {'a': 5}, ('a',)), {'a': None})
        with self.assertRaises(ValueError):
            scorer.counter_delta({'a': 5}, {'a': 4}, ('a',))

    def test_cpu_budget_from_each_source(self):
        stat = '1 (omi) S ' + ' '.join(['0'] * 10) + ' {u} {s} 0'
        budget = scorer.cpu_budget({'source': 'proc_stat', 'start': stat.format(u=0, s=0),
                                    'end': stat.format(u=600, s=300)}, 60)
        self.assertEqual((budget['user_ms_per_min'], budget['system_ms_per_min']), (6000.0, 3000.0))
        self.assertIsNone(budget['wakeups_per_s'])
        budget = scorer.cpu_budget({'source': 'batterystats_checkin', 'package': 'com.friend.ios.dev',
                                    'start': checkin(user=100, system=50, wua=1),
                                    'end': checkin(user=1300, system=650, wua=61)}, 120)
        self.assertEqual(budget['user_ms_per_min'], 600.0)
        self.assertEqual(budget['wakeups_per_s'], 0.5)
        with self.assertRaises(ValueError):
            scorer.cpu_budget({'source': 'proc_stat', 'start': stat.format(u=600, s=0), 'end': stat.format(u=0, s=0)}, 60)
        with self.assertRaises(ValueError):
            scorer.cpu_budget({'source': 'guess'}, 60)

    def test_wake_fraction_cannot_exceed_duration(self):
        self.assertEqual(scorer.wake_budget({'fgs_ms': 30_000}, 60)['fgs_fraction'], 0.5)
        with self.assertRaises(ValueError):
            scorer.wake_budget({'wakelock_ms': 120_000}, 60)


class ScorecardTests(unittest.TestCase):
    def test_score_is_deterministic_and_sums_components(self):
        first, second = scorer.score(bundle()), scorer.score(bundle())
        self.assertEqual(first, second)
        self.assertEqual(first['schema'], scorer.SCHEMA)
        self.assertEqual(set(first['budgets']), set(scorer.BUDGETS))
        self.assertAlmostEqual(first['estimated_mw'], sum(first['components_mw'].values()), places=5)
        parts = first['components_mw']
        self.assertEqual(parts['radio'], round(24 / 600 * 900, 6))
        self.assertEqual(parts['cpu'], round(9000 / 600 / 1000 * 1000 + 1.0 * 2.0, 6))
        self.assertEqual(parts['ble'], round(2.0 * 0.5 + 1 / 60 * 1.0, 6))
        self.assertEqual(parts['disk'], round(10_000 / 1e6 * 30, 6))
        self.assertEqual(parts['wake'], round(0.1 * 30 + 1.0 * 5, 6))

    def test_device_radio_counters_replace_the_trace_model(self):
        summary = scorer.score(bundle(radio={'active_ms': 60_000, 'tx_bytes': 600, 'rx_bytes': 0}))
        self.assertEqual(summary['budgets']['radio']['duty_cycle'], 0.1)
        self.assertIsNone(summary['budgets']['radio']['bursts'])

    def test_compare_flags_regression_and_names_the_budget(self):
        base = [scorer.score(bundle(label=f'A{i}')) for i in range(3)]
        chatty = [scorer.score(bundle(label=f'B{i}', network_events=[{'t': t} for t in range(0, 600, 20)]))
                  for i in range(3)]
        result = scorer.compare(base, chatty)
        self.assertEqual(result['verdict'], 'regression')
        self.assertFalse(result['passed'])
        self.assertGreater(result['components']['radio']['delta_mw'], 0)
        self.assertEqual(result['components']['cpu']['delta_mw'], 0)
        self.assertEqual(scorer.compare(chatty, base)['verdict'], 'improvement')
        self.assertEqual(scorer.compare(base, base)['verdict'], 'neutral')

    def test_compare_is_inconclusive_when_variance_is_high(self):
        base = [scorer.score(bundle()), scorer.score(bundle(cpu={'source': 'totals', 'user_ms': 60_000, 'system_ms': 0}))]
        result = scorer.compare(base, base)
        self.assertEqual(result['verdict'], 'inconclusive')
        self.assertEqual(result['gates']['noisy_arms'], ['before', 'after'])

    def test_compare_fails_closed_on_incomparable_evidence(self):
        good = [scorer.score(bundle()), scorer.score(bundle())]
        with self.assertRaises(ValueError):
            scorer.compare(good[:1], good)
        with self.assertRaises(ValueError):
            scorer.compare(good, [scorer.score(bundle(scenario='other'))] * 2)
        with self.assertRaises(ValueError):
            scorer.compare(good, [scorer.score(bundle(duration_s=1200))] * 2)
        diagnostic = dict(good[0], diagnostic_only=True)
        with self.assertRaises(ValueError):
            scorer.compare(good, [diagnostic, diagnostic])
        measured = dict(good[0], measured={'headline_value': 50.0, 'headline_unit': 'mW'})
        with self.assertRaises(ValueError):
            scorer.compare(good, [measured, measured])

    def test_measured_headline_wins_over_estimate(self):
        runs = [dict(scorer.score(bundle()), measured={'headline_value': v, 'headline_unit': 'mW'}) for v in (100, 101)]
        worse = [dict(scorer.score(bundle()), measured={'headline_value': v, 'headline_unit': 'mW'}) for v in (120, 121)]
        result = scorer.compare(runs, worse)
        self.assertEqual(result['headline_unit'], 'mW')
        self.assertEqual(result['verdict'], 'regression')


class CliTests(unittest.TestCase):
    def test_score_and_compare_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / 'events.jsonl'
            log.write_text('{"t": 0, "tx_bytes": 10}\n{"t": 100, "rx_bytes": 20}\n')
            raw = bundle()
            del raw['network_events']
            (root / 'bundle.json').write_text(json.dumps(raw))
            for name in ('a1', 'a2', 'b1', 'b2'):
                self.assertEqual(cli.main(['score', str(root / 'bundle.json'), '--event-log', str(log),
                                           '--out', str(root / name)]), 0)
            summary = json.loads((root / 'a1' / 'power_summary.json').read_text())
            self.assertEqual(summary['budgets']['radio']['bursts'], 2)
            self.assertEqual(cli.main(['compare', '--before', str(root / 'a1'), str(root / 'a2'),
                                       '--after', str(root / 'b1'), str(root / 'b2'),
                                       '--out', str(root / 'cmp.json')]), 0)
            self.assertEqual(json.loads((root / 'cmp.json').read_text())['verdict'], 'neutral')

    def test_bundle_and_event_log_together_is_ambiguous(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bundle.json'
            path.write_text(json.dumps(bundle()))
            log = Path(directory) / 'log.jsonl'
            log.write_text('{"t": 0}\n')
            with self.assertRaises(ValueError):
                cli.load_bundle(path, log)

    def test_device_receipt_trials_expand(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'power_device_receipt.json'
            path.write_text(json.dumps({'schema': 'omi.power_device_receipt/v1', 'trials': [{'x': 1}, {'x': 2}]}))
            self.assertEqual(len(cli.load_batch([path])), 2)


class RadioProxyTests(unittest.TestCase):
    def test_refuses_non_loopback_upstream(self):
        log = proxy.EventLog(io.StringIO())
        with self.assertRaises(ValueError):
            proxy.serve(0, '8.8.8.8', 443, log)
        with self.assertRaises(ValueError):
            proxy.serve(0, None, None, log, listen_host='0.0.0.0')
        self.assertTrue(proxy.loopback('127.0.0.1'))
        self.assertFalse(proxy.loopback('10.0.0.1'))

    def test_relays_and_records_both_directions(self):
        echo = socket.create_server(('127.0.0.1', 0))
        echo_port = echo.getsockname()[1]

        def echo_once():
            conn, _ = echo.accept()
            with conn:
                conn.sendall(conn.recv(1024).upper())
        threading.Thread(target=echo_once, daemon=True).start()
        stream, stop, bound = io.StringIO(), threading.Event(), []
        ready = threading.Event()
        log = proxy.EventLog(stream)
        server = threading.Thread(target=proxy.serve, args=(0, '127.0.0.1', echo_port, log),
                                  kwargs={'ready': lambda port: (bound.append(port), ready.set()), 'stop': stop},
                                  daemon=True)
        server.start()
        try:
            self.assertTrue(ready.wait(5))
            with socket.create_connection(('127.0.0.1', bound[0]), timeout=5) as client:
                client.sendall(b'hello')
                self.assertEqual(client.recv(1024), b'HELLO')
            for _ in range(50):
                if log.count >= 2:
                    break
                threading.Event().wait(0.05)
        finally:
            stop.set()
            server.join(5)
            echo.close()
        events = scorer.read_event_log(stream.getvalue().splitlines())
        self.assertEqual(sorted(k for event in events for k in event if k.endswith('_bytes')), ['rx_bytes', 'tx_bytes'])
        self.assertEqual(sum(event.get('tx_bytes', 0) for event in events), 5)


if __name__ == '__main__':
    unittest.main()
