import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'dart:io';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/capture/capture_stall_ledger.dart';
import 'package:omi/services/experiments/device_dropoff_telemetry.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/analytics/device_dropoff_signals.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/analytics/secure_link_telemetry.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Aggregates only. The local device id is used for deduplication and never emitted.
class DeviceHealthTelemetry {
  static const eventName = 'Mobile Device Health Daily';
  static final Set<String> _inFlightDevices = {};

  static final Map<String, Future<void>> _writes = {};
  static final Set<String> _packetSeen = {};
  static Future<void> _storageWrite = Future.value();
  static final Map<String, List<_PendingOutageWrite>> _pendingWrites = {};
  static final Set<String> _retryWrites = {};

  // Native battery history coalesces six-minute buckets and may lack a
  // charging flag. Observe live callbacks before either signal is lost.
  static final _cv1 = <String, _Cv1Health>{};

  static bool _isCv1(BtDevice? device) {
    if (device == null || device.type != DeviceType.omi || device.id.isEmpty) return false;
    final name = device.name.trim();
    return DeviceUtils.isOmiCv1(
      modelNumber: device.modelNumber,
      deviceName: name.toUpperCase() == 'UNKNOWN' ? null : name,
    );
  }

  static _Cv1Health? _health(String id) {
    if (!AnalyticsManager.deviceHealthRecordingEnabled || id.isEmpty) return null;
    final key = outageKey(id);
    final current = _cv1[key];
    if (current != null && current.epoch == AnalyticsManager.identityEpoch) return current;
    if (current == null && _cv1.length >= 8) _cv1.remove(_cv1.keys.first);
    return _cv1[key] = _Cv1Health(AnalyticsManager.identityEpoch);
  }

  static void observeServices(String id, List<BleService> services, {DateTime? at}) {
    resetBatterySession(id);
    if (services
        .any((s) => s.characteristicUuids.any((c) => c.toLowerCase() == '30295783-4301-eabd-2904-2849adfeae43'))) {
      _health(id)?.day(at ?? DateTime.now()).legacyWifi = true;
    }
  }

  static void observeCharging(BtDevice? device, bool charging, {required DateTime at}) {
    if (!_isCv1(device)) return;
    final health = _health(device!.id);
    health?.day(at);
    health?.session.charging(charging, at);
  }

  static void observeBattery(BtDevice? device, int level, {required DateTime at}) {
    if (_isCv1(device)) _health(device!.id)?.sample(level, at);
  }

  static void resetBatterySession(String? id) {
    if (id != null) _cv1[outageKey(id)]?.session = _BatterySession();
  }

  static void observeDisconnect(String id, {DateTime? at}) {
    final health = _cv1[outageKey(id)];
    if (health == null) return;
    final undocked = health.session.undocked;
    resetBatterySession(id);
    if (undocked == null ||
        !AnalyticsManager.deviceHealthRecordingEnabled ||
        health.epoch != AnalyticsManager.identityEpoch) {
      return;
    }
    final now = at ?? DateTime.now();
    final elapsed = now.difference(undocked);
    if (!elapsed.isNegative && elapsed <= const Duration(seconds: 30)) health.day(now).disconnects++;
  }

  // Check before entering SharedPreferences: its loader can complete an internal
  // future with a binding error before the caller can attach an error handler.
  static bool get _hasBinding {
    try {
      ServicesBinding.instance;
      return true;
    } on FlutterError {
      return false;
    } on TypeError {
      // In release mode the uninitialized singleton fails its null assertion.
      return false;
    }
  }

  static Future<SharedPreferences?> _availablePreferences() async {
    if (!_hasBinding) return null;
    try {
      return await SharedPreferences.getInstance();
    } catch (_) {
      // An unavailable platform plugin is retryable on the next write too.
      return null;
    }
  }

  static String outageKey(String id) => 'device_health_outage_${id.toUpperCase()}';

  static const policyChannel = MethodChannel('com.omi/device_health_policy');
  static Future<void> _policyWrites = Future.value();
  static Future<void> get policySettled => _policyWrites;

  /// When native recording was first seen on for this identity epoch.
  static const _recordingSincePrefix = 'device_health_native_since_';
  static String recordingSinceKey(String id) => '$_recordingSincePrefix$id';

  /// Test seams: the shared fallback sink, and whether this platform has a native store.
  @visibleForTesting
  static void Function(FallbackEvent) fallbackSink = recordFallback;
  @visibleForTesting
  static bool? nativeStoreExpectedOverride;
  static bool get _nativeStoreExpected => nativeStoreExpectedOverride ?? (Platform.isIOS || Platform.isAndroid);
  static final Set<String> _reportedFallbacks = {};
  static String? _reportedFallbackDay;

  @visibleForTesting
  static void resetFallbackReportsForTesting() {
    _reportedFallbacks.clear();
    _reportedFallbackDay = null;
  }

  /// One report per reason and outcome per local day per process: the emitter
  /// retries hourly, and a stuck device must not flood the fallback event.
  static void _reportFallback(DeviceHealthFallbackReason reason, ApiFallbackOutcome outcome, {DateTime? at}) {
    final now = at ?? DateTime.now();
    final day = '${now.year}-${now.month}-${now.day}';
    if (_reportedFallbackDay != day) {
      _reportedFallbacks.clear();
      _reportedFallbackDay = day;
    }
    if (!_reportedFallbacks.add('${reason.wireName}|${outcome.name}')) return;
    try {
      fallbackSink(DeviceHealthFallbackEvent(reason: reason, outcome: outcome));
    } catch (_) {
      // The report itself must never break BLE flows.
    }
  }

  /// Called synchronously at identity/consent retirement. Queued writers capture
  /// the old epoch and cannot repopulate storage after this fence.
  static Future<void> syncPolicy({required bool enabled, required bool retire}) =>
      _sendPolicy(enabled: enabled, retire: retire).settled;

  /// [delivered] is true once native accepted this epoch and policy. A failed
  /// call never fails [policySettled]: the daily emitter re-sends it.
  static ({Future<void> settled, Future<bool> delivered}) _sendPolicy({required bool enabled, required bool retire}) {
    _packetSeen.clear();
    if (retire) {
      _cv1.clear();
      _pendingWrites.clear();
      _retryWrites.clear();
    }
    final epoch = AnalyticsManager.identityEpoch;
    final pending = List<Future<void>>.from(_writes.values);
    final pendingSecureLink = SecureLinkTelemetry.settled;
    final delivered = Completer<bool>();
    _policyWrites = _policyWrites.catchError((Object _) {}).then((_) async {
      try {
        delivered.complete(await _invokeSetPolicy(enabled: enabled, epoch: epoch, retire: retire));
        await Future.wait(pending.map((write) => write.catchError((Object _) {})));
        await pendingSecureLink.catchError((Object _) {});
        final prefs = await _availablePreferences();
        if (prefs == null) return;
        if (retire) {
          for (final key in prefs
              .getKeys()
              .where((key) =>
                  key.startsWith('device_health_outage_') ||
                  key.startsWith('device_health_day_') ||
                  key.startsWith(_recordingSincePrefix) ||
                  key.startsWith(CaptureStallLedger.keyPrefix) ||
                  key.startsWith(SecureLinkTelemetry.keyPrefix))
              .toList()) {
            await prefs.remove(key);
          }
        }
      } catch (_) {
        if (!delivered.isCompleted) delivered.complete(false);
        _reportFallback(DeviceHealthFallbackReason.policyFailed, ApiFallbackOutcome.degraded);
      }
    });
    return (settled: _policyWrites, delivered: delivered.future);
  }

  static Future<bool> _invokeSetPolicy({required bool enabled, required int epoch, required bool retire}) async {
    // Without a binding there is no channel; the daily emitter re-sends later.
    if (!_hasBinding) return false;
    try {
      await policyChannel.invokeMethod<void>('setPolicy', {'enabled': enabled, 'epoch': epoch, 'retire': retire});
      return true;
    } on MissingPluginException {
      // Unsupported platforms have no native BLE store. On a phone this engine
      // lacks the channel (Android registers it on the main activity engine).
      if (_nativeStoreExpected) {
        _reportFallback(DeviceHealthFallbackReason.policyUnavailable, ApiFallbackOutcome.degraded);
      }
      return false;
    } catch (_) {
      _reportFallback(DeviceHealthFallbackReason.policyFailed, ApiFallbackOutcome.degraded);
      return false;
    }
  }

  /// Re-sends this identity and the start handshake to native. A changed epoch
  /// makes native retire the other epoch's history, so every recording-since
  /// marker goes first: no day before this point can be called unworn.
  static Future<bool> _resendPolicy(SharedPreferences prefs) async {
    for (final key in prefs.getKeys().where((key) => key.startsWith(_recordingSincePrefix)).toList()) {
      await prefs.remove(key);
    }
    final send = _sendPolicy(enabled: true, retire: false);
    await send.settled;
    return send.delivered;
  }

  /// Native has recorded this device for [epoch] since the returned time (millis).
  static Future<int?> _recordingSince(SharedPreferences prefs, String id, int epoch, DateTime now) async {
    final key = recordingSinceKey(id);
    Object? stored;
    try {
      stored = jsonDecode(prefs.getString(key) ?? '{}');
    } on FormatException {
      // A corrupt marker restarts the clock; it never backdates it.
    }
    if (stored is Map && stored['identity_epoch'] == epoch && stored['at'] is int) return stored['at'] as int;
    final at = now.millisecondsSinceEpoch;
    if (!await prefs.setString(key, jsonEncode({'identity_epoch': epoch, 'at': at}))) return null;
    return at;
  }

  /// Each recovery is intersected with calendar days; daily emission cursors
  /// prevent re-emitting earlier open-day exposure after it becomes resolved.
  static Future<void> recordOutage(String id, {DateTime? at}) {
    if (!AnalyticsManager.deviceHealthRecordingEnabled) return Future.value();
    _packetSeen.remove(id.toUpperCase());
    return _writeOutage(id, (record, now) {
      if ((record['last_resolved_start'] as num? ?? -1) >= now) return;
      record['open_since'] ??= now;
    }, at);
  }

  static Future<void> recordRecovery(String id, {DateTime? at}) {
    if (!AnalyticsManager.deviceHealthRecordingEnabled) return Future.value();
    final key = id.toUpperCase();
    if (!_packetSeen.add(key)) return Future.value();
    return _resolveOutage(id, at: at);
  }

  static Future<void> _resolveOutage(
    String id, {
    DateTime? at,
    num? nativeStart,
    bool keepOutagesAfterRecovery = false,
  }) =>
      _writeOutage(id, (record, now) {
        final start = nativeStart ?? record['open_since'] as num?;
        if (start == null || (record['last_resolved_start'] as num? ?? -1) >= start) return;
        // A live audio-bearing link closes markers from before that link.
        // A newer gap on the same link stays open until its own recovery.
        if (keepOutagesAfterRecovery && start > now) return;
        if (record['open_since'] == start) record.remove('open_since');
        final began = DateTime.fromMillisecondsSinceEpoch(start.toInt());
        final days = Map<String, dynamic>.from(record['resolved_days'] as Map? ?? {});
        var day = DateTime(began.year, began.month, began.day);
        final recovery = DateTime.fromMillisecondsSinceEpoch(now);
        final oldest = DateTime(recovery.year, recovery.month, recovery.day - 7);
        if (day.isBefore(oldest)) day = oldest;
        while (day.millisecondsSinceEpoch < now) {
          final end = DateTime(day.year, day.month, day.day + 1);
          final lower = start.clamp(day.millisecondsSinceEpoch, end.millisecondsSinceEpoch);
          final upper = now.clamp(day.millisecondsSinceEpoch, end.millisecondsSinceEpoch);
          final dayKey = day.millisecondsSinceEpoch.toString();
          days[dayKey] = ((days[dayKey] as num? ?? 0) + (upper - lower).clamp(0, 86400000) / 1000).clamp(0, 86400);
          day = end;
        }
        record['resolved_days'] = days;
        record['last_resolved_start'] = start;
      }, at);

  static Future<void> _writeOutage(
    String id,
    void Function(Map<String, dynamic>, int) change,
    DateTime? at,
  ) {
    if (!AnalyticsManager.deviceHealthRecordingEnabled) return Future.value();
    final epoch = AnalyticsManager.identityEpoch;
    final policy = _policyWrites;
    final key = outageKey(id);
    final now = (at ?? DateTime.now()).millisecondsSinceEpoch;
    // Serialize all devices so the next available write also flushes other
    // devices buffered before startup. Preserve observation time, not flush time.
    final next = _storageWrite.catchError((Object _) {}).then((_) async {
      await policy;
      if (!AnalyticsManager.deviceHealthRecordingEnabled || epoch != AnalyticsManager.identityEpoch) return;
      (_pendingWrites[key] ??= []).add(_PendingOutageWrite(epoch, now, change));
      final prefs = await _availablePreferences();
      if (!AnalyticsManager.deviceHealthRecordingEnabled || epoch != AnalyticsManager.identityEpoch) return;
      if (prefs == null) return;
      for (final pendingKey in _pendingWrites.keys.toList()) {
        final pending = _pendingWrites[pendingKey];
        if (pending == null) continue;
        pending.removeWhere((write) => write.epoch != AnalyticsManager.identityEpoch);
        if (pending.isEmpty) {
          _pendingWrites.remove(pendingKey);
          _retryWrites.remove(pendingKey);
          continue;
        }
        try {
          var record = jsonDecode(prefs.getString(pendingKey) ?? '{}') as Map<String, dynamic>;
          if (record['identity_epoch'] != epoch) record = {};
          final before = jsonEncode(record);
          record['identity_epoch'] = epoch;
          for (final write in pending) {
            write.change(record, write.at);
            final days = Map<String, dynamic>.from(record['resolved_days'] as Map? ?? {});
            days.removeWhere((day, _) => int.parse(day) < write.at - 8 * 86400000);
            final retainedDays = days.keys.toList()..sort();
            for (final day in retainedDays.take((retainedDays.length - 8).clamp(0, retainedDays.length))) {
              days.remove(day);
            }
            record['resolved_days'] = days;
          }
          var encoded = jsonEncode(record);
          if (encoded != before || _retryWrites.contains(pendingKey)) {
            // Piggyback only on writes already due. setString updates the
            // preferences cache synchronously, including on platform failure.
            final health = _cv1[pendingKey];
            if (health != null && health.epoch == epoch && health.days.isNotEmpty) {
              record['cv1_days'] = health
                  .mergedDays(record['cv1_days'], pending.last.at)
                  .map((key, event) => MapEntry(key, event.properties));
              encoded = jsonEncode(record);
              health.days.clear();
            }
            // SharedPreferences updates its cache even if the platform write
            // fails. Force a retry rather than mistaking that cache for disk.
            _retryWrites.add(pendingKey);
            if (!await prefs.setString(pendingKey, encoded)) continue;
          }
          // Retirement may have cleared the buffer while persistence was awaited.
          if (!AnalyticsManager.deviceHealthRecordingEnabled || epoch != AnalyticsManager.identityEpoch) return;
          _pendingWrites.remove(pendingKey);
          _retryWrites.remove(pendingKey);
        } catch (_) {
          // Keep the observations for retry; telemetry must never break BLE flows.
        }
      }
    }).catchError((Object _) {});
    _storageWrite = next;
    _writes[key] = next;
    return next;
  }

  static bool hasObservation(Map<String, dynamic> diagnostics, DateTime day) {
    final start = DateTime(day.year, day.month, day.day).millisecondsSinceEpoch;
    final end = DateTime(day.year, day.month, day.day + 1).millisecondsSinceEpoch;
    final open = diagnostics['outage_open_since'];
    if (open is int && open < end) return true;
    if ((diagnostics['outage_resolved_days'] as Map?)?.containsKey(start.toString()) == true) return true;
    for (final key in ['battery_history_v2', 'firmware_diagnostics', 'disconnect_history_v2', 'audio_packet_days']) {
      for (final point in (diagnostics[key] as List? ?? []).whereType<Map>()) {
        final ts = point['ts'] ?? point['timestamp'];
        if (ts is int && ts >= start && ts < end) return true;
      }
    }
    return false;
  }

  static String bucket(num value, List<int> limits) {
    for (final limit in limits) {
      if (value < limit) return '<$limit';
    }
    return '≥${limits.last}';
  }

  /// [dropoff] adds the [DeviceDropoffSignals] fields (schema 3); the kill
  /// switch turns them off and restores the schema 2 shape.
  static Map<String, dynamic> rollup(Map<String, dynamic> diagnostics, DateTime day, {bool dropoff = true}) {
    final start = DateTime(day.year, day.month, day.day).millisecondsSinceEpoch;
    final end = DateTime(day.year, day.month, day.day + 1).millisecondsSinceEpoch;
    // Writers emit integer millis; a fractional observed_at would shift both
    // the exposure and retention bounds.
    final observedAt = diagnostics['observed_at'] is int ? diagnostics['observed_at'] as int : end;
    final exposureEnd = observedAt.clamp(start, end);
    // Disconnect history is age-pruned to seven days. Catch-up can replay a
    // calendar day that starts before that horizon, so intervals which ended
    // earlier are gone and must not widen the disconnected-time budget.
    const historyRetentionMs = 7 * 24 * 3600 * 1000;
    final retentionHorizon = observedAt - historyRetentionMs;
    final events = (diagnostics['disconnect_history_v2'] as List? ?? []).whereType<Map>().toList();
    final battery = (diagnostics['battery_history_v2'] as List? ?? []).whereType<Map>().toList();
    final firmware = (diagnostics['firmware_diagnostics'] as List? ?? []).whereType<Map>().toList();
    final reasons = <String, int>{};
    final reconnectBuckets = <String, int>{};
    final rssiBuckets = <String, int>{};
    var ringReadDisconnects = 0;
    var ringReadKnown = 0;
    final ringReadRssi = List<int>.filled(5, 0);
    final resets = <String, int>{};
    var connectedMs = 0;
    var connectedBeforeHorizonMs = 0;
    // Schema 3 connected time. Same disconnect rows, but the open link counts
    // only once it is established (see DeviceDropoffSignals.linkEstablished).
    var establishedMs = 0;
    var establishedBeforeHorizonMs = 0;
    double? lostAudioSeconds;
    final resolved = (diagnostics['outage_resolved_days'] as Map?)?[start.toString()] as num?;
    if (resolved != null) lostAudioSeconds = resolved.toDouble();
    final openSince = diagnostics['outage_open_since'] is int ? diagnostics['outage_open_since'] as int : null;
    var unresolved =
        openSince == null ? null : (exposureEnd - openSince.clamp(start, exposureEnd)).clamp(0, 86400000) / 1000;
    if (unresolved != null) lostAudioSeconds = (lostAudioSeconds ?? 0) + unresolved;
    final builds = <String>{};
    final firmwares = <String>{};
    for (final point in [
      ...battery,
      ...firmware,
      ...events,
      ...(diagnostics['audio_packet_days'] as List? ?? []).whereType<Map>()
    ]) {
      final ts = point['ts'] ?? point['timestamp'];
      if (ts is! num || ts < start || ts >= end) continue;
      if (point['app_build'] is String) builds.add(point['app_build'] as String);
      if (point['firmware'] is String) firmwares.add(point['firmware'] as String);
    }
    var received = 0;
    var expected = 0;
    for (final event in events) {
      if (event['eventType'] != 'disconnect') continue;
      // Integer millis only: writers emit ints, and a fractional value would
      // truncate into a shifted connected-window inside the lost-audio cap.
      final ts = event['timestamp'] is int ? event['timestamp'] as int : 0;
      final duration = event['connectionDurationMs'] is int ? event['connectionDurationMs'] as int : 0;
      final sessionMs = (ts.clamp(start, end) - (ts - duration).clamp(start, end)).clamp(0, end - start);
      // A measured session start/end is established-link evidence.
      connectedMs += sessionMs;
      establishedMs += sessionMs;
      if (retentionHorizon > start) {
        final prefixEnd = retentionHorizon < end ? retentionHorizon : end;
        final prefixMs =
            (ts.clamp(start, prefixEnd) - (ts - duration).clamp(start, prefixEnd)).clamp(0, prefixEnd - start);
        connectedBeforeHorizonMs += prefixMs;
        establishedBeforeHorizonMs += prefixMs;
      }
      if (ts < start || ts >= end) continue;
      final reason = event['reason']?.toString() ?? 'unknown';
      reasons[reason] = (reasons[reason] ?? 0) + 1;
      final reconnect = (event['timeToReconnectMs'] as num?)?.toInt() ?? 0;
      if (reconnect > 0) {
        final key = bucket(reconnect / 1000, [5, 30, 120, 600]);
        reconnectBuckets[key] = (reconnectBuckets[key] ?? 0) + 1;
      }
      final rssi = (event['lastRssi'] as num?)?.toInt() ?? 0;
      if (event['ring_read_active'] is bool) ringReadKnown++;
      if (event['ring_read_active'] == true) {
        ringReadDisconnects++;
        final index = rssi >= 0 ? 4 : (rssi < -90 ? 0 : (rssi < -80 ? 1 : (rssi < -60 ? 2 : 3)));
        ringReadRssi[index]++;
      }
      if (rssi < 0) {
        final key = bucket(rssi, [-90, -75, -60]);
        rssiBuckets[key] = (rssiBuckets[key] ?? 0) + 1;
      }
      if (event['lostAudioResolvedAt'] == null && event['lostAudioSeconds'] is num) {
        lostAudioSeconds = (lostAudioSeconds ?? 0) + (event['lostAudioSeconds'] as num).toDouble();
      }
      // Legacy whole-session totals are usable only when wholly inside the day.
      if (!diagnostics.containsKey('audio_packet_days') && ts - duration >= start) {
        received += (event['audioPacketsReceived'] as num?)?.toInt() ?? 0;
        expected += (event['audioPacketsExpected'] as num?)?.toInt() ?? 0;
      }
    }
    final activeSince = diagnostics['connected_at'] is int ? diagnostics['connected_at'] as int : 0;
    if (activeSince > 0 && activeSince < exposureEnd) {
      connectedMs += exposureEnd - activeSince.clamp(start, exposureEnd);
      // The legacy fraction keeps billing the open stamp. Schema 3 counts it
      // only when the link is established: Android stamps connected_at when a
      // GATT attempt starts, so a pending attempt is not connected time.
      if (DeviceDropoffSignals.linkEstablished(diagnostics)) {
        establishedMs += exposureEnd - activeSince.clamp(start, exposureEnd);
        if (retentionHorizon > start) {
          final prefixEnd = retentionHorizon < end ? retentionHorizon : end;
          establishedBeforeHorizonMs +=
              (exposureEnd.clamp(start, prefixEnd) - activeSince.clamp(start, prefixEnd)).clamp(0, prefixEnd - start);
        }
      }
      if (retentionHorizon > start) {
        final prefixEnd = retentionHorizon < end ? retentionHorizon : end;
        connectedBeforeHorizonMs +=
            (exposureEnd.clamp(start, prefixEnd) - activeSince.clamp(start, prefixEnd)).clamp(0, prefixEnd - start);
      }
      if (!diagnostics.containsKey('audio_packet_days') && activeSince >= start) {
        received += (diagnostics['audio_packets_received'] as num?)?.toInt() ?? 0;
        expected += (diagnostics['audio_packets_expected'] as num?)?.toInt() ?? 0;
      }
    }
    for (final point in (diagnostics['audio_packet_days'] as List? ?? []).whereType<Map>()) {
      final ts = point['ts'] as num?;
      if (ts == null || ts < start || ts >= end) continue;
      received += (point['received'] as num?)?.toInt() ?? 0;
      expected += (point['expected'] as num?)?.toInt() ?? 0;
    }
    // Lost audio is time without a link. A stale open marker must not bill the
    // connected part of the day. Disconnect history is pruned at seven days, so
    // a replayed day that starts before that horizon has an unknown prefix.
    // Exclude it from the disconnected budget whether or not a packet row
    // survived; packets are not a precondition for the correction.
    var disconnectedMs = (end - start) - connectedMs.clamp(0, end - start);
    // Schema 3 splits the same day against established linked time.
    var establishedDisconnectedMs = (end - start) - establishedMs.clamp(0, end - start);
    var connectionHistoryIncomplete = false;
    if (start < retentionHorizon) {
      final prefixMs = retentionHorizon.clamp(start, end) - start;
      final unknownPrefix = (prefixMs - connectedBeforeHorizonMs.clamp(0, prefixMs)).clamp(0, prefixMs);
      disconnectedMs -= unknownPrefix;
      final establishedUnknownPrefix = (prefixMs - establishedBeforeHorizonMs.clamp(0, prefixMs)).clamp(0, prefixMs);
      establishedDisconnectedMs -= establishedUnknownPrefix;
      connectionHistoryIncomplete = true;
    }
    if (disconnectedMs < 0) disconnectedMs = 0;
    if (establishedDisconnectedMs < 0) establishedDisconnectedMs = 0;
    final disconnectedSeconds = disconnectedMs / 1000;
    if (unresolved != null && unresolved > disconnectedSeconds) {
      lostAudioSeconds = (lostAudioSeconds ?? 0) - (unresolved - disconnectedSeconds);
      unresolved = disconnectedSeconds;
    }
    if (lostAudioSeconds != null && lostAudioSeconds > disconnectedSeconds) {
      lostAudioSeconds = disconnectedSeconds;
    }
    var drainLevels = 0;
    var drainHours = 0.0;
    var chargeEvents = 0;
    var cliffCount = 0;
    var maxStepDrop = 0;
    var maxStepDropSeconds = 0.0;
    Map? previousBattery;
    int? lastOffChargerMvMin;
    int? lastOffChargerMvMax;
    for (final point in battery) {
      final ts = (point['ts'] as num?)?.toInt() ?? 0;
      if (ts < start || ts >= end) {
        previousBattery = point;
        continue;
      }
      if (point['charging'] == true && previousBattery?['charging'] != true) chargeEvents++;
      if (previousBattery != null) {
        final priorTs = (previousBattery['ts'] as num?)?.toInt() ?? 0;
        final elapsed = (ts - priorTs) / 3600000;
        final drop = ((previousBattery['level'] as num?) ?? 0) - ((point['level'] as num?) ?? 0);
        // Unknown flags still count as drain, but an explicitly charging
        // endpoint on either side excludes the interval. The previous day's
        // last sample still anchors the first interval of the day so a drain
        // window crossing midnight is counted by this day's rollup.
        final draining = point['charging'] != true && previousBattery['charging'] != true;
        if (elapsed > 0 && elapsed <= 2 && drop > 0 && draining) {
          drainLevels += drop.toInt();
          drainHours += elapsed;
        }
        if (priorTs >= start && priorTs < end && ts > priorTs && ts - priorTs <= 10 * 60 * 1000 && drop >= 30) {
          cliffCount++;
          if (drop > maxStepDrop) {
            maxStepDrop = drop.toInt();
            maxStepDropSeconds = (ts - priorTs) / 1000;
          }
        }
      }
      previousBattery = point;
    }
    final observedBoots = <int>{};
    int? chargePinEdgesMax;
    int? socFrozenSamples;
    for (final read in firmware) {
      final ts = (read['ts'] as num?)?.toInt() ?? 0;
      if (ts < start || ts >= end) continue;
      final edges = read['charge_pin_edges'];
      if (edges is num && (chargePinEdgesMax == null || edges > chargePinEdgesMax)) {
        chargePinEdgesMax = edges.toInt();
      }
      final offChargerMv = read['last_off_charger_mv'];
      if (offChargerMv is num) {
        final value = offChargerMv.toInt();
        if (lastOffChargerMvMin == null || value < lastOffChargerMvMin) lastOffChargerMvMin = value;
        if (lastOffChargerMvMax == null || value > lastOffChargerMvMax) lastOffChargerMvMax = value;
      }
      if (read['soc_frozen'] is bool) {
        socFrozenSamples = (socFrozenSamples ?? 0) + (read['soc_frozen'] == true ? 1 : 0);
      }
      final bootAt = ts - (((read['uptime_s'] as num?)?.toInt() ?? 0) * 1000);
      final bootBucket = bootAt ~/ 60000;
      if (!observedBoots.add(bootBucket)) continue;
      for (final name in (read['reset_cause_names'] as List? ?? [])) {
        final key = name.toString();
        resets[key] = (resets[key] ?? 0) + 1;
      }
    }
    return {
      'day':
          '${day.year.toString().padLeft(4, '0')}-${day.month.toString().padLeft(2, '0')}-${day.day.toString().padLeft(2, '0')}',
      'connected_time_fraction': (connectedMs / (end - start)).clamp(0, 1),
      if (!connectionHistoryIncomplete)
        'connected_hours': establishedMs.clamp(0, end - start) / Duration.millisecondsPerHour,
      'disconnects_by_reason': reasons,
      'reconnect_latency_buckets': reconnectBuckets,
      'rssi_at_disconnect_buckets': rssiBuckets,
      ...MobileDeviceHealthDailyRingRead(
        disconnectsDuringRingRead: ringReadDisconnects,
        disconnectsWithRingReadState: ringReadKnown,
        rssiBelowMinus90: ringReadRssi[0],
        rssiMinus90ToMinus80: ringReadRssi[1],
        rssiMinus80ToMinus60: ringReadRssi[2],
        rssiAtLeastMinus60: ringReadRssi[3],
        rssiUnknown: ringReadRssi[4],
      ).properties,
      'schema_version': dropoff ? 3 : 2,
      'day_app_build': builds.isEmpty ? null : (builds.toList()..sort()),
      'day_firmware': firmwares.isEmpty ? null : (firmwares.toList()..sort()),
      'lost_audio_seconds': lostAudioSeconds?.clamp(0, 86400),
      if (connectionHistoryIncomplete) 'connection_history_incomplete': true,
      'unresolved_outage_seconds': unresolved,
      'unresolved_outage_open': openSince != null && openSince < end,
      'audio_packet_loss_ratio': expected == 0 ? null : (expected - received).clamp(0, expected) / expected,
      'drain_percent_per_hour': drainHours == 0 ? 0 : drainLevels / drainHours,
      'charge_events': chargeEvents,
      'cliff_count': cliffCount,
      'max_step_drop': maxStepDrop,
      'max_step_drop_seconds': maxStepDropSeconds,
      if (chargePinEdgesMax != null) 'charge_pin_edges_max': chargePinEdgesMax,
      if (lastOffChargerMvMin != null) 'last_off_charger_mv_min': lastOffChargerMvMin,
      if (lastOffChargerMvMax != null) 'last_off_charger_mv_max': lastOffChargerMvMax,
      if (socFrozenSamples != null) 'soc_frozen_samples': socFrozenSamples,
      'device_resets_by_reason': resets,
      if (dropoff) ...{
        // Explicit split: lost_audio_seconds stays "time without a link".
        // Both sides use established-link evidence, so a pending Android GATT
        // attempt is disconnected time, not a connected day.
        'connected_seconds': establishedMs.clamp(0, end - start) ~/ 1000,
        'disconnected_seconds': establishedDisconnectedMs ~/ 1000,
        'audio_packets_per_connected_minute': establishedMs < 60000 ? null : received * 60000 ~/ establishedMs,
        ...DeviceDropoffSignals.rollup(diagnostics, day),
      },
    };
  }

  /// Latest packet time that proves audio on the link that began at [connectedAt].
  /// Day buckets are midnight, so a same-day count is proof only with `last_at`
  /// (or a bucket that itself starts at or after the link).
  static int? _audioEvidenceAt(Map<String, dynamic> diagnostics, int connectedAt) {
    if (connectedAt <= 0) return null;
    int? evidence;
    for (final point in (diagnostics['audio_packet_days'] as List? ?? []).whereType<Map>()) {
      // Integer millis only: a fractional value truncating past connectedAt
      // would fabricate (or shift) the proof boundary.
      final received = point['received'] is int ? point['received'] as int : 0;
      if (received <= 0) continue;
      final lastAt = point['last_at'];
      int? at;
      if (lastAt is int) {
        if (lastAt >= connectedAt) at = lastAt;
      } else {
        final ts = point['ts'];
        if (ts is int && ts >= connectedAt) at = ts;
      }
      if (at != null && (evidence == null || at > evidence)) evidence = at;
    }
    return evidence;
  }

  /// Native stamps for genuine recoveries: the singular pair, plus every proof
  /// still inside native retention. Exact `(start, at)` equality is the proof.
  static List<({int start, int at})> _audioRecoveryStamps(Map<String, dynamic> diagnostics) {
    final stamps = <({int start, int at})>[];
    void add(Object? start, Object? at) {
      // Writers emit integer millis; a fractional value would truncate to a
      // proof it never wrote, so only int counts here.
      if (start is! int || at is! int || start <= 0 || at <= 0) return;
      final pair = (start: start, at: at);
      if (stamps.any((stamp) => stamp.start == pair.start && stamp.at == pair.at)) return;
      stamps.add(pair);
    }

    add(diagnostics['audio_outage_resolved_start'], diagnostics['audio_outage_resolved_at']);
    for (final proof in (diagnostics['audio_outage_recovery_proofs'] as List? ?? []).whereType<Map>()) {
      add(proof['start'], proof['at']);
    }
    return stamps;
  }

  static bool _stampBacksRecovery(Map event, List<({int start, int at})> stamps) {
    final start = event['timestamp'];
    final resolved = event['lostAudioResolvedAt'];
    // Exact integer equality is the proof; a fractional timestamp never
    // matches a stamp and must not truncate into one.
    if (start is! int || resolved is! int) return false;
    return stamps.any((stamp) => stamp.start == start && stamp.at == resolved);
  }

  /// An `audio_recovered` row is billable when a nearby disconnect records it,
  /// or when a native recovery stamp names this exact interval. Android writes
  /// the row alone once the disconnect row is gone; the stamp is what separates
  /// that recovery from a session-start echo. Neither proof means drop it.
  static bool _isUnbackedAudioRecovery(Map event, List<Map> history, List<({int start, int at})> stamps) {
    if (event['eventType'] != 'audio_recovered') return false;
    final start = event['timestamp'];
    if (start is! int || event['lostAudioResolvedAt'] == null) return false;
    if (_stampBacksRecovery(event, stamps)) return false;
    for (final row in history) {
      if (row['eventType'] != 'disconnect') continue;
      final ts = row['timestamp'];
      if (ts is int && (ts - start).abs() <= 5000) return false;
    }
    return true;
  }

  static Future<void> maybeEmit(
    BtDevice device, {
    DateTime? now,
    Future<String> Function(String)? loadDiagnostics,
    void Function(String, Map<String, dynamic>)? emit,
    Map<String, dynamic>? emissionContext,
    Future<bool> Function()? dropoffDisabled,
  }) async {
    if (!AnalyticsManager.deviceHealthRecordingEnabled || !_inFlightDevices.add(device.id)) return;
    final reportAt = now ?? DateTime.now();
    try {
      now ??= DateTime.now();
      final identityEpoch = AnalyticsManager.identityEpoch;
      await policySettled;
      if (!AnalyticsManager.deviceHealthRecordingEnabled || identityEpoch != AnalyticsManager.identityEpoch) return;
      final yesterday = DateTime(now.year, now.month, now.day - 1);
      final key = 'device_health_day_${device.id}';
      final prefs = await SharedPreferences.getInstance();
      final last = DateTime.tryParse(prefs.getString(key) ?? '');
      if (last != null && !last.isBefore(yesterday)) return;
      final Map<String, dynamic> diagnostics;
      try {
        final raw = await (loadDiagnostics ?? BleHostApi().getExtendedDeviceDiagnostics)(device.id);
        diagnostics = jsonDecode(raw) as Map<String, dynamic>;
      } catch (_) {
        // The next app start, connection or hourly tick retries these days.
        _reportFallback(DeviceHealthFallbackReason.diagnosticsUnreadable, ApiFallbackOutcome.degraded, at: reportAt);
        return;
      }
      if (!AnalyticsManager.deviceHealthRecordingEnabled || identityEpoch != AnalyticsManager.identityEpoch) return;
      final nativeEpoch = diagnostics['identity_epoch'];
      // Before bindIdentity the Dart epoch is provisional: re-sending it would
      // retire this account's native history.
      final identityBound = AnalyticsManager.identityKnown;
      if (nativeEpoch != null && nativeEpoch != identityEpoch) {
        // None of native's history belongs to this identity. Re-send the
        // policy (native retires that history) and report at the next chance.
        if (identityBound) {
          final delivered = await _resendPolicy(prefs);
          _reportFallback(DeviceHealthFallbackReason.identityMismatch,
              delivered ? ApiFallbackOutcome.degraded : ApiFallbackOutcome.exhausted,
              at: reportAt);
        }
        return;
      }
      if (nativeEpoch == null && identityBound) {
        // Native answers `{}` while its recording policy is off: the start
        // handshake never landed. Re-send it. Evidence Dart kept is still
        // reported below, but no day can be called unworn.
        final delivered = await _resendPolicy(prefs);
        _reportFallback(DeviceHealthFallbackReason.policyMissing,
            delivered ? ApiFallbackOutcome.degraded : ApiFallbackOutcome.exhausted,
            at: reportAt);
        if (!AnalyticsManager.deviceHealthRecordingEnabled || identityEpoch != AnalyticsManager.identityEpoch) return;
      }
      // A day that starts after native began recording this identity, with no
      // link evidence, was not linked: it is sent as 0 hours, not dropped.
      final recordingSince = nativeEpoch != null && identityBound && device.type == DeviceType.omi
          ? await _recordingSince(prefs, device.id, identityEpoch, now)
          : null;
      if (nativeEpoch != null) {
        for (final key in [
          'battery_history_v2',
          'disconnect_history_v2',
          'firmware_diagnostics',
          'audio_packet_days'
        ]) {
          diagnostics[key] = (diagnostics[key] as List? ?? [])
              .whereType<Map>()
              .where((record) => record['identity_epoch'] == identityEpoch)
              .toList();
        }
      }
      // Import native starts/recoveries missed while Dart was suspended. Native
      // retains the first start, even across failed reconnects and process death.
      // An `audio_recovered` row is billable when a measured disconnect backs it
      // or a native stamp names that same interval. A row with neither is a
      // session-start echo and is not imported.
      // Persisted per-day totals outlive native history (Dart keeps 8 days,
      // native 7). Absence of a history row is not proof a day was synthetic,
      // and a summed day cannot be split after the fact. Leave those totals
      // alone; a false day imported before this build rides out the 8-day retention.
      final historyValue = diagnostics['disconnect_history_v2'];
      final historyPresent = historyValue is List;
      final history =
          (historyValue as List? ?? []).whereType<Map>().map((event) => Map<String, dynamic>.from(event)).toList();
      final stamps = _audioRecoveryStamps(diagnostics);
      final keptHistory = <Map<String, dynamic>>[];
      for (final event in history) {
        if (_isUnbackedAudioRecovery(event, history, stamps)) continue;
        keptHistory.add(event);
      }
      if (historyPresent) diagnostics['disconnect_history_v2'] = keptHistory;
      keptHistory.sort((a, b) => ((a['timestamp'] as num?) ?? 0).compareTo((b['timestamp'] as num?) ?? 0));
      for (final event in keptHistory) {
        // Writers emit integer millis. A fractional timestamp is malformed and
        // must not truncate into a billable resolution.
        final recovered = event['lostAudioResolvedAt'];
        final start = event['timestamp'];
        if (recovered is! int || start is! int) continue;
        await _resolveOutage(device.id, nativeStart: start, at: DateTime.fromMillisecondsSinceEpoch(recovered));
      }
      for (final stamp in stamps) {
        await _resolveOutage(device.id, nativeStart: stamp.start, at: DateTime.fromMillisecondsSinceEpoch(stamp.at));
      }
      // Writers emit integer millis; a fractional nativeStart would truncate
      // into a billable outage boundary it never wrote.
      final nativeStartRaw = diagnostics['audio_outage_started_at'];
      final nativeStart = nativeStartRaw is int ? nativeStartRaw : null;
      final connectedAt = diagnostics['connected_at'] is int ? diagnostics['connected_at'] as int : 0;
      // Cumulative session counters are not proof: Android stamps connected_at
      // when a retry starts and keeps the previous session's packet count until
      // GATT succeeds. Require a packet timestamp at or after the link, and
      // ignore that link when the open marker is newer than the last packet.
      final evidenceAt = _audioEvidenceAt(diagnostics, connectedAt);
      if (evidenceAt != null && (nativeStart == null || nativeStart <= evidenceAt)) {
        // This link has delivered audio. A native marker from before the link
        // is stale (iOS keeps it across restore); close it at the link start
        // instead of reopening a calendar-day outage. Do not import a marker
        // that is still inside the link — packets are already flowing.
        if (nativeStart != null && nativeStart > 0 && nativeStart <= connectedAt) {
          await _resolveOutage(device.id,
              nativeStart: nativeStart, at: DateTime.fromMillisecondsSinceEpoch(connectedAt));
        }
        await _resolveOutage(device.id,
            at: DateTime.fromMillisecondsSinceEpoch(connectedAt), keepOutagesAfterRecovery: true);
      } else if (nativeStart != null && nativeStart > 0) {
        await recordOutage(device.id, at: DateTime.fromMillisecondsSinceEpoch(nativeStart));
      }
      await (_writes[outageKey(device.id)] ?? Future.value());
      await SecureLinkTelemetry.settled.catchError((Object _) {});
      final stored = jsonDecode(prefs.getString(outageKey(device.id)) ?? '{}') as Map;
      final outage = stored['identity_epoch'] == identityEpoch ? stored : {};
      final cv1Days =
          _isCv1(device) ? _health(device.id)?.mergedDays(outage['cv1_days'], now.millisecondsSinceEpoch) : null;
      diagnostics['outage_open_since'] = outage['open_since'];
      diagnostics['outage_resolved_days'] = outage['resolved_days'];
      // The mute spans the phone already keeps (one per mute, any path). Read
      // only: the daily row stores nothing of its own for them.
      final muteWindows = LegacyPauseWindowStore.loadWindows(prefs);
      diagnostics['capture_mute_windows'] = [
        for (final window in muteWindows)
          {'start': window.start * 1000, if (window.end != null) 'end': window.end! * 1000}
      ];
      // A full store has dropped older spans; days before the oldest kept one are unknown.
      if (muteWindows.length >= LegacyPauseWindowStore.maxIntervals) {
        diagnostics['capture_mute_windows_from'] = muteWindows.first.start * 1000;
      }
      final package = emissionContext == null ? await PackageInfo.fromPlatform() : null;
      final phone = emissionContext != null
          ? null
          : Platform.isIOS
              ? (await DeviceInfoPlugin().iosInfo).utsname.machine
              : (await DeviceInfoPlugin().androidInfo).model;
      var dropoff = true;
      try {
        dropoff = !await (dropoffDisabled ?? DeviceDropoffTelemetryPolicy.disabled)();
      } catch (_) {
        // An unreadable kill switch keeps the fields on.
      }
      var day = last == null ? yesterday : DateTime(last.year, last.month, last.day + 1);
      final oldest = DateTime(yesterday.year, yesterday.month, yesterday.day - 6);
      if (day.isBefore(oldest)) day = oldest;
      var unobserved = false;
      while (!day.isAfter(yesterday) &&
          AnalyticsManager.deviceHealthRecordingEnabled &&
          identityEpoch == AnalyticsManager.identityEpoch) {
        final secureLinkDay = SecureLinkTelemetry.readDay(prefs, device.id, day, identityEpoch);
        Map<String, dynamic>? daily;
        if (hasObservation(diagnostics, day)) {
          daily = rollup(diagnostics, day, dropoff: dropoff);
        } else if (recordingSince != null && day.millisecondsSinceEpoch >= recordingSince) {
          final candidate = rollup(diagnostics, day, dropoff: dropoff);
          // Only a whole day inside retained history with no connected time
          // at all (an open link from an earlier day still counts as linked).
          if (candidate['connection_history_incomplete'] != true && candidate['connected_time_fraction'] == 0) {
            daily = candidate..['no_link_evidence'] = true;
          } else if (secureLinkDay != null) {
            daily = candidate;
          }
        } else if (secureLinkDay != null) {
          daily = rollup(diagnostics, day, dropoff: dropoff);
        }
        if (daily == null) {
          if (device.type == DeviceType.omi) unobserved = true;
          day = DateTime(day.year, day.month, day.day + 1);
          continue;
        }
        if (device.type != DeviceType.omi) daily.remove('connected_hours');
        final dayFirmware = daily['day_firmware'] as List?;
        final dayBuild = daily['day_app_build'] as List?;
        final properties = {
          ...daily,
          'firmware': dayFirmware?.length == 1 ? dayFirmware!.single : null,
          'hardware_revision': device.hardwareRevision,
          'app_version': dayBuild?.length == 1 ? dayBuild!.single : null,
          'emission_app_build': emissionContext?['app_build'] ?? '${package?.version}+${package?.buildNumber}',
          'os_version': null,
          'phone_model': phone,
          'device_model': device.modelNumber,
          // SCA-6567: the capture-stall day record (fired A/B, cleared within 24 h, variant).
          // Absent when the detector never ran that day: unobserved, never reported as false.
          ...?CaptureStallLedger.readDay(prefs, day, identityEpoch)?.toDailyProperties(),
          // Daily link-readiness outcome counts and max admission time.
          // Absent when no link-readiness outcomes were recorded for this device that day.
          ...?secureLinkDay?.toDailyProperties(),
        };
        if (emit != null) {
          emit(eventName, properties);
        } else {
          PlatformManager.instance.analytics.track(eventName, properties: properties);
        }
        // Share the existing daily cursor without changing legacy row eligibility
        // or its wire shape. A missing observation must not look like a healthy day.
        final cv1Day = cv1Days?[day.millisecondsSinceEpoch.toString()];
        if (cv1Day != null &&
            AnalyticsManager.deviceHealthRecordingEnabled &&
            identityEpoch == AnalyticsManager.identityEpoch) {
          if (emit != null) {
            emit(cv1Day.wireName, cv1Day.properties);
          } else {
            const TypedEvents().emit(cv1Day);
          }
        }
        await prefs.setString(key, properties['day'] as String);
        day = DateTime(day.year, day.month, day.day + 1);
      }
      // An unreadable day stays a missing row, so a missing row means lost.
      if (unobserved) {
        _reportFallback(DeviceHealthFallbackReason.dayUnobserved, ApiFallbackOutcome.exhausted, at: reportAt);
      }
    } catch (_) {
      // Diagnostics never blocks the connection; the next tick retries.
      _reportFallback(DeviceHealthFallbackReason.emitFailed, ApiFallbackOutcome.degraded, at: reportAt);
    } finally {
      _inFlightDevices.remove(device.id);
    }
  }
}

class _PendingOutageWrite {
  final int epoch;
  final int at;
  final void Function(Map<String, dynamic>, int) change;

  _PendingOutageWrite(this.epoch, this.at, this.change);
}

// At most eight local days, matching the existing outage bucket. Only scalar
// aggregates enter that bucket. Session state never leaves memory.
class _Cv1Health {
  _Cv1Health(this.epoch);

  final int epoch;
  final days = <String, _Cv1Day>{};
  var session = _BatterySession();

  _Cv1Day day(DateTime at) {
    final key = DateTime(at.year, at.month, at.day).millisecondsSinceEpoch.toString();
    if (!days.containsKey(key) && days.length >= 8) days.remove(days.keys.first);
    return days.putIfAbsent(key, _Cv1Day.new);
  }

  Map<String, MobileCv1ChargingHealthDaily> mergedDays(Object? stored, int now) {
    final merged = <String, MobileCv1ChargingHealthDaily>{};
    if (stored is Map) {
      for (final entry in stored.entries) {
        if (entry.key is String && entry.value is Map) merged[entry.key] = _Cv1Day().event(entry.value);
      }
    }
    for (final entry in days.entries) {
      merged[entry.key] = entry.value.event(merged[entry.key]?.properties);
    }
    final cutoff = now - 8 * Duration.millisecondsPerDay;
    merged.removeWhere((key, _) => (int.tryParse(key) ?? 0) < cutoff);
    final keys = merged.keys.toList()..sort();
    for (final key in keys.reversed.skip(8)) {
      merged.remove(key);
    }
    return merged;
  }

  void sample(int level, DateTime at) {
    if (level < 0 || level > 100) return;
    final previous = session.lastAt;
    if (previous != null &&
        (at.isBefore(previous) || at.difference(previous).inMilliseconds > DeviceDropoffSignals.lowSpanMaxMs)) {
      session = _BatterySession();
    }
    session.sample(level, at, day(at));
  }
}

class _Cv1Day {
  int chargingDrops = 0;
  int rapidDrops = 0;
  int stuckLow = 0;
  int disconnects = 0;
  bool legacyWifi = false;

  MobileCv1ChargingHealthDaily event(Map? stored) {
    int count(String key, int delta) {
      final n = stored?[key];
      return ((n is int ? n : 0) + delta).clamp(0, 65535);
    }

    return MobileCv1ChargingHealthDaily(
      chargingSocDropCount: count('charging_soc_drop_count', chargingDrops),
      rapidSocDropCount: count('rapid_soc_drop_count', rapidDrops),
      stuckLowWhileChargingCount: count('stuck_low_while_charging_count', stuckLow),
      disconnectSoonAfterUndockCount: count('disconnect_soon_after_undock_count', disconnects),
      legacyWifiCharPresent: legacyWifi || stored?['legacy_wifi_char_present'] == true,
    );
  }
}

class _BatterySession {
  DateTime? lastAt;
  DateTime? undocked;
  DateTime? _lowSince;
  bool? _charging;
  int? _lastLevel;
  int _declines = 0;
  bool _chargingDropReported = false;
  bool _rapidDropReported = false;
  final _rapid = _DropWindow(const Duration(seconds: 60), 20);
  final _onDock = _DropWindow(const Duration(seconds: 120), 15);

  void charging(bool value, DateTime at) {
    if (value == _charging) return;
    undocked = _charging == true && !value ? at : null;
    _charging = value;
    _lowSince = null;
    _declines = 0;
    _chargingDropReported = false;
    _onDock.clear();
  }

  void sample(int level, DateTime at, _Cv1Day day) {
    if (lastAt == at) return;
    // Repeated BAS notifications still measure time at low charge. Only a
    // strict rise ends a decline or rearms a reported collapse.
    final rising = _lastLevel != null && level > _lastLevel!;
    if (rising) _rapidDropReported = false;
    if (_rapid.dropped(level, at) && !_rapidDropReported) {
      day.rapidDrops++;
      _rapidDropReported = true;
    }
    if (_charging == true) {
      if (_onDock.isEmpty || rising) {
        _declines = 0;
        _chargingDropReported = false;
      } else if (level < _lastLevel!) {
        _declines++;
      }
      // Count a run once, even if it meets both charging criteria.
      final sharp = _onDock.dropped(level, at);
      if (!_chargingDropReported && (sharp || _declines >= 2)) {
        day.chargingDrops++;
        _chargingDropReported = true;
      }
      if (level > 5) {
        _lowSince = null;
      } else {
        _lowSince ??= at;
        if (at.difference(_lowSince!) >= const Duration(minutes: 5)) {
          day.stuckLow++;
          _lowSince = at;
        }
      }
    }
    lastAt = at;
    _lastLevel = level;
  }
}

// Decreasing peaks keep the lookback bounded by 101 possible levels even
// when battery notifications are frequent. Consume a collapse only once.
class _DropWindow {
  _DropWindow(this.window, this.threshold);

  final Duration window;
  final int threshold;
  final _peaks = <({int level, DateTime at})>[];

  bool get isEmpty => _peaks.isEmpty;
  void clear() => _peaks.clear();

  bool dropped(int level, DateTime at) {
    while (_peaks.isNotEmpty && at.difference(_peaks.first.at) > window) {
      _peaks.removeAt(0);
    }
    final drop = _peaks.isNotEmpty && _peaks.first.level - level >= threshold;
    if (drop) clear();
    while (_peaks.isNotEmpty && _peaks.last.level <= level) {
      _peaks.removeLast();
    }
    _peaks.add((level: level, at: at));
    return drop;
  }
}
