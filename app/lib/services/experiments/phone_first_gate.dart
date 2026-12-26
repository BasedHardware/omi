import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Operational kill switch for the phone-first free tier (SCA-6157 C), see `PhoneFirst` in
/// `services/phone_first/phone_first.dart`. On for everyone unless PostHog
/// `mobile-phone-first-disabled` is true (ops_kill). A kill stops advertising `X-Omi-Phone-First`,
/// so new over-allowance uploads are parked in the cloud as before. Recordings already kept on the
/// phone stay there and the on-device runner (its own kill: `mobile-on-device-runner-disabled`)
/// still transcribes them; nothing on the phone is deleted.
///
/// Like [OnDeviceRunnerGate], only an authoritative flag answer changes the state; a missing
/// answer keeps the last one this phone saw (persisted, default on).
abstract final class PhoneFirstGate {
  static const killSwitchFlag = 'mobile-phone-first-disabled';
  static const refreshInterval = Duration(minutes: 10);
  static const _killedPref = 'phoneFirstKilled';

  static DateTime? _lastRefresh;
  static bool? _lastKnownKilled;

  @visibleForTesting
  static bool? debugForce;

  @visibleForTesting
  static void debugReset() {
    _lastRefresh = null;
    _lastKnownKilled = null;
    debugForce = null;
  }

  static bool _storedKilled() {
    try {
      return SharedPreferencesUtil().getBool(_killedPref);
    } catch (_) {
      return false;
    }
  }

  static Future<bool> enabled({
    Future<bool?> Function(String key)? readFlag,
    Future<bool> Function()? reloadFlags,
    DateTime Function()? now,
  }) async {
    final forced = debugForce;
    if (forced != null) return forced;
    final at = (now ?? DateTime.now)();
    final last = _lastRefresh;
    if (last == null || at.difference(last) >= refreshInterval) {
      _lastRefresh = at;
      try {
        await (reloadFlags ?? AnalyticsManager().reloadFeatureFlags)().timeout(const Duration(seconds: 1));
      } catch (_) {
        // Keep the cached answer.
      }
    }
    bool? answer;
    try {
      answer = await (readFlag ??
              (key) => AnalyticsManager().resolvedBooleanFeatureFlag(key, refresh: false))(killSwitchFlag)
          .timeout(const Duration(seconds: 1));
    } catch (_) {
      answer = null;
    }
    if (answer != null && answer != _lastKnownKilled) {
      try {
        await SharedPreferencesUtil().saveBool(_killedPref, answer);
      } catch (_) {
        // The in-memory answer still applies to this process.
      }
    }
    final killed = answer ?? _lastKnownKilled ?? _storedKilled();
    _lastKnownKilled = killed;
    return !killed;
  }
}
