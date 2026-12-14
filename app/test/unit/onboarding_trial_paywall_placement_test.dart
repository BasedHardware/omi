import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/signup_offers.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';

// Where the trial paywall is offered is decided once per onboarding run, and only the server's answer
// (an active rule, the account's stored arm) can put a run in the experiment: a relaunch, a rule that
// changes mid-run, a failed or slow read never moves a reader from one order to another.

Future<void> _relaunch() async {
  final prefs = await SharedPreferences.getInstance();
  SharedPreferences.setMockInitialValues({for (final key in prefs.getKeys()) key: prefs.get(key)!});
  await SharedPreferencesUtil.init();
}

String _stored(String uid) => SharedPreferencesUtil().getString(SignupOffers.placementKey(uid));

Future<void> _turns([int count = 20]) async {
  for (var i = 0; i < count; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    OnboardingTrialPaywallPlacement.resetForTesting();
  });
  tearDown(() {
    OnboardingTrialPaywallPlacement.resetForTesting();
    OnboardingPaywallTests.debugRead = null;
  });

  group('the run keeps its order', () {
    test('an assigned arm is kept across relaunches, and a later answer does not replace it', () async {
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      await SignupOffers.assign('u2', SignupOffers.atSignup);
      await _relaunch();
      await SignupOffers.assign('u1', SignupOffers.atSignup);
      await SignupOffers.assign('u2', SignupOffers.afterConnect);
      expect(SignupOffers.assignedPlacement('u1'), SignupOffers.afterConnect);
      expect(SignupOffers.assignedPlacement('u2'), SignupOffers.atSignup);
      expect(SignupOffers.assignedPlacement(''), isNull);
    });

    test('a run with no arm stores nothing, and reading its arm writes nothing', () async {
      expect(SignupOffers.assignedPlacement('u1'), isNull);
      expect(SignupOffers.undecided('u1'), isTrue);
      await _relaunch();
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getKeys().where((key) => key.startsWith('onboarding/')), isEmpty);
    });

    test('a reader who already left the sign-up paywall is never assigned', () async {
      await SignupOffers.paywall('u1', () async => false);
      expect(SignupOffers.undecided('u1'), isFalse);
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
    });

    test('the both arm is kept like the others', () async {
      await SignupOffers.assign('u5', SignupOffers.both);
      await _relaunch();
      expect(SignupOffers.assignedPlacement('u5'), SignupOffers.both);
    });

    test('only the three arms can be assigned', () async {
      await SignupOffers.assign('u1', 'unassigned');
      await SignupOffers.assign('u1', 'something-else');
      await SignupOffers.assign('', SignupOffers.afterConnect);
      expect(SignupOffers.undecided('u1'), isTrue);
      expect(SignupOffers.assignedPlacement(''), isNull);
    });

    test('each account has its own order, and completing onboarding clears it', () async {
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      await SignupOffers.assign('u2', SignupOffers.atSignup);
      await SignupOffers.claimUpsellPresentation('u1');
      SignupOffers.clear('u1');
      expect(_stored('u1'), isEmpty);
      expect(await SignupOffers.claimUpsellPresentation('u1'), isTrue);
      expect(_stored('u2'), SignupOffers.atSignup);
    });

    test('completing onboarding clears the arm, the receipts and the second paywall', () async {
      await SignupOffers.assign('u1', SignupOffers.both);
      await SignupOffers.claimUpsellPresentation('u1');
      await SignupOffers.paywall('u1', () async => false);
      await SignupOffers.upsell('u1', () async => false);
      await SignupOffers.claimSecondPaywallPresentation('u1');

      SignupOffers.clear('u1');

      final prefs = SharedPreferencesUtil();
      expect(_stored('u1'), isEmpty);
      expect(prefs.getBool(SignupOffers.upsellPresentedKey('u1')), isFalse);
      expect(prefs.getString(SignupOffers.paywallKey('u1')), isEmpty);
      expect(prefs.getBool(SignupOffers.upsellKey('u1')), isFalse);
      expect(prefs.getString(SignupOffers.secondPaywallKey('u1')), isEmpty);
    });
  });

  group('a presentation is stored where it is counted', () {
    test('the first claim counts and is on disk before it returns; the same offer coming back does not', () async {
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      expect(await SignupOffers.claimPaywallPresentation('u1', SignupOffers.afterConnect), isTrue);
      await _relaunch();
      expect(SharedPreferencesUtil().getString(SignupOffers.paywallKey('u1')), 'presented');
      expect(await SignupOffers.claimPaywallPresentation('u1', SignupOffers.afterConnect), isFalse);
      expect(SignupOffers.settled('u1'), isFalse);
      // Still unanswered: it opens again.
      var opened = 0;
      expect(
          await SignupOffers.paywall('u1', () async {
            opened++;
            return false;
          }),
          isFalse);
      expect(opened, 1);
      // Answered: there is nothing left to present, and a claim does not undo the answer.
      expect(await SignupOffers.claimPaywallPresentation('u1', SignupOffers.afterConnect), isNull);
      expect(SharedPreferencesUtil().getString(SignupOffers.paywallKey('u1')), 'closed');
      await SignupOffers.paywall('u1', () async => fail('offered twice'));
    });

    test('the arm is written with the presentation, so a stored presentation always has its arm', () async {
      expect(await SignupOffers.claimPaywallPresentation('u1', SignupOffers.afterConnect), isTrue);
      await _relaunch();
      expect(SignupOffers.assignedPlacement('u1'), SignupOffers.afterConnect);
      expect(await SignupOffers.claimPaywallPresentation('', SignupOffers.afterConnect), isNull);
    });

    test('the downsell: counted once, then the same sheet', () async {
      expect(await SignupOffers.claimUpsellPresentation('u1'), isTrue);
      await _relaunch();
      expect(await SignupOffers.claimUpsellPresentation('u1'), isFalse);
      expect(await SignupOffers.claimUpsellPresentation(''), isNull);
    });

    test('nothing is left to offer after a purchase, or after the paywall and the downsell were both left', () async {
      await SignupOffers.paywall('u1', () async => true);
      expect(SignupOffers.settled('u1'), isTrue);
      await SignupOffers.paywall('u2', () async => false);
      expect(SignupOffers.settled('u2'), isFalse);
      await SignupOffers.claimUpsellPresentation('u2');
      expect(SignupOffers.settled('u2'), isFalse);
      await SignupOffers.upsell('u2', () async => false);
      expect(SignupOffers.settled('u2'), isTrue);
      expect(SignupOffers.settled(''), isFalse);
    });
  });

  group('the both arm\'s second paywall', () {
    test('counted once, comes back after a kill until answered, then never again', () async {
      expect(SignupOffers.secondPaywallAnswered('u1'), isFalse);
      expect(await SignupOffers.claimSecondPaywallPresentation('u1'), isTrue);
      await _relaunch();
      expect(await SignupOffers.claimSecondPaywallPresentation('u1'), isFalse);
      expect(SignupOffers.secondPaywallAnswered('u1'), isFalse);
      await SignupOffers.answerSecondPaywall('u1', false);
      expect(SignupOffers.secondPaywallAnswered('u1'), isTrue);
      expect(await SignupOffers.claimSecondPaywallPresentation('u1'), isNull);
      expect(await SignupOffers.claimSecondPaywallPresentation(''), isNull);
    });

    test('a page that showed no price is not an answer', () async {
      await SignupOffers.claimSecondPaywallPresentation('u1');
      await SignupOffers.answerSecondPaywall('u1', null);
      expect(SignupOffers.secondPaywallAnswered('u1'), isFalse);
    });

    test('a purchase on the sign-up paywall is known to the run', () async {
      await SignupOffers.paywall('u1', () async => true);
      await SignupOffers.paywall('u2', () async => false);
      expect(SignupOffers.purchased('u1'), isTrue);
      expect(SignupOffers.purchased('u2'), isFalse);
      expect(SignupOffers.purchased(''), isFalse);
    });
  });

  group('the enrollment lookup', () {
    late List<String> assigned;
    Future<void> assign(String uid, String arm) async => assigned.add('$uid=$arm');
    setUp(() => assigned = []);

    test('asks the server to assign, and hands its arm to the run', () async {
      final asked = <bool>[];
      OnboardingPaywallTests.debugRead = ({required bool assign}) async {
        asked.add(assign);
        return const OnboardingPaywallArms(placement: 'both');
      };
      OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign);
      await _turns();
      expect(asked, [true]);
      expect(assigned, ['u1=both']);
    });

    for (final answer in <String?>[null, '', 'tuesday']) {
      test('no arm (${answer ?? 'null'}) assigns nothing', () async {
        OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, readArm: () async => answer);
        await _turns();
        expect(assigned, isEmpty);
      });
    }

    test('a failed read and a read that never answers assign nothing', () async {
      OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, readArm: () async => throw StateError('offline'));
      OnboardingTrialPaywallPlacement.lookUp('u2', assign: assign, readArm: () => Completer<String?>().future);
      await _turns();
      expect(assigned, isEmpty);
    });

    test('an answer that arrives after the window closed assigns nothing', () async {
      final answer = Completer<String?>();
      final window = OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, readArm: () => answer.future);
      OnboardingTrialPaywallPlacement.close(window);
      answer.complete('after_connect');
      await _turns();
      expect(assigned, isEmpty);
    });

    test('a lookup for another account replaces the one in flight', () async {
      final first = Completer<String?>();
      OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, readArm: () => first.future);
      OnboardingTrialPaywallPlacement.lookUp('u4', assign: assign, readArm: () async => 'after_connect');
      first.complete('signup');
      await _turns();
      expect(assigned, ['u4=after_connect']);
    });

    test('closing an old window leaves a newer lookup alone', () async {
      final old = OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, readArm: () async => null);
      final answer = Completer<String?>();
      OnboardingTrialPaywallPlacement.lookUp('u4', assign: assign, readArm: () => answer.future);
      OnboardingTrialPaywallPlacement.close(old);
      answer.complete('after_connect');
      await _turns();
      expect(assigned, ['u4=after_connect']);
    });

    test('the kill switch: a deferred offer runs only while the server still has the run in its arm', () async {
      expect(await OnboardingTrialPaywallPlacement.stillIn('both', readArm: () async => 'both'), isTrue);
      expect(await OnboardingTrialPaywallPlacement.stillIn('both', readArm: () async => null), isFalse);
      expect(await OnboardingTrialPaywallPlacement.stillIn('both', readArm: () async => 'signup'), isFalse);
      expect(
          await OnboardingTrialPaywallPlacement.stillIn('both', readArm: () async => throw StateError('x')), isFalse);
      final asked = <bool>[];
      OnboardingPaywallTests.debugRead = ({required bool assign}) async {
        asked.add(assign);
        return const OnboardingPaywallArms(placement: 'after_connect');
      };
      expect(await OnboardingTrialPaywallPlacement.stillIn('after_connect'), isTrue);
      expect(asked, [false]); // reads the stored arm, never enrolls
    });
  });

  group('exposure', () {
    late List<String> sent;
    bool record(String key, String variant, DateTime at) {
      sent.add('$key=$variant@${at.toIso8601String()}');
      return true;
    }

    final entry = DateTime.utc(2026, 12, 2, 9, 30);
    const key = 'onboarding-trial-paywall-after-connect';
    setUp(() => sent = []);

    test('names the arm under the flag key, once per account and arm', () {
      final identity = ValueNotifier<String?>('u3');
      for (var i = 0; i < 2; i++) {
        OnboardingTrialPaywallPlacement.recordExposure('u3', 'after_connect',
            at: entry, identity: identity, record: record);
      }
      expect(sent, ['$key=after_connect@2026-12-02T09:30:00.000Z']);
    });

    test('an identity that settles late: sent then, with the time the reader was exposed', () {
      final identity = ValueNotifier<String?>(null);
      OnboardingTrialPaywallPlacement.recordExposure('u3', 'after_connect',
          at: entry, identity: identity, record: record);
      expect(sent, isEmpty);
      identity.value = 'u3';
      expect(sent, ['$key=after_connect@2026-12-02T09:30:00.000Z']);
      // Sent once: a later identity change does not send it again.
      identity.value = null;
      identity.value = 'u3';
      expect(sent, hasLength(1));
    });

    test('another identity settles instead: dropped, and not sent if the account comes back later', () {
      final identity = ValueNotifier<String?>(null);
      OnboardingTrialPaywallPlacement.recordExposure('u3', 'after_connect',
          at: entry, identity: identity, record: record);
      identity.value = 'someone-else';
      identity.value = null;
      identity.value = 'u3';
      expect(sent, isEmpty);
    });

    test('an account switch replaces the waiting exposure: only the new account is sent, as itself', () {
      final identity = ValueNotifier<String?>(null);
      OnboardingTrialPaywallPlacement.recordExposure('u3', 'after_connect',
          at: entry, identity: identity, record: record);
      OnboardingTrialPaywallPlacement.recordExposure('u1', 'signup',
          at: entry.add(const Duration(minutes: 1)), identity: identity, record: record);
      identity.value = 'u1';
      expect(sent, ['$key=control@2026-12-02T09:31:00.000Z'], reason: 'the sign-up order is PostHog\'s control');
      identity.value = 'u3';
      expect(sent, hasLength(1));
    });

    test('an exposure that could not be sent is tried again on the next entry', () {
      final identity = ValueNotifier<String?>('u3');
      var accept = false;
      bool flaky(String key, String variant, DateTime at) => accept && record(key, variant, at);
      OnboardingTrialPaywallPlacement.recordExposure('u3', 'after_connect',
          at: entry, identity: identity, record: flaky);
      expect(sent, isEmpty);
      accept = true;
      OnboardingTrialPaywallPlacement.recordExposure('u3', 'after_connect',
          at: entry, identity: identity, record: flaky);
      expect(sent, hasLength(1));
    });
  });
}
