import 'package:flutter/foundation.dart';

/// Whether this launch of the app began before first-run onboarding was finished. Things that
/// should not pile onto a person's first session wait for the next launch: the "firmware update
/// available" prompt (Settings → Device can update at any time) and the Home re-show of the trial.
abstract final class FirstRunLaunch {
  static bool? _deferred;

  /// Called once at app start, after preferences load. Later calls keep the first answer, so
  /// finishing onboarding mid-launch does not release the prompt until the next launch.
  static void captureAtLaunch({required bool onboardingCompleted}) => _deferred ??= !onboardingCompleted;

  /// Whether this launch began before onboarding was finished.
  static bool get deferred => _deferred ?? false;

  @visibleForTesting
  static void reset() => _deferred = null;
}
