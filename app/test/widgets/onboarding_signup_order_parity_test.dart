import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_flow.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_pairing_step.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/services.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/fake_play_billing.dart';

// The shipped sign-up order, pinned from the outside: what is stored, which screens show and which
// events are sent, in order, from the consent screen to the step after Connect and across a
// relaunch. The flag store here says the placement rule is active and enrolls the account, and
// the build is the default one, so this is also the proof that the rule alone changes nothing.
//
// Nothing in this file names the experiment's code: the same file passes against the app code of
// the branch this change is based on.

const _flag = 'onboarding-trial-paywall-after-connect';
// An account the experiment's split would put after Connect, were it ever enrolled.
const _uid = 'u3';
const _pairingStep = 4;

final class _SignedInGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: _uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

const _catalog = <String, dynamic>{
  'plans': [
    {'id': 'price_month', 'plan_id': 'unlimited_v2', 'interval': 'month', 'unit_amount': 2999, 'currency': 'usd'},
    {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
  ],
};

class _OfflineHomeProvider extends HomeProvider {
  @override
  Future setupHasSpeakerProfile() async {}
}

class _IdleCapture extends ChangeNotifier implements CaptureProvider {
  // The phone may not record here, so the first-memory step is left out without an Omi.
  @override
  bool get canStartPhoneMic => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoConversations extends ChangeNotifier implements ConversationProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The catalog is whatever the test set; nothing is fetched.
class _Usage extends UsageProvider {
  _Usage({required super.subscriptionRequest, super.playBilling});

  @override
  Future<void> loadAvailablePlans() async {}
}

/// A flag store whose rule is active and enrolls the account, on every read.
class _EnrollingFlagStore
    implements
        AnalyticsAdapter,
        AnalyticsIdentityAdapter,
        AnalyticsFeatureFlagAdapter,
        AnalyticsBooleanFlagAdapter,
        AnalyticsResolvedFlagAdapter {
  int reloads = 0;
  final events = <String>[];

  /// The order each new run was shown, while both are given out.
  final orders = <Object?>[];
  bool _initialized = false;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async => _initialized = true;

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    if (eventName == 'Onboarding Order Shown') orders.add(properties?['order']);
    events.add(eventName == r'$feature_flag_called' ? '$eventName:${properties?[r'$feature_flag']}' : eventName);
  }

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async => identity ?? 'anonymous';

  @override
  bool isBooleanFeatureEnabledCached(String key) => key == _flag;

  @override
  Future<bool> isBooleanFeatureEnabled(String key) async => key == _flag;

  @override
  Future<bool> isFeatureEnabled(String key) async => key == _flag;

  @override
  Future<bool?> resolvedFeatureEnabled(String key) async => key == _flag ? true : null;

  @override
  Future<bool> reloadFeatureFlags() async {
    reloads++;
    return true;
  }

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => null;

  @override
  Future<String?> getFeatureFlagVariant(String key) async => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _World {
  /// [play] null is a Stripe-billed build; [stripeCatalog] false is a catalog that never loaded.
  _World({this.play, this.stripeCatalog = true});
  final FakePlayPlatform? play;
  final bool stripeCatalog;
  final flags = _EnrollingFlagStore();
  late UsageProvider usage;

  /// Every key onboarding keeps for the account, with its value.
  Future<Map<String, Object>> stored() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    return {
      for (final key in prefs.getKeys())
        if (key.startsWith('onboarding/')) key: prefs.get(key)!,
    };
  }

  /// The onboarding step, paywall and downsell events sent so far, in order, and any exposure of
  /// the placement experiment.
  Future<List<String>> events(WidgetTester tester) async {
    for (var i = 0; i < 5 && AnalyticsManager.queuedEventCountForTesting > 0; i++) {
      await AnalyticsManager.flushPending(force: true);
      await tester.pump();
    }
    return [
      for (final name in flags.events)
        if (name.startsWith('Paywall') ||
            name.startsWith('Trial Upsell') ||
            name.startsWith('Onboarding Step') ||
            name == '\$feature_flag_called:$_flag')
          name,
    ];
  }
}

UserSubscriptionResponse _plan(_World world) => UserSubscriptionResponse(
      trialEligible: true,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
      playBilling: world.play == null ? null : playConfig,
    );

Future<void> _settle(WidgetTester tester, [int ticks = 20]) async {
  for (var i = 0; i < ticks; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// One app launch for the signed-in account.
Future<void> _boot(WidgetTester tester, _World world) async {
  tester.view.physicalSize = const Size(1179, 2556);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  AuthService.installLocalHarnessTokenGateway(_SignedInGateway());
  final play = world.play;
  final billing =
      play == null ? null : PlayBilling(platform: () => play, verify: FakePlayServer().call, store: MemoryTokenStore());
  if (billing != null) addTearDown(billing.dispose);
  world.usage = _Usage(subscriptionRequest: () async => _plan(world), playBilling: billing)
    ..debugSetAvailablePlans(world.stripeCatalog ? _catalog : {});
  await world.usage.fetchSubscription();
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: world.usage),
      ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHomeProvider()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => DeviceProvider()),
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => OnboardingProvider()),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _IdleCapture()),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => _NoConversations()),
      ChangeNotifierProvider<AuthenticationProvider>(create: (_) => AuthenticationProvider(initializeListeners: false)),
    ],
    child: MaterialApp(
      navigatorKey: globalNavigatorKey,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const OnboardingWrapper(),
    ),
  ));
  await _settle(tester);
}

/// A new account on the consent screen, about to start onboarding at the Connect step, or where
/// [stored] says.
Future<_World> _signUp(WidgetTester tester, _World world, {Future<void> Function()? stored}) async {
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  SharedPreferencesUtil().uid = _uid;
  SharedPreferencesUtil().aiConsentGiven = false;
  SharedPreferencesUtil().onboardingCompleted = false;
  if (stored == null) {
    await SharedPreferencesUtil().saveInt('onboarding/pocket/v3/resumeStep/$_uid', _pairingStep);
  } else {
    await stored();
  }
  AnalyticsManager.resetForTesting();
  PackageInfo.setMockInitialValues(
      appName: 'Test', packageName: 'test', version: '1', buildNumber: '1', buildSignature: '');
  AnalyticsManager.configure(world.flags);
  await tester.runAsync(() async {
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity(_uid);
    await Future<void>.delayed(Duration.zero);
  });
  await _boot(tester, world);
  return world;
}

/// The app is killed and opened again: what reached storage stays, everything in memory is gone.
Future<void> _relaunch(WidgetTester tester, _World world) async {
  await tester.pumpWidget(const SizedBox.shrink());
  final prefs = await SharedPreferences.getInstance();
  SharedPreferences.setMockInitialValues({for (final key in prefs.getKeys()) key: prefs.get(key)!});
  await SharedPreferencesUtil.init();
  await _boot(tester, world);
}

Future<void> _agree(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('ai_consent_agree')));
  await _settle(tester);
}

Future<void> _close(WidgetTester tester, [Object? result]) async {
  globalNavigatorKey.currentState!.pop(result);
  await _settle(tester);
}

Future<void> _skipPairing(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('pairing_wake_not_now')));
  await _settle(tester);
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    try {
      await ServiceManager.init();
    } catch (_) {
      // No connectivity plugin in tests; the services the pairing page reads are created first.
    }
  });
  tearDown(() {
    AnalyticsManager.resetForTesting();
    RetentionTuning.resetForTesting();
  });

  const resume = 'onboarding/pocket/v3/resumeStep/$_uid';
  const paywall = 'onboarding/signupPaywall/$_uid';
  const downsell = 'onboarding/trialUpsell/$_uid';
  const bypassed = 'onboarding/pocket/v3/voiceStepBypassed/$_uid';
  const consent = ['Onboarding Step AI Consent Completed', 'Onboarding Step Completed'];
  const opened = ['Paywall Variant Shown', 'Paywall Opened'];

  testWidgets('Stripe: paywall, downsell, then the steps; a relaunch offers neither again', (tester) async {
    final world = await _signUp(tester, _World());
    expect(await world.stored(), {resume: _pairingStep});
    expect(await world.events(tester), isEmpty);

    await _agree(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(find.byType(PocketOnboardingFlow), findsNothing);
    expect(await world.stored(), {resume: _pairingStep});
    expect(await world.events(tester), [...consent, ...opened]);

    await _close(tester);
    expect(find.byType(TrialUpsellContent), findsOneWidget);
    expect(find.byType(PocketOnboardingFlow), findsNothing);
    expect(await world.stored(), {resume: _pairingStep, paywall: 'closed'});
    expect(await world.events(tester), [...consent, ...opened, 'Trial Upsell Shown']);

    await _close(tester, false);
    expect(find.byType(PocketPairingStep), findsOneWidget);
    expect(await world.stored(), {resume: _pairingStep, paywall: 'closed', downsell: true});
    const offered = [...consent, ...opened, 'Trial Upsell Shown', 'Trial Upsell Declined'];
    expect(await world.events(tester), offered);

    await _relaunch(tester, world);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byType(TrialUpsellContent), findsNothing);
    expect(find.byType(PocketPairingStep), findsOneWidget);
    expect(await world.stored(), {resume: _pairingStep, paywall: 'closed', downsell: true});
    expect(await world.events(tester), offered);

    // Leaving Connect goes straight to the next step. No Omi connected, so that is past the
    // first-memory step, which could only ask to pair again.
    await _skipPairing(tester);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(find.byType(TrialUpsellContent), findsNothing);
    expect(find.byType(FoundOmiWidget), findsOneWidget);
    expect(await world.stored(), {resume: _pairingStep + 2, paywall: 'closed', downsell: true, bypassed: true});
    expect(await world.events(tester), [...offered, 'Onboarding Step Pairing Completed']);
    // The rule was never asked.
    expect(world.flags.reloads, 0);
  });

  // On a Google Play build the receipt still follows Stripe's catalog, whichever provider's price
  // the page showed. Both mismatches are shipped behavior and stay as they are.
  testWidgets('Play prices without the Stripe catalog: closing stores nothing, a relaunch offers it again',
      (tester) async {
    final world = await _signUp(tester, _World(play: FakePlayPlatform(), stripeCatalog: false));
    await _agree(tester);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(find.textContaining('₹'), findsWidgets);
    expect(await world.events(tester), [...consent, ...opened]);

    await _close(tester);
    // Google Play sells no 30-day trial: no downsell.
    expect(find.byType(TrialUpsellContent), findsNothing);
    expect(find.byType(PocketPairingStep), findsOneWidget);
    expect(await world.stored(), {resume: _pairingStep});
    expect(await world.events(tester), [...consent, ...opened]);

    await _relaunch(tester, world);
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(find.byType(PocketPairingStep), findsNothing);
    expect(await world.stored(), {resume: _pairingStep});
    expect(await world.events(tester), [...consent, ...opened, ...opened]);
    expect(world.flags.reloads, 0);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  for (final (name, platform) in [
    ('unavailable', () => FakePlayPlatform(available: false)),
    ('still loading', () => FakePlayPlatform(hang: true)),
  ]) {
    testWidgets('Stripe catalog with Play $name: closing is stored, a relaunch does not offer it again',
        (tester) async {
      final world = await _signUp(tester, _World(play: platform()));
      await _agree(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      // No price from either provider is on the page.
      expect(find.textContaining('₹'), findsNothing);
      expect(find.textContaining('269.91'), findsNothing);
      expect(await world.events(tester), [...consent, ...opened]);

      await _close(tester);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(await world.stored(), {resume: _pairingStep, paywall: 'closed'});
      expect(await world.events(tester), [...consent, ...opened]);

      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(await world.stored(), {resume: _pairingStep, paywall: 'closed'});
      expect(await world.events(tester), [...consent, ...opened]);
      expect(world.flags.reloads, 0);

      // Past Play's own wait for an answer, so nothing is left running.
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 11));
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));
  }

  // Which of the two orders a run gets (`onboarding_connect_first`, a percent of accounts), after the
  // paywall was answered.
  group('the order given out', () {
    final prefs = SharedPreferencesUtil();
    final gateStep = DeviceGateFlow.resumeKey(_uid);
    Future<void> connectFirstStep(DeviceGateFlowStep step) => prefs.saveString(gateStep, step.name);

    Future<_World> start(WidgetTester tester, {required int percent, Future<void> Function()? stored}) async {
      final world = await _signUp(tester, _World(), stored: () async {
        await prefs.saveString(paywall, 'closed');
        await prefs.saveBool(downsell, true);
        await stored?.call();
      });
      RetentionTuning.apply({'onboarding_connect_first': percent});
      await _agree(tester);
      await world.events(tester);
      return world;
    }

    Future<void> expectOrder(WidgetTester tester, _World world,
        {required bool connectFirst, List<Object?>? shown}) async {
      expect(find.byType(DeviceGateFlow), connectFirst ? findsOneWidget : findsNothing);
      expect(find.byType(PocketOnboardingFlow), connectFirst ? findsNothing : findsOneWidget);
      await world.events(tester);
      expect(world.flags.orders, shown);
    }

    testWidgets('100: a new run starts with an Omi, and says so once', (tester) async {
      final world = await start(tester, percent: 100);
      await expectOrder(tester, world, connectFirst: true, shown: ['connect_first']);
    });

    testWidgets('0: the shipped order, and nothing is counted', (tester) async {
      final world = await start(tester, percent: 0);
      await expectOrder(tester, world, connectFirst: false, shown: []);
    });

    testWidgets('an account outside the share gets the shipped order and is counted there', (tester) async {
      var share = 100;
      SharedPreferences.setMockInitialValues({'uid': _uid});
      await SharedPreferencesUtil.init();
      while (share > 1) {
        RetentionTuning.apply({'onboarding_connect_first': share});
        if (!RetentionTuning.picks(RetentionKnob.onboardingConnectFirst)) break;
        share--;
      }
      RetentionTuning.resetForTesting();
      final world = await start(tester, percent: share);
      await expectOrder(tester, world, connectFirst: false, shown: ['previous']);
    });

    testWidgets('a run that began in the shipped order ends in it, and is not counted as new', (tester) async {
      final world = await start(tester, percent: 100, stored: () => prefs.saveInt(resume, _pairingStep));
      await expectOrder(tester, world, connectFirst: false, shown: []);
    });

    testWidgets('a run past Connect ends in the order it began in with the switch off', (tester) async {
      final world = await start(tester, percent: 0, stored: () => connectFirstStep(DeviceGateFlowStep.name));
      await expectOrder(tester, world, connectFirst: true, shown: []);
    });

    testWidgets('a relaunch before Connect is the same run: not counted again', (tester) async {
      final world = await start(tester, percent: 100, stored: () => connectFirstStep(DeviceGateFlowStep.language));
      await expectOrder(tester, world, connectFirst: true, shown: []);
    });
  });
}
