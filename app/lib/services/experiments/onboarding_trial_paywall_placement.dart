import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// Where first-run onboarding offers the trial paywall and its 30-day downsell: right after
/// sign-up and consent (shipped), or after the Connect step, whether an Omi was paired or not.
///
/// Lifecycle: experiment; default off. The Omi flag [enabledFlag] enrolls an account; the phone
/// splits enrolled accounts in two by a stable hash of the account id ([armFor]). Only a fresh
/// `true` from an active rule enrolls: no rule, an inactive rule, an account the rule leaves out,
/// a failed or slow read all leave the account out, in the sign-up order, with no exposure.
///
/// The lookup never sits on the path to the first step. [lookUp] runs while the reader is on the
/// consent screen and hands the arm to `SignupOffers.assign`, which keeps it for the run; the
/// transition into the steps only reads what is stored (`SignupOffers.offeredAfterConnect`).
abstract final class OnboardingTrialPaywallPlacement {
  /// Omi flag store key. Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'onboarding-trial-paywall-after-connect';

  /// The two arms, as stored for the run and as sent to analytics.
  static const atSignup = 'signup';
  static const afterConnect = 'after_connect';

  /// Debug builds only: `--dart-define=OMI_ONBOARDING_TRIAL_PAYWALL_AFTER_CONNECT=1` puts every
  /// run in the after-Connect arm.
  static const _debugOverride = String.fromEnvironment('OMI_ONBOARDING_TRIAL_PAYWALL_AFTER_CONNECT');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  static String _lookupUid = '';
  static ValueListenable<String?>? _watched;
  static VoidCallback? _watcher;

  /// True only after a successful reload for the signed-in identity that answers enabled; a failed
  /// reload is false, never the answer kept from an earlier one.
  static Future<bool> _readFresh(String key) =>
      AnalyticsManager().refreshBooleanFeatureFlag(key, requireSuccessfulReload: true);

  /// The arm of an enrolled account: half after the Connect step, half at sign-up (the measured
  /// control). A pure function of the account id, independent of the rule's own rollout hash.
  static String armFor(String uid) =>
      sha256.convert(utf8.encode('$enabledFlag:arm:$uid')).bytes.first.isEven ? afterConnect : atSignup;

  /// Asks, off the critical path, whether an active rule enrolls [uid], and hands the arm to
  /// [assign] when it does. Waits for the analytics identity to settle on [uid] first, and drops
  /// the answer when the identity or the looked-up account changed while the read was running.
  /// [identity] and [readFresh] are injectable for tests.
  static void lookUp(
    String uid, {
    required Future<void> Function(String uid, String arm) assign,
    ValueListenable<String?>? identity,
    Future<bool> Function(String key)? readFresh,
  }) {
    _stopWatching();
    _lookupUid = uid;
    if (uid.isEmpty) return;
    if (debugOverrideActive) {
      unawaited(assign(uid, afterConnect));
      return;
    }
    final settled = identity ?? AnalyticsManager.settledIdentity;
    var asked = false;
    void ask() {
      if (asked || _lookupUid != uid || settled.value != uid) return;
      asked = true;
      _stopWatching();
      unawaited(_enroll(uid, settled, readFresh ?? _readFresh, assign));
    }

    _watched = settled;
    _watcher = ask;
    settled.addListener(ask);
    ask();
  }

  static Future<void> _enroll(
    String uid,
    ValueListenable<String?> settled,
    Future<bool> Function(String key) readFresh,
    Future<void> Function(String uid, String arm) assign,
  ) async {
    bool enrolled;
    try {
      enrolled = await readFresh(enabledFlag);
    } catch (_) {
      return;
    }
    // One identity fence: this account was the settled identity before the read and still is.
    if (!enrolled || _lookupUid != uid || settled.value != uid) return;
    await assign(uid, armFor(uid));
  }

  static void _stopWatching() {
    final watcher = _watcher;
    if (watcher != null) _watched?.removeListener(watcher);
    _watched = null;
    _watcher = null;
  }

  /// Records the arm of an enrolled run (`$feature_flag_called`, once per identity and arm, with
  /// the arm as the response) and tags the session's later events with
  /// `$feature/onboarding-trial-paywall-after-connect`.
  static bool recordExposure(String placement, {bool Function(String key, String variant)? record}) =>
      (record ?? AnalyticsManager().recordFeatureFlagExposure)(enabledFlag, placement);
}
