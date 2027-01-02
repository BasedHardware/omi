// Whether analytics may start on this phone, including an "off" from an earlier version.
// Read before the analytics SDK is touched: a started SDK can send what it saved earlier.
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_android/shared_preferences_android.dart';

/// The analytics choice made on this phone. It belongs to the phone, not to an account.
abstract final class AnalyticsChoice {
  /// No value means nobody chose, which is on.
  static const key = 'product_analytics_enabled';

  /// Saved by the switch of earlier versions and by nothing else, so a stored false is a choice.
  static const _earlierSwitchKey = 'optInAnalytics';

  /// The file in which the analytics SDK of those versions kept the switch's "off" on Android, as
  /// `opt_out_<project token>`. It is not part of the app's own preferences.
  static const _earlierSdkFile = 'com.mixpanel.android.mpmetrics.Mixpanel';

  /// Whether analytics may start. An "off" from an earlier version is saved under [key], so every
  /// reader of [key] obeys it from then on; a value already there wins.
  static Future<bool> load(SharedPreferences prefs) async {
    final choice = prefs.getBool(key);
    if (choice != null) return choice;
    if (prefs.getBool(_earlierSwitchKey) != false && !await _earlierSdkIsOff()) return true;
    try {
      await prefs.setBool(key, false);
    } catch (_) {
      // Still off now; the next launch saves it.
    }
    return false;
  }

  static Future<bool> _earlierSdkIsOff() async {
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
    try {
      final saved = await SharedPreferencesAsync(
        options: const SharedPreferencesAsyncAndroidOptions(
          backend: SharedPreferencesAndroidBackendLibrary.SharedPreferences,
          originalSharedPreferencesOptions: AndroidSharedPreferencesStoreOptions(fileName: _earlierSdkFile),
        ),
      ).getAll();
      return saved.entries.any((entry) => entry.key.startsWith('opt_out_') && entry.value == true);
    } catch (_) {
      return false;
    }
  }
}
