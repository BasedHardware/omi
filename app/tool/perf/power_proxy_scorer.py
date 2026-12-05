#!/usr/bin/env python3
"""Deterministic power-proxy scorer: five physical resource budgets -> power_summary.json.

Stdlib only, no network, no device. Every input is an explicit trace or counter
snapshot; nothing here reads the host it runs on. The same schema is produced by
the Tier 2 hardware runner (power_device_run.py), which adds a `measured` block.
See POWER_README.md.
"""
import json
import math
import re
from statistics import mean, median, pstdev

SCHEMA = 'omi.power_summary/v1'
# Coefficients are a fixed, versioned model: change MODEL_VERSION with any edit so
# comparisons across model revisions fail closed instead of drifting silently.
MODEL_VERSION = 'power-proxy/v1'
MODEL = {
    'radio_tail_seconds': 12.0,      # LTE/5G RRC inactivity timer before IDLE
    'radio_active_mw': 900.0,        # CONNECTED + tail draw, cellular modem
    'cpu_core_mw': 1000.0,           # one fully busy core
    'cpu_wakeup_mj': 2.0,            # energy per CPU wakeup from idle
    'ble_crossing_mj': 0.5,          # native<->Dart bridge crossing (BLE payload)
    'ble_rssi_read_mj': 1.0,         # one RSSI radio read
    'disk_mj_per_mb': 30.0,          # flash write energy
    'wakelock_mw': 30.0,             # suspend prevented (partial wake lock)
    'fgs_mw': 5.0,                   # foreground service bookkeeping overhead
    'audio_session_mw': 40.0,        # active AVAudioSession / audio route
}
BUDGETS = ('radio', 'cpu', 'ble', 'disk', 'wake')


def _number(value, name, minimum=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value) or value < minimum:
        raise ValueError(f'{name} must be a number >= {minimum:g}')
    return float(value)


# ---------------------------------------------------------------- radio tail --

def radio_intervals(events, tail_seconds):
    """Merge each transmission [t, t + duration + tail] into disjoint radio-on spans."""
    spans = []
    for index, event in enumerate(events):
        start = _number(event.get('t'), f'network_events[{index}].t', minimum=-math.inf)
        duration = _number(event.get('duration_s', 0.0), f'network_events[{index}].duration_s')
        spans.append((start, start + duration + tail_seconds))
    spans.sort()
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def radio_budget(events, duration_s, tail_seconds=None, window_start=0.0, active_mw=None):
    """RRC radio-tail duty cycle over [window_start, window_start + duration_s].

    A burst is one merged radio-on span (one promotion to CONNECTED). Spans are
    clipped to the window, so a tail running past the end is not counted.
    """
    tail = MODEL['radio_tail_seconds'] if tail_seconds is None else _number(tail_seconds, 'tail_seconds')
    duration = _number(duration_s, 'duration_s')
    if duration <= 0:
        raise ValueError('duration_s must be > 0')
    power = MODEL['radio_active_mw'] if active_mw is None else _number(active_mw, 'radio_active_mw')
    window_end = window_start + duration
    inside = [event for event in events if window_start <= _number(event.get('t'), 'network_events.t', -math.inf) < window_end]
    spans = radio_intervals(inside, tail)
    active = sum(max(0.0, min(end, window_end) - max(start, window_start)) for start, end in spans)
    minutes = duration / 60.0
    tx = sum(_number(event.get('tx_bytes', 0), 'tx_bytes') for event in inside)
    rx = sum(_number(event.get('rx_bytes', 0), 'rx_bytes') for event in inside)
    packets = sum(_number(event.get('packets', 1), 'packets') for event in inside)
    return {
        'tail_seconds': tail,
        'active_s': round(active, 6),
        'duty_cycle': round(min(1.0, active / duration), 6),
        'bursts': len(spans),
        'packets_per_min': round(packets / minutes, 6),
        'tx_bytes_per_min': round(tx / minutes, 3),
        'rx_bytes_per_min': round(rx / minutes, 3),
        'estimated_mwh': round(active * power / 3600.0, 6),
    }


def device_radio_budget(spec, duration_s):
    """Radio budget from OS counters (no per-packet timestamps): bursts/packets stay None."""
    active = _number(spec.get('active_ms', 0), 'radio.active_ms') / 1000.0
    minutes = duration_s / 60.0
    return {
        'tail_seconds': None,
        'active_s': round(min(active, duration_s), 6),
        'duty_cycle': round(min(1.0, active / duration_s), 6),
        'bursts': None,
        'packets_per_min': None,
        'tx_bytes_per_min': round(_number(spec.get('tx_bytes', 0), 'radio.tx_bytes') / minutes, 3),
        'rx_bytes_per_min': round(_number(spec.get('rx_bytes', 0), 'radio.rx_bytes') / minutes, 3),
        'estimated_mwh': round(min(active, duration_s) * MODEL['radio_active_mw'] / 3600.0, 6),
    }


def read_event_log(lines):
    """Parse the loopback proxy's JSONL log. Malformed lines fail closed."""
    events = []
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f'event log line {number}: {error}') from None
        if not isinstance(record, dict) or 't' not in record:
            raise ValueError(f'event log line {number}: missing t')
        events.append(record)
    return events


# ------------------------------------------------------------------- cpu -----

def parse_proc_stat(text, clk_tck=100):
    """/proc/<pid>/stat -> (user_ms, system_ms). comm may contain spaces/parens."""
    tail = text.strip().rsplit(')', 1)
    if len(tail) != 2:
        raise ValueError('malformed /proc/<pid>/stat')
    fields = tail[1].split()
    # fields[0] is state (stat field 3); utime/stime are stat fields 14/15.
    if len(fields) < 13:
        raise ValueError('truncated /proc/<pid>/stat')
    tick_ms = 1000.0 / _number(clk_tck, 'clk_tck', 1)
    return int(fields[11]) * tick_ms, int(fields[12]) * tick_ms


def parse_proc_io(text):
    """/proc/<pid>/io -> bytes actually sent to storage (write_bytes)."""
    values = dict(re.findall(r'^(\w+):\s*(\d+)\s*$', text, re.M))
    if 'write_bytes' not in values:
        raise ValueError('/proc/<pid>/io has no write_bytes')
    return int(values['write_bytes'])


def rusage_delta(start, end, timebase=(1, 1)):
    """proc_pid_rusage (rusage_info_v4) JSON snapshots -> deltas.

    ri_user_time/ri_system_time are mach absolute units; `timebase` is
    mach_timebase_info (numer, denom) converting them to nanoseconds.
    """
    numer, denom = timebase
    scale = _number(numer, 'timebase.numer', 1) / _number(denom, 'timebase.denom', 1) / 1e6

    def delta(key):
        if key not in start or key not in end:
            return None
        value = _number(end[key], key) - _number(start[key], key)
        if value < 0:
            raise ValueError(f'{key} went backwards; process restarted between snapshots')
        return value
    user, system = delta('ri_user_time'), delta('ri_system_time')
    if user is None or system is None:
        raise ValueError('rusage snapshots need ri_user_time and ri_system_time')
    wakeups = [value for value in (delta('ri_pkg_idle_wkups'), delta('ri_interrupt_wkups')) if value is not None]
    return {'user_ms': user * scale, 'system_ms': system * scale,
            'wakeups': sum(wakeups) if wakeups else None,
            'disk_bytes_written': delta('ri_diskio_byteswritten')}


def checkin_uid(text, package):
    """Package -> uid from batterystats --checkin `i,uid` rows; exactly one match."""
    found = {row[4] for row in _checkin_rows(text) if len(row) > 5 and row[3] == 'uid' and row[5] == package}
    if len(found) != 1:
        raise ValueError(f'batterystats checkin maps {package} to {len(found)} uids')
    return found.pop()


def _checkin_rows(text):
    return [line.strip().split(',') for line in text.splitlines() if line.count(',') >= 3]


def parse_batterystats_checkin(text, uid):
    """Per-uid cumulative counters from `dumpsys batterystats --checkin`.

    Rows are `<version>,<uid>,<l|c|u>,<section>,...`; only the since-charge (`l`)
    aggregate is used. Missing sections stay None: zero would be a measurement.
    """
    out = {'user_ms': None, 'system_ms': None, 'wakeups': None, 'wakelock_ms': None,
           'fgs_ms': None, 'mobile_tx_bytes': None, 'mobile_rx_bytes': None,
           'wifi_tx_bytes': None, 'wifi_rx_bytes': None, 'mobile_active_ms': None, 'power_mah': None}

    def add(key, value):
        out[key] = (out[key] or 0) + value
    for row in _checkin_rows(text):
        if row[1] != str(uid) or row[2] != 'l':
            continue
        section, values = row[3], row[4:]
        try:
            if section == 'cpu' and len(values) >= 2:
                add('user_ms', float(values[0]))
                add('system_ms', float(values[1]))
            elif section == 'wl' and len(values) >= 5:
                add('wakelock_ms', float(values[4]))           # partial wake lock time
            elif section == 'wua' and len(values) >= 2:
                add('wakeups', float(values[1]))               # wakeup alarms
            elif section == 'fgs' and values:
                add('fgs_ms', float(values[0]))
            elif section == 'nt' and len(values) >= 4:
                add('mobile_rx_bytes', float(values[0]))
                add('mobile_tx_bytes', float(values[1]))
                add('wifi_rx_bytes', float(values[2]))
                add('wifi_tx_bytes', float(values[3]))
                if len(values) >= 9:
                    add('mobile_active_ms', float(values[8]))
            elif section == 'pwi' and len(values) >= 2 and values[0] == 'uid':
                add('power_mah', float(values[1]))
        except ValueError:
            raise ValueError(f'malformed batterystats checkin {section} row') from None
    return out


def counter_delta(start, end, keys):
    """Cumulative counter deltas; a backwards counter means a reset and fails closed."""
    out = {}
    for key in keys:
        if start.get(key) is None or end.get(key) is None:
            out[key] = None
            continue
        value = end[key] - start[key]
        if value < 0:
            raise ValueError(f'{key} went backwards; counters reset between snapshots')
        out[key] = value
    return out


def cpu_budget(spec, duration_s):
    source = spec.get('source')
    minutes = duration_s / 60.0
    wakeups = spec.get('wakeups')
    if source == 'proc_stat':
        clk = spec.get('clk_tck', 100)
        user0, sys0 = parse_proc_stat(spec['start'], clk)
        user1, sys1 = parse_proc_stat(spec['end'], clk)
        user, system = user1 - user0, sys1 - sys0
        if user < 0 or system < 0:
            raise ValueError('/proc/<pid>/stat went backwards; process restarted between snapshots')
    elif source == 'rusage':
        delta = rusage_delta(spec['start'], spec['end'], tuple(spec.get('timebase', (1, 1))))
        user, system = delta['user_ms'], delta['system_ms']
        wakeups = delta['wakeups'] if wakeups is None else wakeups
    elif source == 'batterystats_checkin':
        uid = spec.get('uid') or checkin_uid(spec['end'], spec['package'])
        delta = counter_delta(parse_batterystats_checkin(spec['start'], uid),
                              parse_batterystats_checkin(spec['end'], uid), ('user_ms', 'system_ms', 'wakeups'))
        if delta['user_ms'] is None or delta['system_ms'] is None:
            raise ValueError(f'batterystats checkin has no cpu row for uid {uid}')
        user, system = delta['user_ms'], delta['system_ms']
        wakeups = delta['wakeups'] if wakeups is None else wakeups
    elif source == 'totals':
        user, system = _number(spec['user_ms'], 'user_ms'), _number(spec['system_ms'], 'system_ms')
    else:
        raise ValueError('cpu.source must be proc_stat, rusage, batterystats_checkin or totals')
    return {'source': source,
            'user_ms_per_min': round(user / minutes, 3),
            'system_ms_per_min': round(system / minutes, 3),
            'wakeups_per_s': None if wakeups is None else round(_number(wakeups, 'wakeups') / duration_s, 6)}


def ble_budget(spec, duration_s):
    return {'bridge_crossings_per_s': round(_number(spec.get('bridge_crossings', 0), 'bridge_crossings') / duration_s, 6),
            'rssi_reads_per_min': round(_number(spec.get('rssi_reads', 0), 'rssi_reads') / (duration_s / 60.0), 6)}


def disk_budget(spec, duration_s):
    source = spec.get('source', 'totals')
    if source == 'proc_io':
        written = parse_proc_io(spec['end']) - parse_proc_io(spec['start'])
    elif source == 'rusage':
        written = rusage_delta(spec['start'], spec['end'])['disk_bytes_written']
        if written is None:
            raise ValueError('rusage snapshots need ri_diskio_byteswritten')
    elif source == 'totals':
        written = _number(spec.get('bytes_written', 0), 'bytes_written')
    else:
        raise ValueError('disk.source must be proc_io, rusage or totals')
    if written < 0:
        raise ValueError('disk counter went backwards; process restarted between snapshots')
    return {'source': source, 'bytes_written_per_min': round(written / (duration_s / 60.0), 3)}


def wake_budget(spec, duration_s):
    ms = duration_s * 1000.0

    def fraction(key):
        value = _number(spec.get(key, 0), key)
        if value > ms * 1.001:
            raise ValueError(f'{key} exceeds the run duration')
        return round(min(1.0, value / ms), 6)
    return {'wakelock_fraction': fraction('wakelock_ms'), 'fgs_fraction': fraction('fgs_ms'),
            'audio_session_fraction': fraction('audio_session_ms')}


# --------------------------------------------------------------- scorecard --

def components_mw(budgets, model=MODEL):
    """Deterministic weighted estimate per budget, in average milliwatts."""
    radio, cpu, ble, disk, wake = (budgets[name] for name in BUDGETS)
    cpu_ms_per_s = (cpu['user_ms_per_min'] + cpu['system_ms_per_min']) / 60.0
    return {
        'radio': round(radio['duty_cycle'] * model['radio_active_mw'], 6),
        'cpu': round(cpu_ms_per_s / 1000.0 * model['cpu_core_mw'] + (cpu['wakeups_per_s'] or 0.0) * model['cpu_wakeup_mj'], 6),
        'ble': round(ble['bridge_crossings_per_s'] * model['ble_crossing_mj']
                     + ble['rssi_reads_per_min'] / 60.0 * model['ble_rssi_read_mj'], 6),
        'disk': round(disk['bytes_written_per_min'] / 60.0 / 1e6 * model['disk_mj_per_mb'], 6),
        'wake': round(wake['wakelock_fraction'] * model['wakelock_mw'] + wake['fgs_fraction'] * model['fgs_mw']
                      + wake['audio_session_fraction'] * model['audio_session_mw'], 6),
    }


def score(bundle):
    """Run bundle (see POWER_README.md) -> power_summary dict."""
    duration = _number(bundle.get('duration_s'), 'duration_s')
    if duration <= 0:
        raise ValueError('duration_s must be > 0')
    events = bundle.get('network_events', [])
    if not isinstance(events, list):
        raise ValueError('network_events must be a list')
    radio = bundle.get('radio')
    budgets = {
        'radio': device_radio_budget(radio, duration) if radio is not None
        else radio_budget(events, duration, bundle.get('tail_seconds'), bundle.get('window_start', 0.0)),
        'cpu': cpu_budget(bundle.get('cpu', {'source': 'totals', 'user_ms': 0, 'system_ms': 0}), duration),
        'ble': ble_budget(bundle.get('ble', {}), duration),
        'disk': disk_budget(bundle.get('disk', {}), duration),
        'wake': wake_budget(bundle.get('wake', {}), duration),
    }
    parts = components_mw(budgets)
    return {
        'schema': SCHEMA,
        'model_version': MODEL_VERSION,
        'model': dict(MODEL),
        'tier': bundle.get('tier', 'proxy'),
        'platform': bundle.get('platform', 'synthetic'),
        'label': bundle.get('label', ''),
        'scenario': bundle.get('scenario', ''),
        'duration_s': duration,
        'qualification': 'proxy',
        'diagnostic_only': False,
        'unavailable': sorted(set(bundle.get('unavailable', []))),
        'budgets': budgets,
        'components_mw': parts,
        'estimated_mw': round(sum(parts.values()), 6),
    }


def headline(summary):
    """(value, unit): hardware ground truth when present, else the proxy estimate.

    Tier 2 receipts set measured.headline_value/headline_unit (`mW` from ODPM or
    the coulomb counter; `power_impact` from Instruments Power Profiler).
    """
    measured = summary.get('measured') or {}
    value = measured.get('headline_value')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value), measured.get('headline_unit', 'mW')
    return float(summary['estimated_mw']), 'estimated_mW'


def compare(before, after, max_regression_percent=5.0, max_cv_percent=10.0, min_runs=2):
    """A/B comparator over lists of power_summary dicts (one per trial).

    Fails closed on incomparable evidence: schema, model, tier, platform,
    scenario or duration mismatches; diagnostic-only receipts; too few runs.
    The regression gate passes only when the median change stays within
    `max_regression_percent` AND both arms have coefficient of variation
    within `max_cv_percent` (otherwise the result is `inconclusive`).
    """
    for name, arm in (('before', before), ('after', after)):
        if len(arm) < min_runs:
            raise ValueError(f'{name} has {len(arm)} runs; at least {min_runs} are required')
        for summary in arm:
            if summary.get('schema') != SCHEMA:
                raise ValueError(f'{name}: incomparable schema {summary.get("schema")}')
            if summary.get('diagnostic_only') is True:
                raise ValueError(f'{name}: diagnostic_only evidence (charging or unqualified) cannot be compared')
            if summary.get('tier') == 'device' and (summary.get('qualified_baseline') is not True
                                                    or headline(summary)[1] == 'estimated_mW'):
                raise ValueError(f'{name}: device evidence needs a qualified hardware headline; '
                                 'a proxy estimate never stands in for a hardware baseline')
    reference = before[0]
    for key in ('model_version', 'tier', 'platform', 'scenario'):
        values = {summary.get(key) for summary in before + after}
        if len(values) != 1:
            raise ValueError(f'incomparable {key}: {sorted(map(str, values))}')
    units = {headline(summary)[1] for summary in before + after}
    if len(units) != 1:
        raise ValueError(f'incomparable headline units: {sorted(units)}')
    durations = {summary['duration_s'] for summary in before + after}
    if max(durations) > min(durations) * 1.05:
        raise ValueError('incomparable duration_s; trials differ by more than 5%')

    def stats(arm):
        values = [headline(summary)[0] for summary in arm]
        centre = median(values)
        spread = pstdev(values) if len(values) > 1 else 0.0
        return {'runs': values, 'median': round(centre, 6), 'mean': round(mean(values), 6),
                'cv_percent': round(spread / mean(values) * 100, 3) if mean(values) else None}
    left, right = stats(before), stats(after)
    change = (right['median'] / left['median'] - 1) * 100 if left['median'] else None
    noisy = [name for name, arm in (('before', left), ('after', right))
             if arm['cv_percent'] is None or arm['cv_percent'] > max_cv_percent]
    components = {}
    for budget in BUDGETS:
        old = median(summary['components_mw'][budget] for summary in before)
        new = median(summary['components_mw'][budget] for summary in after)
        components[budget] = {'before_mw': round(old, 6), 'after_mw': round(new, 6), 'delta_mw': round(new - old, 6)}
    if noisy:
        verdict = 'inconclusive'
    elif change is not None and change > max_regression_percent:
        verdict = 'regression'
    elif change is not None and change < -max_regression_percent:
        verdict = 'improvement'
    else:
        verdict = 'neutral'
    return {'schema': 'omi.power_compare/v1', 'model_version': reference['model_version'],
            'tier': reference['tier'], 'platform': reference['platform'], 'scenario': reference.get('scenario', ''),
            'headline_unit': units.pop(),
            'before': left, 'after': right,
            'change_percent': None if change is None else round(change, 3),
            'gates': {'max_regression_percent': max_regression_percent, 'max_cv_percent': max_cv_percent,
                      'noisy_arms': noisy},
            'components': components, 'verdict': verdict, 'passed': verdict in ('neutral', 'improvement')}
