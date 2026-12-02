import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// Where first-run onboarding offers the trial paywall and its 30-day downsell: right after
/// sign-up and consent (shipped), or after the Connect step, whether an Omi was paired or not.
///
/// Lifecycle: experiment; default off. An account the Omi flag [enabledFlag] admits gets the offer
/// after the Connect step. No rule, an inactive rule, a slow read or an error all keep the sign-up
/// order. `SignupOffers.offeredAfterConnect` keeps the answer for the onboarding run.
abstract final class OnboardingTrialPaywallPlacement {
  /// Omi flag store key. Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'onboarding-trial-paywall-after-connect';

  /// Debug builds only: `--dart-define=OMI_ONBOARDING_TRIAL_PAYWALL_AFTER_CONNECT=1`.
  static const _debugOverride = String.fromEnvironment('OMI_ONBOARDING_TRIAL_PAYWALL_AFTER_CONNECT');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  /// Tests set this to exercise either order.
  @visibleForTesting
  static bool? debugAnswer;

  /// The account's answer, read fresh for the signed-in identity. [readFlag] is injectable for tests.
  static Future<bool> afterConnect({Future<bool> Function(String key)? readFlag}) async {
    if (debugAnswer case final answer?) return answer;
    if (debugOverrideActive) return true;
    try {
      return await (readFlag ?? AnalyticsManager().refreshBooleanFeatureFlag)(enabledFlag)
          .timeout(const Duration(seconds: 2));
    } catch (_) {
      return false;
    }
  }

  /// Records which order the run uses (`$feature_flag_called`, once per identity and order) and
  /// tags the reader's later events, the paywall and upgrade ones included, with
  /// `$feature/onboarding-trial-paywall-after-connect`.
  static bool recordExposure(String placement, {bool Function(String key, String variant)? record}) =>
      (record ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, placement);
}
