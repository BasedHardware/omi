import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// The one switch for Superwall: the Omi flag store boolean [enabledFlag]. The rule enrolls the
/// experiment's accounts; a stable hash of the account id ([armFor]) splits them in half. The
/// [superwall] half gets every free-reader paywall from Superwall (`PaywallRouter`) and has the SDK
/// configured (`SuperwallSession`); the [control] half and every account the rule leaves out get
/// today's paywalls and the SDK is never configured for them. Notes: `product/experiments/superwall-paywalls.md`.
///
/// Fail-closed: no rule, an inactive rule, an account the rule leaves out, a failed or slow read or
/// an identity that has not settled all mean today's paywalls.
///
/// Rollback is the rule set inactive. A running app notices at the next paywall open: an enrolled
/// answer is trusted for [freshFor] after the read that gave it, then costs one read capped at
/// [readTimeout]. The next launch reads before it configures anything.
abstract final class SuperwallGate {
  /// Omi flag store key, registered in `config/feature-flags.yaml`. Also the exposure's flag name.
  static const enabledFlag = 'superwall-paywalls';

  /// The two arms, as sent in the exposure: Superwall's paywalls, or today's.
  static const superwall = 'superwall';
  static const control = 'control';

  /// How long an enrolled answer is used without asking again.
  static const freshFor = Duration(seconds: 30);

  /// The cap on one fresh read; past it the account is not enrolled.
  static const readTimeout = Duration(milliseconds: 2500);

  /// Debug builds only: `--dart-define=OMI_SUPERWALL_PAYWALL=1` enrolls every run.
  static const _debugOverride = String.fromEnvironment('OMI_SUPERWALL_PAYWALL');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  static bool _readCached(String key) => AnalyticsManager().isBooleanFeatureEnabledCached(key);

  static Future<bool> _readFresh(String key) =>
      AnalyticsManager().refreshBooleanFeatureFlag(key, requireSuccessfulReload: true);

  static String? _freshUid;
  static Stopwatch? _sinceFresh;

  @visibleForTesting
  static void resetForTesting() {
    _freshUid = null;
    _sinceFresh = null;
  }

  /// One fresh read for [uid], whatever the cache holds: the launch read, made when the analytics
  /// identity settles. True only for a successful read that enrolls the account.
  static Future<bool> refresh(
    String uid, {
    Future<bool> Function(String key)? readFresh,
    ValueListenable<String?>? identity,
    Stopwatch Function()? stopwatch,
  }) async {
    if (uid.isEmpty) return false;
    if (debugOverrideActive) return true;
    final settled = identity ?? AnalyticsManager.settledIdentity;
    if (settled.value != uid) return false;
    var on = false;
    try {
      on = await (readFresh ?? _readFresh)(enabledFlag).timeout(readTimeout);
    } catch (_) {
      on = false;
    }
    if (on && settled.value == uid) {
      _freshUid = uid;
      _sinceFresh = (stopwatch ?? Stopwatch.new)()..start();
      return true;
    }
    if (_freshUid == uid) resetForTesting();
    return false;
  }

  /// Whether [uid] gets Superwall right now. An account the cached flag leaves out is answered at
  /// once, with no wait. An enrolled one is answered from the cache while its last fresh read is
  /// younger than [freshFor], and otherwise waits for one fresh read. The caller checks [eligible].
  static Future<bool> enrolled(
    String uid, {
    bool Function(String key)? readCached,
    Future<bool> Function(String key)? readFresh,
    ValueListenable<String?>? identity,
    Stopwatch Function()? stopwatch,
  }) async {
    if (uid.isEmpty) return false;
    if (debugOverrideActive) return true;
    final settled = identity ?? AnalyticsManager.settledIdentity;
    if (settled.value != uid) return false;
    try {
      if (!(readCached ?? _readCached)(enabledFlag)) return false;
    } catch (_) {
      return false;
    }
    final since = _sinceFresh;
    if (_freshUid == uid && since != null && since.elapsed < freshFor) return true;
    return refresh(uid, readFresh: readFresh, identity: identity, stopwatch: stopwatch);
  }

  /// Who may get a Superwall paywall at all. Its paywalls promise a free trial and sell through the
  /// Stripe checkout, so readers who buy through Google Play, whose billing provider is not known
  /// yet, who are paid, who cannot get a trial, or who are on a build where subscription UI is
  /// hidden keep today's paywall.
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

  /// The arm of an enrolled account, half and half. A pure function of the account id, independent
  /// of the rule's rollout hash; the backend computes the same (`omi_flags.superwall_paywall_arm`).
  static String armFor(String uid) {
    if (debugOverrideActive) return superwall;
    return sha256.convert(utf8.encode('$enabledFlag:arm:$uid')).bytes.first.isEven ? superwall : control;
  }

  /// `$feature_flag_called` for [enabledFlag] with the reader's [arm], once per identity and arm: an
  /// eligible reader the rule enrolls reached a paywall opener.
  static bool recordExposure(String arm, {bool Function(String key, String variant)? record}) =>
      (record ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, arm);
}
