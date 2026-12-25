import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/services/experiments/onboarding_paywall_hard_position.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Where first-run onboarding offers the trial paywall (Test 3,
/// `product/experiments/onboarding-trial-paywall-after-connect.md`): right after sign-up and consent
/// (shipped), when the reader leaves the Connect step (paired or not), or both: at sign-up and again
/// after Connect for a reader who did not start a trial there.
///
/// The server enrolls and splits the account (`backend/utils/onboarding_paywall_tests.py`): its Omi flag
/// rule [enabledFlag] says who is in, a hash of the account id says which arm, and the arm is stored
/// with the account, so a second phone or a reinstall gets the same one. No rule, an inactive rule, an
/// account the rule leaves out, a failed or slow read all leave the run out: the shipped order, nothing
/// stored, no exposure.
///
/// The lookup never sits on the path to the first step. [lookUp] runs while the reader is on the
/// consent screen and hands the arm to `SignupOffers.assign`; [close] ends that window when the
/// reader agrees, so an answer that arrives later moves nothing.
abstract final class OnboardingTrialPaywallPlacement {
  /// Omi flag store key, read by the server. Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'onboarding-trial-paywall-after-connect';

  /// The three arms, as stored for the run and as sent to analytics.
  static const atSignup = 'signup';
  static const afterConnect = 'after_connect';
  static const both = 'both';
  static const arms = {atSignup, afterConnect, both};

  /// Debug builds only: `--dart-define=OMI_ONBOARDING_TRIAL_PAYWALL_PLACEMENT=after_connect|both`
  /// puts every run in that arm without asking the server.
  static const _debugOverride = String.fromEnvironment('OMI_ONBOARDING_TRIAL_PAYWALL_PLACEMENT');

  static String? get debugOverride => kDebugMode && arms.contains(_debugOverride) ? _debugOverride : null;

  static Object? _window;

  static Future<OnboardingPaywallArms?> _readServer() => OnboardingPaywallTests.read(assign: true);

  /// Asks the server, off the critical path, which arm [uid] is in, and hands it to [assign] when it
  /// has one. The same read answers the hard/soft, start/end test
  /// (`OnboardingPaywallHardPosition`): a run it enrolls goes to [assignPlan] instead, and the server
  /// sends no placement arm with it. Returns the window to [close]; an answer that arrives after it
  /// closed, or after a newer lookup replaced it, assigns nothing. [readArm] and [readArms] are
  /// injectable for tests.
  static Object? lookUp(
    String uid, {
    required Future<void> Function(String uid, String arm) assign,
    Future<void> Function(String uid, OnboardingPaywallPlan plan)? assignPlan,
    Future<String?> Function()? readArm,
    Future<OnboardingPaywallArms?> Function()? readArms,
  }) {
    if (uid.isEmpty) return null;
    final window = _window = Object();
    final planOverride = OnboardingPaywallHardPosition.debugOverride;
    if (planOverride != null && assignPlan != null) {
      unawaited(assignPlan(uid, planOverride));
      return window;
    }
    final override = debugOverride;
    if (override != null) {
      unawaited(assign(uid, override));
      return window;
    }
    final read =
        readArms ?? (readArm == null ? _readServer : () async => OnboardingPaywallArms(placement: await readArm()));
    unawaited(_enroll(uid, window, read, assign, assignPlan));
    return window;
  }

  /// Ends the enrollment [window]: the reader agreed, or left the consent screen. An answer still in
  /// flight is dropped. A window that was already replaced by a newer lookup is left alone.
  static void close(Object? window) {
    if (window == null || !identical(_window, window)) return;
    _window = null;
  }

  static Future<void> _enroll(
    String uid,
    Object window,
    Future<OnboardingPaywallArms?> Function() readArms,
    Future<void> Function(String uid, String arm) assign,
    Future<void> Function(String uid, OnboardingPaywallPlan plan)? assignPlan,
  ) async {
    OnboardingPaywallArms? answer;
    try {
      answer = await readArms();
    } catch (_) {
      return;
    }
    if (answer == null || !identical(_window, window)) return;
    final plan = answer.hardPosition;
    if (plan != null && assignPlan != null) return assignPlan(uid, plan);
    final arm = answer.placement;
    if (arm == null || !arms.contains(arm)) return;
    await assign(uid, arm);
  }

  /// Whether the server still has [uid] in [arm] (the rule is active and the stored arm is the same),
  /// asked before an offer that was deferred past Connect: true or false as the server answered, null
  /// when it could not be read.
  static Future<bool?> readStillIn(String arm, {Future<String?> Function()? readArm}) async {
    if (debugOverride != null) return debugOverride == arm;
    try {
      if (readArm != null) return await readArm() == arm;
      final answer = await OnboardingPaywallTests.read(assign: false);
      return answer == null ? null : answer.placement == arm;
    } catch (_) {
      return null;
    }
  }

  /// [readStillIn] for an offer the reader already had once (the `both` arm's second paywall):
  /// switching the rule off stops it on the next one, and it is never shown on a guess.
  static Future<bool> stillIn(String arm, {Future<String?> Function()? readArm}) async =>
      await readStillIn(arm, readArm: readArm) == true;

  static final Set<String> _exposed = {};
  static ValueListenable<String?>? _exposureIdentity;
  static VoidCallback? _exposureWatcher;

  /// Records the arm of an enrolled run: `$feature_flag_called` with [exposureVariant] as the response, once
  /// per account and arm, and `$feature/onboarding-trial-paywall-after-connect` on the session's
  /// later events. An exposure that happens before the analytics identity has settled on [uid]
  /// waits for it and keeps the time it happened ([at]); it is dropped when another identity
  /// settles instead, or when another account's exposure replaces it.
  static void recordExposure(
    String uid,
    String placement, {
    DateTime? at,
    ValueListenable<String?>? identity,
    bool Function(String key, String variant, DateTime occurredAt)? record,
  }) {
    if (uid.isEmpty || _exposed.contains('$uid:$placement')) return;
    _dropPendingExposure();
    final settled = identity ?? AnalyticsManager.settledIdentity;
    final occurredAt = at ?? clock.now();
    final send = record ??
        (key, variant, occurredAt) =>
            AnalyticsManager().recordFeatureFlagExposure(key, variant, occurredAt: occurredAt);
    void deliver() {
      final current = settled.value;
      if (current == null) return;
      _dropPendingExposure();
      if (current != uid) return;
      if (send(enabledFlag, exposureVariant(placement), occurredAt)) _exposed.add('$uid:$placement');
    }

    _exposureIdentity = settled;
    _exposureWatcher = deliver;
    settled.addListener(deliver);
    deliver();
  }

  /// The arm as PostHog's experiment sees it: the sign-up order is its `control`.
  static String exposureVariant(String placement) => placement == atSignup ? 'control' : placement;

  static void _dropPendingExposure() {
    final watcher = _exposureWatcher;
    if (watcher != null) _exposureIdentity?.removeListener(watcher);
    _exposureIdentity = null;
    _exposureWatcher = null;
  }

  @visibleForTesting
  static void resetForTesting() {
    _window = null;
    _dropPendingExposure();
    _exposed.clear();
  }
}
