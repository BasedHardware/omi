import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/signup_offers.dart';
import 'package:omi/services/experiments/onboarding_paywall_hard_position.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';

// The hard/soft, start/end test on the phone: what the server said is kept for the run, a hard
// paywall holds only while the server keeps confirming it, and the exposure is one event per arm.

const _hardEnd = OnboardingPaywallPlan(arm: 'hard_end', position: OnboardingPaywallPosition.end, dismissible: false);
const _softStart =
    OnboardingPaywallPlan(arm: 'soft_start', position: OnboardingPaywallPosition.start, dismissible: true);

Future<void> _relaunch() async {
  final prefs = await SharedPreferences.getInstance();
  SharedPreferences.setMockInitialValues({for (final key in prefs.getKeys()) key: prefs.get(key)!});
  await SharedPreferencesUtil.init();
}

Future<void> _turns([int count = 20]) async {
  for (var i = 0; i < count; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

/// The arms the app builds from one 200 answer of the endpoint, the way `OnboardingPaywallTests.read` does.
OnboardingPaywallArms armsOf(String body) =>
    OnboardingPaywallArms.fromAnswer(onboardingPaywallTestsFromResponse(200, body)!);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    OnboardingTrialPaywallPlacement.resetForTesting();
    OnboardingPaywallHardPosition.resetForTesting();
  });
  tearDown(() {
    OnboardingTrialPaywallPlacement.resetForTesting();
    OnboardingPaywallHardPosition.resetForTesting();
    OnboardingPaywallTests.debugRead = null;
  });

  group('what the server says', () {
    test('position and dismissible decide; the arm is only a name', () {
      final arms = armsOf('{"hard_position": "late_lock", "paywall_position": "end", "paywall_dismissible": false}');
      expect(arms.hardPosition,
          const OnboardingPaywallPlan(arm: 'late_lock', position: OnboardingPaywallPosition.end, dismissible: false));
      expect(arms.placement, isNull);
      expect(arms.trialTerms, isNull);
    });

    test('after_connect survives a relaunch and keeps the exact server variant', () {
      final plan = armsOf(
        '{"hard_position":"hard_after_connect","paywall_position":"after_connect","paywall_dismissible":false}',
      ).hardPosition!;
      expect(plan.position, OnboardingPaywallPosition.afterConnect);
      expect(plan.dismissible, isFalse);
      expect(plan.encode(), 'hard_after_connect|after_connect|hard');
      expect(OnboardingPaywallPlan.decode(plan.encode()), plan);
      expect(OnboardingPaywallHardPosition.exposureVariant(plan.arm), 'hard_after_connect');
    });

    test('an answer without all three fields, or with a position this build does not know, is no plan', () {
      OnboardingPaywallPlan? plan(String body) => armsOf(body).hardPosition;
      expect(plan('{}'), isNull);
      expect(plan('{"placement": "both"}'), isNull);
      expect(plan('{"hard_position": "hard_end", "paywall_position": "end"}'), isNull);
      expect(plan('{"hard_position": "hard_end", "paywall_dismissible": false}'), isNull);
      expect(plan('{"paywall_position": "end", "paywall_dismissible": false}'), isNull);
      expect(plan('{"hard_position": "x", "paywall_position": "middle", "paywall_dismissible": false}'), isNull);
      expect(plan('{"hard_position": "", "paywall_position": "end", "paywall_dismissible": false}'), isNull);
    });

    test('a plan survives the phone store as it was', () {
      for (final plan in [
        _hardEnd,
        _softStart,
        const OnboardingPaywallPlan(arm: 'x1', position: OnboardingPaywallPosition.end, dismissible: true)
      ]) {
        expect(OnboardingPaywallPlan.decode(plan.encode()), plan);
      }
      for (final stored in ['', 'hard_end', 'hard_end|end', 'hard_end|end|maybe', 'a|b|soft', '|end|hard']) {
        expect(OnboardingPaywallPlan.decode(stored), isNull, reason: stored);
      }
    });
  });

  group('the run keeps its plan', () {
    test('kept across relaunches; a later answer of either test replaces nothing', () async {
      await SignupOffers.assignPlan('u1', _hardEnd);
      await _relaunch();
      await SignupOffers.assignPlan('u1', _softStart);
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      expect(SignupOffers.assignedPlan('u1'), _hardEnd);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
      expect(SignupOffers.undecided('u1'), isFalse);
    });

    test('a run already in the placement test, or past its sign-up paywall, takes no plan', () async {
      await SignupOffers.assign('u1', SignupOffers.both);
      await SignupOffers.assignPlan('u1', _hardEnd);
      expect(SignupOffers.assignedPlan('u1'), isNull);
      await SignupOffers.paywall('u2', () async => false);
      await SignupOffers.assignPlan('u2', _hardEnd);
      expect(SignupOffers.assignedPlan('u2'), isNull);
    });

    test('an open paywall is unanswered until bought or closed, and its plan is written with it', () async {
      expect(await SignupOffers.claimPlannedPaywallPresentation('u1', _hardEnd), isTrue);
      expect(SignupOffers.paywallUnanswered('u1'), isTrue);
      expect(SignupOffers.assignedPlan('u1'), _hardEnd);
      await _relaunch();
      // The same presentation coming back is not a second impression.
      expect(await SignupOffers.claimPlannedPaywallPresentation('u1', _hardEnd), isFalse);
      // Left while held: nothing is stored, so it is still unanswered.
      expect(await SignupOffers.paywall('u1', () async => null), isFalse);
      expect(SignupOffers.paywallUnanswered('u1'), isTrue);
      expect(await SignupOffers.paywall('u1', () async => true), isTrue);
      expect(SignupOffers.paywallUnanswered('u1'), isFalse);
      expect(SignupOffers.settled('u1'), isTrue);
    });

    test('finishing onboarding clears the plan', () async {
      await SignupOffers.assignPlan('u1', _hardEnd);
      SignupOffers.clear('u1');
      expect(SignupOffers.assignedPlan('u1'), isNull);
      expect(SignupOffers.undecided('u1'), isTrue);
    });
  });

  group('enrollment on the consent screen', () {
    late List<String> assigned;
    Future<void> assign(String uid, String arm) async => assigned.add('$uid=$arm');
    Future<void> assignPlan(String uid, OnboardingPaywallPlan plan) async => assigned.add('$uid=${plan.encode()}');
    setUp(() => assigned = []);

    test('one read answers both tests; the hard/soft plan wins and no placement arm is taken', () async {
      final asked = <bool>[];
      OnboardingPaywallTests.debugRead = ({required bool assign}) async {
        asked.add(assign);
        return const OnboardingPaywallArms(placement: 'both', hardPosition: _hardEnd);
      };
      OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, assignPlan: assignPlan);
      await _turns();
      expect(asked, [true]);
      expect(assigned, ['u1=hard_end|end|hard']);
    });

    test('without a plan the placement arm is assigned as before', () async {
      OnboardingTrialPaywallPlacement.lookUp('u1',
          assign: assign,
          assignPlan: assignPlan,
          readArms: () async => const OnboardingPaywallArms(placement: 'after_connect'));
      await _turns();
      expect(assigned, ['u1=after_connect']);
    });

    test('a failed read, an empty answer or an answer after the window closed assigns nothing', () async {
      OnboardingTrialPaywallPlacement.lookUp('u1', assign: assign, assignPlan: assignPlan, readArms: () async => null);
      OnboardingTrialPaywallPlacement.lookUp('u2',
          assign: assign, assignPlan: assignPlan, readArms: () async => const OnboardingPaywallArms());
      OnboardingTrialPaywallPlacement.lookUp('u3',
          assign: assign, assignPlan: assignPlan, readArms: () async => throw StateError('offline'));
      await _turns();
      final answer = Completer<OnboardingPaywallArms?>();
      final window = OnboardingTrialPaywallPlacement.lookUp('u4',
          assign: assign, assignPlan: assignPlan, readArms: () => answer.future);
      OnboardingTrialPaywallPlacement.close(window);
      answer.complete(const OnboardingPaywallArms(hardPosition: _hardEnd));
      await _turns();
      expect(assigned, isEmpty);
    });
  });

  group('is it still hard', () {
    Future<bool?> ask(OnboardingPaywallArms? answer, {String arm = 'hard_end'}) {
      OnboardingPaywallTests.debugRead = ({required bool assign}) async {
        expect(assign, isFalse); // a hold only reads the stored arm, it never enrolls
        return answer;
      };
      return OnboardingPaywallHardPosition.readHard(arm);
    }

    test('true only while the server names the same arm and says it cannot be closed', () async {
      expect(await ask(const OnboardingPaywallArms(hardPosition: _hardEnd)), isTrue);
      // The rule is off, the arm was dropped, made soft, or the account is in another arm.
      expect(await ask(const OnboardingPaywallArms()), isFalse);
      expect(await ask(const OnboardingPaywallArms(hardPosition: _softStart)), isFalse);
      expect(
          await ask(const OnboardingPaywallArms(
              hardPosition:
                  OnboardingPaywallPlan(arm: 'hard_end', position: OnboardingPaywallPosition.end, dismissible: true))),
          isFalse);
      expect(await ask(const OnboardingPaywallArms(hardPosition: _hardEnd), arm: 'hard_start'), isFalse);
    });

    test('unknown when the server cannot be read or does not answer in time', () async {
      expect(await ask(null), isNull);
      OnboardingPaywallTests.debugRead = ({required bool assign}) async => throw StateError('offline');
      expect(await OnboardingPaywallHardPosition.readHard('hard_end'), isNull);
      OnboardingPaywallTests.debugRead = ({required bool assign}) => Completer<OnboardingPaywallArms?>().future;
      expect(
          await OnboardingPaywallHardPosition.readHard('hard_end', timeout: const Duration(milliseconds: 10)), isNull);
    });
  });

  group('the hold', () {
    test('nobody is held on a guess: no hold unless the first read says hard', () async {
      expect(await PaywallHold.open(() async => false, observeLifecycle: false), isNull);
      expect(await PaywallHold.open(() async => null, observeLifecycle: false), isNull);
      expect(await PaywallHold.open(() async => throw StateError('x'), observeLifecycle: false), isNull);
    });

    test('the rule switched off releases the reader at the next read, and switched on holds again', () {
      fakeAsync((async) {
        bool? answer = true;
        var reads = 0;
        PaywallHold? hold;
        PaywallHold.open(() async {
          reads++;
          return answer;
        }, observeLifecycle: false)
            .then((opened) => hold = opened);
        async.flushMicrotasks();
        expect(hold!.held.value, isTrue);
        async.elapse(const Duration(seconds: 61));
        expect(reads, 4); // the opening read and one every 20 s
        expect(hold!.held.value, isTrue);
        answer = false;
        async.elapse(PaywallHold.defaultEvery);
        expect(hold!.held.value, isFalse);
        answer = true;
        async.elapse(PaywallHold.defaultEvery);
        expect(hold!.held.value, isTrue);
        hold!.dispose();
        final before = reads;
        async.elapse(const Duration(minutes: 5));
        expect(reads, before);
      });
    });

    test('a server that cannot be read releases after two reads in a row, retried sooner', () {
      fakeAsync((async) {
        bool? answer = true;
        PaywallHold? hold;
        PaywallHold.open(() async => answer, observeLifecycle: false).then((opened) => hold = opened);
        async.flushMicrotasks();
        answer = null;
        async.elapse(PaywallHold.defaultEvery);
        // One lost read is not yet "cannot be read".
        expect(hold!.held.value, isTrue);
        async.elapse(PaywallHold.defaultRetry);
        expect(hold!.held.value, isFalse);
        // Back online and still hard: held again.
        answer = true;
        async.elapse(PaywallHold.defaultEvery);
        expect(hold!.held.value, isTrue);
        // A good read in between starts the count again.
        answer = null;
        async.elapse(PaywallHold.defaultEvery);
        answer = true;
        async.elapse(PaywallHold.defaultRetry);
        answer = null;
        async.elapse(PaywallHold.defaultEvery);
        expect(hold!.held.value, isTrue);
        hold!.dispose();
      });
    });

    test('coming back to the foreground asks at once', () {
      fakeAsync((async) {
        bool? answer = true;
        PaywallHold? hold;
        PaywallHold.open(() async => answer).then((opened) => hold = opened);
        async.flushMicrotasks();
        answer = false;
        hold!.didChangeAppLifecycleState(AppLifecycleState.resumed);
        async.flushMicrotasks();
        expect(hold!.held.value, isFalse);
        hold!.dispose();
      });
    });
  });

  group('exposure', () {
    late List<String> sent;
    bool record(String key, String variant, DateTime at) {
      sent.add('$key=$variant');
      return true;
    }

    setUp(() => sent = []);

    test('one event per account and arm, the shipped flow as control', () {
      final identity = ValueNotifier<String?>('u1');
      for (var i = 0; i < 3; i++) {
        OnboardingPaywallHardPosition.recordExposure('u1', 'soft_start', identity: identity, record: record);
        OnboardingPaywallHardPosition.recordExposure('u1', 'hard_end', identity: identity, record: record);
      }
      expect(sent, ['onboarding-paywall-hard-position=control', 'onboarding-paywall-hard-position=hard_end']);
    });

    test('waits for the identity to settle on the account, and is dropped for another one', () {
      final identity = ValueNotifier<String?>(null);
      OnboardingPaywallHardPosition.recordExposure('u1', 'hard_start', identity: identity, record: record);
      expect(sent, isEmpty);
      identity.value = 'u1';
      expect(sent, ['onboarding-paywall-hard-position=hard_start']);

      final other = ValueNotifier<String?>(null);
      OnboardingPaywallHardPosition.recordExposure('u2', 'soft_end', identity: other, record: record);
      other.value = 'someone-else';
      other.value = 'u2';
      expect(sent, hasLength(1));
    });
  });
}
