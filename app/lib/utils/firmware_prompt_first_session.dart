import 'package:flutter/foundation.dart';

/// Holds the "firmware update available" prompt back for the whole launch in which a person goes
/// through first-run onboarding: their first session is pairing and a first conversation, not an
/// update. The next launch prompts as usual; Settings → Device can update at any time.
abstract final class FirmwarePromptFirstSession {
  static bool? _deferred;

  /// Called once at app start, after preferences load. Later calls keep the first answer, so
  /// finishing onboarding mid-launch does not release the prompt until the next launch.
  static void captureAtLaunch({required bool onboardingCompleted}) => _deferred ??= !onboardingCompleted;

  /// Whether this launch began before onboarding was finished.
  static bool get deferred => _deferred ?? false;

  @visibleForTesting
  static void reset() => _deferred = null;
}
