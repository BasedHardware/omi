import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// The onboarding paywall experiment: today's trial paywall (control) against a paywall served by
/// Superwall (`superwall`). Pre-registration: `product/experiments/onboarding-superwall-paywall.md`.
///
/// Enrollment is the Omi flag store boolean [enabledFlag]: its rollout percentage is the share of
/// eligible new owners enrolled. The phone splits enrolled accounts 50/50 with [armFor], a stable
/// hash of the account id that the backend can compute too (the decline-moment test refuses every
/// enrolled account, in either arm). Fail-closed: no rule, an inactive rule, a failed or slow read
/// or no settled identity all leave the account out, with no exposure; it gets today's paywall.
///
/// Only the onboarding placement is in the test. Every other paywall surface is unchanged for both
/// arms, and payment is the shipped Stripe checkout in both.
abstract final class SuperwallPaywallExperiment {
  /// Omi flag store key, registered in `config/feature-flags.yaml`. Also the exposure's flag name.
  static const enabledFlag = 'onboarding-superwall-paywall';

  static const control = 'control';
  static const superwall = 'superwall';

  /// How long the onboarding paywall waits for the one fresh read an enrolled account gets; after
  /// that the reader is not enrolled and gets today's paywall.
  static const readTimeout = Duration(seconds: 3);

  /// Debug builds only: `--dart-define=OMI_SUPERWALL_PAYWALL=1` puts every run in [superwall].
  static const _debugOverride = String.fromEnvironment('OMI_SUPERWALL_PAYWALL');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  /// The arm of an enrolled account. A pure function of the account id, independent of the
  /// rule's own rollout bucket.
  static String armFor(String uid) =>
      sha256.convert(utf8.encode('$enabledFlag:arm:$uid')).bytes.first.isEven ? superwall : control;

  static bool _readCached(String key) => AnalyticsManager().isBooleanFeatureEnabledCached(key);

  static Future<bool> _readFresh(String key) =>
      AnalyticsManager().refreshBooleanFeatureFlag(key, requireSuccessfulReload: true);

  static String? _warmed;

  /// Fills the flag cache for [uid] off the critical path (the consent screen), so [arm] can answer
  /// from it at the paywall. Once per account; waits for the analytics identity to settle on [uid].
  /// [reload] and [identity] are injectable for tests.
  static void warm(String uid, {Future<void> Function()? reload, ValueListenable<String?>? identity}) {
    if (uid.isEmpty || _warmed == uid) return;
    _warmed = uid;
    final settled = identity ?? AnalyticsManager.settledIdentity;
    final run = reload ?? () async => AnalyticsManager().reloadFeatureFlags();
    void listener() {
      if (settled.value != uid) return;
      settled.removeListener(listener);
      unawaited(run().catchError((_) {}));
    }

    settled.addListener(listener);
    listener();
  }

  @visibleForTesting
  static void resetWarmForTesting() => _warmed = null;

  /// The arm for [uid], or null when the account is not enrolled (the shipped paywall, no
  /// exposure). Answers from the cached flag with no wait: an account the cache leaves out (or
  /// whose identity has not settled) gets today's paywall at once. Only an account the cache says
  /// is enrolled costs one fresh read, capped at [readTimeout], so a rule turned off since the
  /// cache filled enrolls nobody. The caller checks [eligible] first. [readCached], [readFresh] and
  /// [identity] are injectable for tests.
  static Future<String?> arm(
    String uid, {
    bool Function(String key)? readCached,
    Future<bool> Function(String key)? readFresh,
    ValueListenable<String?>? identity,
  }) async {
    if (uid.isEmpty) return null;
    if (debugOverrideActive) return superwall;
    final settled = identity ?? AnalyticsManager.settledIdentity;
    if (settled.value != uid) return null;
    try {
      if (!(readCached ?? _readCached)(enabledFlag)) return null;
      final on = await (readFresh ?? _readFresh)(enabledFlag).timeout(readTimeout);
      return on && settled.value == uid ? armFor(uid) : null;
    } catch (_) {
      return null;
    }
  }

  /// Who may be enrolled at all. Readers who buy through Google Play, whose billing provider is
  /// not known yet, who are paid, who cannot get a trial, or who are on a build where subscription
  /// UI is hidden keep today's paywall and are never enrolled.
  static bool eligible({
    required bool showSubscriptionUI,
    required bool paid,
    required bool trialEligible,
    required bool buysThroughPlay,
    required bool playBilledPurchaser,
    required bool billingProviderUnknown,
    required bool platformSupported,
  }) =>
      showSubscriptionUI &&
      !paid &&
      trialEligible &&
      !buysThroughPlay &&
      !playBilledPurchaser &&
      !billingProviderUnknown &&
      platformSupported;

  /// `$feature_flag_called` for this experiment, once per identity and arm.
  static bool recordExposure(String arm, {bool Function(String key, String variant)? record}) =>
      (record ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, arm);
}
