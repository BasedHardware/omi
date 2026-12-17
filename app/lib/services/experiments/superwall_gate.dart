import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// The one switch for Superwall: the Omi flag store boolean [enabledFlag]. An account its rule
/// enrolls gets every free-reader paywall from Superwall (`PaywallRouter`) and has the SDK
/// configured (`SuperwallSession`); every other account gets today's paywalls and the SDK is never
/// configured for it. Notes: `product/experiments/superwall-paywalls.md`.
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

  /// The exposure response of a reader routed to Superwall.
  static const superwall = 'superwall';

  /// How long an enrolled answer is used without asking again.
  static const freshFor = Duration(seconds: 30);

  /// The cap on one fresh read; past it the account is not enrolled.
  static const readTimeout = Duration(milliseconds: 2500);

  /// Debug builds only: `--dart-define=OMI_SUPERWALL_PAYWALL=1` enrolls every run.
  static const _debugOverride = String.fromEnvironment('OMI_SUPERWALL_PAYWALL');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  static bool _readCached(String key) => AnalyticsManager().isBooleanFeatureEnabledCached(key);

  static Future<bool?> _readResolvedFresh(String key) async {
    final analytics = AnalyticsManager();
    if (!await analytics.reloadFeatureFlags()) return null;
    return analytics.isBooleanFeatureEnabledCached(key);
  }

  static String? _freshUid;
  static Stopwatch? _sinceFresh;
  static String? _confirmedOffUid;

  /// Notifies listeners when [refresh] settles enrollment state for an account.
  static final ValueNotifier<int> stateRevision = ValueNotifier<int>(0);

  @visibleForTesting
  static void resetForTesting() {
    _freshUid = null;
    _sinceFresh = null;
    _confirmedOffUid = null;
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
    bool? resolved;
    try {
      resolved = readFresh != null
          ? await readFresh(enabledFlag).timeout(readTimeout)
          : await _readResolvedFresh(enabledFlag).timeout(readTimeout);
    } catch (_) {
      resolved = null;
    }
    if (resolved == true && settled.value == uid) {
      _freshUid = uid;
      _sinceFresh = (stopwatch ?? Stopwatch.new)()..start();
      if (_confirmedOffUid == uid) _confirmedOffUid = null;
      stateRevision.value++;
      return true;
    }
    if (_freshUid == uid) {
      _freshUid = null;
      _sinceFresh = null;
    }
    if (resolved == false && settled.value == uid) {
      _confirmedOffUid = uid;
    } else if (_confirmedOffUid == uid) {
      _confirmedOffUid = null;
    }
    stateRevision.value++;
    return false;
  }

  /// Synchronous fail-closed check for whether [uid] may be routed to Superwall on the next
  /// paywall open. True when the debug override is active, the cached flag is enabled, identity
  /// has not settled, or [refresh] has not yet confirmed the rule is off for [uid].
  ///
  /// Pre-paywall surfaces (`FreeCapSheet`) use this to avoid claiming a `$0` `TrialPaywallPage`
  /// offer when Upgrade may open a remotely configured Superwall paywall instead.
  static bool mayRouteToSuperwall(
    String uid, {
    bool Function(String key)? readCached,
    ValueListenable<String?>? identity,
  }) {
    if (uid.isEmpty) return false;
    if (debugOverrideActive) return true;
    final settled = identity ?? AnalyticsManager.settledIdentity;
    if (settled.value != uid) return true;
    try {
      if ((readCached ?? _readCached)(enabledFlag)) return true;
    } catch (_) {
      return true;
    }
    return _confirmedOffUid != uid;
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

  /// `$feature_flag_called` for [enabledFlag], once per identity: this reader was routed to Superwall.
  static bool recordExposure({bool Function(String key, String variant)? record}) =>
      (record ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, superwall);
}
