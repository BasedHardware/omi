// Off-charger shutdown backoff for CV1 3.0.20/3.0.21 ring reads.
//
// Legacy firmware samples the battery every 5 s while connected and powers off
// on one low reading. A sagging cell therefore dies on any read longer than a
// few seconds, reconnects, and is read again: roughly six induced shutdowns a
// minute. Window size cannot dodge the sample; only not reading can. After
// [threshold] link losses within [strikeWithin] of a read's first READ while
// the pendant is not known to be charging, reads are deferred for a cooldown.
// Charging, a manual sync, a completed pass or a read that keeps receiving
// data for [survived] clears it. See PENDANT_RING_CUSTODY.md §9.
import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/legacy_ring_fix_gates.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

bool isLegacyRingFirmware(String? firmware) =>
    const {'3.0.20', '3.0.21'}.contains(RingProtocol.baseFirmwareVersion(firmware));

class LegacyRingBrownoutBackoff {
  static const prefsKey = 'legacyRingBrownoutBackoffV1';
  static const strikeWithin = Duration(seconds: 15);
  static const survived = Duration(seconds: 20);
  static const threshold = 3;
  static const cooldowns = [Duration(minutes: 5), Duration(minutes: 15), Duration(minutes: 60)];
  static const maxDevices = 8;
  static const entryExpiry = Duration(hours: 24);
  static const clockJump = Duration(minutes: 60);
  static const _deferLogInterval = Duration(minutes: 5);

  LegacyRingBrownoutBackoff({SharedPreferences? Function()? prefs})
      : _prefs = prefs ?? (() => SharedPreferencesUtil.rawPreferences);

  static final shared = LegacyRingBrownoutBackoff();

  final SharedPreferences? Function() _prefs;
  final _lastDeferLog = <String, DateTime>{};

  Map<String, ({int strikes, int untilMs, int updatedMs})> _load(DateTime now) {
    final raw = _prefs()?.getString(prefsKey);
    final result = <String, ({int strikes, int untilMs, int updatedMs})>{};
    if (raw == null) return result;
    try {
      final json = jsonDecode(raw);
      if (json is! Map) return result;
      final nowMs = now.millisecondsSinceEpoch;
      for (final MapEntry(:key, :value) in json.entries) {
        if (key is! String || value is! Map) continue;
        final strikes = value['strikes'], untilMs = value['untilMs'], updatedMs = value['updatedMs'];
        if (strikes is! int || untilMs is! int || updatedMs is! int || strikes <= 0) continue;
        // Stale state expires; a cooldown or update in the far future means the clock jumped.
        if (nowMs - updatedMs > entryExpiry.inMilliseconds) continue;
        if (updatedMs - nowMs > clockJump.inMilliseconds || untilMs - nowMs > clockJump.inMilliseconds) continue;
        result[key] = (strikes: strikes, untilMs: untilMs, updatedMs: updatedMs);
      }
    } catch (error) {
      Logger.debug('LegacyRingBrownoutBackoff: unreadable state: $error');
    }
    return result;
  }

  Future<void> _save(Map<String, ({int strikes, int untilMs, int updatedMs})> state) async {
    final prefs = _prefs();
    if (prefs == null) return;
    final newest = state.entries.toList()..sort((a, b) => b.value.updatedMs.compareTo(a.value.updatedMs));
    await prefs.setString(
        prefsKey,
        jsonEncode({
          for (final e in newest.take(maxDevices))
            e.key: {'strikes': e.value.strikes, 'untilMs': e.value.untilMs, 'updatedMs': e.value.updatedMs},
        }));
  }

  int strikes(String deviceId, DateTime now) => _load(now)[deviceId]?.strikes ?? 0;

  /// At least [threshold] recent strikes: reads need [admits].
  bool engaged(String deviceId, DateTime now) => strikes(deviceId, now) >= threshold;

  /// Whether a read may start. Charging clears the backoff; unknown charging
  /// is never treated as charging. At cooldown expiry one probe is admitted.
  Future<bool> admits(String deviceId, {required bool? charging, required DateTime now}) async {
    final entry = _load(now)[deviceId];
    if (entry == null || entry.strikes < threshold) return true;
    if (charging == true) {
      await clear(deviceId, 'charging', now: now);
      return true;
    }
    return now.millisecondsSinceEpoch >= entry.untilMs;
  }

  Future<void> strike(String deviceId, DateTime now) async {
    final state = _load(now);
    final strikes = (state[deviceId]?.strikes ?? 0) + 1;
    final cooldown = strikes < threshold ? null : cooldowns[(strikes - threshold).clamp(0, cooldowns.length - 1)];
    final nowMs = now.millisecondsSinceEpoch;
    state[deviceId] =
        (strikes: strikes, untilMs: cooldown == null ? 0 : nowMs + cooldown.inMilliseconds, updatedMs: nowMs);
    await _save(state);
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'legacy_brownout_strike',
      'device': deviceId,
      'strikes': strikes,
      if (cooldown != null) 'cooldown_s': cooldown.inSeconds,
    });
  }

  Future<void> clear(String deviceId, String reason, {DateTime? now}) async {
    final state = _load(now ?? DateTime.now());
    final removed = state.remove(deviceId);
    if (removed == null) return;
    await _save(state);
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'legacy_brownout_cleared',
      'device': deviceId,
      'reason': reason,
      'strikes': removed.strikes,
    });
  }

  /// The pass gate in `syncAll`, before any sync state changes. Not engaged
  /// does no I/O; [charging] is consulted only while engaged.
  Future<bool> admitRead({
    required String deviceId,
    required String? firmware,
    required bool manual,
    required DateTime now,
    required Future<bool?> Function() charging,
  }) async {
    if (!isLegacyRingFirmware(firmware) || !LegacyRingFixGates.backoff) return true;
    if (manual) {
      await clear(deviceId, 'manual', now: now);
      return true;
    }
    if (!engaged(deviceId, now)) return true;
    bool? isCharging;
    try {
      isCharging = await charging();
    } catch (_) {}
    if (await admits(deviceId, charging: isCharging, now: now)) return true;
    final last = _lastDeferLog[deviceId];
    if (last == null || now.difference(last) >= _deferLogInterval || now.isBefore(last)) {
      _lastDeferLog[deviceId] = now;
      DebugLogManager.logEvent('pendant_custody', {
        'action': 'read_deferred',
        'reason': 'legacy_brownout_backoff',
        'device': deviceId,
        'strikes': strikes(deviceId, now),
        'charging': isCharging,
      });
    }
    return false;
  }

  /// Settle one windowed legacy pass. [firstReadAt] is when its first READ was
  /// sent; [lastDataAt] is when transfer data last arrived; [linkLost] is a
  /// lost link (not an app cancel or an idle expiry). Survival is measured to
  /// [lastDataAt], not to settlement: a pendant that went silent mid-read and
  /// was ended by the idle timer did not survive.
  Future<void> settlePass({
    required String deviceId,
    required DateTime? firstReadAt,
    required DateTime? lastDataAt,
    required DateTime now,
    required bool complete,
    required bool linkLost,
    required bool? charging,
  }) async {
    final elapsed = firstReadAt == null ? null : now.difference(firstReadAt);
    final receiving = firstReadAt == null || lastDataAt == null ? null : lastDataAt.difference(firstReadAt);
    if (complete) return clear(deviceId, 'pass_complete', now: now);
    if (receiving != null && receiving >= survived) return clear(deviceId, 'read_survived', now: now);
    if (charging == true) return clear(deviceId, 'charging', now: now);
    if (linkLost && elapsed != null && !elapsed.isNegative && elapsed <= strikeWithin) return strike(deviceId, now);
  }
}
