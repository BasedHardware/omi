import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/device_dropoff_signals.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';

const _minute = 60 * 1000;
const _hour = 60 * _minute;

void main() {
  final day = DateTime(2026, 11, 20);
  final start = day.millisecondsSinceEpoch;
  final nextDay = DateTime(2026, 11, 21).millisecondsSinceEpoch;

  Map<String, dynamic> disconnect(
    int at, {
    int durationMs = 2 * _hour,
    int? packets = 500,
    String reason = 'connection_timeout',
    bool manual = false,
    int rssi = -60,
    int rssiAgeMs = 5000,
    String trend = 'sudden',
    int timeToReconnectMs = 0,
  }) =>
      {
        'timestamp': at,
        'eventType': 'disconnect',
        'reason': reason,
        'isManual': manual,
        'lastRssi': rssi,
        'lastRssiAgeMs': rssiAgeMs,
        'rssiTrend': trend,
        'connectionDurationMs': durationMs,
        'audioPacketsReceived': packets,
        'timeToReconnectMs': timeToReconnectMs,
      };

  Map<String, dynamic> battery(int at, int level, {bool? charging}) =>
      {'ts': at, 'level': level, if (charging != null) 'charging': charging};

  group('gap cause', () {
    Map<String, dynamic> rowAt(
            {String reason = 'connection_timeout', int rssi = -60, int age = 5000, String trend = 'sudden'}) =>
        disconnect(start + 10 * _hour, reason: reason, rssi: rssi, rssiAgeMs: age, trend: trend);

    test('reason-backed causes win over signal and battery', () {
      expect(DeviceDropoffSignals.cause(disconnect(start, manual: true), battery(start, 1)), 'manual');
      expect(DeviceDropoffSignals.cause(rowAt(reason: 'pairing_lost'), null), 'pairing_lost');
      expect(DeviceDropoffSignals.cause(rowAt(reason: 'bluetooth_off'), null), 'phone_side');
    });

    test('a recent low uncharged level is a flat battery; charging or stale is not', () {
      final row = rowAt();
      final ts = row['timestamp'] as int;
      expect(DeviceDropoffSignals.cause(row, battery(ts - 30 * _minute, 4)), 'battery_flat');
      expect(DeviceDropoffSignals.cause(row, battery(ts - 30 * _minute, 4, charging: true)), 'power_off');
      expect(DeviceDropoffSignals.cause(row, battery(ts - 2 * _hour, 4)), 'power_off');
      expect(DeviceDropoffSignals.cause(row, battery(ts - 30 * _minute, 6)), 'power_off');
      // No charging bit, but the level was rising into the loss: on a charger.
      expect(DeviceDropoffSignals.cause(row, battery(ts - 5 * _minute, 4), battery(ts - 20 * _minute, 2)), 'power_off');
      expect(
          DeviceDropoffSignals.cause(row, battery(ts - 5 * _minute, 4), battery(ts - 20 * _minute, 6)), 'battery_flat');
    });

    test('fresh RSSI separates walking away from an abrupt loss at strong signal', () {
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -92), null), 'out_of_range');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -70, trend: 'fading'), null), 'out_of_range');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -60), null), 'power_off');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -80), null), 'unknown');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -60, age: 45000), null), 'unknown');
      expect(DeviceDropoffSignals.cause({...rowAt(rssi: -60)}..remove('lastRssiAgeMs'), null), 'unknown');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: 0), null), 'unknown');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -95, age: -1), null), 'unknown');
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -60, age: 30001), null), 'unknown');
      expect(DeviceDropoffSignals.cause(rowAt(reason: 'app_closed'), null), 'phone_side');
    });

    test('a link the pendant terminated itself is a shutdown, whatever the signal was', () {
      const terminated = 'remote_device_terminated';
      // Was unknown: no recent RSSI, or a level between the two thresholds.
      expect(DeviceDropoffSignals.cause(rowAt(reason: terminated, rssi: -80), null), 'pendant_shutdown');
      expect(DeviceDropoffSignals.cause(rowAt(reason: terminated, rssi: -60, age: 45000), null), 'pendant_shutdown');
      // The phone heard the terminate, so neither RSSI guess applies.
      expect(DeviceDropoffSignals.cause(rowAt(reason: terminated, rssi: -60), null), 'pendant_shutdown');
      expect(DeviceDropoffSignals.cause(rowAt(reason: terminated, rssi: -92), null), 'pendant_shutdown');
      expect(DeviceDropoffSignals.cause(rowAt(reason: terminated, trend: 'fading'), null), 'pendant_shutdown');
      // The rules above it are unchanged: a low uncharged level is still a flat battery, manual still wins.
      final row = rowAt(reason: terminated);
      final ts = row['timestamp'] as int;
      expect(DeviceDropoffSignals.cause(row, battery(ts - 30 * _minute, 4)), 'battery_flat');
      expect(DeviceDropoffSignals.cause(row, battery(ts - 30 * _minute, 40)), 'pendant_shutdown');
      expect(DeviceDropoffSignals.cause(disconnect(ts, reason: terminated, manual: true), null), 'manual');
      // Every other reason keeps its class.
      expect(DeviceDropoffSignals.cause(rowAt(rssi: -80), null), 'unknown');
    });
  });

  test('a shutdown gap is counted under its own cause', () {
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay,
      'disconnect_history_v2': [disconnect(start + 9 * _hour, reason: 'remote_device_terminated', rssi: -80)],
    }, day);
    expect(result['long_gaps_by_cause'], {'pendant_shutdown': 1});
    expect(result['gap_cause'], 'pendant_shutdown');
  });

  group('capture mute', () {
    Map<String, dynamic> window(int from, [int? to]) => {'start': from, if (to != null) 'end': to};
    Map<String, dynamic> muteRollup(Object? windows, {int? coveredFrom, List<Map<String, dynamic>>? history}) =>
        DeviceDropoffSignals.rollup({
          'observed_at': nextDay + _hour,
          'disconnect_history_v2': history ?? [disconnect(start + 6 * _hour, durationMs: 3 * _hour)],
          if (windows != null) 'capture_mute_windows': windows,
          if (coveredFrom != null) 'capture_mute_windows_from': coveredFrom,
        }, day);

    test('counts only muted time inside a link, and reads the state at the day end', () {
      // Linked 03:00 to 06:00. Muted 04:00 to 05:00, then from 20:00 with no unmute.
      final result = muteRollup([window(start + 4 * _hour, start + 5 * _hour), window(start + 20 * _hour)]);
      expect(result['connected_muted_seconds'], 3600);
      expect(result['muted_at_day_end'], isTrue);
    });

    test('a mute from the day before covers the link from its start', () {
      final result = muteRollup([window(start - 2 * _hour, start + 4 * _hour)]);
      expect(result['connected_muted_seconds'], 3600);
      expect(result['muted_at_day_end'], isFalse);
    });

    test('a link still open at the snapshot counts while muted', () {
      final connectedAt = start + 22 * _hour;
      final result = DeviceDropoffSignals.rollup({
        'observed_at': nextDay + _hour,
        'connected_at': connectedAt,
        'rssi_samples': [
          {'ts': connectedAt + _minute, 'rssi': -60}
        ],
        'capture_mute_windows': [window(start + 23 * _hour)],
      }, day);
      expect(result['connected_muted_seconds'], 3600);
      expect(result['muted_at_day_end'], isTrue);
    });

    test('overlapping spans from a backward clock step count once and never exceed the link', () {
      // Unmuted at 05:00, the clock stepped back to 04:30, muted again until 05:30.
      final stepped = muteRollup([
        window(start + 4 * _hour, start + 5 * _hour),
        window(start + 4 * _hour + 30 * _minute, start + 5 * _hour + 30 * _minute),
      ]);
      expect(stepped['connected_muted_seconds'], 90 * 60);
      // Out of order, nested and repeated spans over the whole link are still the link, 3 h.
      final repeated = muteRollup([
        window(start + 2 * _hour, start + 7 * _hour),
        window(start, start + 8 * _hour),
        window(start + 3 * _hour, start + 6 * _hour),
        window(start + 5 * _hour),
      ]);
      expect(repeated['connected_muted_seconds'], 3 * 3600);
      expect(repeated['muted_at_day_end'], isTrue);
    });

    test('never muted is zero and false, not absent', () {
      final result = muteRollup(const []);
      expect(result['connected_muted_seconds'], 0);
      expect(result['muted_at_day_end'], isFalse);
    });

    test('unknown is absent: no spans supplied, or spans that no longer reach the day start', () {
      expect(muteRollup(null).containsKey('connected_muted_seconds'), isFalse);
      final dropped = muteRollup([window(start + 4 * _hour, start + 5 * _hour)], coveredFrom: start + _hour);
      expect(dropped.containsKey('connected_muted_seconds'), isFalse);
      expect(dropped.containsKey('muted_at_day_end'), isFalse);
      final kept = muteRollup([window(start + 4 * _hour, start + 5 * _hour)], coveredFrom: start - _hour);
      expect(kept['connected_muted_seconds'], 3600);
    });
  });

  test('short reconnects are not gaps; the latest gap before day end carries battery and attempts', () {
    final gapAt = start + 20 * _hour;
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay + 9 * _hour,
      'disconnect_history_v2': [
        disconnect(start + 8 * _hour, rssi: -95, timeToReconnectMs: 10 * _minute),
        disconnect(start + 12 * _hour, rssi: -95, timeToReconnectMs: 45 * _minute),
        disconnect(gapAt, rssi: -58),
        {'timestamp': gapAt + _hour, 'eventType': 'fail_to_connect', 'reason': 'connection_failed_instant_passed'},
        {'timestamp': gapAt - _hour, 'eventType': 'fail_to_connect', 'reason': 'connection_failed_instant_passed'},
      ],
      'battery_history_v2': [battery(gapAt - 3 * _hour, 62), battery(gapAt - 20 * _minute, 41, charging: false)],
    }, day);
    expect(result['long_gaps'], 2);
    expect(result['long_gaps_by_cause'], {'out_of_range': 1, 'power_off': 1});
    expect(result['gap_cause'], 'power_off');
    expect(result['gap_battery_level'], 41);
    expect(result['gap_battery_age_min'], 20);
    expect(result['gap_battery_charging'], false);
    expect(result['gap_last_rssi'], -58);
    expect(result['gap_rssi_age_s'], 5);
    expect(result['gap_rssi_trend'], 'sudden');
    expect(result['gap_fail_to_connect'], 1);
    expect(result['gap_age_hours'], 4);
    expect(result['gap_minutes'], 240);
    expect(result['gap_open_at_day_end'], true);
    // Android snapshots carry no reconnect-scan log: no scan fields, not zeros.
    expect(result.containsKey('gap_advert_sightings'), isFalse);
  });

  test('a fully disconnected later day carries the open gap forward', () {
    final gapAt = start + 22 * _hour;
    final later = DateTime(2026, 11, 22);
    final result = DeviceDropoffSignals.rollup({
      'observed_at': DateTime(2026, 11, 23, 8).millisecondsSinceEpoch,
      'disconnect_history_v2': [disconnect(gapAt, rssi: -91)],
      'battery_history_v2': [battery(gapAt - 10 * _minute, 73)],
      'saved_reconnect_enabled': true,
      'reconnect_suppressed': false,
    }, later);
    expect(result['long_gaps'], 0);
    expect(result['gap_cause'], 'out_of_range');
    expect(result['gap_battery_level'], 73);
    expect(result['gap_age_hours'], 50);
    expect(result['gap_open_at_day_end'], true);
    expect(result['gap_saved_reconnect_enabled'], true);
    expect(result['gap_reconnect_suppressed'], false);
    // The iOS log keeps 24 h; it cannot reach back to a gap two days old.
    expect(result['gap_scan_covered'], false);
    expect(result.containsKey('gap_advert_sightings'), isFalse);
    expect(result.containsKey('gap_scan_windows'), isFalse);
  });

  test('a gap that ended before day end is closed and drops the reconnect snapshot', () {
    final gapAt = start + 2 * _hour;
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay + _hour,
      'disconnect_history_v2': [
        disconnect(gapAt, manual: true),
        disconnect(start + 9 * _hour, durationMs: 4 * _hour, rssi: -40, timeToReconnectMs: _minute),
      ],
      'saved_reconnect_enabled': true,
    }, day);
    expect(result['gap_cause'], 'manual');
    expect(result['gap_minutes'], 180);
    expect(result['gap_open_at_day_end'], false);
    expect(result.containsKey('gap_saved_reconnect_enabled'), isFalse);
  });

  test('audio resuming after the outage closes the gap without a later disconnect row', () {
    final at = start + 10 * _hour;
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay + _hour,
      'disconnect_history_v2': [
        {...disconnect(at, rssi: -95), 'lostAudioResolvedAt': at + 10 * _minute},
      ],
    }, day);
    expect(result['long_gaps'], 0);
    expect(result.containsKey('gap_cause'), isFalse);
  });

  test('an Android attempt stamp without audio on the link is not a reconnect', () {
    final at = start + 10 * _hour;
    Map<String, dynamic> snapshot(List<Map<String, dynamic>> packetDays) => {
          'observed_at': nextDay + _hour,
          'disconnect_history_v2': [disconnect(at, rssi: -95)],
          'connected_at': at + 5 * _minute,
          'audio_packets_received': 0,
          'audio_packet_days': packetDays,
        };
    final pending = DeviceDropoffSignals.rollup(snapshot([]), day);
    expect(pending['gap_cause'], 'out_of_range');
    expect(pending['gap_open_at_day_end'], true);
    final live = DeviceDropoffSignals.rollup(
        snapshot([
          {'ts': start, 'received': 10, 'last_at': at + 6 * _minute},
        ]),
        day);
    expect(live['long_gaps'], 0);
  });

  test('a pending Android GATT attempt contributes zero schema 3 connected seconds', () {
    final attemptAt = start + 20 * _hour;
    final diagnostics = {
      'observed_at': nextDay,
      // connectGatt started, so Android stamped connected_at, but GATT never
      // came up: no packet and no RSSI read belongs to this link. The previous
      // session's counter is still set.
      'connected_at': attemptAt,
      'audio_packets_received': 5400,
      'audio_packet_days': [
        {'ts': start, 'received': 5400, 'expected': 5400, 'last_at': start + 3 * _hour},
      ],
      'rssi_samples': [
        {'ts': start + 3 * _hour - 5000, 'rssi': -60},
      ],
      'disconnect_history_v2': [
        disconnect(start + 3 * _hour, durationMs: 2 * _hour, packets: 5400),
      ],
    };
    final result = DeviceHealthTelemetry.rollup(diagnostics, day);
    expect(result['connected_seconds'], 2 * 3600);
    expect(result['connected_hours'], 2);
    expect(result['disconnected_seconds'], 22 * 3600);
    expect(result['audio_packets_per_connected_minute'], 45);
    expect(result['connected_no_audio_seconds'], 0);
    // The legacy schema 2 fraction still bills the open stamp, unchanged.
    expect(result['connected_time_fraction'], closeTo(6 / 24, 0.00001));
  });

  test('a completed disconnect with a stale stamp and historical sample adds no connected time', () {
    final sessionStart = start + 8 * _hour;
    final disconnectedAt = start + 10 * _hour;
    final diagnostics = {
      'observed_at': DateTime(2026, 11, 21, 12).millisecondsSinceEpoch,
      // Android teardown persisted the disconnect but left connected_at and
      // the RSSI history in place, so the stamp and its samples describe a
      // session that has already ended.
      'connected_at': sessionStart,
      'audio_packets_received': 5400,
      'audio_packet_days': [
        {'ts': start, 'received': 5400, 'expected': 5400, 'last_at': disconnectedAt - 1000},
      ],
      'rssi_samples': [
        {'ts': sessionStart + 10000, 'rssi': -60},
        {'ts': disconnectedAt - 5000, 'rssi': -62},
      ],
      'disconnect_history_v2': [
        disconnect(disconnectedAt, durationMs: 2 * _hour, packets: 5400),
      ],
    };
    final current = DeviceHealthTelemetry.rollup(diagnostics, day);
    expect(current['connected_seconds'], 2 * 3600);
    expect(current['disconnected_seconds'], 22 * 3600);
    expect(current['connected_no_audio_seconds'], 0);
    // The dead stamp must not bill the next, fully disconnected day: the
    // documented stop query reads a zero connected day.
    final dayAfter = DeviceHealthTelemetry.rollup(diagnostics, DateTime(2026, 11, 21));
    expect(dayAfter['connected_seconds'], 0);
    final signalsAfter = DeviceDropoffSignals.rollup(diagnostics, DateTime(2026, 11, 21));
    expect(signalsAfter['connected_no_audio_sessions'], 0);
  });

  test('an established active iOS session with zero audio counts as connected without audio', () {
    final linkAt = start + 21 * _hour;
    final diagnostics = {
      'observed_at': nextDay,
      // iOS stamps connected_at in didConnect, and the RSSI read proves the
      // link is up, even though this link has delivered no audio.
      'connected_at': linkAt,
      'audio_packets_received': 0,
      'audio_packet_days': [
        {'ts': start, 'received': 5400, 'expected': 5400, 'last_at': start + 3 * _hour},
      ],
      'rssi_samples': [
        {'ts': linkAt + 10000, 'rssi': -60},
      ],
      'disconnect_history_v2': [
        disconnect(start + 3 * _hour, durationMs: 2 * _hour, packets: 5400),
      ],
    };
    final signals = DeviceDropoffSignals.rollup(diagnostics, day);
    expect(signals['connected_no_audio_seconds'], 3 * 3600);
    expect(signals['connected_no_audio_sessions'], 1);
    final daily = DeviceHealthTelemetry.rollup(diagnostics, day);
    expect(daily['connected_seconds'], 5 * 3600);
    expect(daily['disconnected_seconds'], 19 * 3600);
  });

  test('malformed rows are skipped, not thrown', () {
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay + _hour,
      'disconnect_history_v2': [
        'junk',
        {'timestamp': 1.5, 'eventType': 'disconnect'},
        {'timestamp': start + _hour, 'eventType': 'disconnect', 'lastRssi': 'x', 'connectionDurationMs': '9'},
      ],
      'battery_history_v2': [
        {'ts': 'x', 'level': 3},
        {'ts': start, 'level': null},
      ],
      'ble_log': ['junk', 7],
      'saved_reconnect_enabled': true,
    }, day);
    expect(result['gap_cause'], 'unknown');
    expect(result['long_gaps'], 1);
  });

  test('a gap still under 30 minutes at observation is not a gap yet', () {
    final result = DeviceDropoffSignals.rollup({
      'observed_at': start + 10 * _hour + 20 * _minute,
      'disconnect_history_v2': [disconnect(start + 10 * _hour, rssi: -95)],
    }, day);
    expect(result['long_gaps'], 0);
    expect(result.containsKey('gap_cause'), isFalse);
  });

  test('iOS reconnect-scan sightings inside the gap are counted when the log covers it', () {
    final gapAt = start + 20 * _hour;
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay + 8 * _hour,
      'disconnect_history_v2': [disconnect(gapAt, rssi: -60)],
      'saved_reconnect_enabled': true,
      'ble_log': [
        {'ts': gapAt - _minute, 'event': 'reconnect_scan_result', 'detail': 'saved_target=true,rssi=-60'},
        {'ts': gapAt + 100, 'event': 'reconnect_scan_started', 'detail': 'diagnostic:5s:service_filtered'},
        {'ts': gapAt + 2000, 'event': 'reconnect_scan_result', 'detail': 'saved_target=false,rssi=-70'},
        {'ts': gapAt + 3000, 'event': 'reconnect_scan_result', 'detail': 'saved_target=true,rssi=-88'},
      ],
    }, day);
    expect(result['gap_scan_covered'], true);
    expect(result['gap_scan_windows'], 1);
    expect(result['gap_advert_sightings'], 1);
  });

  test('a full 500-row scan log covers the gap only from its first row', () {
    final gapAt = start + 20 * _hour;
    Map<String, dynamic> withLogFrom(int first) => DeviceDropoffSignals.rollup({
          'observed_at': nextDay + 2 * _hour,
          'disconnect_history_v2': [disconnect(gapAt, rssi: -60)],
          'saved_reconnect_enabled': true,
          'ble_log': [
            for (var i = 0; i < 500; i++)
              {
                'ts': first + i * 1000,
                'event': i == 0 ? 'reconnect_scan_started' : 'reconnect_scan_result',
                'detail': 'saved_target=true,rssi=-70',
              },
          ],
        }, day);
    final late = withLogFrom(gapAt + 1);
    expect(late['gap_scan_covered'], false);
    expect(late.containsKey('gap_advert_sightings'), isFalse);
    final early = withLogFrom(gapAt);
    expect(early['gap_scan_covered'], true);
    expect(early['gap_scan_windows'], 1);
    expect(early['gap_advert_sightings'], 499);
  });

  test('connected time without audio is split from disconnected time, only for streaming devices', () {
    final diagnostics = {
      'observed_at': nextDay + _hour,
      'disconnect_history_v2': [
        disconnect(start + 3 * _hour, durationMs: 2 * _hour, packets: 0, timeToReconnectMs: _minute),
        disconnect(start + 6 * _hour, durationMs: 2 * _hour, packets: 9000, timeToReconnectMs: _minute),
        disconnect(start + 7 * _hour, durationMs: 30 * 1000, packets: 0, timeToReconnectMs: _minute),
        disconnect(start + 2 * _hour, durationMs: 4 * _hour, packets: null, timeToReconnectMs: _minute),
      ],
    };
    final result = DeviceDropoffSignals.rollup(diagnostics, day);
    expect(result['connected_no_audio_seconds'], 2 * 3600);
    expect(result['connected_no_audio_sessions'], 1);

    // A restarted counter reads zero, but the day bucket saw a packet inside it.
    final restarted = DeviceDropoffSignals.rollup({
      ...diagnostics,
      'audio_packet_days': [
        {'ts': start, 'received': 40, 'last_at': start + 2 * _hour},
      ],
    }, day);
    expect(restarted['connected_no_audio_seconds'], 0);

    final neverStreams = DeviceDropoffSignals.rollup({
      'disconnect_history_v2': [disconnect(start + 3 * _hour, packets: 0)],
    }, day);
    expect(neverStreams.containsKey('connected_no_audio_seconds'), isFalse);
  });

  test('charging is inferred from a rising run, once, on the day it crosses the threshold', () {
    final result = DeviceDropoffSignals.rollup({
      'battery_history_v2': [
        battery(start - _hour, 30),
        battery(start + _hour, 28),
        battery(start + 2 * _hour, 29),
        battery(start + 3 * _hour, 31),
        battery(start + 4 * _hour, 34),
        battery(start + 5 * _hour, 60),
        battery(start + 6 * _hour, 59),
        battery(start + 7 * _hour, 60),
        battery(start + 9 * _hour, 98),
      ],
    }, day);
    expect(result['charge_inferred_events'], 2);
    expect(result['battery_min_level'], 28);
    expect(result['battery_max_level'], 98);
    final jitter = DeviceDropoffSignals.rollup({
      'battery_history_v2': [battery(start, 50), battery(start + _hour, 52), battery(start + 2 * _hour, 49)],
    }, day);
    expect(jitter['charge_inferred_events'], 0);
  });

  test('connect-then-drop sessions are counted per day and carried onto the gap that follows', () {
    final gapAt = start + 20 * _hour;
    final result = DeviceDropoffSignals.rollup({
      'observed_at': nextDay + 8 * _hour,
      'disconnect_history_v2': [
        disconnect(start - 2 * _hour, durationMs: 8000, timeToReconnectMs: 1000),
        for (var i = 0; i < 4; i++)
          disconnect(gapAt - (i + 1) * 5 * _minute, durationMs: 12000, timeToReconnectMs: 1000, rssi: -55),
        disconnect(gapAt - 3 * _hour, durationMs: 29999, timeToReconnectMs: 1000),
        disconnect(gapAt - 2 * _hour, durationMs: 30000, timeToReconnectMs: 1000),
        disconnect(gapAt, durationMs: 9000, rssi: -55),
      ],
      'connected_at': nextDay + 7 * _hour,
    }, day);
    expect(result['short_sessions'], 6);
    expect(result['gap_short_sessions_24h'], 7);
    expect(result['gap_cause'], 'power_off');
  });

  test('erratic steps and time stuck low come from the battery samples', () {
    final result = DeviceDropoffSignals.rollup({
      'battery_history_v2': [
        battery(start - 30 * _minute, 3),
        battery(start + 30 * _minute, 2),
        battery(start + 90 * _minute, 1),
        battery(start + 5 * _hour, 1),
        battery(start + 5 * _hour + 5 * _minute, 100),
        battery(start + 5 * _hour + 10 * _minute, 70),
        battery(start + 6 * _hour, 90),
      ],
    }, day);
    expect(result['battery_low_seconds'], 95 * 60);
    expect(result['battery_erratic_steps'], 2);
  });

  test('daily rollup reports schema 3 split fields, and the kill-switch shape is schema 2', () {
    final diagnostics = {
      'observed_at': nextDay + _hour,
      'disconnect_history_v2': [disconnect(start + 6 * _hour, durationMs: 3 * _hour, packets: 5400)],
      'audio_packet_days': [
        {'ts': start, 'received': 5400, 'expected': 5400},
      ],
    };
    final on = DeviceHealthTelemetry.rollup(diagnostics, day);
    expect(on['schema_version'], 3);
    expect(on['connected_seconds'], 3 * 3600);
    expect(on['disconnected_seconds'], 21 * 3600);
    expect(on['audio_packets_per_connected_minute'], 30);
    expect(on['connected_no_audio_seconds'], 0);
    final off = DeviceHealthTelemetry.rollup(diagnostics, day, dropoff: false);
    expect(off['schema_version'], 2);
    expect(off.keys.toSet().intersection({'connected_seconds', 'gap_cause', 'long_gaps', 'charge_inferred_events'}),
        isEmpty);
    expect(on.keys.toSet().containsAll(off.keys.toSet()), isTrue);
    for (final key in off.keys.where((key) => key != 'schema_version')) {
      expect(on[key], off[key], reason: key);
    }
  });

  group('emitter kill switch', () {
    setUp(() async {
      await DeviceHealthTelemetry.policySettled;
      AnalyticsManager.resetForTesting();
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });
    tearDown(() async {
      await DeviceHealthTelemetry.policySettled;
      AnalyticsManager.resetForTesting();
    });

    Future<Map<String, dynamic>> emitOnce(String id, Future<bool> Function() disabled) async {
      final emitted = <Map<String, dynamic>>[];
      await DeviceHealthTelemetry.maybeEmit(
        BtDevice.empty().copyWith(id: id),
        now: DateTime(2026, 11, 21, 9),
        emissionContext: {},
        dropoffDisabled: disabled,
        loadDiagnostics: (_) async => jsonEncode({
          'observed_at': DateTime(2026, 11, 21, 9).millisecondsSinceEpoch,
          'disconnect_history_v2': [disconnect(start + 20 * _hour, rssi: -95)],
        }),
        emit: (_, properties) => emitted.add(properties),
      );
      expect(emitted, hasLength(1));
      return emitted.single;
    }

    test('on by default, off when the flag is true, on when the read fails', () async {
      final on = await emitOnce('dropoff-on', () async => false);
      expect(on['schema_version'], 3);
      expect(on['gap_cause'], 'out_of_range');
      final off = await emitOnce('dropoff-off', () async => true);
      expect(off['schema_version'], 2);
      expect(off.containsKey('gap_cause'), isFalse);
      final unreadable = await emitOnce('dropoff-unreadable', () async => throw StateError('flags'));
      expect(unreadable['schema_version'], 3);
    });

    test('the daily row reads the mute spans the phone already keeps, and the kill switch drops them', () async {
      // The link ran 18:00 to 20:00. Muted 19:00 to 21:00.
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
        LegacyPauseWindowStore.windowsPrefsKey,
        jsonEncode([
          {'start': (start + 19 * _hour) ~/ 1000, 'end': (start + 21 * _hour) ~/ 1000},
        ]),
      );
      final on = await emitOnce('mute-on', () async => false);
      expect(on['connected_muted_seconds'], 3600);
      expect(on['muted_at_day_end'], isFalse);
      final off = await emitOnce('mute-off', () async => true);
      expect(off.containsKey('connected_muted_seconds'), isFalse);
      expect(off.containsKey('muted_at_day_end'), isFalse);
    });
  });
}
