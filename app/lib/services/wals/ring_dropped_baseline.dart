import 'dart:async';
import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/debug_log_manager.dart';

/// Persists the last-observed cumulative firmware `dropped_packets` counter per
/// `(deviceId, ringId)` so app restarts never re-warn on historical ring
/// overflows with zero new drops (SCA-7508).
class RingDroppedBaselineStore {
  static const String prefsKey = 'ringDroppedPacketsBaselineV1';
  static const int maxEntries = 32;

  final Map<String, int> _memory = {};
  bool _loadedFromPrefs = false;

  void _ensureLoaded(SharedPreferences? prefs) {
    if (_loadedFromPrefs || prefs == null) return;
    _loadedFromPrefs = true;
    try {
      final raw = prefs.getString(prefsKey);
      if (raw == null || raw.isEmpty) return;
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return;
      for (final entry in decoded.entries) {
        if (entry.key is String && entry.value is int && (entry.value as int) >= 0) {
          _memory.putIfAbsent(entry.key as String, () => entry.value as int);
        }
      }
    } catch (_) {
      // Corrupt preference payload must never block ring sync.
    }
  }

  /// Read-only delta against the last recorded baseline, or null if no
  /// baseline exists yet.
  int? peekDelta(String key, int current, {SharedPreferences? prefs}) {
    _ensureLoaded(prefs);
    final last = _memory[key];
    if (last == null) return null;
    if (current < last) return current.clamp(0, 1 << 62);
    return (current - last).clamp(0, 1 << 62);
  }

  /// Records [current] as the new baseline for [key] and returns the delta
  /// since the previous baseline (`null` on first observation; [current] if
  /// the ring counter reset below the prior baseline).
  int? observe(String key, int current, {SharedPreferences? prefs}) {
    _ensureLoaded(prefs);
    final last = _memory[key];
    final delta = last == null
        ? null
        : current < last
            ? current.clamp(0, 1 << 62)
            : (current - last).clamp(0, 1 << 62);
    final changed = last != current;
    // Refresh insertion order for bounded eviction.
    _memory.remove(key);
    _memory[key] = current;
    while (_memory.length > maxEntries) {
      _memory.remove(_memory.keys.first);
    }
    if (changed && prefs != null) {
      try {
        unawaited(prefs.setString(prefsKey, jsonEncode(_memory)).catchError((_) => false));
      } catch (_) {
        // Best-effort persistence: never fail sync on prefs write error.
      }
    }
    return delta;
  }

  /// Observes [droppedPackets] for [key], returns the delta since the prior
  /// baseline, and logs a WARN only when new packets were overwritten (or a
  /// one-time INFO baseline when first observing a nonzero lifetime counter).
  int? observeAndLog(
    String key,
    int droppedPackets, {
    required String ringInfoSummary,
    SharedPreferences? prefs,
  }) {
    final droppedDelta = observe(key, droppedPackets, prefs: prefs);
    if (droppedDelta != null && droppedDelta > 0) {
      DebugLogManager.logWarning(
        'RingStorageSync: ring overwrote $droppedDelta new packets before sync (lifetime=$droppedPackets)',
        {
          'new_dropped_packets': droppedDelta,
          'lifetime_dropped_packets': droppedPackets,
          'ringInfo': ringInfoSummary,
        },
      );
    } else if (droppedDelta == null && droppedPackets > 0) {
      DebugLogManager.logInfo(
        'RingStorageSync: observed lifetime ring overwrites baseline=$droppedPackets (no prior baseline)',
        {
          'lifetime_dropped_packets': droppedPackets,
          'ringInfo': ringInfoSummary,
        },
      );
    }
    return droppedDelta;
  }
}
