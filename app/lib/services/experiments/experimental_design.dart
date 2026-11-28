import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The experimental design: one switch for the newest look of the app, the one likely to be
/// released next.
///
/// On for a person who turns it on in Developer Settings, and for an account the Omi flag
/// [enabledFlag] admits. Lifecycle: rollout; default off; off while the flag is unknown.
abstract final class ExperimentalDesign {
  static const enabledFlag = 'mobile-experimental-design';
  static const prefKey = 'experimentalDesignEnabled';

  static final ValueNotifier<bool> _active = ValueNotifier(false);
  static bool _flag = false;
  static bool _started = false;

  /// Tests set this to exercise either look.
  @visibleForTesting
  static bool? debugOverride;

  /// The Developer Settings choice, kept on this phone.
  static bool get manual => SharedPreferencesUtil().getBool(prefKey);

  static set manual(bool value) {
    SharedPreferencesUtil().saveBool(prefKey, value);
    _sync();
  }

  /// Whether the account's flag turns the design on, whatever the Developer Settings choice.
  static bool get byFlag => _flag;

  /// The current answer without subscribing. A widget's build should use [of].
  static bool get enabled => debugOverride ?? _active.value;

  /// The current answer; under an [ExperimentalDesignScope] the widget rebuilds when it changes.
  static bool of(BuildContext context) {
    context.dependOnInheritedWidgetOfExactType<ExperimentalDesignScope>();
    return enabled;
  }

  /// Called once at startup, after preferences have loaded. Reads the saved choice and follows the
  /// account's flag from then on: read again whenever the analytics identity settles or changes.
  static void start() {
    _sync();
    if (_started) return;
    _started = true;
    AnalyticsManager.settledIdentity.addListener(_readFlag);
    _readFlag();
  }

  static int _read = 0;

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
    if (read != _read) return;
    _flag = flag;
    _sync();
  }

  /// Tests: what a flag read would have set.
  @visibleForTesting
  static void debugSetFlag(bool flag) {
    _flag = flag;
    _sync();
  }

  static void _sync() {
    var manual = false;
    try {
      manual = ExperimentalDesign.manual;
    } catch (_) {
      // Preferences not loaded (a test without them): the saved choice reads as off.
    }
    _active.value = manual || _flag;
  }
}

/// A conversation row's title: the theme's, or 17pt medium in the experimental design.
TextStyle? experimentalRowTitleStyle(BuildContext context) {
  final style = Theme.of(context).textTheme.titleMedium;
  return ExperimentalDesign.of(context)
      ? style?.copyWith(fontSize: OmiType.body.fontSize, fontWeight: FontWeight.w500)
      : style;
}

/// Rebuilds the widgets that read [ExperimentalDesign.of] when the answer changes. One at the root
/// of the app.
class ExperimentalDesignScope extends InheritedNotifier<ValueNotifier<bool>> {
  ExperimentalDesignScope({super.key, required super.child}) : super(notifier: ExperimentalDesign._active);
}
