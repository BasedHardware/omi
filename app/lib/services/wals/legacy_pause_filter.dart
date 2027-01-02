// SCA-7060: Drop CV1 legacy-ring records captured during an explicit user pause
// window on firmware without hardware captureMute (e.g. CV1 3.0.20 / 3.0.21).
//
// Firmware 3.0.20/3.0.21 lacks OmiFeatures.captureMute: while BLE is connected
// and unsubscribed it drops packets, but any BLE disconnect or charger boot
// from sys_poweroff() writes audio straight to the SD ring buffer. This filter
// records explicit user pause windows (and per-device sequence watermarks for
// untrusted device clocks) beside the canonical capturePolicy and discards
// post-pause ring records on receive before WAL persistence or upload, while
// preserving all pre-pause backlog drain.
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/models.dart' show timeSyncReadCharacteristicUuid, timeSyncServiceUuid;
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/utils/debug_log_manager.dart';

class LegacyPauseSeqRange {
  final int start;
  final int? end;

  // Reconnect can also seal an end after offline resume. That upper bound
  // includes any speech recorded between resume and reconnect.
  final bool endAtResume;

  const LegacyPauseSeqRange({required this.start, this.end, this.endAtResume = false});

  Map<String, Object?> toJson() =>
      <String, Object?>{'s': start, if (end != null) 'e': end, if (endAtResume) 'atResume': true};

  static LegacyPauseSeqRange? tryParse(Object? raw) {
    if (raw is! Map) return null;
    final start = raw['s'];
    final end = raw['e'];
    if (start is! int || start < 0) return null;
    if (end != null && (end is! int || end < start)) return null;
    return LegacyPauseSeqRange(start: start, end: end, endAtResume: end != null && raw['atResume'] == true);
  }

  bool containsSeq(int seq, {required bool allowOpen}) {
    if (seq < start) return false;
    if (end == null) return allowOpen;
    return seq < end!;
  }
}

class LegacyPauseWindow {
  final int start;
  final int? end;
  final Map<String, LegacyPauseSeqRange> seqRanges;

  const LegacyPauseWindow({
    required this.start,
    this.end,
    this.seqRanges = const {},
  });

  LegacyPauseWindow copyWith({
    int? end,
    Map<String, LegacyPauseSeqRange>? seqRanges,
  }) =>
      LegacyPauseWindow(
        start: start,
        end: end ?? this.end,
        seqRanges: seqRanges ?? this.seqRanges,
      );

  Map<String, Object?> toJson() => <String, Object?>{
        'start': start,
        if (end != null) 'end': end,
        if (seqRanges.isNotEmpty) 'seq': {for (final e in seqRanges.entries) e.key: e.value.toJson()},
      };

  static LegacyPauseWindow? tryParse(Object? raw) {
    if (raw is! Map) return null;
    final start = raw['start'];
    final end = raw['end'];
    if (start is! int || start <= 0) return null;
    if (end != null && (end is! int || end < start)) return null;
    final rawSeq = raw['seq'];
    final seqRanges = <String, LegacyPauseSeqRange>{};
    if (rawSeq is Map) {
      for (final entry in rawSeq.entries) {
        if (entry.key is String && (entry.key as String).isNotEmpty) {
          final parsed = LegacyPauseSeqRange.tryParse(entry.value);
          if (parsed != null) seqRanges[entry.key as String] = parsed;
        }
      }
    }
    return LegacyPauseWindow(start: start, end: end, seqRanges: seqRanges);
  }

  /// Whether [recordTsSec] falls squarely inside this pause window.
  ///
  /// [boundaryMarginSeconds] preserves any in-progress record captured right
  /// before the user tapped Pause (a CV1 ring record spans ~160 ms).
  bool containsRecordTime(int recordTsSec, {int boundaryMarginSeconds = 1}) {
    if (recordTsSec < start + boundaryMarginSeconds) return false;
    return end == null || recordTsSec < end!;
  }
}

/// Durable, bounded store of explicit user pause windows, per-episode legacy
/// `write_seq` watermarks (fallback for untrusted clocks), and known legacy devices lacking hardware `captureMute`.
abstract final class LegacyPauseWindowStore {
  static const String windowsPrefsKey = 'legacyCapturePauseWindowsV1';
  static const String knownLegacyDevicesPrefsKey = 'legacyNoCaptureMuteDevicesV1';
  static const int maxIntervals = 64;
  static const int maxKnownLegacyDevices = 16;
  static const int retentionSeconds = 30 * 86400;

  @visibleForTesting
  static DateTime Function() clock = DateTime.now;

  // Ephemeral bridges for DeviceMuteSync's ordering where device.setCaptureMuted
  // runs immediately before SharedPreferencesUtil.setCaptureMuted on the same
  // serialized queue. Cleared on the matching policy transition or startup.
  static final Map<String, int> _pendingStartSeqs = <String, int>{};
  static final Map<String, int> _pendingEndSeqs = <String, int>{};

  static int nowSeconds() => clock().millisecondsSinceEpoch ~/ 1000;

  static List<LegacyPauseWindow> loadWindows(SharedPreferences? prefs) {
    if (prefs == null) return const [];
    final raw = prefs.getString(windowsPrefsKey);
    if (raw == null || raw.isEmpty) return const [];
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! List) return const [];
      return [
        for (final item in decoded)
          if (LegacyPauseWindow.tryParse(item) case final w?) w,
      ];
    } catch (_) {
      return const [];
    }
  }

  static List<String> _loadKnownLegacyDevices(SharedPreferences? prefs) {
    if (prefs == null) return const [];
    final raw = prefs.getString(knownLegacyDevicesPrefsKey);
    if (raw == null || raw.isEmpty) return const [];
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! List) return const [];
      return [
        for (final item in decoded)
          if (item is String && item.isNotEmpty) item,
      ];
    } catch (_) {
      return const [];
    }
  }

  static bool isKnownLegacyDevice(SharedPreferences? prefs, String deviceId) {
    if (prefs == null || deviceId.isEmpty) return false;
    return _loadKnownLegacyDevices(prefs).contains(deviceId);
  }

  static Future<void> recordKnownLegacyDevice(
    SharedPreferences? prefs,
    String deviceId, {
    required bool isLegacy,
  }) async {
    if (prefs == null || deviceId.isEmpty) return;
    final devices = List<String>.of(_loadKnownLegacyDevices(prefs));
    final present = devices.contains(deviceId);
    if (isLegacy) {
      if (present) return;
      devices.add(deviceId);
      final bounded =
          devices.length > maxKnownLegacyDevices ? devices.sublist(devices.length - maxKnownLegacyDevices) : devices;
      await _persistString(prefs, knownLegacyDevicesPrefsKey, jsonEncode(bounded));
    } else if (present) {
      devices.remove(deviceId);
      await _persistString(prefs, knownLegacyDevicesPrefsKey, jsonEncode(devices));
    }
  }

  static Future<bool> _persistString(SharedPreferences prefs, String key, String value) async {
    if (await prefs.setString(key, value)) return true;
    try {
      await prefs.reload();
    } catch (_) {}
    return await prefs.setString(key, value);
  }

  static Future<void> _saveWindows(SharedPreferences prefs, List<LegacyPauseWindow> windows, int nowSec) async {
    final cutoff = nowSec - retentionSeconds;
    final pruned = <LegacyPauseWindow>[
      for (final w in windows)
        if (w.end == null || w.end! >= cutoff) w,
    ];
    final bounded = pruned.length > maxIntervals ? pruned.sublist(pruned.length - maxIntervals) : pruned;
    await _persistString(prefs, windowsPrefsKey, jsonEncode([for (final w in bounded) w.toJson()]));
  }

  /// Reconcile stored pause windows with the durable capturePolicy on startup.
  ///
  /// - When [muted] is true (e.g. upgraded while paused), seed an open window if
  ///   none is open.
  /// - When [muted] is false, close any orphaned open window left by a crash or
  ///   interrupted unmute write so it can never discard future ring audio.
  static Future<void> reconcileOnStartup(SharedPreferences? prefs, {required bool muted}) async {
    _pendingStartSeqs.clear();
    _pendingEndSeqs.clear();
    if (prefs == null) return;
    final nowSec = nowSeconds();
    final windows = loadWindows(prefs);
    if (muted) {
      if (windows.any((w) => w.end == null)) return;
      await _saveWindows(prefs, [...windows, LegacyPauseWindow(start: nowSec)], nowSec);
      return;
    }
    var changed = false;
    final updated = <LegacyPauseWindow>[];
    for (final w in windows) {
      if (w.end == null) {
        changed = true;
        if (nowSec > w.start) {
          updated.add(w.copyWith(end: nowSec));
        }
      } else {
        updated.add(w);
      }
    }
    if (changed) {
      await _saveWindows(prefs, updated, nowSec);
    }
  }

  /// Record a durable mute/unmute transition from `SharedPreferencesUtil.setCaptureMuted`.
  /// Must run serialized on `_capturePolicyQueue`.
  static Future<void> recordPolicyTransition(SharedPreferences? prefs, {required bool muted}) async {
    if (prefs == null) return;
    final nowSec = nowSeconds();
    final windows = List<LegacyPauseWindow>.of(loadWindows(prefs));
    if (muted) {
      _pendingEndSeqs.clear();
      final pendingStarts = Map<String, int>.of(_pendingStartSeqs);
      _pendingStartSeqs.clear();
      final openIdx = windows.lastIndexWhere((w) => w.end == null);
      if (openIdx < 0) {
        final seqRanges = <String, LegacyPauseSeqRange>{
          for (final e in pendingStarts.entries) e.key: LegacyPauseSeqRange(start: e.value),
        };
        windows.add(LegacyPauseWindow(start: nowSec, seqRanges: seqRanges));
        await _saveWindows(prefs, windows, nowSec);
      } else if (pendingStarts.isNotEmpty) {
        final open = windows[openIdx];
        final merged = Map<String, LegacyPauseSeqRange>.of(open.seqRanges);
        var updatedOpen = false;
        for (final e in pendingStarts.entries) {
          if (!merged.containsKey(e.key)) {
            merged[e.key] = LegacyPauseSeqRange(start: e.value);
            updatedOpen = true;
          }
        }
        if (updatedOpen) {
          windows[openIdx] = open.copyWith(seqRanges: merged);
          await _saveWindows(prefs, windows, nowSec);
        }
      }
      return;
    }

    _pendingStartSeqs.clear();
    final pendingEnds = Map<String, int>.of(_pendingEndSeqs);
    _pendingEndSeqs.clear();
    var changed = false;
    final updated = <LegacyPauseWindow>[];
    for (final w in windows) {
      if (w.end == null) {
        changed = true;
        final closedSeqs = _applySeqEnds(w.seqRanges, pendingEnds);
        if (nowSec >= w.start) {
          updated.add(LegacyPauseWindow(start: w.start, end: nowSec, seqRanges: closedSeqs));
        }
      } else {
        updated.add(w);
      }
    }
    if (changed) {
      await _saveWindows(prefs, updated, nowSec);
    }
  }

  static Map<String, LegacyPauseSeqRange> _applySeqEnds(
    Map<String, LegacyPauseSeqRange> ranges,
    Map<String, int> endSeqs,
  ) {
    if (ranges.isEmpty || endSeqs.isEmpty) return ranges;
    final out = <String, LegacyPauseSeqRange>{};
    for (final e in ranges.entries) {
      final endSeq = endSeqs[e.key];
      if (e.value.end != null || endSeq == null) {
        out[e.key] = e.value;
      } else if (endSeq > e.value.start) {
        out[e.key] = LegacyPauseSeqRange(start: e.value.start, end: endSeq, endAtResume: true);
      }
      // If endSeq <= start (no records written during pause, or ring reset),
      // drop the empty seq range.
    }
    return out;
  }

  /// Attach a legacy pendant's `writeSeq` start watermark to the current pause
  /// episode (or stash it for the immediately-following `setCaptureMuted(true)`).
  /// Must run serialized on `_capturePolicyQueue`.
  static Future<void> recordPausedStartSeq(
    SharedPreferences? prefs,
    String deviceId,
    int? writeSeq, {
    required bool currentlyMuted,
  }) async {
    if (prefs == null || deviceId.isEmpty || writeSeq == null || writeSeq < 0) return;
    final windows = List<LegacyPauseWindow>.of(loadWindows(prefs));
    final openIdx = windows.lastIndexWhere((w) => w.end == null);
    if (currentlyMuted && openIdx >= 0) {
      final open = windows[openIdx];
      if (open.seqRanges.containsKey(deviceId)) return;
      final merged = Map<String, LegacyPauseSeqRange>.of(open.seqRanges)
        ..[deviceId] = LegacyPauseSeqRange(start: writeSeq);
      windows[openIdx] = open.copyWith(seqRanges: merged);
      await _saveWindows(prefs, windows, nowSeconds());
    } else {
      _pendingStartSeqs[deviceId] = writeSeq;
    }
  }

  /// Seal a legacy pendant's `writeSeq` end watermark on resume (or stash it for
  /// the immediately-following `setCaptureMuted(false)`).
  /// Must run serialized on `_capturePolicyQueue`.
  static Future<void> recordPausedEndSeq(
    SharedPreferences? prefs,
    String deviceId,
    int? writeSeq, {
    required bool currentlyMuted,
  }) async {
    if (prefs == null || deviceId.isEmpty || writeSeq == null || writeSeq < 0) return;
    final windows = List<LegacyPauseWindow>.of(loadWindows(prefs));
    if (currentlyMuted) {
      _pendingEndSeqs[deviceId] = writeSeq;
      return;
    }
    if (_sealOpenSeqRanges(windows, deviceId, writeSeq, closedWindowsOnly: true)) {
      await _saveWindows(prefs, windows, nowSeconds());
    }
  }

  /// Seal any closed pause windows for [deviceId] that still have an unsealed
  /// `seqRanges` entry (e.g. user tapped Resume while the pendant was
  /// disconnected, then reconnected with `rtcValid == false`).
  /// Must run serialized on `_capturePolicyQueue`.
  static Future<void> sealClosedSeqEnds(
    SharedPreferences? prefs,
    String deviceId, {
    required int writeSeq,
  }) async {
    if (prefs == null || deviceId.isEmpty || writeSeq < 0) return;
    final windows = List<LegacyPauseWindow>.of(loadWindows(prefs));
    if (_sealOpenSeqRanges(windows, deviceId, writeSeq, closedWindowsOnly: true)) {
      await _saveWindows(prefs, windows, nowSeconds());
    }
  }

  static bool _sealOpenSeqRanges(
    List<LegacyPauseWindow> windows,
    String deviceId,
    int writeSeq, {
    required bool closedWindowsOnly,
  }) {
    var changed = false;
    for (var i = 0; i < windows.length; i++) {
      final w = windows[i];
      if (closedWindowsOnly && w.end == null) continue;
      final existing = w.seqRanges[deviceId];
      if (existing == null || existing.end != null) continue;
      changed = true;
      final nextRanges = Map<String, LegacyPauseSeqRange>.of(w.seqRanges);
      if (writeSeq > existing.start) {
        nextRanges[deviceId] = LegacyPauseSeqRange(start: existing.start, end: writeSeq);
      } else {
        nextRanges.remove(deviceId);
      }
      windows[i] = w.copyWith(seqRanges: nextRanges);
    }
    return changed;
  }
}

/// Per-read decision filter for `RingStorageSyncImpl._readRingRange`.
class LegacyPauseRingFilter {
  /// Returns whether [connection] supports hardware capture mute.
  /// Defaults to true on test fakes that `implements DeviceConnection` via
  /// `noSuchMethod` without implementing `supportsCaptureMute`.
  static Future<bool> deviceSupportsCaptureMute(DeviceConnection connection) async {
    try {
      return await connection.supportsCaptureMute();
    } on NoSuchMethodError {
      return true;
    }
  }

  /// The Time Read characteristic is a little-endian UTC second, unlike
  /// the big-endian timestamp on a stored record. Never infer now from backlog.
  static Future<int?> readDeviceUtcNow(DeviceConnection connection) async {
    try {
      final bytes = await connection.transport
          .readCharacteristic(timeSyncServiceUuid, timeSyncReadCharacteristicUuid)
          .timeout(const Duration(seconds: 3));
      if (bytes.length != 4) return null;
      return ByteData.sublistView(Uint8List.fromList(bytes)).getUint32(0, Endian.little);
    } catch (_) {
      return null;
    }
  }

  static bool clocksAgree(int? deviceUtcNow, int phoneNow) =>
      deviceUtcNow != null && (deviceUtcNow - phoneNow).abs() <= 120;

  LegacyPauseRingFilter._({
    required List<LegacyPauseWindow> windows,
    required String deviceId,
    required bool currentlyMuted,
    required bool rtcValid,
    required bool useTimestamps,
  })  : _windows = windows,
        _deviceId = deviceId,
        _currentlyMuted = currentlyMuted,
        _rtcValid = rtcValid,
        _useTimestamps = useTimestamps;

  /// Build a filter for one ring read, or null when the filter does not apply:
  /// modern firmware with hardware `captureMute`, kill switch enabled, or no
  /// effective pause windows.
  static LegacyPauseRingFilter? forRead({
    required bool legacyNoCaptureMute,
    required String deviceId,
    required bool rtcValid,
    required int? deviceUtcNow,
    required int phoneNow,
    required bool currentlyMuted,
    required SharedPreferences? prefs,
  }) {
    if (!legacyNoCaptureMute || !LegacyPauseRingDropGate.enabled) return null;
    final allWindows = LegacyPauseWindowStore.loadWindows(prefs);
    // Never honour an orphaned open window when capture is not currently muted.
    final effectiveWindows = currentlyMuted
        ? allWindows
        : [
            for (final w in allWindows)
              if (w.end != null) w
          ];
    if (effectiveWindows.isEmpty) return null;
    return LegacyPauseRingFilter._(
      windows: effectiveWindows,
      deviceId: deviceId,
      currentlyMuted: currentlyMuted,
      rtcValid: rtcValid,
      // An RTC can be set but hours off. A plausible recording date alone
      // cannot authorize reclaim against a phone-clock pause window.
      useTimestamps: rtcValid && clocksAgree(deviceUtcNow, phoneNow),
    );
  }

  final List<LegacyPauseWindow> _windows;
  final String _deviceId;
  final bool _currentlyMuted;
  final bool _rtcValid;
  final bool _useTimestamps;

  int droppedRecords = 0;
  int keptRecords = 0;
  final List<(int, int)> _droppedRanges = [];
  int? _firstMatchedWindowStart;
  int? _lastMatchedWindowEnd;
  bool _matchedOpenWindow = false;

  bool shouldDropRecord({
    required int seq,
    required int rawTs,
    required bool recordTimePlausible,
  }) {
    LegacyPauseWindow? matched;
    if (_useTimestamps && recordTimePlausible) {
      for (final w in _windows) {
        if (w.containsRecordTime(rawTs)) {
          matched = w;
          break;
        }
      }
    } else if (!_useTimestamps) {
      for (final w in _windows) {
        final range = w.seqRanges[_deviceId];
        if (range == null) continue;
        // Preserve the existing unset-RTC policy. When a set RTC fails
        // verification, never promote a reconnect estimate or an unmarked
        // historical end into permission to discard post-resume speech.
        if (_rtcValid && w.end != null && !range.endAtResume) continue;
        final allowOpen = w.end == null && _currentlyMuted;
        if (range.containsSeq(seq, allowOpen: allowOpen)) {
          matched = w;
          break;
        }
      }
    }
    if (matched != null) {
      droppedRecords++;
      if (_firstMatchedWindowStart == null || matched.start < _firstMatchedWindowStart!) {
        _firstMatchedWindowStart = matched.start;
      }
      if (matched.end == null) {
        _matchedOpenWindow = true;
      } else if (_lastMatchedWindowEnd == null || matched.end! > _lastMatchedWindowEnd!) {
        _lastMatchedWindowEnd = matched.end;
      }
      if (_droppedRanges.isNotEmpty && _droppedRanges.last.$2 == seq) {
        _droppedRanges[_droppedRanges.length - 1] = (_droppedRanges.last.$1, seq + 1);
      } else {
        _droppedRanges.add((seq, seq + 1));
      }
      return true;
    } else {
      keptRecords++;
      return false;
    }
  }

  /// Advance [provenSeq] past any contiguous dropped-because-paused sequence
  /// ranges so already-persisted pre-pause chunks still complete cleanly.
  int advanceProvenOverDropped(int provenSeq) {
    var next = provenSeq;
    for (final range in _droppedRanges) {
      if (range.$1 <= next && next < range.$2) {
        next = range.$2;
      }
    }
    return next;
  }

  void logSummary() {
    if (droppedRecords == 0) return;
    DebugLogManager.logEvent('legacy_pause_ring_drop', {
      'reason': 'user_paused_on_legacy_firmware_without_hardware_mute',
      'dropped_records': droppedRecords,
      'kept_records': keptRecords,
      'rtc_valid': _rtcValid,
      'using_timestamps': _useTimestamps,
      'currently_muted': _currentlyMuted,
      if (_firstMatchedWindowStart != null) 'pause_window_start_sec': _firstMatchedWindowStart,
      if (_lastMatchedWindowEnd != null) 'pause_window_end_sec': _lastMatchedWindowEnd,
      if (_matchedOpenWindow) 'pause_window_open': true,
    });
  }
}
