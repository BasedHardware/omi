from contextlib import contextmanager
import json
import queue
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import power_gym as gym
from power_gym_vm import ProfileWindow, VmService, allocations, gc_metrics, gc_timeline_pause, top_functions


def dart_function(name, token, uri='package:omi/wal.dart'):
    return {'kind': 'Dart', 'resolvedUrl': uri,
            'function': {'name': name, 'location': {'script': {'id': 'scripts/2', 'uri': uri}, 'tokenPos': token}}}


def profile(stacks):
    return {'functions': [dart_function('encodeWalFrames', 12), dart_function('ingest', 17),
                          {'kind': 'Native', 'function': {'name': 'pc'}}],
            'samples': [{'stack': stack} for stack in stacks]}


def allocation(name, size):
    return {'memoryUsage': {'type': 'MemoryUsage', 'heapUsage': 40, 'externalUsage': 6},
            'members': [{'class': {'name': name, 'library': {'uri': 'dart:typed_data'}},
                         'accumulatedSize': size, 'bytesCurrent': 8, 'instancesAccumulated': 2},
                        {'class': {'name': 'Unknown'}, 'accumulatedSize': -1}]}


class FakeVm:
    def __init__(self):
        self.timestamp = 150
        self.events = []
        self.calls = []

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == 'getVM':
            return {'isolates': [{'id': 'main', 'name': 'main'}]}
        if method == 'getIsolate':
            return {'name': 'gym runner'}
        if method == 'getVMTimelineMicros':
            self.timestamp += 10
            return {'timestamp': self.timestamp}
        if method == 'getAllocationProfile':
            return allocation('Uint8List', 20 if params.get('reset') else 143)
        if method == 'getCpuSamples':
            return profile([[0, 1]])
        if method == 'getObject':
            return {'tokenPosTable': [[30, 12, 5], [45, 17, 7]]}
        return {}


class VmPayloadTests(unittest.TestCase):
    def test_top_functions_merges_isolates_and_counts_recursive_frames_once(self):
        count, funcs = top_functions([('main', profile([[0, 0, 1], [2, 0], [1]])),
                                     ('worker', profile([[0, 1]]))], lambda _isolate, location: location['tokenPos'])
        self.assertEqual(count, 4)
        self.assertEqual(funcs[0], {'function_name': 'encodeWalFrames', 'script_uri': 'package:omi/wal.dart',
                                    'line': 12, 'exclusive_pct': 50.0, 'inclusive_pct': 75.0})
        self.assertEqual(funcs[1]['exclusive_pct'], 25.0)
        self.assertEqual(funcs[1]['inclusive_pct'], 75.0)
        self.assertEqual(len(funcs), 2)

    def test_allocation_size_and_memory_usage_are_distinct(self):
        result = allocations([allocation('Uint8List', 64), allocation('Uint8List', 128), allocation('Other', 9)])
        self.assertEqual(result['alloc_bytes'], 201)
        self.assertEqual(result['heap_used_bytes'], 120)
        self.assertEqual(result['heap_external_bytes'], 18)
        self.assertEqual(result['allocators'][0]['allocated_bytes'], 192)
        self.assertEqual(result['allocators'][0]['instances_allocated'], 4)
        self.assertIsNone(allocations([])['alloc_bytes'])
        self.assertEqual(allocations([allocation('Uint8List', 128)],
                                     [allocation('Uint8List', 96)])['alloc_bytes'], 32)

    def test_vm_live_counter_is_reported_without_an_allocation_total(self):
        old = allocation('Uint8List', 8)
        new = allocation('Uint8List', 12)
        new['members'][0]['bytesCurrent'] = 12
        result = allocations([new], [old])
        self.assertIsNone(result['alloc_bytes'])
        self.assertEqual(result['allocator_metric'], 'live_growth_bytes')
        self.assertEqual(result['allocators'][0]['live_growth_bytes'], 4)

    def test_gc_explicit_pause_and_unavailable_pause(self):
        first = {'streamId': 'GC', 'event': {'kind': 'GC', 'durationMicros': 600}}
        second = {'streamId': 'GC', 'event': {'kind': 'GC', 'startTime': 10, 'endTime': 410}}
        unknown = {'streamId': 'GC', 'event': {'kind': 'GC', 'old': {'time': 1.2}}}
        self.assertEqual(gc_metrics([first, second]), {'gc_count': 2, 'gc_ms': 1})
        self.assertEqual(gc_metrics([first, unknown]), {'gc_count': 2, 'gc_ms': None})

    def test_gc_outer_timeline_intervals_are_unioned(self):
        self.assertEqual(gc_timeline_pause([
            {'cat': 'GC', 'name': 'CollectNewGeneration', 'tid': 1, 'ph': 'B', 'ts': 100},
            {'cat': 'GC', 'name': 'Scavenge', 'tid': 2, 'ph': 'X', 'ts': 200, 'dur': 700},
            {'cat': 'GC', 'name': 'CollectOldGeneration', 'tid': 3, 'ph': 'X', 'ts': 800, 'dur': 800},
            {'cat': 'GC', 'name': 'CollectNewGeneration', 'tid': 1, 'ph': 'E', 'ts': 1100},
        ]), 1.5)
        self.assertIsNone(gc_timeline_pause([]))

    def test_profile_brackets_work_and_resolves_token_position(self):
        vm = FakeVm()
        window = ProfileWindow(vm)
        vm.events += [{'streamId': 'Isolate', 'event': {'kind': 'IsolateStart',
                                                        'isolate': {'id': 'worker', 'name': 'wal-worker'}}}]
        result = window.finish()
        self.assertEqual(result['active_isolates'], [{'name': 'gym runner', 'id': 'main', 'system': False}])
        self.assertEqual(result['isolate_spawns'], 1)
        self.assertEqual(result['spawned_isolates'], ['wal-worker'])
        self.assertEqual(result['gc_count'], 0)
        self.assertEqual(result['functions'][0]['line'], 30)
        self.assertEqual(result['alloc_bytes'], 123)
        self.assertIn(('getAllocationProfile', {'isolateId': 'main', 'reset': True}), vm.calls)
        self.assertIn(('getCpuSamples', {'isolateId': 'main', 'timeOriginMicros': 170, 'timeExtentMicros': 10}), vm.calls)

    def test_cpu_polling_covers_disjoint_sample_intervals(self):
        vm = FakeVm()
        window = ProfileWindow(vm)
        window.capture_cpu(175)
        result = window.finish()
        self.assertEqual(result['cpu_samples'], 2)
        cpu_calls = [params for method, params in vm.calls if method == 'getCpuSamples']
        self.assertEqual([(row['timeOriginMicros'], row['timeExtentMicros']) for row in cpu_calls],
                         [(170, 5), (175, 5)])

    def test_vm_target_must_be_loopback(self):
        for url in ['ws://example.com:80/ws', 'http://192.168.1.3:9230/', 'ws://127.0.0.1/ws']:
            with self.assertRaises(ValueError):
                VmService(url)


class GymTest(unittest.TestCase):
    def test_bench_scoring_normalizes_fixed_workload_and_marks_unavailable(self):
        data = {'codec': 'opus', 'packets_per_second': 100, 'wall_ms': 300, 'cpu_ms': 240,
                'simulated_seconds': 60, 'bytes_written_disk': 384000}
        first = gym.bench_summary(data, 'baseline')
        second = gym.bench_summary(data | {'wall_ms': 1000, 'cpu_ms': 120}, 'new')
        self.assertEqual(first['scenario'], 'pendant_pipeline_opus_100pps')
        self.assertEqual(first['duration_s'], 60)
        self.assertEqual(first['budgets']['cpu']['user_ms_per_min'], 240)
        self.assertEqual(first['unavailable'], ['ble', 'radio', 'wake'])
        self.assertLess(second['estimated_mw'], first['estimated_mw'])
        with tempfile.TemporaryDirectory() as out:
            folder = Path(out)
            gym.save_results(folder, first, {'functions': [], 'allocators': []})
            self.assertEqual(gym.load_batch([folder]), [first])
            self.assertIsNone(list(gym.load_hotspots([folder]))[0]['radio_bursts'])

    def test_delta_reports_missing_rank_without_inventing_zero(self):
        name = {'function_name': 'encode', 'script_uri': 'package:omi/wal.dart', 'line': 40}
        allocator = {'class_name': 'Array', 'library_uri': 'dart:core', 'allocated_bytes': 2000}
        before = {'redraw_fps': 3, 'radio_bursts': 4, 'functions': [name | {'exclusive_pct': 7}],
                  'allocators': [allocator]}
        after = {'redraw_fps': 0, 'radio_bursts': 6, 'functions': [name | {'exclusive_pct': 5}]}
        by_metric = {row['name']: row for row in gym.hotspot_deltas([before], [after])}
        self.assertEqual(by_metric['encode (package:omi/wal.dart:40)']['delta'], -2)
        self.assertEqual(by_metric['redraw_fps']['delta'], -3)
        self.assertEqual(by_metric['radio_bursts']['delta'], 2)
        self.assertIsNone(by_metric['Array (dart:core)']['after'])
        self.assertIsNone(by_metric['Array (dart:core)']['delta'])

    def test_short_simulator_marker_uses_the_driver_receipt_when_vm_is_disabled(self):
        @contextmanager
        def fake_child(*_args):
            messages = queue.Queue()
            messages.put('flutter: OMI_POWER_SIM {"via":"driver"}')
            messages.put(None)
            yield Mock(wait=Mock(return_value=0)), messages

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            receipt = out / 'integration_response_data.json'
            receipt.write_text(json.dumps({'power_gym': {'duration_s': 12}}))
            with patch.object(gym, 'child_process', fake_child):
                bundle, vm = gym.run_flutter([], out / 'sim.log', 'OMI_POWER_SIM', False, 2, driver_receipt=receipt)
        self.assertEqual(bundle, {'duration_s': 12})
        self.assertFalse(vm['vm_available'])

    def test_radio_is_clipped_and_rebased_to_the_app_window(self):
        events = [{'t': t, 'tx_bytes': 10} for t in [1, 2, 3, 4]]
        self.assertEqual(gym.rebase_radio(events, 2, 2), [{'t': t, 'tx_bytes': 10} for t in [0, 1]])
        self.assertEqual(gym.read_payload('flutter: OMI_POWER_VM {"uri":"test"} suffix', 'OMI_POWER_VM '),
                         {'uri': 'test'})

    def test_wal_history_argument_defaults_and_bounds(self):
        self.assertEqual(gym.parse_args(['bench', '--out', '/tmp/a']).wal_history, 0)
        self.assertEqual(gym.parse_args(['bench', '--out', '/tmp/a', '--wal-history', '3000']).wal_history, 3000)
        self.assertEqual(gym.parse_args(['sim', '--device', 'ios-1', '--out', '/tmp/a', '--wal-history', '3000']).wal_history, 3000)
        for bad in ('-1', '80001'):
            with self.assertRaises(SystemExit):
                gym.parse_args(['bench', '--out', '/tmp/a', '--wal-history', bad])
            with self.assertRaises(SystemExit):
                gym.parse_args(['sim', '--device', 'ios-1', '--out', '/tmp/a', '--wal-history', bad])

    def test_bench_passes_wal_history_define_and_records_protocol_metadata(self):
        captured = {}

        def fake_run_flutter(argv, *_args, **_kwargs):
            captured['argv'] = argv
            return ({
                'codec': 'opus', 'packets_per_second': 100, 'wall_ms': 400, 'cpu_ms': 320,
                'simulated_seconds': 10, 'bytes_written_disk': 250000, 'wal_history_count': 3000,
            }, {'vm_available': False, 'functions': [], 'allocators': []})

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            args = gym.parse_args(['bench', '--out', str(out), '--seconds', '10', '--wal-history', '3000'])
            with patch.object(gym, 'run_flutter', side_effect=fake_run_flutter):
                gym.run_bench(args)
            summary = json.loads((out / 'power_summary.json').read_text())
        self.assertIn('--dart-define=OMI_POWER_GYM_WAL_HISTORY=3000', captured['argv'])
        self.assertEqual(summary['wal_history_count'], 3000)
        self.assertEqual(summary['gym_protocol']['wal_history_count'], 3000)

    def test_sim_passes_wal_history_define_and_records_protocol_metadata(self):
        captured = {}

        @contextmanager
        def fake_relay(*_args):
            yield {'port': 43210, 'epoch': 100.0}

        def fake_run_flutter(argv, *_args, **_kwargs):
            captured['argv'] = argv
            return ({
                'label': 'sim', 'platform': 'ios', 'scenario': 'pendant_recording_home_fg',
                'duration_s': 10, 'measurement_start_epoch_s': 101.0,
                'cpu': {'source': 'totals', 'user_ms': 500, 'system_ms': 0},
                'disk': {'source': 'totals', 'bytes_written': 1024},
                'ble': {'bridge_crossings': 0, 'rssi_reads': 0},
                'unavailable': ['ble', 'wake'],
                'frames': {'redraw_fps': 12.0},
                'process': {'cpu_ms': 500},
                'pendant': {'upload_requests': 0, 'packets_per_second': 100, 'wal_history_count': 3000},
                'wal_history_count': 3000,
            }, {'vm_available': False, 'functions': [], 'allocators': []})

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'radio.jsonl').write_text('')
            args = gym.parse_args(['sim', '--device', 'sim-1', '--out', str(out), '--seconds', '10',
                                   '--no-observe', '--wal-history', '3000'])
            with patch.object(gym, 'flutter_target', return_value='ios'), \
                 patch.object(gym, 'available_port', return_value=43211), \
                 patch.object(gym, 'radio_relay', fake_relay), \
                 patch.object(gym, 'run_flutter', side_effect=fake_run_flutter):
                gym.run_sim(args)
            summary = json.loads((out / 'power_summary.json').read_text())
        self.assertIn('--dart-define=OMI_POWER_GYM_WAL_HISTORY=3000', captured['argv'])
        self.assertEqual(summary['wal_history_count'], 3000)
        self.assertEqual(summary['gym_protocol']['wal_history_count'], 3000)

    def test_compare_rejects_mismatched_wal_history_counts_and_accepts_matching(self):
        def make_summary(cpu_ms, history, *, legacy=False):
            data = {'codec': 'opus', 'packets_per_second': 100, 'wall_ms': 300, 'cpu_ms': cpu_ms,
                    'simulated_seconds': 60, 'bytes_written_disk': 384000}
            summary = gym.bench_summary(data, f'h{history}')
            protocol = {'observe': False, 'packets_per_second': 100, 'warmup_seconds': 10}
            if not legacy:
                protocol['wal_history_count'] = history
                summary['wal_history_count'] = history
            summary['gym_protocol'] = protocol
            return summary

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, summary in (
                ('zero1', make_summary(240, 0)),
                ('zero2', make_summary(242, 0)),
                ('legacy1', make_summary(240, 0, legacy=True)),
                ('legacy2', make_summary(242, 0, legacy=True)),
                ('hist1', make_summary(500, 3000)),
                ('hist2', make_summary(504, 3000)),
                ('hist_after1', make_summary(300, 3000)),
                ('hist_after2', make_summary(302, 3000)),
            ):
                gym.save_results(root / name, summary, {'functions': [], 'allocators': []})

            # 0 vs 3000 fails closed.
            args = gym.parse_args(['compare', '--before', str(root / 'zero1'), str(root / 'zero2'),
                                   '--after', str(root / 'hist1'), str(root / 'hist2')])
            with self.assertRaisesRegex(ValueError, 'WAL history count'):
                gym.run_compare(args)

            # Legacy (no wal_history_count) vs 3000 fails closed.
            args = gym.parse_args(['compare', '--before', str(root / 'legacy1'), str(root / 'legacy2'),
                                   '--after', str(root / 'hist1'), str(root / 'hist2')])
            with self.assertRaisesRegex(ValueError, 'WAL history count'):
                gym.run_compare(args)

            # Legacy (implicitly 0) vs explicit 0 stays comparable.
            args = gym.parse_args(['compare', '--before', str(root / 'legacy1'), str(root / 'legacy2'),
                                   '--after', str(root / 'zero1'), str(root / 'zero2')])
            self.assertEqual(gym.run_compare(args), 0)

            # Matching 3000 vs 3000 succeeds.
            args = gym.parse_args(['compare', '--before', str(root / 'hist1'), str(root / 'hist2'),
                                   '--after', str(root / 'hist_after1'), str(root / 'hist_after2')])
            self.assertEqual(gym.run_compare(args), 0)


if __name__ == '__main__':
    unittest.main()
