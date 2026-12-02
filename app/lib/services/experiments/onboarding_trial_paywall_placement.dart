import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// Where first-run onboarding offers the trial paywall and its 30-day downsell: right after
/// sign-up and consent (shipped), or after the Connect step, whether an Omi was paired or not.
///
/// Lifecycle: experiment; default off. An account the Omi flag [enabledFlag] admits gets the offer
/// after the Connect step. No rule, an inactive rule, a slow read or an error all keep the sign-up
/// order, and only a rule's answer counts as an experiment exposure.
/// `SignupOffers.offeredAfterConnect` keeps the answer for the onboarding run.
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

  /// The rule's answer for the signed-in identity, or null when there is none: no rule for the key
  /// (the reload answers false for an absent key, the cached read tells it apart), a failed reload,
  /// analytics off or an identity that has not settled.
  static Future<bool?> _read(String key) async {
    final flags = AnalyticsManager();
    if (await flags.resolvedBooleanFeatureFlag(key, refresh: true) == null) return null;
    return flags.resolvedBooleanFeatureFlag(key, refresh: false);
  }

  /// Starts the read for [uid] while the reader is on the consent screen, so the first step does
  /// not wait for the network.
  static void warm(String uid, {Future<bool?> Function(String key)? readFlag}) {
    if (uid.isEmpty || debugAnswer != null || debugOverrideActive) return;
    _warmUid = uid;
    _warm = (readFlag ?? _read)(enabledFlag).then<bool?>((answer) => answer, onError: (_) => null);
  }

  /// The rule's answer for [uid]: true after the Connect step, false at sign-up, null when no rule
  /// assigned the account (the caller keeps the sign-up order). Uses the read [warm] started for
  /// the same account; a warm read without an answer is read once more, and one still running
  /// after the wait counts as no answer. [readFlag] is injectable for tests.
  static Future<bool?> afterConnect(String uid, {Future<bool?> Function(String key)? readFlag}) async {
    if (debugAnswer case final answer?) return answer;
    if (debugOverrideActive) return true;
    final warmed = _warmUid == uid ? _warm : null;
    _warm = null;
    try {
      if (warmed != null) {
        var late = false;
        final answer = await warmed.timeout(_wait, onTimeout: () {
          late = true;
          return null;
        });
        if (answer != null || late) return answer;
      }
      return await (readFlag ?? _read)(enabledFlag).timeout(_wait);
    } catch (_) {
      return null;
    }
  }

  /// Records which order the run uses (`$feature_flag_called`, once per identity and order) and
  /// tags the reader's later events, the paywall and upgrade ones included, with
  /// `$feature/onboarding-trial-paywall-after-connect`.
  static bool recordExposure(String placement, {bool Function(String key, String variant)? record}) =>
      (record ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, placement);
}
