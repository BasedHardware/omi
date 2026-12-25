#!/usr/bin/env python3
"""Tier 2 hardware ground truth: unplugged A/B/A/B power trials on a DEV build.

Android (Pixel ODPM + coulomb counter, Wi-Fi ADB) and iOS (wireless xctrace
Power Profiler) runs produce the same power_summary schema as Tier 1, plus a
`measured` block, and one power_device_receipt.json for the batch.

Safety (matches tool/perf/README.md): DEV bundle only; never install, uninstall,
clear or force-stop; `--keep-app-running` is mandatory; admission fails closed;
a charging device (AC/USB/wireless/dock, or a wired iPhone) is rejected unless
`--allow-charging-diagnostic`, which marks every receipt diagnostic_only and
never qualified_baseline. See POWER_README.md.
"""
import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

_here = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('power_proxy_scorer', _here / 'power_proxy_scorer.py')
scorer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scorer)

ANDROID_DEV_PACKAGE = 'com.friend.ios.dev'
IOS_DEV_BUNDLE = 'com.friend-app-with-wearable.ios12.development'
# Production identifiers, matched anywhere in the command text (a DEV suffix is not a match).
PROTECTED_ID_PATTERN = re.compile(r'com\.friend\.ios(?![\w.-])|com\.friend-app-with-wearable\.ios12(?![\w.-])')
# Device-destructive operations, matched as words anywhere in the joined command text so
# quoting (`sh -c '... uninstall ...'`) or a device-side shell cannot hide them.
FORBIDDEN_PATTERN = re.compile(
    r'(?<![\w-])(uninstall|install|install-multiple|install-create|clear|force-stop|kill|kill-all|killall|'
    r'reboot|terminate|erase|wipe|factory|unplug|set-inactive|rm|pkill)(?![\w-])|--reset(?![\w-])', re.I)
# Interpreters and command wrappers run arbitrary text the guard cannot see; refused anywhere.
INTERPRETERS = frozenset((
    'sh', 'bash', 'zsh', 'dash', 'fish', 'csh', 'tcsh', 'ksh', 'mksh', 'busybox', 'toybox', 'env', 'eval',
    'exec', 'command', 'xargs', 'nohup', 'nice', 'timeout', 'time', 'sudo', 'su', 'doas', 'script', 'watch',
    'python', 'python2', 'python3', 'perl', 'ruby', 'node', 'deno', 'bun', 'php', 'lua', 'tclsh', 'osascript',
    'swift', 'awk', 'gawk', 'sed', 'find', 'make', 'open'))
# --prepare-* commands may only start with these executables.
PREPARE_EXECUTABLES = frozenset(('adb', 'xcrun'))
EXIT_ADMISSION = 65
RECEIPT_SCHEMA = 'omi.power_device_receipt/v1'


class AdmissionError(ValueError):
    """The device or request cannot produce a trustworthy receipt; nothing ran."""


def _interpreter(token):
    name = os.path.basename(token.strip().strip('\'"')).lower()
    return name in INTERPRETERS or re.fullmatch(r'(python|perl|ruby|node|php|lua)[\d.]*', name) is not None


def guard_argv(argv):
    """Refuse destructive, production-targeting or interpreter-wrapped commands before they spawn."""
    tokens = [str(token) for token in argv]
    if not tokens:
        raise AdmissionError('refusing an empty command')
    text = ' '.join(tokens)
    for token in tokens:
        for word in re.split(r"[\s'\"`;&|()]+", token):
            if word and _interpreter(word):
                raise AdmissionError(f'refusing interpreter or command wrapper {word!r}: {shlex.join(tokens)}')
    match = FORBIDDEN_PATTERN.search(text)
    if match:
        raise AdmissionError(f'refusing destructive operation {match.group(0)!r}: {shlex.join(tokens)}')
    match = PROTECTED_ID_PATTERN.search(text)
    if match:
        raise AdmissionError(f'refusing to target production app {match.group(0)!r}')
    return tokens


def guard_prepare(command):
    """--prepare-* commands: a direct adb/xcrun invocation, never a shell string."""
    tokens = guard_argv(shlex.split(command))
    if os.path.basename(tokens[0]) not in PREPARE_EXECUTABLES:
        raise AdmissionError(f'--prepare commands must start with one of {sorted(PREPARE_EXECUTABLES)}; '
                             f'got {tokens[0]!r}')
    return tokens


class Runner:
    """Executes guarded host commands and logs every argv into the receipt."""

    def __init__(self, timeout=180):
        self.timeout = timeout
        self.log = []

    def __call__(self, argv, check=True, *, timeout=None):
        tokens = guard_argv(argv)
        self.log.append(tokens)
        limit = self.timeout if timeout is None else timeout
        result = subprocess.run(tokens, capture_output=True, text=True, timeout=limit)
        if check and result.returncode != 0:
            raise RuntimeError(f'{shlex.join(tokens)} exited {result.returncode}: {result.stderr.strip()[:400]}')
        return result.stdout


# ------------------------------------------------------------------ android --

def parse_dumpsys_battery(text):
    def value(name):
        match = re.search(rf'^\s*{re.escape(name)}:\s*(.+?)\s*$', text, re.M)
        return match.group(1) if match else None

    def integer(name):
        raw = value(name)
        return int(raw) if raw is not None and re.fullmatch(r'-?\d+', raw) else None
    powered = {kind: value(f'{kind} powered') for kind in ('AC', 'USB', 'Wireless', 'Dock')}
    if all(raw is None for raw in powered.values()):
        raise AdmissionError('dumpsys battery has no powered lines; cannot prove the device is unplugged')
    charge = integer('Charge counter')
    return {
        'powered': {kind.lower(): raw == 'true' for kind, raw in powered.items() if raw is not None},
        'level': integer('level'),
        'voltage_mv': integer('voltage'),
        'charge_counter_uah': charge if charge is not None and charge > 0 else None,
    }


def charging(battery):
    return any(battery['powered'].values())


_CHANNEL = re.compile(r'ChannelId:\s*(\d+),\s*ChannelName:\s*([^,\n]+?)\s*(?:,\s*ChannelSubsystem:\s*([^\n]+?))?\s*$', re.M)
_ENERGY = re.compile(r'ChannelId:\s*(\d+),\s*Timestamp \(ms\):\s*(\d+),\s*Duration \(ms\):\s*(\d+),\s*Energy \(uWs\):\s*(\d+)')


def parse_powerstats(text):
    """`dumpsys powerstats` ODPM rails -> {channel: {name, subsystem, timestamp_ms, energy_uws}}."""
    channels = {cid: {'name': name.strip(), 'subsystem': (subsystem or '').strip()}
                for cid, name, subsystem in _CHANNEL.findall(text)}
    rails = {}
    for cid, stamp, _duration, energy in _ENERGY.findall(text):
        meta = channels.get(cid, {'name': f'channel_{cid}', 'subsystem': ''})
        # The last measurement per channel is the newest accumulated reading.
        rails[cid] = {**meta, 'timestamp_ms': int(stamp), 'energy_uws': int(energy)}
    return rails


def powerstats_delta(before, after):
    if not before or not after:
        return None
    if set(before) != set(after):
        raise ValueError('ODPM channel set changed between snapshots')
    rails, spans = {}, []
    for cid, old in before.items():
        new = after[cid]
        energy = new['energy_uws'] - old['energy_uws']
        span = new['timestamp_ms'] - old['timestamp_ms']
        if energy < 0 or span <= 0:
            raise ValueError(f'ODPM rail {old["name"]} did not advance; counters reset or stale')
        rails[old['name']] = energy
        spans.append(span)
    duration = max(spans)
    total = sum(rails.values())
    return {'rails_uws': rails, 'total_uws': total, 'duration_ms': duration,
            'energy_mwh': round(total / 3.6e6, 6), 'average_mw': round(total / duration, 6)}


def perfetto_config(duration_ms, poll_ms=250):
    """Perfetto text config capturing ODPM power rails plus battery counters."""
    return (f'duration_ms: {int(duration_ms)}\n'
            'buffers { size_kb: 16384 fill_policy: RING_BUFFER }\n'
            'data_sources { config { name: "android.power" android_power_config {\n'
            f'  battery_poll_ms: {int(poll_ms)}\n'
            '  battery_counters: BATTERY_COUNTER_CHARGE\n'
            '  battery_counters: BATTERY_COUNTER_CURRENT\n'
            '  battery_counters: BATTERY_COUNTER_VOLTAGE\n'
            '  collect_power_rails: true\n'
            '} } }\n')


def coulomb(before, after, seconds):
    start, end = before['charge_counter_uah'], after['charge_counter_uah']
    volts = [v for v in (before['voltage_mv'], after['voltage_mv']) if v]
    if start is None or end is None or not volts or end > start:
        return None
    drop = start - end
    energy = drop * (sum(volts) / len(volts)) / 1e6     # uAh * mV = nWh
    return {'charge_drop_uah': drop, 'energy_mwh': round(energy, 6),
            'average_mw': round(energy * 3600.0 / seconds, 6)}


def qualify(summary, failure):
    """A device trial is a baseline only with a hardware headline and a verified unplugged battery."""
    summary['qualified_baseline'] = failure is None
    summary['diagnostic_only'] = failure is not None
    summary['qualification'] = 'qualified_baseline' if failure is None else 'diagnostic_only'
    if failure is not None:
        summary['qualification_failure'] = failure
    return summary


def adb(serial, *args):
    return ['adb', '-s', serial, *args]


def admit_android(run, serial, package, allow_charging):
    if package != ANDROID_DEV_PACKAGE:
        raise AdmissionError(f'only the DEV package {ANDROID_DEV_PACKAGE} may be measured; got {package}')
    if ':' not in serial and '_adb-tls-connect' not in serial:
        raise AdmissionError(f'{serial} is not a Wi-Fi ADB serial; a USB cable charges the phone. '
                             'Use `adb pair`/`adb connect` and unplug the cable.')
    if run(adb(serial, 'shell', 'getprop', 'ro.kernel.qemu'), check=False).strip() == '1':
        raise AdmissionError('emulators have no battery or ODPM; use a physical device')
    if not run(adb(serial, 'shell', 'pm', 'path', package), check=False).strip().startswith('package:'):
        raise AdmissionError(f'{package} is not installed; install it yourself first (this runner never installs)')
    battery = parse_dumpsys_battery(run(adb(serial, 'shell', 'dumpsys', 'battery')))
    if charging(battery) and not allow_charging:
        raise AdmissionError(f'device is powered ({battery["powered"]}); unplug it or pass '
                             '--allow-charging-diagnostic (receipt becomes diagnostic_only)')
    return battery


def app_pid(run, serial, package):
    pids = run(adb(serial, 'shell', 'pidof', package), check=False).split()
    if len(pids) != 1:
        raise AdmissionError(f'expected exactly one running {package} process, found {len(pids)}; '
                             'open the DEV app yourself (this runner never launches or stops it)')
    return pids[0]


def proc_io(run, serial, package, pid):
    try:
        return scorer.parse_proc_io(run(adb(serial, 'shell', 'run-as', package, 'cat', f'/proc/{pid}/io')))
    except (RuntimeError, ValueError):
        return None


def android_trial(run, serial, package, seconds, label, scenario, allow_charging, sleep=time.sleep):
    battery0 = admit_android(run, serial, package, allow_charging)
    pid = app_pid(run, serial, package)
    checkin0 = run(adb(serial, 'shell', 'dumpsys', 'batterystats', '--checkin'))
    rails0 = parse_powerstats(run(adb(serial, 'shell', 'dumpsys', 'powerstats'), check=False))
    io0 = proc_io(run, serial, package, pid)
    sleep(seconds)
    rails1 = parse_powerstats(run(adb(serial, 'shell', 'dumpsys', 'powerstats'), check=False))
    io1 = proc_io(run, serial, package, pid)
    checkin1 = run(adb(serial, 'shell', 'dumpsys', 'batterystats', '--checkin'))
    battery1 = parse_dumpsys_battery(run(adb(serial, 'shell', 'dumpsys', 'battery')))
    if app_pid(run, serial, package) != pid:
        raise AdmissionError('the DEV app restarted during the trial; per-process counters are invalid')
    plugged = charging(battery0) or charging(battery1)
    if plugged and not allow_charging:
        raise AdmissionError('device was plugged in during the trial; rerun unplugged')
    uid = scorer.checkin_uid(checkin1, package)
    keys = ('user_ms', 'system_ms', 'wakeups', 'wakelock_ms', 'fgs_ms', 'mobile_tx_bytes', 'mobile_rx_bytes',
            'wifi_tx_bytes', 'wifi_rx_bytes', 'mobile_active_ms', 'power_mah')
    delta = scorer.counter_delta(scorer.parse_batterystats_checkin(checkin0, uid),
                                 scorer.parse_batterystats_checkin(checkin1, uid), keys)
    if delta['user_ms'] is None or delta['system_ms'] is None:
        raise ValueError(f'batterystats has no cpu row for uid {uid}')
    unavailable = ['ble']
    disk = {'source': 'totals', 'bytes_written': 0}
    if io0 is not None and io1 is not None and io1 >= io0:
        disk['bytes_written'] = io1 - io0
    else:
        unavailable.append('disk')
    if delta['mobile_active_ms'] is None:
        unavailable.append('radio')
    wake = {key: min(delta[key] or 0, seconds * 1000.0) for key in ('wakelock_ms', 'fgs_ms')}
    summary = scorer.score({
        'tier': 'device', 'platform': 'android', 'label': label, 'scenario': scenario, 'duration_s': seconds,
        'radio': {'active_ms': delta['mobile_active_ms'] or 0,
                  'tx_bytes': (delta['mobile_tx_bytes'] or 0) + (delta['wifi_tx_bytes'] or 0),
                  'rx_bytes': (delta['mobile_rx_bytes'] or 0) + (delta['wifi_rx_bytes'] or 0)},
        'cpu': {'source': 'totals', 'user_ms': delta['user_ms'], 'system_ms': delta['system_ms']},
        'disk': disk, 'wake': wake, 'unavailable': unavailable,
    })
    summary['budgets']['cpu']['source'] = 'batterystats_checkin'
    if delta['wakeups'] is not None:
        summary['budgets']['cpu']['wakeups_per_s'] = round(delta['wakeups'] / seconds, 6)
    odpm = powerstats_delta(rails0, rails1)
    charge = coulomb(battery0, battery1, seconds)
    measured = {'odpm': odpm, 'coulomb': charge, 'app_attributed_mah': delta['power_mah'],
                'scope': 'device_rails' if odpm else 'battery_coulomb'}
    best = odpm or charge
    if best:
        measured.update(headline_value=best['average_mw'], headline_unit='mW',
                        headline_source='odpm' if odpm else 'coulomb')
    summary['measured'] = measured
    qualify(summary, 'charging' if plugged else None if best else 'no_hardware_headline')
    summary['device'] = {'serial': serial, 'package': package, 'pid': pid, 'uid': uid,
                         'battery_start': battery0, 'battery_end': battery1}
    return summary


# ---------------------------------------------------------------------- ios --

def ios_transport(run, udid):
    listing = run(['xcrun', 'devicectl', 'list', 'devices', '--json-output', '/dev/stdout'])
    for entry in json.loads(listing[listing.index('{'):]).get('result', {}).get('devices', []):
        if entry.get('hardwareProperties', {}).get('udid') == udid:
            return entry.get('connectionProperties', {}).get('transportType')
    return None


def ios_dev_pid(run, udid, bundle):
    """PID of the DEV Runner: match its installed bundle URL against running executables."""
    apps = run(['xcrun', 'devicectl', 'device', 'info', 'apps', '--device', udid,
                '--bundle-id', bundle, '--json-output', '/dev/stdout'])
    urls = [app.get('url', '') for app in json.loads(apps[apps.index('{'):]).get('result', {}).get('apps', [])
            if app.get('bundleIdentifier') == bundle]
    if len(urls) != 1 or not urls[0]:
        raise AdmissionError(f'{bundle} is not installed exactly once on {udid}; install it yourself first')
    processes = run(['xcrun', 'devicectl', 'device', 'info', 'processes', '--device', udid,
                     '--json-output', '/dev/stdout'])
    root = urls[0].rstrip('/') + '/'
    pids = [entry['processIdentifier'] for entry in
            json.loads(processes[processes.index('{'):]).get('result', {}).get('runningProcesses', [])
            if str(entry.get('executable', '')).startswith(root) and '/PlugIns/' not in str(entry.get('executable', ''))]
    if len(pids) != 1:
        raise AdmissionError(f'expected exactly one running DEV Runner process, found {len(pids)}; '
                             'open the DEV app yourself (this runner never launches or stops it)')
    return pids[0]


def ios_battery(run, udid, transport):
    """Battery state from lockdownd (libimobiledevice `ideviceinfo`): charging, or None when unverifiable.

    Transport alone cannot prove the phone is unplugged (MagSafe/Qi charge wirelessly),
    so an unreadable state is treated as unverified, never as unplugged.
    """
    argv = ['ideviceinfo', '-u', udid, '-q', 'com.apple.mobile.battery', '-x']
    if transport == 'localNetwork':
        argv.insert(1, '-n')
    try:
        state = plistlib.loads(run(argv).encode())
    except (OSError, RuntimeError, ValueError, plistlib.InvalidFileException, subprocess.TimeoutExpired):
        return None
    charging, external = state.get('BatteryIsCharging'), state.get('ExternalConnected')
    if not isinstance(charging, bool) or not isinstance(external, bool):
        return None
    return charging or external


def parse_xctrace_toc(text):
    return sorted({table.get('schema') for table in ET.fromstring(text).iter('table') if table.get('schema')})


def parse_xctrace_table(text):
    """`xctrace export --xpath` table XML -> (schema, columns, rows). Resolves id/ref reuse."""
    root = ET.fromstring(text)
    node = root.find('.//node') if root.tag != 'node' else root
    if node is None:
        raise ValueError('xctrace export has no node')
    schema = node.find('schema')
    if schema is None:
        raise ValueError('xctrace export has no schema')
    columns = [col.findtext('mnemonic') for col in schema.findall('col')]
    ids = {}
    rows = []
    for row in node.findall('row'):
        values = {}
        for column, element in zip(columns, list(row)):
            if element.get('ref') is not None:
                element = ids.get(element.get('ref'), element)
            for item in element.iter():
                if item.get('id') is not None:
                    ids[item.get('id')] = item
            values[column] = None if element.tag == 'sentinel' else (element.text or '').strip()
        rows.append(values)
    return schema.get('name'), columns, rows


def _numeric(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summarize_xctrace(tables, impact_columns=None):
    """Raw per-column stats for every exported table plus a power-impact headline.

    Instruments column mnemonics vary by Xcode release, so the headline is the
    mean per-row sum of columns whose mnemonic contains `impact` (override with
    --xctrace-impact-column). Raw stats are kept so the mapping is auditable.
    """
    stats, headline_rows = {}, []
    for schema, columns, rows in tables:
        numeric = {}
        for column in columns:
            values = [v for v in (_numeric(row.get(column)) for row in rows) if v is not None]
            if values:
                numeric[column] = {'n': len(values), 'sum': round(sum(values), 6),
                                   'mean': round(sum(values) / len(values), 6)}
        stats[schema] = {'rows': len(rows), 'columns': numeric}
        chosen = [c for c in numeric if (c in impact_columns if impact_columns else 'impact' in c.lower())]
        if chosen:
            headline_rows.extend(sum(_numeric(row.get(c)) or 0.0 for c in chosen) for row in rows)
    measured = {'xctrace': stats, 'scope': 'process_power_impact'}
    if headline_rows:
        measured.update(headline_value=round(sum(headline_rows) / len(headline_rows), 6),
                        headline_unit='power_impact', headline_source='xctrace')
    return measured


def trace_timeout(seconds):
    """Subprocess limit for a trace of `seconds`: the recording itself plus finalize/export headroom."""
    return max(180, int(seconds) + 120)


def ios_trial(run, udid, seconds, label, scenario, allow_charging, out, impact_columns=None):
    transport = ios_transport(run, udid)
    if transport is None:
        raise AdmissionError(f'{udid} is not listed by devicectl')
    wired = transport == 'wired'
    if wired and not allow_charging:
        raise AdmissionError(f'{udid} is connected over USB, which charges it; connect wirelessly (localNetwork) '
                             'and unplug, or pass --allow-charging-diagnostic')
    start_charging = ios_battery(run, udid, transport)
    if start_charging is not False and not allow_charging:
        raise AdmissionError(f'{udid} battery is {"charging" if start_charging else "unverified"}; unplug it '
                             '(including MagSafe/Qi) and make `ideviceinfo -q com.apple.mobile.battery` readable '
                             '(brew install libimobiledevice), or pass --allow-charging-diagnostic')
    pid = ios_dev_pid(run, udid, IOS_DEV_BUNDLE)
    trace = Path(out) / f'{label}.trace'
    run(['xcrun', 'xctrace', 'record', '--device', udid, '--template', 'Power Profiler',
         '--attach', str(pid), '--time-limit', f'{int(seconds)}s', '--output', str(trace), '--no-prompt'],
        timeout=trace_timeout(seconds))
    if ios_dev_pid(run, udid, IOS_DEV_BUNDLE) != pid:
        raise AdmissionError('the DEV app restarted during the trial; the attached trace is invalid')
    end_charging = ios_battery(run, udid, transport)
    if end_charging is not False and not allow_charging:
        raise AdmissionError(f'{udid} battery was {"charging" if end_charging else "unverified"} at the end of '
                             'the trial; rerun unplugged')
    schemas = parse_xctrace_toc(run(['xcrun', 'xctrace', 'export', '--input', str(trace), '--toc'],
                                    timeout=trace_timeout(seconds)))
    wanted = [s for s in schemas if any(word in s.lower() for word in ('power', 'energy', 'cpu', 'network'))]
    tables = [parse_xctrace_table(run(['xcrun', 'xctrace', 'export', '--input', str(trace), '--xpath',
                                       f'/trace-toc/run[@number="1"]/data/table[@schema="{schema}"]'],
                                      timeout=trace_timeout(seconds)))
              for schema in wanted]
    summary = scorer.score({'tier': 'device', 'platform': 'ios', 'label': label, 'scenario': scenario,
                            'duration_s': seconds, 'unavailable': ['radio', 'cpu', 'ble', 'disk', 'wake']})
    summary['measured'] = summarize_xctrace(tables, impact_columns)
    if wired or start_charging is not False or end_charging is not False:
        failure = 'charging' if wired or start_charging or end_charging else 'charging_unverified'
    else:
        failure = None if summary['measured'].get('headline_value') is not None else 'no_hardware_headline'
    qualify(summary, failure)
    summary['device'] = {'udid': udid, 'bundle': IOS_DEV_BUNDLE, 'pid': pid, 'transport': transport,
                         'trace': str(trace), 'battery_charging_start': start_charging,
                         'battery_charging_end': end_charging}
    return summary


# -------------------------------------------------------------- offline iOS --

def ios_import(args, run=None):
    spec = importlib.util.spec_from_file_location('power_ios_import', _here / 'power_ios_import.py')
    importer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(importer)
    run = run or importer.local_command
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ios-import-', dir=out) as temporary:
        trace = importer.prepare_trace(args.input, Path(temporary), run)
        rich = importer.read_trace(trace, args.process_name, args.pid, args.dsym_dir, run)
    whole = rich['phases']['all']
    value = whole.get('system_power', {}).get('pct_per_hr')
    unit, source = 'pct_per_hr', 'SystemPowerLevel'
    if value is None:
        impacts = [metric for kind in whole.get('process_power_by_row_kind', {}).values()
                   for name, metric in kind.items() if name.endswith('-impact') and metric is not None]
        if impacts:
            value, unit, source = sum(impacts), 'power_impact', 'ProcessSubsystemPowerImpact'
    failure = ('charging' if rich['charging_intervals'] else 'charging_unverified') if not rich['verified_unplugged'] else None
    if failure is None and any(phase.get('system_power', {}).get('rejected') for phase in rich['phases'].values()):
        failure = 'system_power_coverage_exceeds_wall'
    if failure is None and value is None:
        failure = 'no_hardware_headline'
    if failure is None and args.scenario == 'pendant_fg_bg' and any(
            rich['phases'][phase]['duration_s'] <= 0 for phase in ('foreground', 'background')):
        failure = 'missing_lifecycle_phase'
    rich.update(schema='omi.ios_power_import/v1', source=str(args.input.resolve()),
                label=args.label, scenario=args.scenario, allow_charging_diagnostic=args.allow_charging_diagnostic)
    qualify(rich, failure)
    summary = scorer.score({'tier': 'device', 'platform': 'ios', 'scenario': args.scenario, 'label': args.label,
                            'duration_s': rich['duration_s'], 'unavailable': list(scorer.BUDGETS)})
    summary['measured'] = {'headline_value': value, 'headline_unit': unit if value is not None else None,
                           'headline_source': source if value is not None else None,
                           'scope': 'system' if unit == 'pct_per_hr' else 'process_power_impact'}
    summary['verified_unplugged'] = rich['verified_unplugged']
    qualify(summary, failure)
    receipt = qualify({'schema': RECEIPT_SCHEMA, 'platform': 'ios', 'scenario': args.scenario,
                       'verified_unplugged': rich['verified_unplugged'], 'trials': [summary]}, failure)
    for name, data in [('ios_import_summary.json', rich), ('power_device_receipt.json', receipt)]:
        path = out / name
        pending = path.with_suffix('.json.pending')
        pending.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
        pending.replace(path)
    return rich


def parse_import_args(argv):
    parser = argparse.ArgumentParser(prog='power_device_run.py ios-import', description='Import an offline iOS trace')
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--label', required=True)
    parser.add_argument('--scenario', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--process-name', default='Runner')
    parser.add_argument('--pid', type=int, help='use the exact trace PID if the process name is ambiguous')
    parser.add_argument('--dsym-dir', type=Path)
    parser.add_argument('--allow-charging-diagnostic', action='store_true',
                        help='acknowledge diagnostic evidence; charging traces remain ineligible for comparison')
    return parser.parse_args(argv)


# -------------------------------------------------------------------- batch --

def trial_labels(order):
    if not order or set(order) - {'A', 'B'} or 'A' not in order or 'B' not in order:
        raise AdmissionError('--order must interleave A and B, e.g. ABAB')
    counts = {'A': 0, 'B': 0}
    labels = []
    for arm in order:
        counts[arm] += 1
        labels.append((arm, f'{arm}{counts[arm]}'))
    return labels


def run_batch(args, run=None, sleep=time.sleep):
    run = run or Runner()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    prepare = {'A': args.prepare_a, 'B': args.prepare_b}
    receipt = {'schema': RECEIPT_SCHEMA, 'platform': args.platform, 'scenario': args.scenario,
               'order': args.order, 'seconds': args.seconds, 'keep_app_running': True,
               'allow_charging_diagnostic': args.allow_charging_diagnostic,
               'started_at_utc': datetime.now(timezone.utc).isoformat(), 'trials': [], 'arms': {'A': [], 'B': []}}
    for arm, label in trial_labels(args.order):
        if prepare[arm]:
            run(guard_prepare(prepare[arm]))
        if args.platform == 'android':
            summary = android_trial(run, args.device, args.package, args.seconds, label, args.scenario,
                                    args.allow_charging_diagnostic, sleep)
        else:
            summary = ios_trial(run, args.device, args.seconds, label, args.scenario,
                                args.allow_charging_diagnostic, out, args.xctrace_impact_column)
        summary['arm'] = arm
        (out / label).mkdir(exist_ok=True)
        (out / label / 'power_summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n')
        receipt['trials'].append(summary)
        receipt['arms'][arm].append(label)
    diagnostic = any(trial['diagnostic_only'] for trial in receipt['trials'])
    receipt.update(diagnostic_only=diagnostic, qualified_baseline=not diagnostic,
                   qualification='diagnostic_only' if diagnostic else 'qualified_baseline',
                   finished_at_utc=datetime.now(timezone.utc).isoformat(), commands=getattr(run, 'log', []))
    if not diagnostic:
        arms = {arm: [t for t in receipt['trials'] if t['arm'] == arm] for arm in 'AB'}
        receipt['comparison'] = scorer.compare(arms['A'], arms['B'], args.max_regression_percent,
                                               args.max_cv_percent, min_runs=1)
    (out / 'power_device_receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    return receipt


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog='Offline iOS recordings: power_device_run.py ios-import --help')
    parser.add_argument('--platform', choices=('android', 'ios'), required=True)
    parser.add_argument('--device', required=True, help='Wi-Fi ADB serial (ip:port) or iPhone UDID')
    parser.add_argument('--package', default=ANDROID_DEV_PACKAGE, help='Android DEV package (only DEV is accepted)')
    parser.add_argument('--scenario', required=True, help='name of the scenario being held during each trial')
    parser.add_argument('--seconds', type=float, default=600.0)
    parser.add_argument('--order', default='ABAB')
    parser.add_argument('--prepare-a', help='host command run before each A trial (guarded)')
    parser.add_argument('--prepare-b', help='host command run before each B trial (guarded)')
    parser.add_argument('--out', required=True)
    parser.add_argument('--keep-app-running', action='store_true',
                        help='mandatory acknowledgement: the runner never launches, stops or uninstalls the app')
    parser.add_argument('--allow-charging-diagnostic', action='store_true')
    parser.add_argument('--xctrace-impact-column', action='append')
    parser.add_argument('--max-regression-percent', type=float, default=5.0)
    parser.add_argument('--max-cv-percent', type=float, default=10.0)
    args = parser.parse_args(argv)
    if not args.keep_app_running:
        raise AdmissionError('--keep-app-running is mandatory (Rule 1: never uninstall; see tool/perf/README.md)')
    if args.seconds < 60:
        raise AdmissionError('--seconds must be >= 60; shorter windows cannot resolve the radio tail or ODPM')
    trial_labels(args.order)
    for command in (args.prepare_a, args.prepare_b):
        if command:
            guard_prepare(command)
    return args


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == 'ios-import':
        args = parse_import_args(argv[1:])
        rich = ios_import(args)
        print(f"{rich['qualification']} verified_unplugged={str(rich['verified_unplugged']).lower()}"
              f" -> {args.out / 'ios_import_summary.json'}")
        for name, phase in rich['phases'].items():
            power = phase.get('system_power', {}).get('pct_per_hr')
            power_text = f'{power:.2f}%/hr' if power is not None else 'unavailable'
            print(f"{name}: {phase['duration_s']:.2f}s, {power_text}, hangs={phase.get('hangs', {}).get('count')}")
        return 0
    try:
        args = parse_args(argv)
        receipt = run_batch(args)
    except AdmissionError as error:
        print(f'power device run refused: {error}', file=sys.stderr)
        return EXIT_ADMISSION
    print(f"{receipt['qualification']}: {len(receipt['trials'])} trials -> {Path(args.out) / 'power_device_receipt.json'}")
    if 'comparison' in receipt:
        print(f"A/B verdict: {receipt['comparison']['verdict']} ({receipt['comparison']['change_percent']}%)")
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError, ET.ParseError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f'power device run failed: {error}')
