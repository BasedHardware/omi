// What Superwall is told about an account's plan while accounts and the analytics identity change.
import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
// The plugin's own channel codec, to read what is sent to the native SDK.
// ignore: implementation_imports
import 'package:superwallkit_flutter/src/generated/superwallhost.g.dart' as host;

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/billing/superwall_session.dart';

UserSubscriptionResponse _plan({required bool paid}) => UserSubscriptionResponse(
      subscription: Subscription(plan: paid ? PlanType.unlimited : PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const codec = host.PSuperwallHostApi.pigeonChannelCodec;
  const methods = ['reset', 'identify', 'setUserAttributes', 'setSubscriptionStatus'];

  late UsageProvider usage;
  late ValueNotifier<String?> identity;

  /// Everything sent to the native SDK, in order.
  final told = <String>[];

  /// Holds back the native SDK's next answer to a call.
  final hold = <String, Completer<void>>{};

  /// The enrollment answers a test gives itself; every other account is enrolled.
  final enrollment = <String, Completer<bool>>{};

  Future<void> settle() async {
    for (var i = 0; i < 20; i++) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  void bind(String? uid, {Completer<bool>? configured}) {
    SharedPreferencesUtil().uid = uid ?? '';
    SuperwallService.debugIdentify(uid, configured: configured);
    identity = ValueNotifier(uid);
    Future<bool> enrolled(String uid) => enrollment[uid]?.future ?? Future.value(true);
    SuperwallSession.start(usage, identity: identity, enrolls: enrolled, enrolledNow: enrolled);
  }

  Future<void> signOut() async {
    SharedPreferencesUtil().uid = '';
    usage.debugSetSubscription(null);
    identity.value = null;
    await settle();
  }

  Future<void> signIn(String uid, {bool? paid}) async {
    SharedPreferencesUtil().uid = uid;
    if (paid != null) usage.debugSetSubscription(_plan(paid: paid));
    identity.value = uid;
    await settle();
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    usage = UsageProvider();
    told.clear();
    hold.clear();
    enrollment.clear();
    for (final method in methods) {
      messenger.setMockMessageHandler('dev.flutter.pigeon.superwallkit_flutter.PSuperwallHostApi.$method',
          (message) async {
        final args = codec.decodeMessage(message) as List<Object?>?;
        told.add(switch (method) {
          'identify' => 'identify ${args!.first}',
          'setUserAttributes' => 'attributes',
          'setSubscriptionStatus' => args!.first is host.PActive ? 'paid' : 'free',
          _ => method,
        });
        await hold.remove(method)?.future;
        return codec.encodeMessage(<Object?>[null]);
      });
    }
  });

  tearDown(() {
    SuperwallSession.debugStop();
    SuperwallService.debugIdentify(null);
    for (final method in methods) {
      messenger.setMockMessageHandler('dev.flutter.pigeon.superwallkit_flutter.PSuperwallHostApi.$method', null);
    }
  });

  test('analytics settling again never turns an account that has just paid back to free', () async {
    bind('a');
    await settle();
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    expect(told.where((t) => t == 'free'), hasLength(1));
    told.clear();

    await SuperwallService.setPaid(true); // The checkout tells Superwall before the plan is read again.
    identity.value = null; // Tracking switched off, or the identity settling: nobody signed out.
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    expect(told, ['paid']);
    identity.value = 'a';
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    expect(told, ['paid']);

    usage.debugSetSubscription(_plan(paid: true));
    await settle();
    expect(told, ['paid', 'attributes']);
    usage.debugSetSubscription(_plan(paid: false)); // The plan really ended.
    await settle();
    expect(told, ['paid', 'attributes', 'free', 'attributes']);
  });

  test('the next account\'s plan is told only once Superwall holds that account', () async {
    bind('a');
    await settle();
    usage.debugSetSubscription(_plan(paid: true));
    await settle();
    told.clear();

    SharedPreferencesUtil().uid = 'b';
    usage.debugSetSubscription(null);
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    expect(told, isEmpty);

    identity.value = 'b';
    await settle();
    expect(told, ['reset', 'identify b', 'attributes', 'free']);
    usage.debugSetSubscription(_plan(paid: true));
    await settle();
    expect(told.skip(4), ['paid', 'attributes']);
  });

  test('the next account\'s plan is told when it arrives late and reads like the previous one\'s', () async {
    bind('a');
    await settle();
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    SharedPreferencesUtil().uid = 'b';
    usage.debugSetSubscription(null);
    identity.value = 'b';
    await settle();
    told.clear();
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    expect(told, ['free', 'attributes']);
  });

  test('an account that left while Superwall was taking it gets no plan of the next one', () async {
    bind('z');
    await settle();
    told.clear();
    final identified = hold['identify'] = Completer();
    SharedPreferencesUtil().uid = 'a';
    identity.value = 'a';
    await settle();
    expect(told, ['reset', 'identify a']);
    SharedPreferencesUtil().uid = 'b';
    usage.debugSetSubscription(_plan(paid: true));
    identified.complete();
    await settle();
    expect(told, isNot(contains('paid')));
  });

  test('after a sign-out the plan is told again, also when it reads the same', () async {
    bind('a');
    await settle();
    usage.debugSetSubscription(_plan(paid: false));
    await SuperwallService.setPaid(true);
    await settle();

    await signOut();
    await signIn('a');
    told.clear();
    usage.debugSetSubscription(_plan(paid: false));
    await settle();
    expect(told, ['free', 'attributes']);
  });

  for (final step in ['reset', 'identify', 'setUserAttributes', 'setSubscriptionStatus']) {
    for (final signsOut in [false, true]) {
      test(
          'a paid account replaced during $step ${signsOut ? 'by sign-out and sign-in' : 'at once'} leaves nothing behind',
          () async {
        bind('z');
        await settle();
        final late = hold[step] = Completer();
        await signIn('a', paid: true);
        if (signsOut) await signOut();
        await signIn('b', paid: false);
        late.complete();
        await settle();
        final last = told.lastIndexWhere((t) => t.startsWith('identify'));
        expect(told[last], 'identify b');
        expect(told.sublist(last + 1), ['attributes', 'free']);
        expect(told.sublist(0, last), contains('reset'));
        expect(SuperwallService.identified, 'b');
      });
    }
  }

  test('an account that signed out before the SDK was ready is never handed to it', () async {
    final configured = Completer<bool>();
    bind(null, configured: configured);
    await signIn('a', paid: true);
    await signOut();
    configured.complete(true);
    await settle();
    expect(told, isEmpty);
    expect(SuperwallService.identified, isNull);
    await signIn('b', paid: false);
    expect(told, ['identify b', 'attributes', 'free']);
  });

  test('the same account signed in again is told its new plan, not the one of its first start', () async {
    bind('z');
    await settle();
    final late = hold['setUserAttributes'] = Completer();
    await signIn('a', paid: true);
    await signOut();
    await signIn('a', paid: false);
    late.complete();
    await settle();
    expect(told, isNot(contains('paid')));
    expect(told.last, 'free');
  });

  test('a late yes for an account that has left does not bring it back', () async {
    bind('z');
    await settle();
    enrollment['a'] = Completer();
    await signIn('a', paid: true);
    await signOut();
    await signIn('b', paid: false);
    told.clear();
    enrollment['a']!.complete(true);
    await settle();
    expect(told, isEmpty);
    expect(SuperwallService.identified, 'b');
  });

  test('a late no for an account that has left does not sign the next one out', () async {
    bind('z');
    await settle();
    enrollment['b'] = Completer();
    await signIn('b', paid: false);
    await signIn('c', paid: true);
    told.clear();
    enrollment['b']!.complete(false);
    await settle();
    expect(told, isEmpty);
    expect(SuperwallService.identified, 'c');
  });

  test('an account that is not enrolled still takes the previous one off', () async {
    bind('a');
    await settle();
    enrollment['b'] = Completer()..complete(false);
    told.clear();
    await signIn('b', paid: false);
    expect(told, ['reset']);
    expect(SuperwallService.identified, isNull);
  });

  test('two starts for the same account both finish', () async {
    bind('z');
    await settle();
    final late = hold['identify'] = Completer();
    SharedPreferencesUtil().uid = 'a';
    final first = SuperwallService.start('a', paid: true);
    await settle();
    final second = SuperwallService.start('a', paid: true);
    await settle();
    late.complete();
    expect(await Future.wait([first, second]), [true, true]);
    expect(told.where((t) => t == 'reset'), hasLength(1));
    expect(told.where((t) => t == 'paid'), hasLength(1));
    expect(SuperwallService.identified, 'a');
  });

  testWidgets('a paywall that was asked for by an account that has left does not bring it back', (tester) async {
    await tester.pumpWidget(const SizedBox());
    final context = tester.element(find.byType(SizedBox));
    await tester.runAsync(() async {
      bind('a');
      await settle();
      enrollment['a'] = Completer();
      final ready = SuperwallSession.readyForPaywall(context);
      await signOut();
      await signIn('b', paid: false);
      told.clear();
      enrollment['a']!.complete(true);
      expect(await ready, isFalse);
      await settle();
      expect(told, isEmpty);
      expect(SuperwallService.identified, 'b');
    });
  });

  test('an account that signs out while its plan is being told is not ready', () async {
    bind('z');
    await settle();
    final late = hold['setSubscriptionStatus'] = Completer();
    SharedPreferencesUtil().uid = 'a';
    final ready = SuperwallService.start('a', paid: true);
    await settle();
    expect(told.last, 'paid');
    await signOut();
    late.complete();
    expect(await ready, isFalse);
  });

  test('an account that signs out while Superwall is taking it is forgotten too', () async {
    bind('z');
    await settle();
    final late = hold['identify'] = Completer();
    await signIn('a', paid: true);
    await signOut();
    late.complete();
    await settle();
    expect(told, ['reset', 'identify a', 'reset']);
    expect(SuperwallService.identified, isNull);
  });

  test('an account that comes back while the next one was being taken is held again', () async {
    bind('a');
    await settle();
    told.clear();
    final late = hold['reset'] = Completer();
    await signIn('b', paid: false);
    await signIn('a', paid: true);
    late.complete();
    await settle();
    expect(told, ['reset', 'identify a', 'attributes', 'paid']);
    expect(SuperwallService.identified, 'a');
  });
}
