import 'package:omi/utils/analytics/analytics_manager.dart';

/// Remote kill switches of default-on cost cuts. Each is false (the new behaviour) until the
/// account's flag snapshot loads, for an unknown key, and when analytics has no settled identity;
/// true restores the behaviour before the cut.
abstract final class CostKillSwitches {
  /// Home's task badges re-read on every list read again (SCA-3656, F4).
  static bool taskPresenceIdentityKey() => _read(_TaskPresenceIdentityKey.killSwitchFlag);

  /// `inactive` and an unreported lifecycle count as listen foreground again (SCA-3656, F3).
  static bool listenForegroundLegacy() => _read(_ListenForegroundLegacy.killSwitchFlag);

  static bool _read(String key) {
    try {
      return AnalyticsManager().isBooleanFeatureEnabledCached(key);
    } catch (_) {
      return false;
    }
  }
}

// One class per key: the flag registry check reads `killSwitchFlag` literals in this folder.
abstract final class _TaskPresenceIdentityKey {
  static const killSwitchFlag = 'task_presence_identity_key';
}

abstract final class _ListenForegroundLegacy {
  static const killSwitchFlag = 'listen_foreground_legacy';
}
