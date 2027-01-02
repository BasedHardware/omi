import 'package:flutter/material.dart';

import 'package:omi/services/experiments/default_on_flags.dart';
import 'package:omi/ui/omi_tokens.dart';

/// The app's design. Default on; only an explicit `false` for [enabledFlag] in the Omi flag store
/// brings the earlier look back ([DefaultOnFlags]).
abstract final class ExperimentalDesign {
  static const enabledFlag = 'mobile-experimental-design';

  /// On from the first frame, so the design never switches while the flag loads.
  static final ValueNotifier<bool> _active = ValueNotifier(true);
  static bool _started = false;

  /// Tests set this to exercise either look.
  @visibleForTesting
  static bool? debugOverride;

  /// The current answer without subscribing. A widget's build should use [of].
  static bool get enabled => debugOverride ?? _active.value;

  /// The current answer; under an [ExperimentalDesignScope] the widget rebuilds when it changes.
  static bool of(BuildContext context) {
    context.dependOnInheritedWidgetOfExactType<ExperimentalDesignScope>();
    return enabled;
  }

  /// Called once at startup: follows the store's answer from then on.
  static void start() {
    if (_started) return;
    _started = true;
    DefaultOnFlags.changes.addListener(_sync);
    _sync();
  }

  static void _sync() => _active.value = DefaultOnFlags.enabled(enabledFlag);
}

/// A conversation row's title: the theme's, or 17pt medium in the new design.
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
