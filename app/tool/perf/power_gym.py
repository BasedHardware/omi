#!/usr/bin/env python3
"""Local virtual pendant benchmarks, VM attribution and Tier 1 comparisons."""
import argparse
from collections import defaultdict
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import queue
import re
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from power_gym_vm import ProfileWindow, RpcError, VmService
from power_proxy_run import load_batch, scorer, write_json

APP = Path(__file__).resolve().parents[2]
SCENARIOS = ('pendant_recording_home_fg', 'pendant_recording_bg', 'idle_connected_bg')


def bench_summary(result, label):
    return scorer.score({
        'label': label, 'scenario': f'pendant_pipeline_{result["codec"]}_{result["packets_per_second"]}pps',
        'platform': f'headless-{sys.platform}',
        # Normalize CPU and disk by the fixed amount of simulated audio. A
        # faster run finishing in less wall time must not score as busier.
        'duration_s': result['simulated_seconds'],
        'cpu': {'source': 'totals', 'user_ms': result['cpu_ms'], 'system_ms': 0},
        'disk': {'source': 'totals', 'bytes_written': result['bytes_written_disk']},
        'unavailable': ['radio', 'ble', 'wake'],
    }) | {'benchmark': result}


def read_payload(line, marker):
    if marker not in line:
        return None
    start = line.index(marker) + len(marker)
    return json.JSONDecoder().raw_decode(line[start:].lstrip())[0]


@contextmanager
def child_process(argv, output, env=None):
    with output.open('w') as log:
        process = subprocess.Popen(argv, cwd=APP, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, errors='replace', start_new_session=True, env=env)
        messages = queue.Queue()

        def consume():
            try:
                for line in process.stdout:
                    if 'OMI_POWER_VM ' not in line:
                        log.write(line)
                        log.flush()
                    messages.put(line)
            finally:
                messages.put(None)

        reader = threading.Thread(target=consume, daemon=True)
        reader.start()
        try:
            yield process, messages
        finally:
            if process.poll() is None or reader.is_alive():
                try:
                    signal_process(process, signal.SIGTERM)
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    signal_process(process, signal.SIGKILL)
                    process.wait(timeout=5)
            reader.join(timeout=5)
            process.stdout.close()


def signal_process(process, sig):
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        pass


def run_flutter(argv, output, marker, profile_enabled, deadline_s, map_uri=lambda uri, _: uri,
                env=None, poll_cpu=False, driver_receipt=None):
    bundle, profile = None, {'vm_available': False, 'functions': [], 'allocators': []}
    deadline = time.monotonic() + deadline_s
    with ExitStack() as stack:
        process, lines = stack.enter_context(child_process(argv, output, env))
        client = window = isolate = None
        attempted_profile = False
        next_cpu = deadline
        while time.monotonic() < deadline:
            # Drain the VM's finite CPU sample ring during long simulator runs.
            if window is not None and time.monotonic() >= next_cpu:
                try:
                    window.capture_cpu()
                    next_cpu = time.monotonic() + 2
                except (RpcError, OSError) as error:
                    window.errors.append(f'periodic CPU snapshot interrupted ({type(error).__name__})')
                    next_cpu = deadline
            try:
                line = lines.get(timeout=max(0.01, min(next_cpu, deadline) - time.monotonic()))
            except queue.Empty:
                continue
            if line is None:
                if process.wait(timeout=10):
                    raise ValueError(f'Flutter exited {process.returncode}; see {output}')
                if bundle is None and driver_receipt is not None and driver_receipt.exists():
                    bundle = (json.loads(driver_receipt.read_text()) or {}).get('power_gym')
                if bundle is None:
                    raise ValueError(f'Flutter produced no {marker} receipt; see {output}')
                if profile_enabled and not attempted_profile:
                    profile['vm_error'] = 'Flutter did not announce a VM service'
                return bundle, profile
            payload = read_payload(line, 'OMI_POWER_VM ')
            if payload is not None and profile_enabled and not attempted_profile:
                attempted_profile = True
                try:
                    uri = map_uri(payload['uri'], stack)
                    client = stack.enter_context(VmService(uri))
                    isolate = payload['isolate']
                    session = ProfileWindow(client)
                    client.call('ext.omi.power.start', isolateId=isolate)
                    window = session
                    if poll_cpu:
                        next_cpu = time.monotonic() + 2
                except (ValueError, RpcError, OSError, subprocess.SubprocessError) as error:
                    profile['vm_error'] = f'could not attach to the VM service ({type(error).__name__})'
            payload = read_payload(line, marker + ' ')
            if payload is not None:
                bundle = payload if 'via' not in payload else None
                if window is not None:
                    try:
                        if payload.get('via') == 'vm':
                            bundle = client.call('ext.omi.power.receipt', isolateId=isolate)
                        measurements = bundle.get('process', bundle) if bundle is not None else None
                        profile = window.finish(measured=measurements)
                    except (RpcError, OSError) as error:
                        profile['vm_error'] = str(error)
                    finally:
                        try:
                            client.call('ext.omi.power.finish', isolateId=isolate)
                        except (RpcError, OSError):
                            profile['vm_finish_acknowledged'] = False
                    window = None
                    next_cpu = deadline
        raise ValueError(f'Flutter did not finish within {deadline_s:g}s; see {output}')


def save_results(out, summary, profile):
    write_json(out / 'power_summary.json', summary)
    write_json(out / 'hotspots.json', {
        'schema': 'omi.power_gym_hotspots/v1', **profile,
        'redraw_fps': summary.get('frames', {}).get('redraw_fps'),
        'radio_bursts': summary['budgets']['radio']['bursts'] if 'radio' not in summary['unavailable'] else None,
    })


def run_bench(args):
    args.out.mkdir(parents=True, exist_ok=True)
    argv = ['flutter', 'test', '--no-pub', '--no-test-assets', '--reporter=expanded', '--concurrency=1']
    if args.observe:
        argv.extend(['--enable-vmservice', '--dart-define=OMI_POWER_GYM_OBSERVE=true'])
    argv.extend([f'--dart-define=OMI_POWER_GYM_SECONDS={args.seconds}',
                 f'--dart-define=OMI_POWER_GYM_RATE={args.rate}',
                 f'--dart-define=OMI_POWER_GYM_WARMUP_SECONDS={args.warmup_seconds}',
                 f'--dart-define=OMI_POWER_GYM_PCM={str(args.codec == "pcm").lower()}',
                 f'--dart-define=OMI_POWER_GYM_WAL_HISTORY={args.wal_history}',
                 'tool/perf/pendant_pipeline_bench.dart'])
    timeout = max(300, args.seconds + args.warmup_seconds + 180)
    result, profile = run_flutter(argv, args.out / 'bench.log', 'OMI_POWER_BENCH', args.observe, timeout)
    if 'compute_calls' in result:
        profile['compute_calls'] = result['compute_calls']
        profile['compute_counter_source'] = result['compute_counter_source']
    for key in ('gc_count', 'gc_ms', 'alloc_bytes', 'isolate_spawns'):
        result[key] = profile.get(key)
    summary = bench_summary(result, args.label)
    summary['wal_history_count'] = args.wal_history
    summary['gym_protocol'] = {'observe': args.observe, 'packets_per_second': args.rate,
                               'warmup_seconds': args.warmup_seconds,
                               'wal_history_count': args.wal_history}
    save_results(args.out, summary, profile)
    print(json.dumps(result, sort_keys=True))


def flutter_target(device):
    query = subprocess.run(['flutter', 'devices', '--machine'], cwd=APP, capture_output=True, text=True,
                           timeout=45, check=True)
    devices = [record for record in json.loads(query.stdout) if record.get('id') == device]
    if len(devices) != 1:
        raise ValueError('provide the exact ID of a booted virtual target from flutter devices --machine')
    target = devices[0]
    platform = target.get('targetPlatform', '')
    if target.get('emulator') and platform == 'ios':
        return 'ios'
    if target.get('emulator') and platform.startswith('android-') and re.fullmatch(r'emulator-\d+', device):
        return 'android'
    if device == 'macos' and platform.startswith('darwin-'):
        if not (APP / 'macos/Runner.xcodeproj').is_dir():
            raise ValueError('the Flutter app checkout needs a macOS Runner project for --device macos')
        return 'macos'
    raise ValueError('sim accepts an iOS Simulator, Android Emulator, or macOS target')


def available_port():
    with socket.create_server(('127.0.0.1', 0)) as sock:
        return sock.getsockname()[1]


def adb_port(stack, device, command, source, destination):
    adb = ['adb', '-s', device, command]
    result = subprocess.run([*adb, '--no-rebind', source, destination], capture_output=True, text=True,
                            check=True, timeout=10)
    bound = 'tcp:' + result.stdout.strip() if source == 'tcp:0' else source
    stack.callback(subprocess.run, [*adb, '--remove', bound], capture_output=True, timeout=10)
    return int(bound.split(':')[1])


@contextmanager
def radio_relay(upstream_port, log_path):
    clock = log_path.with_name('radio-clock.json')
    output = log_path.with_name('radio-proxy.log')
    argv = [sys.executable, str(Path(__file__).with_name('power_radio_proxy.py')), '--listen-port', '0',
            '--upstream', f'127.0.0.1:{upstream_port}', '--log', str(log_path.resolve()),
            '--clock-file', str(clock.resolve())]
    with child_process(argv, output) as (process, messages):
        try:
            line = messages.get(timeout=5)
        except queue.Empty:
            line = None
        if line is None or not line.startswith('power radio proxy listening'):
            raise ValueError(f'radio proxy did not bind loopback; see {output}')
        yield json.loads(clock.read_text())
        if process.poll() is not None:
            raise ValueError(f'radio proxy exited during the run; see {output}')


def rebase_radio(events, offset, duration):
    return [dict(event, t=round(event['t'] - offset, 6)) for event in events
            if offset <= event['t'] < offset + duration]


def run_sim(args):
    platform = flutter_target(args.device)
    args.out.mkdir(parents=True, exist_ok=True)
    fixture_port = available_port()
    event_path = args.out / 'radio.jsonl'
    with ExitStack() as stack:
        upstream = fixture_port
        if platform == 'android':
            upstream = adb_port(stack, args.device, 'forward', 'tcp:0', f'tcp:{fixture_port}')
        proxy = stack.enter_context(radio_relay(upstream, event_path))
        proxy_port = proxy['port']
        map_uri = lambda uri, _: uri
        if platform == 'android':
            adb_port(stack, args.device, 'reverse', f'tcp:{proxy_port}', f'tcp:{proxy_port}')

            def map_uri(uri, scope):
                original = urlsplit(uri)
                port = adb_port(scope, args.device, 'forward', 'tcp:0', f'tcp:{original.port}')
                return urlunsplit(original._replace(netloc=f'127.0.0.1:{port}'))

        # drive lets HeavyProfileBinding own real frame scheduling. flutter
        # test installs a stock IntegrationTest binding before main() runs.
        argv = ['flutter', 'drive', '--debug', '--no-pub', '--no-dds', '--no-uninstall-first',
                '--driver=test_driver/integration_test_driver.dart',
                '--target=integration_test/perf/power_gym_main.dart', '-d', args.device]
        if platform != 'macos':
            argv.extend(['--flavor', 'dev'])
        driver_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='power-driver-', dir=args.out.resolve())))
        env = dict(os.environ, OMI_PERF_DEVICE_OUTPUT_DIR=str(driver_dir))
        if platform == 'ios':
            xcconfig = args.out.resolve() / 'simulator.xcconfig'
            xcconfig.write_text('ARCHS = arm64\nEXCLUDED_ARCHS[sdk=iphonesimulator*] = i386 x86_64\n'
                                'CODE_SIGNING_ALLOWED = NO\nCODE_SIGN_ENTITLEMENTS =\n')
            env['XCODE_XCCONFIG_FILE'] = str(xcconfig)
        defines = {
            'OMI_APP_PROFILE': 'local_dev',
            'OMI_POWER_GYM_SCENARIO': args.scenario, 'OMI_POWER_GYM_SECONDS': args.seconds,
            'OMI_POWER_GYM_RATE': args.rate, 'OMI_POWER_GYM_FIXTURE_PORT': fixture_port,
            'OMI_POWER_GYM_WAL_HISTORY': args.wal_history,
            'OMI_POWER_RADIO_PROXY_URL': f'http://127.0.0.1:{proxy_port}/',
            'OMI_POWER_GYM_OBSERVE': str(args.observe).lower(),
        }
        argv.extend(f'--dart-define={key}={value}' for key, value in defines.items())
        bundle, profile = run_flutter(argv, args.out / 'sim.log', 'OMI_POWER_SIM', args.observe,
                                      args.seconds + args.startup_timeout, map_uri, env, poll_cpu=True,
                                      driver_receipt=driver_dir / 'integration_response_data.json')
    window_start = bundle['measurement_start_epoch_s'] - proxy['epoch']
    bundle['network_events'] = rebase_radio(scorer.read_event_log(event_path.read_text().splitlines()),
                                           window_start, bundle['duration_s'])
    if bundle['pendant']['upload_requests'] and not bundle['network_events']:
        raise ValueError('fixture saw uploads but radio proxy observed no bytes during the run')
    bundle['label'] = args.label
    bundle['platform'] = f'{platform}-virtual'
    write_json(args.out / 'bundle.json', bundle)
    summary = scorer.score(bundle) | {key: bundle[key] for key in ('frames', 'process', 'pendant')}
    summary['wal_history_count'] = args.wal_history
    summary['gym_protocol'] = {'observe': args.observe, 'packets_per_second': args.rate,
                               'wal_history_count': args.wal_history}
    for key in ('compute_calls', 'compute_counter_source'):
        profile[key] = bundle['process'].get(key)
    save_results(args.out, summary, profile)
    print(f"{args.scenario}: estimated_mw={summary['estimated_mw']:.3f}, "
          f"redraw_fps={summary['frames']['redraw_fps']:.2f}, bursts={summary['budgets']['radio']['bursts']}")


def hotspot_deltas(before, after):
    def aggregate(profiles):
        metrics = defaultdict(list)
        for profile in profiles:
            measures = {('window', name): profile[name] for name in ('redraw_fps', 'radio_bursts')
                        if profile.get(name) is not None}
            for row in profile.get('functions', []):
                source = f'{row["script_uri"] or "?"}:{row["line"] or "?"}'
                measures[('Dart exclusive %', f'{row["function_name"]} ({source})')] = row['exclusive_pct']
            allocator_field = profile.get('allocator_metric', 'allocated_bytes')
            for row in profile.get('allocators', []):
                source = row['library_uri'] or '?'
                if row.get(allocator_field) is not None:
                    measures[(allocator_field.replace('_', ' '), f'{row["class_name"]} ({source})')] = row[allocator_field]
            for metric, reading in measures.items():
                metrics[metric].append(reading)
        return {key: statistics.median(values) for key, values in metrics.items()}

    left, right = aggregate(before), aggregate(after)
    rows = []
    for kind, name in sorted(left.keys() | right.keys()):
        old, new = left.get((kind, name)), right.get((kind, name))
        rows.append({'metric': kind, 'name': name, 'before': old, 'after': new,
                     'delta': new - old if old is not None and new is not None else None})
    return rows


def load_hotspots(paths):
    for raw in paths:
        item = Path(raw)
        path = (item if item.is_dir() else item.parent) / 'hotspots.json'
        if path.exists():
            yield json.loads(path.read_text())


def normalized_gym_protocol(summary):
    protocol = summary.get('gym_protocol')
    top_history = summary.get('wal_history_count')
    if protocol is None:
        return None
    if top_history is not None and 'wal_history_count' in protocol and protocol['wal_history_count'] != top_history:
        raise ValueError('inconsistent wal_history_count between summary and gym_protocol')
    normalized = dict(protocol)
    normalized.setdefault('wal_history_count', 0 if top_history is None else top_history)
    return normalized


def run_compare(args):
    before, after = load_batch(args.before), load_batch(args.after)
    combined = before + after
    protocols = {json.dumps(normalized_gym_protocol(item), sort_keys=True) for item in combined}
    history_counts = {
        item.get('wal_history_count', (item.get('gym_protocol') or {}).get('wal_history_count', 0))
        for item in combined
    }
    if len(protocols) > 1 or len(history_counts) > 1:
        raise ValueError(
            'gym comparisons require matching packet rate, warmup, WAL history count, and VM observation settings'
        )
    result = scorer.compare(before, after, args.max_regression_percent, args.max_cv_percent, args.min_runs)
    rows = hotspot_deltas(load_hotspots(args.before), load_hotspots(args.after))
    if args.out:
        write_json(args.out, result | {'hotspot_deltas': rows})
    print(f"{result['verdict']}: {result['before']['median']:.4f} -> {result['after']['median']:.4f} "
          f"{result['headline_unit']} ({result['change_percent']}%)")
    if rows:
        print('| Metric | Hotspot | Before | After | Delta |')
        print('|---|---|---:|---:|---:|')
        for row in rows:
            values = ['—' if row[key] is None else f'{row[key]:.4g}' for key in ('before', 'after', 'delta')]
            name = row['name'].replace('|', r'\|')
            print(f"| {row['metric']} | {name} | {' | '.join(values)} |")
    return 0 if result['passed'] else 1


def parse_args(argv=None):
    command = argparse.ArgumentParser(description=__doc__)
    sub = command.add_subparsers(dest='command', required=True)
    bench = sub.add_parser('bench', help='run the compressed headless Dart WAL benchmark')
    sim = sub.add_parser('sim', help='run the full fixture on a booted virtual Flutter device')
    for parser, seconds in ((bench, 60), (sim, 120)):
        parser.add_argument('--out', required=True, type=Path)
        parser.add_argument('--label', default=parser.prog.split()[-1])
        parser.add_argument('--seconds', type=int, default=seconds)
        parser.add_argument('--rate', type=int, default=100)
        parser.add_argument('--observe', action=argparse.BooleanOptionalAction, default=parser is sim)
        parser.add_argument('--wal-history', type=int, default=0,
                            help='historical synced WAL rows to seed before warmup/measurement (default: 0)')
    bench.add_argument('--codec', choices=('opus', 'pcm'), default='opus')
    bench.add_argument('--warmup-seconds', type=int, default=10)
    sim.add_argument('--device', required=True)
    sim.add_argument('--startup-timeout', default=1200, type=int, help='maximum seconds for cold build and startup')
    sim.add_argument('--scenario', choices=SCENARIOS, default=SCENARIOS[0])
    vm = sub.add_parser('vm-profile', help='read an existing loopback VM service without resetting its counters')
    vm.add_argument('--uri', required=True)
    vm.add_argument('--out', required=True, type=Path)
    compare = sub.add_parser('compare', help='compare scorer receipts and their associated hotspots')
    compare.add_argument('--before', nargs='+', required=True)
    compare.add_argument('--after', nargs='+', required=True)
    compare.add_argument('--out', type=Path)
    compare.add_argument('--max-regression-percent', default=5, type=float)
    compare.add_argument('--max-cv-percent', default=10, type=float)
    compare.add_argument('--min-runs', default=2, type=int)
    args = command.parse_args(argv)
    if args.command in ('bench', 'sim') and (
            not 1 <= args.rate <= 1000 or not (4 if args.command == 'sim' else 1) <= args.seconds <= 900):
        command.error('rate must be 1–1000 and seconds must be 1–900 (4–900 for sim)')
    if args.command in ('bench', 'sim') and not 0 <= args.wal_history <= 80000:
        command.error('--wal-history must be 0–80000')
    if args.command == 'bench' and not 0 <= args.warmup_seconds <= 60:
        command.error('--warmup-seconds must be 0–60')
    if args.command == 'sim' and args.startup_timeout < 60:
        command.error('--startup-timeout must be at least 60 seconds')
    return args


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.command == 'bench':
            run_bench(args)
        elif args.command == 'sim':
            run_sim(args)
        elif args.command == 'compare':
            return run_compare(args)
        else:
            with VmService(args.uri) as service:
                profile = ProfileWindow(service, reset=False).finish(reset=False)
            write_json(args.out / 'hotspots.json', profile)
            print(f"{profile['cpu_samples']} CPU samples across {profile['active_isolate_count']} active isolates")
        return 0
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'power gym: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    def interrupted(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
