import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Kill switch for two panes on unfolded phones (docs/ux-contract.md §1).
///
/// On unless the account's [killSwitchFlag] is true; missing, offline or unread keeps it on. The
/// last answer is kept on this phone so a killed layout does not flash at the next launch.
abstract final class AdaptivePanesGate {
  static const killSwitchFlag = 'mobile-adaptive-panes-disabled';
  static const _prefKey = 'adaptivePanesDisabled';

  static final ValueNotifier<bool> _enabled = ValueNotifier(true);

  /// Whether panes may be used. Turning it off returns a running app to one pane at once.
  static ValueListenable<bool> get enabled => _enabled;

  static bool _started = false;

  /// Called once at startup, after preferences have loaded.
  static void start({Future<bool> Function(String key)? readFlag}) {
    _enabled.value = !SharedPreferencesUtil().getBool(_prefKey);
    if (_started) return;
    _started = true;
    Future<void> read() => refresh(readFlag: readFlag);
    AnalyticsManager.settledIdentity.addListener(read);
    read();
  }

  @visibleForTesting
  static Future<void> refresh({Future<bool> Function(String key)? readFlag}) async {
    final identity = AnalyticsManager.settledIdentity.value;
    if (readFlag == null && identity == null) return;
    try {
      final disabled = await (readFlag ?? AnalyticsManager().refreshBooleanFeatureFlag)(killSwitchFlag);
      if (AnalyticsManager.settledIdentity.value != identity) return;
      SharedPreferencesUtil().saveBool(_prefKey, disabled);
      _enabled.value = !disabled;
    } catch (_) {
      // An unread switch keeps the last answer.
    }
  }
}
