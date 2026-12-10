"""Offline Xcode Power Profiler archive dispatch and phase attribution."""
from collections import Counter, defaultdict
from pathlib import Path
import math
import re
import subprocess
import xml.etree.ElementTree as ET

SCHEMAS = {
    'DeviceChargingState', 'DisplayBrightnessLevel', 'ProcessLifecycleChange',
    'SystemPowerLevel', 'ProcessSubsystemPowerImpact', 'ProcessQOSExecution',
    'SystemThermalState', 'SystemSleepState', 'OSSignpostIntervals', 'MicrostackshotsProfile',
}
IMPACT = {0: ('cpu-impact', 'display-impact'), 1: ('networking-impact',), 2: ('gpu-impact',)}
COUNTERS = {0: ('cpu-instructions',), 1: ('wifi-received', 'wifi-transmitted',
                                         'cellular-received', 'cellular-transmitted'), 2: ()}
QOS = ('Default', 'User Interactive', 'User Initiated', 'Utility', 'Background')


def local_command(argv):
    """Fixed offline commands only. No device commands or shell interpolation."""
    result = subprocess.run(argv, capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f'{argv[:3]} exited {result.returncode}: {result.stderr.strip()[:600]}')
    return result.stdout


def prepare_trace(source, temporary, run):
    source = source.resolve(strict=True)
    if source.suffix.lower() == '.aar' and source.is_file():
        extracted = temporary / 'extracted'
        extracted.mkdir()
        run(['/usr/bin/aa', 'extract', '-i', str(source), '-d', str(extracted)])
        candidates = [path for path in extracted.rglob('*')
                      if not path.is_symlink() and path.suffix.lower() in ('.atrc', '.trace')
                      and path.resolve().is_relative_to(extracted)
                      and not any(part.lower().endswith('.trace') for part in path.relative_to(extracted).parts[:-1])]
        if len(candidates) != 1:
            raise ValueError(f'expected one .atrc or .trace in archive, found {len(candidates)}')
        source = candidates[0]
    if source.suffix.lower() == '.atrc' and source.is_file():
        trace = temporary / 'imported.trace'
        run(['xcrun', 'xctrace', 'import', '--input', str(source), '--output', str(trace)])
        return trace
    if source.suffix.lower() == '.trace' and (source.is_file() or source.is_dir()):
        return source
    raise ValueError('expected an iOS Power Profiler .aar, .atrc or .trace')


class Table:
    """Retain structured cells so nested process, frame and binary refs resolve."""
    def __init__(self, xml, expected):
        root = ET.fromstring(xml)
        nodes = [root] if root.tag == 'node' else root.findall('.//node')
        schemas = [node.find('schema') for node in nodes if node.find('schema') is not None]
        if not schemas or nodes[0].find('schema') is None or any(schema.get('name') != expected for schema in schemas):
            raise ValueError(f'expected {expected} export')
        columns = [col.findtext('mnemonic') for col in schemas[0].findall('col')]
        if any([col.findtext('mnemonic') for col in schema.findall('col')] != columns for schema in schemas):
            raise ValueError(f'{expected} column set changed across tables')
        # xctrace emits continuation nodes for multiple instruments exporting
        # the same schema. Those nodes inherit columns and refs.
        self.ids = {element.get('id'): element for node in nodes
                    for element in node.iter() if element.get('id') is not None}
        self.rows = []
        for node in nodes:
            for row in node.findall('row'):
                if len(row) != len(columns):
                    raise ValueError(f'{expected} row does not match its schema')
                self.rows.append(dict(zip(columns, map(self.resolve, row))))

    def resolve(self, element):
        if element is not None and 'ref' in element.attrib:
            try:
                return self.ids[element.get('ref')]
            except KeyError as error:
                raise ValueError(f'unresolved xctrace cell reference {error}') from error
        return element

    def pid(self, row):
        process = row.get('process')
        if process is None:
            return None
        return int(value({'pid': self.resolve(process.find('pid'))}, 'pid', 0))


def value(row, key, default=None):
    cell = row.get(key)
    if cell is None or cell.tag == 'sentinel':
        return default
    return cell.text.strip() if cell.text and cell.text.strip() else default


def formatted(row, key, default=None):
    cell = row.get(key)
    return cell.get('fmt', value(row, key, default)) if cell is not None else default


def seconds(row, key):
    return int(value(row, key, 0)) / 1e9


def interval(row):
    start = seconds(row, 'start')
    return start, start + seconds(row, 'duration')


def overlap(row, windows):
    start, end = interval(row)
    return sum(max(0, min(end, right) - max(start, left)) for left, right in windows)


def inside(t, windows):
    return any(left <= t < right for left, right in windows)


def _subtract(windows, cut_left, cut_right):
    kept = []
    for left, right in windows:
        if cut_right <= left or cut_left >= right:
            kept.append((left, right))
            continue
        if left < cut_left:
            kept.append((left, cut_left))
        if cut_right < right:
            kept.append((cut_right, right))
    return kept


def phase_windows(lifecycle, brightness, duration):
    periods = [(max(0, start), min(duration, end), value(row, 'application-period'))
               for row in lifecycle for start, end in [interval(row)] if end > start]
    periods.sort()
    if any(later[0] + 1e-6 < earlier[1] for earlier, later in zip(periods, periods[1:])):
        raise ValueError('target process has overlapping lifecycle periods')
    foreground = [(start, end) for start, end, phase in periods if phase == 'Foreground' and end > start]
    # Initial background does not belong to the locked recording after the Home period.
    background = [(start, end) for start, end, phase in periods if phase == 'Background' and end > start
                  and (not foreground or start >= foreground[0][1] - 1e-6)]
    levels = sorted((seconds(row, 'start'), float(value(row, 'brightness')))
                    for row in brightness if value(row, 'brightness') is not None)
    unlock = None
    bright = []
    for index, ((previous_t, previous), (t, current)) in enumerate(zip(levels, levels[1:])):
        if not inside(t, background):
            continue
        # AOD can be nonzero. Require restoration to the pre-lock brightness
        # band as well as a substantial jump over the preceding locked value.
        pre_lock = [level for at, level in levels if at <= previous_t and inside(at, foreground)]
        if foreground and not pre_lock:
            pre_lock = [level for at, level in levels if at <= foreground[0][0]]
        if not pre_lock or current < 0.8 * max(pre_lock) or current < previous + 20:
            continue
        if duration - 10 <= t < duration:
            # The phone was unlocked to stop the capture: the rest is not locked.
            unlock = t
            background = [(start, min(end, t)) for start, end in background if start < t]
            break
        # A lit screen inside a background period (lock-screen wake, notification
        # read) is a different display state: exclude it until the display dims.
        end = next((at for at, level in levels[index + 2:] if level < 0.8 * max(pre_lock)), duration)
        bright.append((t, end))
        background = _subtract(background, t, end)
    windows = {'all': [(0, duration)], 'foreground': foreground, 'background': background}
    return windows, periods, unlock, bright


def phase_summary(tables, pid, windows):
    wall = sum(right - left for left, right in windows)
    result = {'duration_s': round(wall, 6), 'windows_s': windows}
    if not wall:
        return result
    if 'SystemPowerLevel' in tables:
        weighted = covered = 0.0
        count = spikes = 0
        for row in tables['SystemPowerLevel'].rows:
            span, power = overlap(row, windows), value(row, 'power-usage')
            if not span or power is None:
                continue
            power = float(power)
            if seconds(row, 'start') == 0 and power > 500:
                spikes += 1
                continue
            weighted += power * span
            covered += span
            count += 1
        # Overlapping rows (a duplicated track) can make coverage exceed wall time.
        # A rate weighted over that double-counted time is not a measurement.
        excess = covered > wall + max(1e-3, wall * 1e-4)
        result['system_power'] = {'pct_per_hr': round(weighted / covered, 6) if covered and not excess else None,
                                  'coverage_s': round(covered, 6), 'samples': count,
                                  'init_spikes_filtered': spikes}
        if excess:
            result['system_power']['rejected'] = 'coverage_exceeds_wall'

    if 'ProcessSubsystemPowerImpact' in tables:
        table = tables['ProcessSubsystemPowerImpact']
        groups = {}
        for kind, impacts in IMPACT.items():
            weighted, coverage, totals = Counter(), Counter(), Counter()
            for row in table.rows:
                if table.pid(row) != pid or value(row, 'row-kind') != str(kind):
                    continue
                span = overlap(row, windows)
                if not span:
                    continue
                for name in impacts:
                    metric = float(value(row, name, -1))
                    if metric >= 0:
                        weighted[name] += metric * span
                        coverage[name] += span
                for name in COUNTERS[kind]:
                    raw = int(value(row, name, 0))
                    row_duration = seconds(row, 'duration')
                    totals[name] += raw if abs(span - row_duration) < 1e-8 else raw * span / row_duration
            groups[str(kind)] = {
                **{name: round(weighted[name] / coverage[name], 6) if coverage[name] else None for name in impacts},
                **{name: round(totals[name]) for name in COUNTERS[kind]},
                'coverage_s': {name: round(coverage[name], 6) for name in impacts},
            }
        groups['0']['gips'] = round(groups['0']['cpu-instructions'] / wall / 1e9, 6)
        result['process_power_by_row_kind'] = groups
    if 'ProcessQOSExecution' in tables:
        table = tables['ProcessQOSExecution']
        qos = Counter(dict.fromkeys(QOS, 0))
        for row in table.rows:
            if table.pid(row) == pid and (span := overlap(row, windows)):
                qos[formatted(row, 'qos-class', 'Unknown')] += (
                    seconds(row, 'qos-duration') * span / seconds(row, 'duration'))
        total = sum(qos.values())
        result['cpu'] = {'cpu_s': round(total, 6), 'active_cores': round(total / wall, 6),
                         'qos': {name: {'cpu_s': round(cpu, 6), 'pct': round(cpu / total * 100, 6) if total else 0}
                                 for name, cpu in sorted(qos.items())}}
    if 'SystemThermalState' in tables:
        result['thermal'] = [{'start_s': max(left, start), 'duration_s': min(right, end) - max(left, start),
                              'state': formatted(row, 'thermal-state')}
                             for row in tables['SystemThermalState'].rows for start, end in [interval(row)]
                             for left, right in windows if min(right, end) > max(left, start)]
    if 'SystemSleepState' in tables:
        result['sleep_intervals'] = sum(bool(overlap(row, windows)) for row in tables['SystemSleepState'].rows)
    if 'OSSignpostIntervals' in tables:
        table = tables['OSSignpostIntervals']
        hangs = [round(seconds(row, 'duration') * 1000, 6) for row in table.rows
                 if value(row, 'name') == 'HangInterval' and table.pid(row) == pid
                 and inside(seconds(row, 'start'), windows)]
        result['hangs'] = {'count': len(hangs), 'max_ms': max(hangs, default=None), 'durations_ms': hangs}
    if 'MicrostackshotsProfile' in tables:
        result['microstackshots'] = microstackshots(tables['MicrostackshotsProfile'], pid, windows)
    return result


def microstackshots(table, pid, windows):
    cores, threads, binaries, offsets = Counter(), Counter(), Counter(), Counter()
    load_addresses = {}
    rows = 0
    for row in table.rows:
        if table.pid(row) != pid or not inside(seconds(row, 'timestamp'), windows):
            continue
        rows += 1
        core = formatted(row, 'core', '')
        weight = int(value(row, 'weight', 1))
        cores['P' if '(P Core)' in core else 'E' if '(E Core)' in core else 'unknown'] += weight
        threads[formatted(row, 'thread', 'unknown')] += weight
        backtrace = row.get('backtrace')
        if backtrace is None:
            continue
        seen_images, seen_offsets = set(), set()
        for raw_frame in backtrace.findall('frame'):
            frame = table.resolve(raw_frame)
            binary = table.resolve(frame.find('binary'))
            if binary is None or not binary.get('UUID'):
                continue
            name, uuid = binary.get('name', '(unknown)'), binary.get('UUID').upper()
            seen_images.add((name, uuid))
            if frame.get('addr') and binary.get('load-addr'):
                load_addr = int(binary.get('load-addr'), 0)
                offset = int(frame.get('addr'), 0) - load_addr
                if offset >= 0:
                    location = (name, uuid, binary.get('arch') or '', offset)
                    seen_offsets.add(location)
                    load_addresses[location] = load_addr
        binaries.update({image: weight for image in seen_images})
        offsets.update({location: weight for location in seen_offsets})
    total = sum(cores.values())

    def top(counter):
        return sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:10]

    return {'samples': rows, 'weighted_samples': total, 'core_samples': dict(cores),
            'core_share_pct': {core: round(cores[core] * 100 / total, 6) if total else None
                               for core in ('P', 'E', 'unknown')},
            'top_threads': [{'thread': thread, 'samples': count} for thread, count in top(threads)],
            'top_binaries': [{'binary': name, 'uuid': uuid, 'samples': count}
                             for (name, uuid), count in top(binaries)],
            'top_offsets': [{'binary': name, 'uuid': uuid, 'arch': arch, 'offset': hex(offset),
                             'load_address': hex(load_addresses[(name, uuid, arch, offset)]), 'samples': count}
                            for (name, uuid, arch, offset), count in top(offsets)]}


def symbolize(phases, directory, run):
    symbols = {}
    for dwarf in sorted(directory.rglob('*.dSYM/Contents/Resources/DWARF/*')):
        if dwarf.is_file():
            for uuid, arch in re.findall(r'UUID: ([A-Fa-f0-9-]+) \(([^)]+)\)',
                                         run(['xcrun', 'dwarfdump', '--uuid', str(dwarf)])):
                symbols[(uuid.upper(), arch)] = dwarf
    groups = defaultdict(list)
    for phase in phases.values():
        for entry in phase.get('microstackshots', {}).get('top_offsets', []):
            key = (entry['uuid'], entry['arch'])
            if key in symbols:
                groups[(*key, entry['load_address'])].append(entry)
    for (uuid, arch, load), entries in groups.items():
        offsets = list(dict.fromkeys(entry['offset'] for entry in entries))
        addresses = [hex(int(load, 0) + int(offset, 0)) for offset in offsets]
        lines = run(['xcrun', 'atos', '-o', str(symbols[(uuid, arch)]), '-arch', arch, '-l', load, *addresses]).splitlines()
        if len(lines) == len(offsets):
            lookup = dict(zip(offsets, lines))
            for entry in entries:
                name = lookup[entry['offset']]
                if name and not name.startswith('0x'):
                    entry['symbol'] = name


def read_trace(trace, process_name, target_pid, dsym_dir, run):
    command = ['xcrun', 'xctrace', 'export', '--input', str(trace)]
    toc = ET.fromstring(run([*command, '--toc']))
    traces = toc.findall('run')
    if len(traces) != 1:
        raise ValueError(f'expected one Power Profiler run, found {len(traces)}')
    entry = traces[0]
    number = int(entry.attrib['number'])
    duration = float(entry.findtext('info/summary/duration'))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('trace has no positive duration')
    processes = [process for process in entry.findall('processes/process')
                 if (process.get('name') == process_name if target_pid is None else process.get('pid') == str(target_pid))]
    if len(processes) != 1:
        raise ValueError(f'expected one target {process_name!r} (or use --pid), found {len(processes)}')
    process = processes[0]
    pid = int(process.attrib['pid'])
    schemas = {table.get('schema') for table in entry.findall('data/table')}
    tables = {
        name: Table(run([*command, '--xpath', f'/trace-toc/run[@number="{number}"]/data/table[@schema="{name}"]']), name)
        for name in sorted(schemas & SCHEMAS)
    }
    lifecycle = tables.get('ProcessLifecycleChange')
    display = tables.get('DisplayBrightnessLevel')
    windows, periods, unlock, bright = phase_windows(
        [row for row in lifecycle.rows if lifecycle.pid(row) == pid] if lifecycle else [],
        display.rows if display else [], duration)
    phases = {name: phase_summary(tables, pid, window) for name, window in windows.items()}
    if dsym_dir:
        symbolize(phases, dsym_dir.resolve(strict=True), run)
    charging = tables.get('DeviceChargingState')
    return {'trace_run': number, 'duration_s': duration,
            'process': {'name': process.get('name'), 'pid': pid},
            'instruments_version': entry.findtext('info/summary/instruments-version'),
            'os_version': entry.find('info/target/device').get('os-version') if entry.find('info/target/device') is not None else None,
            'available_tables': sorted(tables), 'missing_tables': sorted(SCHEMAS - tables.keys()),
            'charging_intervals': len(charging.rows) if charging else None,
            'verified_unplugged': charging is not None and not charging.rows,
            'lifecycle_periods': [{'start_s': left, 'end_s': right, 'state': phase} for left, right, phase in periods],
            'unlock_tail_start_s': unlock, 'background_bright_excluded_s': bright, 'phases': phases}
