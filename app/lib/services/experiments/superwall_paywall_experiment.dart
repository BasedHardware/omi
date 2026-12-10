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

  /// How long the onboarding paywall waits for the enrollment answer; after that the reader is not
  /// enrolled and gets today's paywall.
  static const readTimeout = Duration(seconds: 3);

  /// Debug builds only: `--dart-define=OMI_SUPERWALL_PAYWALL=1` puts every run in [superwall].
  static const _debugOverride = String.fromEnvironment('OMI_SUPERWALL_PAYWALL');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  /// The arm of an enrolled account. A pure function of the account id, independent of the
  /// rule's own rollout bucket.
  static String armFor(String uid) =>
      sha256.convert(utf8.encode('$enabledFlag:arm:$uid')).bytes.first.isEven ? superwall : control;

  static Future<bool> _readFresh(String key) =>
      AnalyticsManager().refreshBooleanFeatureFlag(key, requireSuccessfulReload: true);

  static Future<bool> _enrolled(
    String uid,
    Future<bool> Function(String key) readFresh,
    ValueListenable<String?> settled,
  ) async {
    if (settled.value != uid) {
      // Wait briefly for the analytics identity to settle on this account: a read under the
      // anonymous id would answer for someone else.
      final done = Completer<void>();
      void listener() {
        if (settled.value == uid && !done.isCompleted) done.complete();
      }

      settled.addListener(listener);
      try {
        await done.future.timeout(readTimeout);
      } on TimeoutException {
        return false;
      } finally {
        settled.removeListener(listener);
      }
    }
    try {
      final on = await readFresh(enabledFlag);
      return on && settled.value == uid;
    } catch (_) {
      return false;
    }
  }

  /// The arm for [uid], or null when the account is not enrolled (the shipped paywall, no
  /// exposure). The caller checks [eligible] first, so an ineligible reader never costs a flag
  /// read. [readFresh] and [identity] are injectable for tests.
  static Future<String?> arm(
    String uid, {
    Future<bool> Function(String key)? readFresh,
    ValueListenable<String?>? identity,
  }) async {
    if (uid.isEmpty) return null;
    if (debugOverrideActive) return superwall;
    bool enrolled;
    try {
      enrolled = await _enrolled(uid, readFresh ?? _readFresh, identity ?? AnalyticsManager.settledIdentity)
          .timeout(readTimeout);
    } catch (_) {
      enrolled = false;
    }
    return enrolled ? armFor(uid) : null;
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
