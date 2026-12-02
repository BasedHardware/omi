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
    OnboardingTrialPaywallPlacement.resetForTesting();
    OnboardingTrialPaywallPlacement.enrollmentForTesting = true;
  });
  tearDown(OnboardingTrialPaywallPlacement.resetForTesting);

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

    test('only the two arms can be assigned', () async {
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

    test('a build that enrolls nobody leaves keys another build stored, and still clears the receipts', () async {
      await SignupOffers.assign('u1', SignupOffers.afterConnect);
      await SignupOffers.claimUpsellPresentation('u1');
      await SignupOffers.paywall('u1', () async => false);
      await SignupOffers.upsell('u1', () async => false);
      OnboardingTrialPaywallPlacement.enrollmentForTesting = false;

      SignupOffers.clear('u1');

      final prefs = SharedPreferencesUtil();
      expect(_stored('u1'), SignupOffers.afterConnect);
      expect(prefs.getBool(SignupOffers.upsellPresentedKey('u1')), isTrue);
      expect(prefs.getString(SignupOffers.paywallKey('u1')), isEmpty);
      expect(prefs.getBool(SignupOffers.upsellKey('u1')), isFalse);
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

    test('a build without enrollment never asks, whatever the rule says', () async {
      OnboardingTrialPaywallPlacement.enrollmentForTesting = false;
      expect(OnboardingTrialPaywallPlacement.enrollmentBuilt, isFalse);
      expect(OnboardingTrialPaywallPlacement.enrollmentEnabled, isFalse);
      final identity = ValueNotifier<String?>('u3');
      var asked = 0;
      final window =
          OnboardingTrialPaywallPlacement.lookUp('u3', assign: assign, identity: identity, readFresh: (_) async {
        asked++;
        return true;
      });
      await _turns();
      expect(window, isNull);
      expect(asked, 0);
      expect(assigned, isEmpty);
      expect(OnboardingTrialPaywallPlacement.watchingForTesting, isFalse);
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

    test('an answer that arrives after the window closed assigns nothing', () async {
      final identity = ValueNotifier<String?>('u3');
      final answer = Completer<bool>();
      final window = OnboardingTrialPaywallPlacement.lookUp('u3',
          assign: assign, identity: identity, readFresh: (_) => answer.future);
      await _turns();
      OnboardingTrialPaywallPlacement.close(window);
      answer.complete(true);
      await _turns();
      expect(assigned, isEmpty);
    });

    test('a lookup whose identity never settles stops listening when the window closes', () async {
      final identity = ValueNotifier<String?>(null);
      var asked = 0;
      final window =
          OnboardingTrialPaywallPlacement.lookUp('u3', assign: assign, identity: identity, readFresh: (_) async {
        asked++;
        return true;
      });
      expect(OnboardingTrialPaywallPlacement.watchingForTesting, isTrue);
      OnboardingTrialPaywallPlacement.close(window);
      expect(OnboardingTrialPaywallPlacement.watchingForTesting, isFalse);
      identity.value = 'u3';
      await _turns();
      expect(asked, 0);
      expect(assigned, isEmpty);
    });

    test('closing an old window leaves a newer lookup alone', () async {
      final identity = ValueNotifier<String?>(null);
      final old = OnboardingTrialPaywallPlacement.lookUp('u3',
          assign: assign, identity: identity, readFresh: (_) async => true);
      OnboardingTrialPaywallPlacement.lookUp('u4', assign: assign, identity: identity, readFresh: (_) async => true);
      OnboardingTrialPaywallPlacement.close(old);
      OnboardingTrialPaywallPlacement.close(null);
      identity.value = 'u4';
      await _turns();
      expect(assigned, ['u4=after_connect']);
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
      expect(sent, ['$key=signup@2026-12-02T09:31:00.000Z']);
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

    List<Map> captures() => [
          for (final call in calls)
            if (call.method == 'capture') call.arguments as Map,
        ];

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
      expect(SignupOffers.assignedPlacement(enrolled), SignupOffers.afterConnect);

      final later = _uidIn(SignupOffers.afterConnect, from: 1000);
      await signIn(later);
      await lookUp(later);
      expect(_stored(later), isEmpty);
      expect(SignupOffers.assignedPlacement(later), isNull);
    });

    test('a build without enrollment does not reload the flags, even for an active rule', () async {
      OnboardingTrialPaywallPlacement.enrollmentForTesting = false;
      final uid = _uidIn(SignupOffers.afterConnect);
      store = {_flag: on};
      await signIn(uid);
      OnboardingTrialPaywallPlacement.lookUp(uid, assign: SignupOffers.assign);
      await Future<void>.delayed(const Duration(milliseconds: 100));
      expect(refreshes, 0);
      expect(_stored(uid), isEmpty);
    });

    test('an enrolled run sends one exposure, with the arm as the response and on later events', () async {
      final uid = _uidIn(SignupOffers.afterConnect, from: 2000);
      store = {_flag: on};
      await signIn(uid);
      await lookUp(uid);
      calls.clear();
      final placement = SignupOffers.assignedPlacement(uid)!;
      OnboardingTrialPaywallPlacement.recordExposure(uid, placement);
      OnboardingTrialPaywallPlacement.recordExposure(uid, placement);
      await AnalyticsManager.flushPending(force: true);
      await _turns();
      final exposure = captures().singleWhere((capture) => capture['eventName'] == r'$feature_flag_called');
      final properties = exposure['properties'] as Map;
      expect(properties[r'$feature_flag'], _flag);
      expect(properties[r'$feature_flag_response'], 'after_connect');
      final registered = {
        for (final call in calls)
          if (call.method == 'register') (call.arguments as Map)['key']: (call.arguments as Map)['value'],
      };
      expect(registered['\$feature/$_flag'], 'after_connect');
    });

    test('an exposure from before the identity settled is sent after, as that account, with its own time', () async {
      final uid = _uidIn(SignupOffers.afterConnect, from: 3000);
      store = {_flag: on};
      await signIn(uid);
      // The account signs in again: the identity is unsettled while the reader enters the steps.
      final entry = DateTime.utc(2026, 12, 2, 9, 30);
      AnalyticsManager().bindIdentity(null);
      AnalyticsManager().bindIdentity(uid);
      expect(AnalyticsManager.settledIdentity.value, isNull);
      calls.clear();
      OnboardingTrialPaywallPlacement.recordExposure(uid, 'after_connect', at: entry);
      for (var i = 0; i < 50 && AnalyticsManager.settledIdentity.value != uid; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      await AnalyticsManager.flushPending(force: true);
      await _turns();
      final exposure = captures().singleWhere((capture) => capture['eventName'] == r'$feature_flag_called');
      final properties = exposure['properties'] as Map;
      expect(properties[r'$feature_flag_response'], 'after_connect');
      expect(properties['occurred_at'], '2026-12-02T09:30:00.000Z');
    });

    test('an exposure waiting for one account is never sent as the account that signs in instead', () async {
      final uid = _uidIn(SignupOffers.afterConnect, from: 4000);
      final other = _uidIn(SignupOffers.atSignup, from: 4000);
      store = {_flag: on};
      await signIn(uid);
      AnalyticsManager().bindIdentity(other);
      calls.clear();
      OnboardingTrialPaywallPlacement.recordExposure(uid, 'after_connect');
      for (var i = 0; i < 50 && AnalyticsManager.settledIdentity.value != other; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      await AnalyticsManager.flushPending(force: true);
      await _turns();
      expect(captures().where((capture) => capture['eventName'] == r'$feature_flag_called'), isEmpty);
    });
  });
}
