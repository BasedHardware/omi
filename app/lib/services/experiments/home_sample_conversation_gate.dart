import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Gate for the sample conversation Home draws for a new account with nothing on it yet. Client
/// presentation only: nothing about the sample reaches the server. Fail-closed: no identity, a slow
/// read or any error mean "off". Same shape as `YearlySwitchPromptGate`.
abstract final class HomeSampleConversationGate {
  /// Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'home-sample-conversation';

  /// Debug builds only: `--dart-define=OMI_HOME_SAMPLE_CONVERSATION=1`. Never reaches a store build.
  static const _debugOverride = String.fromEnvironment('OMI_HOME_SAMPLE_CONVERSATION');

  static Future<bool>? _session;
  static String? _sessionUid;

  /// An "on" answer holds for the app session. An "off" is asked again next time: a read before the
  /// account settles must not hide the sample until the next launch.
  static Future<bool> isEnabled({Future<bool> Function(String key)? readFlag}) {
    if (debugValue case final value?) return Future.value(value);
    if (readFlag != null) return _read(readFlag);
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty) return Future.value(false);
    if (_sessionUid != uid) {
      // Another account signed in: its answer is its own.
      _sessionUid = uid;
      _session = null;
    }
    return _session ??= _read(AnalyticsManager().isFeatureEnabled).then((on) {
      if (_sessionUid == uid && !on) _session = null;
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

  /// Render tests that pump Home through its shell answer the flag here; null reads it.
  @visibleForTesting
  static bool? debugValue;

  @visibleForTesting
  static void resetSession() {
    _session = null;
    _sessionUid = null;
    debugValue = null;
  }
}
