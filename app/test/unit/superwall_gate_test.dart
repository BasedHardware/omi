import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

// The one switch for Superwall fails closed, never makes an account it leaves out wait, and lets a
// rule turned off reach a running app within the freshness window plus one capped read.

bool _eligible({
  bool showSubscriptionUI = true,
  bool paid = false,
  bool trialEligible = true,
  bool buysThroughPlay = false,
  bool playBilledPurchaser = false,
  bool billingProviderUnknown = false,
  bool platformSupported = true,
}) =>
    SuperwallGate.eligible(
      showSubscriptionUI: showSubscriptionUI,
      paid: paid,
      trialEligible: trialEligible,
      buysThroughPlay: buysThroughPlay,
      playBilledPurchaser: playBilledPurchaser,
      billingProviderUnknown: billingProviderUnknown,
      platformSupported: platformSupported,
    );

class _Clock implements Stopwatch {
  Duration now = Duration.zero;

  @override
  Duration get elapsed => now;

  @override
  void start() {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  setUp(SuperwallGate.resetForTesting);

  test('only a free, trial-eligible Stripe buyer on a supported platform is eligible', () {
    expect(_eligible(), isTrue);
    expect(_eligible(showSubscriptionUI: false), isFalse, reason: 'App Review builds hide subscription UI');
    expect(_eligible(paid: true), isFalse);
    expect(_eligible(trialEligible: false), isFalse, reason: 'a former subscriber gets no trial');
    expect(_eligible(buysThroughPlay: true), isFalse, reason: 'a build that sells through Google Play');
    expect(_eligible(playBilledPurchaser: true), isFalse, reason: 'Play-billed Android keeps today\'s paywall');
    expect(_eligible(billingProviderUnknown: true), isFalse);
    expect(_eligible(platformSupported: false), isFalse, reason: 'no Superwall key for this platform');
  });

  test('an account the cached flag enrolls is enrolled after one fresh read of the one key', () async {
    final asked = <String>[];
    final on = await SuperwallGate.enrolled('uid-a', readCached: (key) {
      asked.add('cached:$key');
      return true;
    }, readFresh: (key) async {
      asked.add('fresh:$key');
      return true;
    }, identity: ValueNotifier<String?>('uid-a'));
    expect(on, isTrue);
    expect(asked, ['cached:superwall-paywalls', 'fresh:superwall-paywalls']);
  });

  test('an account the cache leaves out gets today\'s paywall at once, with no request', () async {
    var fresh = 0;
    final on = await SuperwallGate.enrolled('uid-a',
        readCached: (_) => false,
        readFresh: (_) async {
          fresh++;
          return true;
        },
        identity: ValueNotifier<String?>('uid-a'));
    expect(on, isFalse);
    expect(fresh, 0, reason: 'accounts outside the rollout must not wait on /v1/flags');
  });

  test('an identity that has not settled on the account is not waited for', () async {
    var asked = 0;
    final on = await SuperwallGate.enrolled('uid-a', readCached: (_) {
      asked++;
      return true;
    }, readFresh: (_) async {
      asked++;
      return true;
    }, identity: ValueNotifier<String?>(null));
    expect(on, isFalse);
    expect(asked, 0);
    expect(await SuperwallGate.enrolled('', readCached: (_) => true, readFresh: (_) async => true), isFalse);
  });

  test('a rule turned off since the cache filled, a failed read or another identity enrolls nobody', () async {
    final identity = ValueNotifier<String?>('uid-a');
    Future<bool> enrolled(Future<bool> Function(String key) readFresh) =>
        SuperwallGate.enrolled('uid-a', readCached: (_) => true, readFresh: readFresh, identity: identity);
    expect(await enrolled((_) async => false), isFalse);
    expect(await enrolled((_) async => throw StateError('offline')), isFalse);
    expect(
        await enrolled((_) async {
          identity.value = 'uid-b';
          return true;
        }),
        isFalse);
  });

  test('the fresh read is capped at the read timeout', () {
    fakeAsync((async) {
      bool? result;
      SuperwallGate.enrolled('uid-a',
              readCached: (_) => true,
              readFresh: (_) => Completer<bool>().future,
              identity: ValueNotifier<String?>('uid-a'))
          .then((value) => result = value);
      async.elapse(SuperwallGate.readTimeout - const Duration(milliseconds: 1));
      expect(result, isNull);
      async.elapse(const Duration(milliseconds: 2));
      expect(result, isFalse);
    });
  });

  test('an enrolled answer is reused for the freshness window, then read again', () async {
    final identity = ValueNotifier<String?>('uid-a');
    final clock = _Clock();
    var fresh = 0;
    var on = true;
    Future<bool> enrolled() => SuperwallGate.enrolled('uid-a',
        readCached: (_) => true,
        readFresh: (_) async {
          fresh++;
          return on;
        },
        identity: identity,
        stopwatch: () => clock);

    expect(await enrolled(), isTrue);
    expect(fresh, 1);
    clock.now = SuperwallGate.freshFor - const Duration(seconds: 1);
    expect(await enrolled(), isTrue);
    expect(fresh, 1, reason: 'a paywall open inside the window costs no request');

    // The rule is set inactive; the cache still says on.
    on = false;
    clock.now = SuperwallGate.freshFor;
    expect(await enrolled(), isFalse, reason: 'the first open past the window reads and gets today\'s paywall');
    expect(fresh, 2);
    expect(await enrolled(), isFalse, reason: 'a refused account is never trusted from an old answer');
    expect(fresh, 3);
  });

  test('the window is the worst case a running app needs to notice a rollback', () {
    // Window + the backend's 15 s version check + one capped read stays inside a minute.
    expect(SuperwallGate.freshFor + const Duration(seconds: 15) + SuperwallGate.readTimeout,
        lessThan(const Duration(seconds: 60)));
  });

  test('an answer for one account is never used for another', () async {
    final identity = ValueNotifier<String?>('uid-a');
    var fresh = 0;
    Future<bool> enrolled(String uid) => SuperwallGate.enrolled(uid,
        readCached: (_) => true,
        readFresh: (_) async {
          fresh++;
          return true;
        },
        identity: identity);
    expect(await enrolled('uid-a'), isTrue);
    identity.value = 'uid-b';
    expect(await enrolled('uid-b'), isTrue);
    expect(fresh, 2);
  });

  test('the launch read asks whatever the cache holds and enrolls only on a successful on', () async {
    final identity = ValueNotifier<String?>('uid-a');
    expect(await SuperwallGate.refresh('uid-a', readFresh: (_) async => true, identity: identity), isTrue);
    expect(await SuperwallGate.refresh('uid-a', readFresh: (_) async => false, identity: identity), isFalse);
    expect(await SuperwallGate.refresh('uid-a', readFresh: (_) async => throw StateError('x'), identity: identity),
        isFalse);
    expect(await SuperwallGate.refresh('uid-b', readFresh: (_) async => true, identity: identity), isFalse,
        reason: 'the identity settled on another account');
  });

  test('exposure is recorded under the flag key', () {
    final recorded = <String>[];
    SuperwallGate.recordExposure(record: (key, variant) {
      recorded.add('$key=$variant');
      return true;
    });
    expect(recorded, ['superwall-paywalls=superwall']);
  });

  test('mayRouteToSuperwall fails closed until refresh confirms the rule is off for that account', () async {
    final identity = ValueNotifier<String?>('uid-a');
    var revisions = 0;
    void onRev() => revisions++;
    SuperwallGate.stateRevision.addListener(onRev);
    addTearDown(() => SuperwallGate.stateRevision.removeListener(onRev));

    expect(SuperwallGate.mayRouteToSuperwall('', readCached: (_) => true, identity: identity), isFalse);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a', readCached: (_) => false, identity: identity), isTrue,
        reason: 'launch refresh has not confirmed the rule is off yet');
    expect(SuperwallGate.mayRouteToSuperwall('uid-b', readCached: (_) => false, identity: identity), isTrue,
        reason: 'unsettled identity fails closed');

    // Enrolled refresh keeps mayRouteToSuperwall true.
    expect(await SuperwallGate.refresh('uid-a', readFresh: (_) async => true, identity: identity), isTrue);
    expect(revisions, 1);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a', readCached: (_) => true, identity: identity), isTrue);

    // Confirmed-off refresh lets non-Superwall callers know Superwall will not take over.
    expect(await SuperwallGate.refresh('uid-a', readFresh: (_) async => false, identity: identity), isFalse);
    expect(revisions, 2);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a', readCached: (_) => false, identity: identity), isFalse);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a', readCached: (_) => true, identity: identity), isTrue,
        reason: 'a cached flag flip to true immediately re-engages Superwall');

    // A failed refresh clears the confirmed-off stamp and fails closed again.
    expect(await SuperwallGate.refresh('uid-a', readFresh: (_) async => throw StateError('net'), identity: identity),
        isFalse);
    expect(revisions, 3);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a', readCached: (_) => false, identity: identity), isTrue);
  });

  test('failed AnalyticsManager reload with stale cached true fails closed on refresh and mayRouteToSuperwall',
      () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    AnalyticsManager.resetForTesting();
    addTearDown(AnalyticsManager.resetForTesting);
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    final adapter = _StaleFlagAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('uid-a');
    await pumpEventQueue();

    // Cached value is true (e.g. before a rollback), but reloadFeatureFlags fails: must NOT enroll
    // from stale cache (fail-closed rollback), and mayRouteToSuperwall must stay true.
    adapter.cached = true;
    adapter.reloadSucceeds = false;
    expect(await SuperwallGate.refresh('uid-a'), isFalse);
    expect(await SuperwallGate.enrolled('uid-a'), isFalse);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a'), isTrue);

    // Once reload succeeds and the flag is absent/false (rolled back or platform-excluded),
    // refresh stays false and mayRouteToSuperwall clears to false.
    adapter.cached = false;
    adapter.reloadSucceeds = true;
    expect(await SuperwallGate.refresh('uid-a'), isFalse);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a'), isFalse);

    // A subsequent failed reload while cached is false clears confirmed-off and fails closed again.
    adapter.reloadSucceeds = false;
    expect(await SuperwallGate.refresh('uid-a'), isFalse);
    expect(SuperwallGate.mayRouteToSuperwall('uid-a'), isTrue);
  });
}

class _StaleFlagAdapter
    implements
        AnalyticsAdapter,
        AnalyticsIdentityAdapter,
        AnalyticsFeatureFlagAdapter,
        AnalyticsBooleanFlagAdapter,
        AnalyticsResolvedFlagAdapter {
  bool _initialized = false;
  bool cached = false;
  bool reloadSucceeds = false;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async => _initialized = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async => identity ?? 'anon';

  @override
  bool isBooleanFeatureEnabledCached(String key) => cached;

  @override
  Future<bool> isBooleanFeatureEnabled(String key) async => cached;

  @override
  Future<bool> isFeatureEnabled(String key) async => cached;

  @override
  Future<bool?> resolvedFeatureEnabled(String key) async => cached ? true : null;

  @override
  Future<bool> reloadFeatureFlags() async => reloadSucceeds;

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => null;

  @override
  Future<String?> getFeatureFlagVariant(String key) async => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}
