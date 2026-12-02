import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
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
import 'package:omi/services/services.dart';

// The order of the experiment that offers the trial after the Connect step, through the real
// wrapper: no paywall at sign-up, the same paywall when the reader leaves pairing (paired or not),
// then the 30-day downsell, then the next step. A relaunch never shows it twice or moves it.
// The stored keys are spelled out so this file also runs against a build without that order.

const _uid = 'u1';
const _placementKey = 'onboarding/trialPaywallPlacement/$_uid';
const _paywallKey = 'onboarding/signupPaywall/$_uid';
const _upsellKey = 'onboarding/trialUpsell/$_uid';
const _resumeKey = 'onboarding/pocket/v3/resumeStep/$_uid';
const _pairingStep = 4;
const _firstMemoryStep = 5;

final class _SignedInGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: _uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

final _plans = <String, dynamic>{
  'plans': [
    {'id': 'price_month', 'plan_id': 'unlimited_v2', 'interval': 'month', 'unit_amount': 2999, 'currency': 'usd'},
    {'id': 'price_year', 'plan_id': 'unlimited_v2', 'interval': 'year', 'unit_amount': 26991, 'currency': 'usd'},
  ],
};

class _OfflineHomeProvider extends HomeProvider {
  @override
  Future setupHasSpeakerProfile() async {}
}

/// The step after pairing reads these; with no Omi connected it only asks for one and uses neither.
class _IdleCapture extends ChangeNotifier implements CaptureProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoConversations extends ChangeNotifier implements ConversationProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

UsageProvider _trialEligibleFreeReader() => UsageProvider()
  ..debugSetSubscription(UserSubscriptionResponse(
    trialEligible: true,
    subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
    transcriptionSecondsUsed: 0,
    transcriptionSecondsLimit: 18000,
    wordsTranscribedUsed: 0,
    wordsTranscribedLimit: 0,
    insightsGainedUsed: 0,
    insightsGainedLimit: 0,
    showSubscriptionUi: true,
  ))
  ..debugSetAvailablePlans(_plans);

Future<void> _settle(WidgetTester tester) async {
  for (var i = 0; i < 20; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _launch(WidgetTester tester, {required int step, Map<String, Object> stored = const {}}) async {
  // A phone-sized surface: the wake screen's Not Now sits below the default 800x600 test window.
  tester.view.physicalSize = const Size(1179, 2556);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  SharedPreferencesUtil().uid = _uid;
  SharedPreferencesUtil().aiConsentGiven = true;
  SharedPreferencesUtil().onboardingCompleted = false;
  await SharedPreferencesUtil().saveInt(_resumeKey, step);
  for (final entry in stored.entries) {
    final value = entry.value;
    if (value is bool) await SharedPreferencesUtil().saveBool(entry.key, value);
    if (value is String) await SharedPreferencesUtil().saveString(entry.key, value);
  }
  AuthService.installLocalHarnessTokenGateway(_SignedInGateway());
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: _trialEligibleFreeReader()),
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

  group('offer after the Connect step', () {
    testWidgets('no paywall at sign-up: the run opens on its step', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {_placementKey: 'after_connect'});
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
    });

    testWidgets('skipping pairing shows the paywall, and the next step waits for it', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {_placementKey: 'after_connect'});
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(tester.widget<TrialPaywallPage>(find.byType(TrialPaywallPage)).source, 'onboarding');
      expect(find.byType(FirstMemoryStep), findsNothing);
      // Still unanswered: a kill here resumes on pairing and offers it again after it.
      expect(SharedPreferencesUtil().getInt(_resumeKey), _pairingStep);
      expect(SharedPreferencesUtil().getString(_paywallKey), isEmpty);
    });

    testWidgets('pairing an Omi shows the same paywall', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {_placementKey: 'after_connect'});
      tester.widget<PocketPairingStep>(find.byType(PocketPairingStep)).onDone(true);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(FirstMemoryStep), findsNothing);
    });

    testWidgets('closing it offers the 30-day downsell, then the first-memory step', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {_placementKey: 'after_connect'});
      await _skipPairing(tester);
      globalNavigatorKey.currentState!.pop();
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(SharedPreferencesUtil().getString(_paywallKey), 'closed');
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      expect(find.byType(FirstMemoryStep), findsNothing);

      globalNavigatorKey.currentState!.pop(false);
      await _settle(tester);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(SharedPreferencesUtil().getBool(_upsellKey), isTrue);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
      expect(SharedPreferencesUtil().getInt(_resumeKey), _firstMemoryStep);
    });

    testWidgets('a relaunch after both were left does not offer them again', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {
        _placementKey: 'after_connect',
        _paywallKey: 'closed',
        _upsellKey: true,
      });
      expect(find.byType(TrialPaywallPage), findsNothing);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
    });

    testWidgets('a relaunch past the Connect step with no answer offers it before the step', (tester) async {
      await _launch(tester, step: _firstMemoryStep, stored: {_placementKey: 'after_connect'});
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
    });

    testWidgets('a relaunch past the Connect step after an answer goes straight to the step', (tester) async {
      await _launch(tester, step: _firstMemoryStep, stored: {
        _placementKey: 'after_connect',
        _paywallKey: 'closed',
        _upsellKey: true,
      });
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
    });
  });

  group('offer at sign-up (shipped order)', () {
    testWidgets('nothing stored and no flag: the paywall is the first thing shown', (tester) async {
      await _launch(tester, step: _pairingStep);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
      // No rule answered: the run keeps the sign-up order and is not counted as assigned.
      expect(SharedPreferencesUtil().getString(_placementKey), anyOf(isEmpty, 'unassigned'));
    });

    testWidgets('leaving pairing shows no paywall', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed', _upsellKey: true});
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
    });
  });
}
