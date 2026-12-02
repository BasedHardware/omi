import 'dart:async';
import 'dart:convert';

import 'package:clock/clock.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

/// Where first-run onboarding offers the trial paywall and its 30-day downsell: right after
/// sign-up and consent (shipped), or after the Connect step, whether an Omi was paired or not.
///
/// Lifecycle: experiment, dormant. Two things must both be true to enroll an account: this build
/// has [enrollmentBuilt], and a fresh answer from the active Omi flag rule [enabledFlag] says yes.
/// The phone then splits enrolled accounts in two by a stable hash of the account id ([armFor]).
/// No rule, an inactive rule, an account the rule leaves out, a failed or slow read all leave the
/// account out: the shipped order, nothing stored, no exposure.
///
/// The lookup never sits on the path to the first step. [lookUp] runs while the reader is on the
/// consent screen and hands the arm to `SignupOffers.assign`; [close] ends that window when the
/// reader agrees, so an answer that arrives later moves nothing.
abstract final class OnboardingTrialPaywallPlacement {
  /// Omi flag store key. Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'onboarding-trial-paywall-after-connect';

  /// The two arms, as stored for the run and as sent to analytics.
  static const atSignup = 'signup';
  static const afterConnect = 'after_connect';

  /// Build-time gate, off. While it is false the rule alone cannot enroll anyone: the lookup does
  /// not run, nothing is stored and onboarding is the shipped sequence.
  ///
  /// Not ready to enable. Turn it on only in the change that lands the blocking preconditions in
  /// `product/experiments/onboarding-trial-paywall-after-connect.md`:
  ///  - the first order and the offer history are kept per account, across devices and reinstalls;
  ///  - outcomes come from the payment provider (trial start, length, cancellation);
  ///  - eligibility is read again before each deferred offer, the 30-day downsell included;
  ///  - the backend rejects ineligible trial requests before reactivation and keeps one
  ///    completable trial checkout per account (`backend/routers/payment.py`).
  static const enrollmentBuilt = false;

  /// Tests only: stands in for [enrollmentBuilt]. Ignored outside debug builds.
  @visibleForTesting
  static bool enrollmentForTesting = false;

  /// Debug builds only: `--dart-define=OMI_ONBOARDING_TRIAL_PAYWALL_AFTER_CONNECT=1` puts every
  /// run in the after-Connect arm.
  static const _debugOverride = String.fromEnvironment('OMI_ONBOARDING_TRIAL_PAYWALL_AFTER_CONNECT');

  static bool get debugOverrideActive => kDebugMode && _debugOverride == '1';

  /// Whether this build can enroll anyone at all.
  static bool get enrollmentEnabled =>
      enrollmentBuilt || (kDebugMode && (enrollmentForTesting || _debugOverride == '1'));

  static Object? _window;
  static ValueListenable<String?>? _watched;
  static VoidCallback? _watcher;

  /// True only after a successful reload for the signed-in identity that answers enabled; a failed
  /// reload is false, never the answer kept from an earlier one. The same read
  /// `SyncBacklogFleetGate` makes: the app has no shared sign-in flag fetch to take a receipt from.
  static Future<bool> _readFresh(String key) =>
      AnalyticsManager().refreshBooleanFeatureFlag(key, requireSuccessfulReload: true);

  /// The arm of an enrolled account: half after the Connect step, half at sign-up (the measured
  /// control). A pure function of the account id, independent of the rule's own rollout hash.
  static String armFor(String uid) =>
      sha256.convert(utf8.encode('$enabledFlag:arm:$uid')).bytes.first.isEven ? afterConnect : atSignup;

  /// Asks, off the critical path, whether an active rule enrolls [uid], and hands the arm to
  /// [assign] when it does. Does nothing, and returns null, unless [enrollmentEnabled]. Waits for
  /// the analytics identity to settle on [uid] first, and drops the answer when the identity
  /// changed, or the window was [close]d or replaced, while the read was running. Returns the
  /// window to [close]. [identity] and [readFresh] are injectable for tests.
  static Object? lookUp(
    String uid, {
    required Future<void> Function(String uid, String arm) assign,
    ValueListenable<String?>? identity,
    Future<bool> Function(String key)? readFresh,
  }) {
    if (!enrollmentEnabled || uid.isEmpty) return null;
    _stopWatching();
    final window = _window = Object();
    if (debugOverrideActive) {
      unawaited(assign(uid, afterConnect));
      return window;
    }
    final settled = identity ?? AnalyticsManager.settledIdentity;
    var asked = false;
    void ask() {
      if (asked || !identical(_window, window) || settled.value != uid) return;
      asked = true;
      _stopWatching();
      unawaited(_enroll(uid, window, settled, readFresh ?? _readFresh, assign));
    }

    _watched = settled;
    _watcher = ask;
    settled.addListener(ask);
    ask();
    return window;
  }

  /// Ends the enrollment [window]: the reader agreed, or left the consent screen. A lookup still
  /// waiting for the identity stops listening, and an answer still in flight is dropped. A window
  /// that was already replaced by a newer lookup is left alone.
  static void close(Object? window) {
    if (window == null || !identical(_window, window)) return;
    _stopWatching();
    _window = null;
  }

  static Future<void> _enroll(
    String uid,
    Object window,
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
    // One fence: the window is still open, and its account is still the settled identity.
    if (!enrolled || !identical(_window, window) || settled.value != uid) return;
    await assign(uid, armFor(uid));
  }

  static void _stopWatching() {
    final watcher = _watcher;
    if (watcher != null) _watched?.removeListener(watcher);
    _watched = null;
    _watcher = null;
  }

  /// Whether a lookup is still listening for the identity to settle.
  @visibleForTesting
  static bool get watchingForTesting => _watcher != null;

  static final Set<String> _exposed = {};
  static ValueListenable<String?>? _exposureIdentity;
  static VoidCallback? _exposureWatcher;

  /// Records the arm of an enrolled run: `$feature_flag_called` with the arm as the response, once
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
      if (send(enabledFlag, placement, occurredAt)) _exposed.add('$uid:$placement');
    }

    _exposureIdentity = settled;
    _exposureWatcher = deliver;
    settled.addListener(deliver);
    deliver();
  }

  static void _dropPendingExposure() {
    final watcher = _exposureWatcher;
    if (watcher != null) _exposureIdentity?.removeListener(watcher);
    _exposureIdentity = null;
    _exposureWatcher = null;
  }

  @visibleForTesting
  static void resetForTesting() {
    _stopWatching();
    _window = null;
    _dropPendingExposure();
    _exposed.clear();
    enrollmentForTesting = false;
  }
}
