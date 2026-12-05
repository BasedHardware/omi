// SCA-7060: Drop CV1 legacy-ring records captured during an explicit user pause
// window on firmware without hardware captureMute (e.g. CV1 3.0.20 / 3.0.21).
//
// Firmware 3.0.20/3.0.21 lacks OmiFeatures.captureMute: while BLE is connected
// and unsubscribed it drops packets, but any BLE disconnect or charger boot
// from sys_poweroff() writes audio straight to the SD ring buffer. This filter
// records explicit user pause windows beside the canonical capturePolicy and
// discards post-pause ring records on receive before WAL persistence or upload,
// while preserving all pre-pause backlog drain.
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/utils/debug_log_manager.dart';

class LegacyPauseWindow {
  final int start;
  final int? end;

  const LegacyPauseWindow({required this.start, this.end});

  Map<String, Object?> toJson() => <String, Object?>{'start': start, if (end != null) 'end': end};

  static LegacyPauseWindow? tryParse(Object? raw) {
    if (raw is! Map) return null;
    final start = raw['start'];
    final end = raw['end'];
    if (start is! int || start <= 0) return null;
    if (end != null && (end is! int || end < start)) return null;
    return LegacyPauseWindow(start: start, end: end);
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

/// Durable, bounded store of explicit user pause windows and optional legacy
/// `write_seq` anchors (fallback when a legacy pendant reboots with `rtcValid == 0`).
abstract final class LegacyPauseWindowStore {
  static const String windowsPrefsKey = 'legacyCapturePauseWindowsV1';
  static const String pausedSeqPrefsKey = 'legacyCapturePausedSeqV1';
  static const int maxIntervals = 64;
  static const int retentionSeconds = 30 * 86400;

  @visibleForTesting
  static DateTime Function() clock = DateTime.now;

  static int _nowSeconds() => clock().millisecondsSinceEpoch ~/ 1000;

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

  static Map<String, int> loadPausedSeqs(SharedPreferences? prefs) {
    if (prefs == null) return const {};
    final raw = prefs.getString(pausedSeqPrefsKey);
    if (raw == null || raw.isEmpty) return const {};
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return const {};
      final out = <String, int>{};
      for (final entry in decoded.entries) {
        if (entry.key is String && entry.value is int && (entry.value as int) >= 0) {
          out[entry.key as String] = entry.value as int;
        }
      }
      return out;
    } catch (_) {
      return const {};
    }
  }

  static Future<void> _saveWindows(SharedPreferences prefs, List<LegacyPauseWindow> windows, int nowSec) async {
    final cutoff = nowSec - retentionSeconds;
    final pruned = <LegacyPauseWindow>[
      for (final w in windows)
        if (w.end == null || w.end! >= cutoff) w,
    ];
    final bounded = pruned.length > maxIntervals ? pruned.sublist(pruned.length - maxIntervals) : pruned;
    await prefs.setString(windowsPrefsKey, jsonEncode([for (final w in bounded) w.toJson()]));
  }

  /// Seed an open pause interval at startup if the user was already paused
  /// before upgrading to a build that records pause windows.
  static Future<void> seedIfMutedOnStartup(SharedPreferences? prefs) async {
    if (prefs == null) return;
    final windows = loadWindows(prefs);
    if (windows.any((w) => w.end == null)) return;
    final nowSec = _nowSeconds();
    await _saveWindows(prefs, [...windows, LegacyPauseWindow(start: nowSec)], nowSec);
  }

  /// Record a durable mute/unmute transition from `SharedPreferencesUtil.setCaptureMuted`.
  static Future<void> recordPolicyTransition(SharedPreferences? prefs, {required bool muted}) async {
    if (prefs == null) return;
    final nowSec = _nowSeconds();
    final windows = List<LegacyPauseWindow>.of(loadWindows(prefs));
    if (muted) {
      if (!windows.any((w) => w.end == null)) {
        windows.add(LegacyPauseWindow(start: nowSec));
        await _saveWindows(prefs, windows, nowSec);
      }
      return;
    }
    var changed = false;
    final updated = <LegacyPauseWindow>[];
    for (final w in windows) {
      if (w.end == null) {
        changed = true;
        if (nowSec >= w.start) {
          updated.add(LegacyPauseWindow(start: w.start, end: nowSec));
        }
      } else {
        updated.add(w);
      }
    }
    if (changed) {
      await _saveWindows(prefs, updated, nowSec);
    }
    if (prefs.containsKey(pausedSeqPrefsKey)) {
      await prefs.remove(pausedSeqPrefsKey);
    }
  }

  /// Snapshot a legacy pendant's `writeSeq` when pausing while connected so a
  /// subsequent reboot with `rtcValid == 0` can still identify post-pause records.
  /// Never overwrites an existing anchor for the same pause episode.
  static Future<void> recordPausedWriteSeqIfUnset(SharedPreferences? prefs, String deviceId, int? writeSeq) async {
    if (prefs == null || deviceId.isEmpty || writeSeq == null || writeSeq < 0) return;
    final map = Map<String, int>.of(loadPausedSeqs(prefs));
    if (map.containsKey(deviceId)) return;
    map[deviceId] = writeSeq;
    await prefs.setString(pausedSeqPrefsKey, jsonEncode(map));
  }
}

/// Per-read decision filter for `RingStorageSyncImpl._readRingRange`.
class LegacyPauseRingFilter {
  /// Returns whether [connection] supports hardware capture mute.
  /// Defaults to true on unknown/test implementations that omit the method so
  /// existing non-legacy connections and mocks never drop audio.
  static Future<bool> deviceSupportsCaptureMute(DeviceConnection connection) async {
    try {
      return await connection.supportsCaptureMute();
    } on NoSuchMethodError {
      return true;
    }
  }

  LegacyPauseRingFilter._({
    required List<LegacyPauseWindow> windows,
    required bool currentlyMuted,
    required int? pausedWriteSeq,
    required bool rtcValid,
  })  : _windows = windows,
        _currentlyMuted = currentlyMuted,
        _pausedWriteSeq = pausedWriteSeq,
        _rtcValid = rtcValid;

  /// Build a filter for one ring read, or null when the filter does not apply:
  /// modern firmware with hardware `captureMute`, kill switch enabled, or no
  /// recorded pause windows and not muted.
  static LegacyPauseRingFilter? forRead({
    required bool legacyNoCaptureMute,
    required String deviceId,
    required bool rtcValid,
    required bool currentlyMuted,
    required SharedPreferences? prefs,
  }) {
    if (!legacyNoCaptureMute || !LegacyPauseRingDropGate.enabled) return null;
    final windows = LegacyPauseWindowStore.loadWindows(prefs);
    final pausedWriteSeq = LegacyPauseWindowStore.loadPausedSeqs(prefs)[deviceId];
    if (windows.isEmpty && (!currentlyMuted || pausedWriteSeq == null)) return null;
    return LegacyPauseRingFilter._(
      windows: windows,
      currentlyMuted: currentlyMuted,
      pausedWriteSeq: pausedWriteSeq,
      rtcValid: rtcValid,
    );
  }

  final List<LegacyPauseWindow> _windows;
  final bool _currentlyMuted;
  final int? _pausedWriteSeq;
  final bool _rtcValid;

  int droppedRecords = 0;
  int keptRecords = 0;
  final List<(int, int)> _droppedRanges = [];

  bool shouldDropRecord({
    required int seq,
    required int rawTs,
    required bool recordTimePlausible,
  }) {
    var drop = false;
    if (_rtcValid && recordTimePlausible) {
      for (final w in _windows) {
        if (w.containsRecordTime(rawTs)) {
          drop = true;
          break;
        }
      }
    } else if (!_rtcValid && _currentlyMuted && _pausedWriteSeq != null && seq >= _pausedWriteSeq!) {
      drop = true;
    }
    if (drop) {
      droppedRecords++;
      if (_droppedRanges.isNotEmpty && _droppedRanges.last.$2 == seq) {
        _droppedRanges[_droppedRanges.length - 1] = (_droppedRanges.last.$1, seq + 1);
      } else {
        _droppedRanges.add((seq, seq + 1));
      }
    } else {
      keptRecords++;
    }
    return drop;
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
      'dropped_records': droppedRecords,
      'kept_records': keptRecords,
      'rtc_valid': _rtcValid,
    });
  }
}
