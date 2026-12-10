import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/experiments/superwall_paywall_experiment.dart';

// Enrollment in the onboarding Superwall experiment fails closed, and the arm is a stable 50/50
// function of the account id that the backend can reproduce.

bool _eligible({
  bool showSubscriptionUI = true,
  bool paid = false,
  bool trialEligible = true,
  bool buysThroughPlay = false,
  bool playBilledPurchaser = false,
  bool billingProviderUnknown = false,
  bool platformSupported = true,
}) =>
    SuperwallPaywallExperiment.eligible(
      showSubscriptionUI: showSubscriptionUI,
      paid: paid,
      trialEligible: trialEligible,
      buysThroughPlay: buysThroughPlay,
      playBilledPurchaser: playBilledPurchaser,
      billingProviderUnknown: billingProviderUnknown,
      platformSupported: platformSupported,
    );

void main() {
  test('the arm is stable per account and splits about 50/50', () {
    expect(SuperwallPaywallExperiment.armFor('uid-1'), SuperwallPaywallExperiment.armFor('uid-1'));
    var superwall = 0;
    for (var i = 0; i < 10000; i++) {
      if (SuperwallPaywallExperiment.armFor('user-$i') == SuperwallPaywallExperiment.superwall) superwall++;
    }
    expect(superwall, inInclusiveRange(4800, 5200));
  });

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

  test('an account the cached flag enrolls gets its hashed arm after one fresh read', () async {
    final identity = ValueNotifier<String?>('uid-a');
    final asked = <String>[];
    final arm = await SuperwallPaywallExperiment.arm('uid-a', readCached: (key) {
      asked.add('cached:$key');
      return true;
    }, readFresh: (key) async {
      asked.add('fresh:$key');
      return true;
    }, identity: identity);
    expect(arm, SuperwallPaywallExperiment.armFor('uid-a'));
    expect(asked, ['cached:onboarding-superwall-paywall', 'fresh:onboarding-superwall-paywall']);
  });

  test('an account the cache leaves out gets today\'s paywall at once, with no request', () async {
    var fresh = 0;
    final arm = await SuperwallPaywallExperiment.arm('uid-a',
        readCached: (_) => false,
        readFresh: (_) async {
          fresh++;
          return true;
        },
        identity: ValueNotifier<String?>('uid-a'));
    expect(arm, isNull);
    expect(fresh, 0, reason: 'unenrolled readers must not wait on /v1/flags');
  });

  test('an identity that has not settled on the account is not waited for', () async {
    var asked = 0;
    final arm = await SuperwallPaywallExperiment.arm('uid-a', readCached: (_) {
      asked++;
      return true;
    }, readFresh: (_) async {
      asked++;
      return true;
    }, identity: ValueNotifier<String?>(null));
    expect(arm, isNull);
    expect(asked, 0);
  });

  test('a rule turned off since the cache filled, a failed or slow read, or another identity enrolls nobody', () async {
    final identity = ValueNotifier<String?>('uid-a');
    Future<String?> arm(Future<bool> Function(String key) readFresh) =>
        SuperwallPaywallExperiment.arm('uid-a', readCached: (_) => true, readFresh: readFresh, identity: identity);
    expect(await arm((_) async => false), isNull);
    expect(await arm((_) async => throw StateError('offline')), isNull);
    expect(
        await arm((_) async {
          identity.value = 'uid-b';
          return true;
        }),
        isNull);
  });

  test('the fresh read is capped at the read timeout', () {
    fakeAsync((async) {
      String? result = 'unset';
      SuperwallPaywallExperiment.arm('uid-a',
              readCached: (_) => true,
              readFresh: (_) => Completer<bool>().future,
              identity: ValueNotifier<String?>('uid-a'))
          .then((value) => result = value);
      async.elapse(SuperwallPaywallExperiment.readTimeout - const Duration(milliseconds: 1));
      expect(result, 'unset');
      async.elapse(const Duration(milliseconds: 2));
      expect(result, isNull);
    });
  });

  test('warming fills the cache once per account, after its identity settles', () async {
    SuperwallPaywallExperiment.resetWarmForTesting();
    final identity = ValueNotifier<String?>(null);
    var reloads = 0;
    Future<void> reload() async => reloads++;
    SuperwallPaywallExperiment.warm('uid-a', reload: reload, identity: identity);
    expect(reloads, 0, reason: 'a read under the anonymous id would answer for someone else');
    identity.value = 'uid-a';
    await Future<void>.delayed(Duration.zero);
    expect(reloads, 1);
    SuperwallPaywallExperiment.warm('uid-a', reload: reload, identity: identity);
    identity.value = 'uid-b';
    identity.value = 'uid-a';
    await Future<void>.delayed(Duration.zero);
    expect(reloads, 1);
    SuperwallPaywallExperiment.resetWarmForTesting();
  });

  test('exposure is recorded under the experiment key with the arm', () {
    final recorded = <String>[];
    SuperwallPaywallExperiment.recordExposure('superwall', record: (key, variant) {
      recorded.add('$key=$variant');
      return true;
    });
    expect(recorded, ['onboarding-superwall-paywall=superwall']);
  });
}
