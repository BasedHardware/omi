import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// Home with nothing listed under a live Omi: say when the conversation shows up.
///
/// Omi flag [enabledFlag], read once the analytics identity settles and again when it changes.
/// Default off; no rule, an inactive rule or a failed read keep today's Home.
abstract final class HomeEmptyListeningHint {
  static const enabledFlag = 'home-empty-listening-hint';

  static final ValueNotifier<bool> _on = ValueNotifier(false);
  static bool _started = false;
  static int _read = 0;

  /// Rebuild on this; [enabled] is its current value.
  static ValueListenable<bool> get listenable => _on;

  static bool get enabled => _on.value;

  /// Called when Home opens; later calls do nothing.
  static void start() {
    if (_started) return;
    _started = true;
    AnalyticsManager.settledIdentity.addListener(_readFlag);
    _readFlag();
  }

  static Future<void> _readFlag() async {
    final read = ++_read;
    var flag = false;
    if (AnalyticsManager.settledIdentity.value != null) {
      try {
        flag = await AnalyticsManager().refreshBooleanFeatureFlag(enabledFlag);
      } catch (_) {
        flag = false;
      }
    }
    if (read == _read) _on.value = flag;
  }

  /// Tests and debug harnesses: what a flag read would have set. No account read follows.
  @visibleForTesting
  static void debugSetFlag(bool flag) {
    _started = true;
    _on.value = flag;
  }
}
