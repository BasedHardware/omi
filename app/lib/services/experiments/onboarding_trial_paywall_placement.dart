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

  static const _wait = Duration(seconds: 2);
  static Future<bool?>? _warm;
  static String _warmUid = '';

  static Future<bool?> _read(String key) => AnalyticsManager().resolvedBooleanFeatureFlag(key, refresh: true);

  /// Starts the read for [uid] while the reader is on the consent screen, so the first step does
  /// not wait for the network.
  static void warm(String uid, {Future<bool?> Function(String key)? readFlag}) {
    if (uid.isEmpty || debugAnswer != null || debugOverrideActive) return;
    _warmUid = uid;
    _warm = (readFlag ?? _read)(enabledFlag).then<bool?>((answer) => answer, onError: (_) => null);
  }

  /// The answer for [uid], from the read [warm] started for the same account, else read now.
  /// [readFlag] returns null when no answer for the signed-in identity is available. Injectable
  /// for tests.
  static Future<bool> afterConnect(String uid, {Future<bool?> Function(String key)? readFlag}) async {
    if (debugAnswer case final answer?) return answer;
    if (debugOverrideActive) return true;
    final warmed = _warmUid == uid ? _warm : null;
    _warm = null;
    try {
      if (warmed != null) {
        // A warm read that is still running after the wait keeps the sign-up order.
        final answer = await warmed.timeout(_wait, onTimeout: () => false);
        if (answer != null) return answer;
      }
      return await (readFlag ?? _read)(enabledFlag).timeout(_wait) ?? false;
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
