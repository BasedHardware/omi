import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Gate for the two switch-to-yearly entry points outside Plans & Billing: Home's prompt row and
/// the Settings row. Client presentation only; the backend still decides who can switch.
/// Fail-closed: no identity, a slow read or any error mean "off".
abstract final class YearlySwitchPromptGate {
  /// Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'mobile-yearly-switch-prompt';

  /// Debug builds only: `--dart-define=OMI_YEARLY_SWITCH_PROMPT=1`. Never reaches a store build.
  static const _debugOverride = String.fromEnvironment('OMI_YEARLY_SWITCH_PROMPT');

  static Future<bool>? _session;
  static String? _sessionUid;
  static bool _knownOn = false;

  /// This account's read has answered "on": Settings may draw its row without waiting.
  static bool get knownOn => _knownOn && _sessionUid == SharedPreferencesUtil().uid;

  /// An "on" answer holds for the app session, so both entry points agree. An "off" is asked again
  /// next time: a read before the account settles must not hide the offer until the next launch.
  static Future<bool> isEnabled({Future<bool> Function(String key)? readFlag}) {
    if (readFlag != null) return _read(readFlag);
    final uid = SharedPreferencesUtil().uid;
    if (_sessionUid != uid) {
      // Another account signed in: its answer is its own.
      _sessionUid = uid;
      _session = null;
      _knownOn = false;
    }
    return _session ??= _read(AnalyticsManager().isFeatureEnabled).then((on) {
      if (_sessionUid != uid) return on;
      _knownOn = on;
      if (!on) _session = null;
      return on;
    });
  }

  static Future<bool> _read(Future<bool> Function(String key) readFlag) async {
    if (kDebugMode && _debugOverride == '1') return true;
    try {
      return await readFlag(enabledFlag).timeout(const Duration(seconds: 2));
    } catch (_) {
      return false;
    }
  }

  @visibleForTesting
  static void resetSession() {
    _session = null;
    _sessionUid = null;
    _knownOn = false;
  }
}
