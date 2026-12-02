import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/signup_offers.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';

// Where the trial paywall is offered is decided once per onboarding run: a relaunch, a flag that
// changes mid-run, or a failed read never moves a reader from one order to the other.

Future<void> _relaunch() async {
  final prefs = await SharedPreferences.getInstance();
  SharedPreferences.setMockInitialValues({for (final key in prefs.getKeys()) key: prefs.get(key)!});
  await SharedPreferencesUtil.init();
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    OnboardingTrialPaywallPlacement.debugAnswer = null;
  });

  group('the run keeps its order', () {
    test('decided once: a relaunch does not ask again, whatever the flag says now', () async {
      expect(await SignupOffers.offeredAfterConnect('u1', () async => true), isTrue);
      await _relaunch();
      expect(await SignupOffers.offeredAfterConnect('u1', () async => fail('asked again')), isTrue);

      expect(await SignupOffers.offeredAfterConnect('u2', () async => false), isFalse);
      await _relaunch();
      expect(await SignupOffers.offeredAfterConnect('u2', () async => fail('asked again')), isFalse);
    });

    test('a reader who already left the sign-up paywall stays in the sign-up order', () async {
      await SignupOffers.paywall('u1', () async => false);
      expect(await SignupOffers.offeredAfterConnect('u1', () async => fail('asked')), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
      await _relaunch();
      expect(await SignupOffers.offeredAfterConnect('u1', () async => fail('asked again')), isFalse);
    });

    test('no answer keeps the sign-up order for the run without counting as assigned', () async {
      expect(await SignupOffers.offeredAfterConnect('u1', () async => null), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
      await _relaunch();
      expect(await SignupOffers.offeredAfterConnect('u1', () async => fail('asked again')), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
    });

    test('a rule that answers is the assigned order, on or off', () async {
      await SignupOffers.offeredAfterConnect('u1', () async => true);
      await SignupOffers.offeredAfterConnect('u2', () async => false);
      expect(SignupOffers.assignedPlacement('u1'), SignupOffers.afterConnect);
      expect(SignupOffers.assignedPlacement('u2'), SignupOffers.atSignup);
      expect(SignupOffers.assignedPlacement(''), isNull);
    });

    test('each account has its own order, and completing onboarding clears it', () async {
      await SignupOffers.offeredAfterConnect('u1', () async => true);
      expect(await SignupOffers.offeredAfterConnect('u2', () async => false), isFalse);
      SignupOffers.clear('u1');
      expect(SharedPreferencesUtil().getString(SignupOffers.placementKey('u1')), isEmpty);
      expect(SharedPreferencesUtil().getString(SignupOffers.placementKey('u2')), SignupOffers.atSignup);
    });
  });

  group('the flag read', () {
    test('default off: a rule that says off is false; no rule, an error or a slow read is no answer', () async {
      expect(await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => false), isFalse);
      expect(await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => null), isNull);
      expect(
        await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => throw StateError('x')),
        isNull,
      );
      expect(
        await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) => Completer<bool?>().future)
            .timeout(const Duration(seconds: 3)),
        isNull,
      );
    });

    test('an admitted account gets the order after the Connect step, read under its own key', () async {
      String? asked;
      expect(
        await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (key) async {
          asked = key;
          return true;
        }),
        isTrue,
      );
      expect(asked, 'onboarding-trial-paywall-after-connect');
    });

    test('the read started on the consent screen answers without a second read', () async {
      OnboardingTrialPaywallPlacement.warm('u1', readFlag: (_) async => true);
      expect(
        await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => fail('read again')),
        isTrue,
      );
      OnboardingTrialPaywallPlacement.warm('u1', readFlag: (_) async => false);
      expect(
        await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => fail('read again')),
        isFalse,
      );
      // Used once: the next decision reads again.
      expect(await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => true), isTrue);
    });

    test('a warm read for another account is not used', () async {
      OnboardingTrialPaywallPlacement.warm('u1', readFlag: (_) async => true);
      expect(await OnboardingTrialPaywallPlacement.afterConnect('u2', readFlag: (_) async => false), isFalse);
    });

    test('a warm read with no answer or an error reads again; one still running is no answer', () async {
      OnboardingTrialPaywallPlacement.warm('u1', readFlag: (_) async => null);
      expect(await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => true), isTrue);

      OnboardingTrialPaywallPlacement.warm('u1', readFlag: (_) async => throw StateError('x'));
      expect(await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => true), isTrue);

      OnboardingTrialPaywallPlacement.warm('u1', readFlag: (_) => Completer<bool?>().future);
      expect(
        await OnboardingTrialPaywallPlacement.afterConnect('u1', readFlag: (_) async => fail('read again'))
            .timeout(const Duration(seconds: 3)),
        isNull,
      );
    });

    test('exposure names the order under the flag key', () {
      final sent = <String>[];
      OnboardingTrialPaywallPlacement.recordExposure(SignupOffers.afterConnect, record: (key, variant) {
        sent.add('$key=$variant');
        return true;
      });
      expect(sent, ['onboarding-trial-paywall-after-connect=after_connect']);
    });
  });
}
