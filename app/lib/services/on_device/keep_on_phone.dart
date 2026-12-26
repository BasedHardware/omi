import 'dart:convert';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/wals/wal.dart';

/// "Keep everything on this phone": while it is on, no recording leaves the phone by any route.
/// Recordings are transcribed here, or wait here until they can be.
abstract final class KeepOnPhone {
  static const timesKey = 'onDeviceTranscription.keptTimes';

  /// Read from storage each time, so it holds before the on-device controller loads and whatever its
  /// flags say. A stored value that is not a bool counts as on, as in `recordingChoicesToKeep`.
  static bool get on {
    final value = SharedPreferencesUtil.rawPreferences?.get(OnDeviceSettingsStore.keepOnDeviceKey);
    return value != null && value != false;
  }

  /// Notes when the switch went on or off, as `[from, until]` seconds; an open pair is still on.
  static Future<void> noteTime([DateTime? now]) async {
    final times = _times();
    final open = times.isNotEmpty && times.last.length == 1;
    if (open == on) return;
    final at = (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
    open ? times.last.add(at) : times.add([at]);
    await SharedPreferencesUtil().saveString(timesKey, jsonEncode(times));
  }

  /// Whether [wal] is phone-only because the switch was on. Other phone-only recordings may already have
  /// a live transcript, and a second one would be a duplicate conversation.
  static bool kept(Wal wal) {
    if (wal.capturedOnDeviceOnly != true) return false;
    final end = wal.timerStart + wal.seconds;
    return _times().any((t) => end > t.first && (t.length == 1 || wal.timerStart < t.last));
  }

  static List<List<int>> _times() {
    try {
      final raw = SharedPreferencesUtil().getString(timesKey);
      return [for (final pair in raw.isEmpty ? const [] : jsonDecode(raw) as List) List<int>.from(pair as List)];
    } catch (_) {
      return [];
    }
  }
}
