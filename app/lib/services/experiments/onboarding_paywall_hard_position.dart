import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

enum OnboardingPaywallPosition {
  start('start'),
  afterConnect('after_connect'),
  end('end');

  const OnboardingPaywallPosition(this.wire);
  final String wire;
}

/// What the server told this phone to do with the onboarding trial paywall in the hard/soft,
/// start/end test (`product/experiments/onboarding-paywall-hard-position.md`). The phone acts on
/// [position] and [dismissible] alone; [arm] is only a name for analytics, so the server can add an
/// arm from its rule payload without an app build.
@immutable
class OnboardingPaywallPlan {
  const OnboardingPaywallPlan({required this.arm, required this.position, required this.dismissible});

  final String arm;

  final OnboardingPaywallPosition position;

  /// False is the hard paywall: no close control and no back, while the server keeps saying so.
  final bool dismissible;

  /// Null unless the server sent all three fields in a form this build understands.
  static OnboardingPaywallPlan? fromWire({String? arm, String? position, bool? dismissible}) {
    if (arm == null || arm.isEmpty || arm.contains('|') || dismissible == null) return null;
    final parsed = OnboardingPaywallPosition.values.where((value) => value.wire == position).firstOrNull;
    if (parsed == null) return null;
    return OnboardingPaywallPlan(arm: arm, position: parsed, dismissible: dismissible);
  }

  /// Kept with the onboarding run (`SignupOffers`), so a relaunch never moves the reader.
  String encode() => '$arm|${position.wire}|${dismissible ? 'soft' : 'hard'}';

  static OnboardingPaywallPlan? decode(String stored) {
    final parts = stored.split('|');
    if (parts.length != 3 || (parts[2] != 'soft' && parts[2] != 'hard')) return null;
    return fromWire(arm: parts[0], position: parts[1], dismissible: parts[2] == 'soft');
  }

  @override
  bool operator ==(Object other) =>
      other is OnboardingPaywallPlan &&
      other.arm == arm &&
      other.position == position &&
      other.dismissible == dismissible;

  @override
  int get hashCode => Object.hash(arm, position, dismissible);
}

/// The hard/soft, start/end test. The server enrolls, splits and stores the account
/// (`backend/utils/onboarding_paywall_tests.py`, arms and weights from the rule payload); the phone
/// keeps the answer for the run, records the exposure and shows the paywall where and how it says.
abstract final class OnboardingPaywallHardPosition {
  /// Omi flag store key, read by the server. Registered in `config/feature-flags.yaml`.
  static const enabledFlag = 'onboarding-paywall-hard-position';

  /// The shipped flow; PostHog compares every arm against `control`.
  static const control = 'soft_start';

  static const _builtIn = {
    control: OnboardingPaywallPlan(arm: control, position: OnboardingPaywallPosition.start, dismissible: true),
    'hard_start':
        OnboardingPaywallPlan(arm: 'hard_start', position: OnboardingPaywallPosition.start, dismissible: false),
    'hard_after_connect': OnboardingPaywallPlan(
        arm: 'hard_after_connect', position: OnboardingPaywallPosition.afterConnect, dismissible: false),
    'soft_end': OnboardingPaywallPlan(arm: 'soft_end', position: OnboardingPaywallPosition.end, dismissible: true),
    'hard_end': OnboardingPaywallPlan(arm: 'hard_end', position: OnboardingPaywallPosition.end, dismissible: false),
  };

  /// Debug builds only: `--dart-define=OMI_ONBOARDING_PAYWALL_HARD_POSITION=hard_end` (or
  /// `soft_start`, `hard_start`, `hard_after_connect`, `soft_end`) puts every run in that arm without asking the server.
  static const _debugOverride = String.fromEnvironment('OMI_ONBOARDING_PAYWALL_HARD_POSITION');

  static OnboardingPaywallPlan? get debugOverride => kDebugMode ? _builtIn[_debugOverride] : null;

  /// The arm as PostHog's experiment sees it.
  static String exposureVariant(String arm) => arm == control ? 'control' : arm;

  static final Set<String> _exposed = {};
  static ValueListenable<String?>? _exposureIdentity;
  static VoidCallback? _exposureWatcher;

  /// `$feature_flag_called` for an enrolled run entering the steps, once per account and arm, the
  /// same moment in every arm. Before the analytics identity has settled on [uid] it waits for it
  /// and keeps the time of entry; it is dropped when another identity settles instead.
  static void recordExposure(
    String uid,
    String arm, {
    DateTime? at,
    ValueListenable<String?>? identity,
    bool Function(String key, String variant, DateTime occurredAt)? record,
  }) {
    if (uid.isEmpty || _exposed.contains('$uid:$arm')) return;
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
      if (send(enabledFlag, exposureVariant(arm), occurredAt)) _exposed.add('$uid:$arm');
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

  /// One server read: true when it says [arm] is still this account's arm and still hard, false
  /// when it says anything else (the rule is off, the arm was dropped or made soft), null when it
  /// could not be read in time.
  static Future<bool?> readHard(String arm, {Duration timeout = const Duration(seconds: 4)}) async {
    final override = debugOverride;
    if (override != null) return override.arm == arm && !override.dismissible;
    try {
      final arms = await OnboardingPaywallTests.read(assign: false).timeout(timeout);
      if (arms == null) return null;
      final plan = arms.hardPosition;
      return plan != null && plan.arm == arm && !plan.dismissible;
    } catch (_) {
      return null;
    }
  }

  @visibleForTesting
  static void resetForTesting() {
    _dropPendingExposure();
    _exposed.clear();
  }
}

/// Whether a hard paywall may still hold its reader, kept current while the paywall is open.
///
/// A hold starts only on a server read that says hard ([open]); nobody is held on a guess. While
/// open it asks again every [every] and when the app comes back to the foreground. The reader is
/// released the moment a read says the account is no longer in a hard arm (the rule switched off is
/// the kill switch), and after [maxFailures] reads in a row that could not be answered. A later read
/// that says hard holds again.
class PaywallHold with WidgetsBindingObserver {
  PaywallHold._(this._read, this.every, this.retry, this.maxFailures);

  static const defaultEvery = Duration(seconds: 20);
  static const defaultRetry = Duration(seconds: 5);

  final Future<bool?> Function() _read;
  final Duration every;
  final Duration retry;
  final int maxFailures;

  final ValueNotifier<bool> _held = ValueNotifier<bool>(true);

  /// True while the paywall has no way out but a purchase or a restore.
  ValueListenable<bool> get held => _held;

  Timer? _timer;
  int _failures = 0;
  bool _reading = false;
  bool _disposed = false;

  /// Null unless [read] answers true now: a reader the server cannot confirm gets the soft paywall.
  static Future<PaywallHold?> open(
    Future<bool?> Function() read, {
    Duration every = defaultEvery,
    Duration retry = defaultRetry,
    int maxFailures = 2,
    bool observeLifecycle = true,
  }) async {
    bool? first;
    try {
      first = await read();
    } catch (_) {
      first = null;
    }
    if (first != true) return null;
    final hold = PaywallHold._(read, every, retry, maxFailures);
    if (observeLifecycle) WidgetsBinding.instance.addObserver(hold);
    hold._schedule(every);
    return hold;
  }

  void _schedule(Duration after) {
    _timer?.cancel();
    if (_disposed) return;
    _timer = Timer(after, check);
  }

  /// Asks once now. Also the timer's and the foreground return's entry.
  Future<void> check() async {
    if (_disposed || _reading) return;
    _reading = true;
    bool? answer;
    try {
      answer = await _read();
    } catch (_) {
      answer = null;
    }
    _reading = false;
    if (_disposed) return;
    if (answer == null) {
      _failures++;
      if (_failures >= maxFailures) _held.value = false;
      _schedule(_held.value ? retry : every);
      return;
    }
    _failures = 0;
    _held.value = answer;
    _schedule(every);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) unawaited(check());
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _timer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
  }
}
