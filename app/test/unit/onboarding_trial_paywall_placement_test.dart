import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/signup_offers.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

// Where the trial paywall is offered is decided once per onboarding run, and only a fresh answer
// from an active rule can put a run in the experiment: a relaunch, a rule that changes mid-run, a
// failed or slow read never moves a reader from one order to the other.

const _flag = OnboardingTrialPaywallPlacement.enabledFlag;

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

/// An account id that the phone's split puts in [arm].
String _uidIn(String arm, {int from = 0}) {
  for (var i = from;; i++) {
    if (OnboardingTrialPaywallPlacement.armFor('reader-$i') == arm) return 'reader-$i';
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('the run keeps its order', () {
    test('an assigned arm is kept across relaunches, and a later answer does not replace it', () async {
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      await SignupOffers.assign('u2', SignupOffers.atSignup);
      await _relaunch();
      await SignupOffers.assign('u1', SignupOffers.atSignup);
      await SignupOffers.assign('u2', SignupOffers.afterConnect);
      expect(SignupOffers.offeredAfterConnect('u1'), isTrue);
      expect(SignupOffers.offeredAfterConnect('u2'), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), SignupOffers.afterConnect);
      expect(SignupOffers.assignedPlacement('u2'), SignupOffers.atSignup);
      expect(SignupOffers.assignedPlacement(''), isNull);
    });

    test('a run with no arm when the steps start is pinned to the sign-up order, unassigned', () async {
      expect(SignupOffers.offeredAfterConnect('u1'), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
      expect(SignupOffers.undecided('u1'), isFalse);
      // The answer that arrives a moment later, or on any later launch, changes nothing.
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      await _relaunch();
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      expect(SignupOffers.offeredAfterConnect('u1'), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
    });

    test('a reader who already left the sign-up paywall is never assigned', () async {
      await SignupOffers.paywall('u1', () async => false);
      expect(SignupOffers.undecided('u1'), isFalse);
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      expect(SignupOffers.offeredAfterConnect('u1'), isFalse);
      expect(SignupOffers.assignedPlacement('u1'), isNull);
    });

    test('only the two arms can be assigned', () async {
      await SignupOffers.assign('u1', 'unassigned');
      await SignupOffers.assign('u1', 'something-else');
      await SignupOffers.assign('', SignupOffers.afterConnect);
      expect(SignupOffers.undecided('u1'), isTrue);
      expect(SignupOffers.offeredAfterConnect(''), isFalse);
    });

    test('each account has its own order, and completing onboarding clears it', () async {
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      await SignupOffers.assign('u2', SignupOffers.atSignup);
      SignupOffers.markUpsellPresented('u1');
      SignupOffers.clear('u1');
      expect(_stored('u1'), isEmpty);
      expect(SignupOffers.upsellPresented('u1'), isFalse);
      expect(_stored('u2'), SignupOffers.atSignup);
    });
  });

  group('an offer on screen is stored apart from its answer', () {
    test('a presented paywall is still unanswered: it opens again, as the same presentation', () async {
      SignupOffers.markPaywallPresented('u1');
      await _relaunch();
      expect(SignupOffers.paywallPresented('u1'), isTrue);
      expect(SignupOffers.settled('u1'), isFalse);
      var opened = 0;
      expect(
          await SignupOffers.paywall('u1', () async {
            opened++;
            return false;
          }),
          isFalse);
      expect(opened, 1);
      // Answered: no longer "presented", and marking it again does not undo the answer.
      SignupOffers.markPaywallPresented('u1');
      expect(SignupOffers.paywallPresented('u1'), isFalse);
      await SignupOffers.paywall('u1', () async => fail('offered twice'));
    });

    test('nothing is left to offer after a purchase, or after the paywall and the downsell were both left', () async {
      await SignupOffers.paywall('u1', () async => true);
      expect(SignupOffers.settled('u1'), isTrue);
      await SignupOffers.paywall('u2', () async => false);
      expect(SignupOffers.settled('u2'), isFalse);
      SignupOffers.markUpsellPresented('u2');
      expect(SignupOffers.settled('u2'), isFalse);
      await SignupOffers.upsell('u2', () async => false);
      expect(SignupOffers.settled('u2'), isTrue);
      expect(SignupOffers.settled(''), isFalse);
    });

    test('an arm whose write was lost is recovered from the offer it presented', () async {
      SignupOffers.markPaywallPresented('u1');
      SignupOffers.markUpsellPresented('u2');
      await _relaunch();
      expect(_stored('u1'), isEmpty);
      expect(SignupOffers.offeredAfterConnect('u1'), isTrue);
      expect(SignupOffers.offeredAfterConnect('u2'), isTrue);
      expect(SignupOffers.assignedPlacement('u1'), SignupOffers.afterConnect);
    });
  });

  group('the split of enrolled accounts', () {
    test('is a fixed property of the account, and close to half', () {
      final afterConnect = [
        for (var i = 0; i < 4000; i++)
          if (OnboardingTrialPaywallPlacement.armFor('account-$i') == SignupOffers.afterConnect) i,
      ].length;
      expect(afterConnect, inInclusiveRange(1900, 2100));
      expect(OnboardingTrialPaywallPlacement.armFor('u1'), SignupOffers.atSignup);
      expect(OnboardingTrialPaywallPlacement.armFor('u3'), SignupOffers.afterConnect);
      expect(OnboardingTrialPaywallPlacement.armFor('u3'), OnboardingTrialPaywallPlacement.armFor('u3'));
    });
  });

  group('the enrollment lookup', () {
    late List<String> assigned;
    Future<void> assign(String uid, String arm) async => assigned.add('$uid=$arm');
    setUp(() => assigned = []);

    test('waits for the analytics identity to settle on the account, then reads the flag under its key', () async {
      final identity = ValueNotifier<String?>(null);
      final asked = <String>[];
      OnboardingTrialPaywallPlacement.lookUp('u3', assign: assign, identity: identity, readFresh: (key) async {
        asked.add(key);
        return true;
      });
      await _turns();
      expect(asked, isEmpty);
      identity.value = 'someone-else';
      await _turns();
      expect(asked, isEmpty);
      identity.value = 'u3';
      await _turns();
      expect(asked, ['onboarding-trial-paywall-after-connect']);
      expect(assigned, ['u3=after_connect']);
      // One read per lookup.
      identity.value = null;
      identity.value = 'u3';
      await _turns();
      expect(asked, hasLength(1));
    });

    test('not enrolled, an error and a read that never answers assign nothing', () async {
      final identity = ValueNotifier<String?>('u3');
      OnboardingTrialPaywallPlacement.lookUp('u3', assign: assign, identity: identity, readFresh: (_) async => false);
      await _turns();
      OnboardingTrialPaywallPlacement.lookUp('u3',
          assign: assign, identity: identity, readFresh: (_) async => throw StateError('x'));
      await _turns();
      OnboardingTrialPaywallPlacement.lookUp('u3',
          assign: assign, identity: identity, readFresh: (_) => Completer<bool>().future);
      await _turns();
      expect(assigned, isEmpty);
    });

    test('an answer for an identity that changed while it was read is dropped', () async {
      final identity = ValueNotifier<String?>('u3');
      final answer = Completer<bool>();
      OnboardingTrialPaywallPlacement.lookUp('u3', assign: assign, identity: identity, readFresh: (_) => answer.future);
      await _turns();
      identity.value = 'u4';
      answer.complete(true);
      await _turns();
      expect(assigned, isEmpty);
    });

    test('a lookup for another account replaces the one in flight', () async {
      final identity = ValueNotifier<String?>('u3');
      final first = Completer<bool>();
      OnboardingTrialPaywallPlacement.lookUp('u3', assign: assign, identity: identity, readFresh: (_) => first.future);
      await _turns();
      OnboardingTrialPaywallPlacement.lookUp('u4', assign: assign, identity: identity, readFresh: (_) async => true);
      first.complete(true);
      identity.value = 'u4';
      await _turns();
      expect(assigned, ['u4=after_connect']);
    });

    test('exposure names the arm under the flag key', () {
      final sent = <String>[];
      OnboardingTrialPaywallPlacement.recordExposure(SignupOffers.afterConnect, record: (key, variant) {
        sent.add('$key=$variant');
        return true;
      });
      expect(sent, ['onboarding-trial-paywall-after-connect=after_connect']);
    });
  });

  // The real adapter and the flag store's answer shape: every registered key comes back for the
  // account, with `enabled: false` for an inactive rule and for an account the rule leaves out.
  group('through the real flag adapter', () {
    late List<MethodCall> calls;
    Map<String, OmiFlag>? store;
    var refreshes = 0;

    Future<void> signIn(String uid) async {
      calls = [];
      refreshes = 0;
      String? distinctId;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('posthog_flutter'),
        (call) async {
          calls.add(call);
          if (call.method == 'identify') distinctId = (call.arguments as Map)['userId'] as String?;
          if (call.method == 'reset') distinctId = null;
          if (call.method == 'distinctId') return distinctId ?? 'anonymous';
          return null;
        },
      );
      AnalyticsManager.resetForTesting();
      PackageInfo.setMockInitialValues(
          appName: 'Test', packageName: 'test', version: '1', buildNumber: '1', buildSignature: '');
      AnalyticsManager.configure(PostHogAnalyticsAdapter(
          apiKey: 'test',
          omiFlags: () async {
            refreshes++;
            return store;
          },
          exposedFlags: const {_flag}));
      await AnalyticsManager.init();
      AnalyticsManager().bindIdentity(uid);
      for (var i = 0; i < 50 && AnalyticsManager.settledIdentity.value != uid; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect(AnalyticsManager.settledIdentity.value, uid);
    }

    /// The app's own lookup, with nothing injected; returns once the store was asked and answered.
    Future<void> lookUp(String uid) async {
      final before = refreshes;
      OnboardingTrialPaywallPlacement.lookUp(uid, assign: SignupOffers.assign);
      for (var i = 0; i < 50 && refreshes == before; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect(refreshes, before + 1);
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }

    const on = (enabled: true, variant: null, payloadJson: null);
    const off = (enabled: false, variant: null, payloadJson: null);

    tearDown(() {
      AnalyticsManager.resetForTesting();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('posthog_flutter'), null);
    });

    test('a fresh answer from an active rule enrolls the account in its half', () async {
      for (final arm in [SignupOffers.afterConnect, SignupOffers.atSignup]) {
        final uid = _uidIn(arm);
        store = {_flag: on};
        await signIn(uid);
        await lookUp(uid);
        expect(_stored(uid), arm);
      }
    });

    test('an inactive rule, an account the rule leaves out and a missing rule enroll nobody', () async {
      final uid = _uidIn(SignupOffers.afterConnect);
      for (final answer in <Map<String, OmiFlag>>[
        {_flag: off},
        {},
        {'another-flag': on},
      ]) {
        store = answer;
        await signIn(uid);
        await lookUp(uid);
        expect(_stored(uid), isEmpty);
      }
    });

    test('a multivariate answer is not a boolean yes', () async {
      final uid = _uidIn(SignupOffers.afterConnect);
      store = {_flag: (enabled: true, variant: 'after_connect', payloadJson: null)};
      await signIn(uid);
      await lookUp(uid);
      expect(_stored(uid), isEmpty);
    });

    for (final cached in [on, off]) {
      test('a failed refresh does not enroll, with enabled=${cached.enabled} kept from an earlier read', () async {
        final uid = _uidIn(SignupOffers.afterConnect);
        store = {_flag: cached};
        await signIn(uid);
        expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
        expect(AnalyticsManager().isBooleanFeatureEnabledCached(_flag), cached.enabled);
        // The store stops answering: the adapter keeps the earlier answer for other callers.
        store = null;
        await lookUp(uid);
        expect(AnalyticsManager().isBooleanFeatureEnabledCached(_flag), cached.enabled);
        expect(_stored(uid), isEmpty);
      });
    }

    test('turning the rule off keeps enrolled runs where they are and enrolls no new one', () async {
      final enrolled = _uidIn(SignupOffers.afterConnect);
      store = {_flag: on};
      await signIn(enrolled);
      await lookUp(enrolled);
      expect(_stored(enrolled), SignupOffers.afterConnect);

      store = {_flag: off};
      await lookUp(enrolled);
      await _relaunch();
      expect(SignupOffers.offeredAfterConnect(enrolled), isTrue);

      final later = _uidIn(SignupOffers.afterConnect, from: 1000);
      await signIn(later);
      await lookUp(later);
      expect(_stored(later), isEmpty);
      expect(SignupOffers.offeredAfterConnect(later), isFalse);
      expect(SignupOffers.assignedPlacement(later), isNull);
    });

    test('an enrolled run sends one exposure, with the arm as the response and on later events', () async {
      final uid = _uidIn(SignupOffers.afterConnect, from: 2000);
      store = {_flag: on};
      await signIn(uid);
      await lookUp(uid);
      calls.clear();
      expect(OnboardingTrialPaywallPlacement.recordExposure(SignupOffers.assignedPlacement(uid)!), isTrue);
      expect(OnboardingTrialPaywallPlacement.recordExposure(SignupOffers.assignedPlacement(uid)!), isFalse);
      await AnalyticsManager.flushPending(force: true);
      await _turns();
      final captures = [
        for (final call in calls)
          if (call.method == 'capture') call.arguments as Map,
      ];
      final exposure = captures.singleWhere((capture) => capture['eventName'] == r'$feature_flag_called');
      final properties = exposure['properties'] as Map;
      expect(properties[r'$feature_flag'], _flag);
      expect(properties[r'$feature_flag_response'], 'after_connect');
      final registered = {
        for (final call in calls)
          if (call.method == 'register') (call.arguments as Map)['key']: (call.arguments as Map)['value'],
      };
      expect(registered['\$feature/$_flag'], 'after_connect');
    });
  });
}
