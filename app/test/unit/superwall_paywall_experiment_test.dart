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

  test('an enrolled account gets its hashed arm', () async {
    final identity = ValueNotifier<String?>('uid-a');
    final arm = await SuperwallPaywallExperiment.arm('uid-a', readFresh: (_) async => true, identity: identity);
    expect(arm, SuperwallPaywallExperiment.armFor('uid-a'));
  });

  test('a rule that says no, a failed read or another identity enrolls nobody', () async {
    final identity = ValueNotifier<String?>('uid-a');
    expect(await SuperwallPaywallExperiment.arm('uid-a', readFresh: (_) async => false, identity: identity), isNull);
    expect(
      await SuperwallPaywallExperiment.arm('uid-a',
          readFresh: (_) async => throw StateError('offline'), identity: identity),
      isNull,
    );
    // The identity moved to another account while the read ran.
    expect(
      await SuperwallPaywallExperiment.arm('uid-a', readFresh: (_) async {
        identity.value = 'uid-b';
        return true;
      }, identity: identity),
      isNull,
    );
  });

  test('the read asks the experiment key', () async {
    final asked = <String>[];
    await SuperwallPaywallExperiment.arm('uid-a', readFresh: (key) async {
      asked.add(key);
      return true;
    }, identity: ValueNotifier<String?>('uid-a'));
    expect(asked, ['onboarding-superwall-paywall']);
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
