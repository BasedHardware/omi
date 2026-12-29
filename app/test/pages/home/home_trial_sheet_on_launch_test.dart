import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/home/home_trial_sheet_on_launch.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/utils/first_run_launch.dart';

UserSubscriptionResponse _plan({bool eligible = true}) => UserSubscriptionResponse(
      trialEligible: eligible,
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    );

class _Usage extends UsageProvider {
  @override
  bool get mayOfferNewOwnerPrice => false;

  late final fetched = Completer<void>();
  late final catalog = Completer<void>();
  int loads = 0;

  @override
  Future<void> loadAvailablePlans() {
    loads++;
    return catalog.future;
  }

  int reads = 0;

  @override
  Future<void> fetchSubscription({bool fresh = false}) {
    reads++;
    return fetched.future;
  }
}

void main() {
  late _Usage usage;
  late HomeProvider home;
  late int decisions;
  final navigator = globalNavigatorKey;
  bool pending() => SharedPreferencesUtil().homeTrialSheetPending;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().homeTrialSheetPending = true;
    usage = _Usage()..debugSetSubscription(_plan());
    home = HomeProvider();

    OnboardingPaywallTests.debugRead = ({required assign}) async => const OnboardingPaywallArms();
    decisions = 0;
    PaywallRouter.superwallForTesting = (_, source) async {
      expect(source, 'home_next_launch');
      decisions++;
      return true;
    };
    PaywallRouter.superwallPageForTesting =
        ({required source, onPresented, onOfferPresented}) => const Scaffold(body: Text('Superwall'));
  });

  tearDown(() {
    PaywallRouter.superwallForTesting = null;
    PaywallRouter.superwallPageForTesting = null;
    FirstRunLaunch.reset();
    PromptQueue.instance.reset();
    OnboardingPaywallTests.debugRead = null;
  });

  Future<void> mount(WidgetTester tester) async {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ChangeNotifierProvider<HomeProvider>.value(value: home),
      ],
      child: MaterialApp(
        navigatorKey: navigator,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const HomeTrialSheetOnLaunch(child: Scaffold(body: Text('Home'))),
      ),
    ));
  }

  void background(WidgetTester tester) {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
  }

  void foreground(WidgetTester tester) {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  }

  Future<void> resume(WidgetTester tester) async {
    foreground(tester);
    await tester.pumpAndSettle();
  }

  Future<void> launch(WidgetTester tester) async {
    await mount(tester);
    await tester.pump(const Duration(milliseconds: 1500));
    await tester.pump();
  }

  void useSuperwallPage(Future<bool> Function(BuildContext) prepare) {
    PaywallRouter.superwallPageForTesting = ({required source, onPresented, onOfferPresented}) => SuperwallPaywallPage(
          source: source,
          prepare: prepare,
          paywall: (callbacks) {
            WidgetsBinding.instance.addPostFrameCallback((_) => callbacks.onPresent(1, 2));
            return const Text('Embedded');
          },
        );
  }

  void provideCatalog() {
    usage.debugSetAvailablePlans({
      'plans': [
        {'plan_id': 'unlimited_v2', 'interval': 'year', 'id': 'test', 'unit_amount': 100}
      ]
    });
    usage.catalog.complete();
  }

  testWidgets('cold start in background keeps the offer through the SDK timeout, resumes once', (tester) async {
    await mount(tester);
    background(tester);
    await tester.pump(const Duration(seconds: 10));
    expect(pending(), isTrue);
    expect(decisions, 0);
    await resume(tester);
    expect(find.text('Superwall'), findsOneWidget);
    expect(pending(), isFalse);
    navigator.currentState!.pop(false);
    await tester.pumpAndSettle();
    background(tester);
    await resume(tester);
    expect(decisions, 1);
    expect(find.text('Home'), findsOneWidget);
  });

  testWidgets('a subscription fetched while paused waits for resume', (tester) async {
    usage.debugSetSubscription(null);
    await launch(tester);
    expect(usage.reads, 1);
    background(tester);
    usage.debugSetSubscription(_plan());
    usage.fetched.complete();
    await tester.pump();
    expect(decisions, 0);
    expect(pending(), isTrue);
    await resume(tester);
    expect(find.text('Superwall'), findsOneWidget);
    expect(usage.reads, 1);
  });

  testWidgets('resuming during a slow subscription check does not start a second check', (tester) async {
    usage.debugSetSubscription(null);
    await launch(tester);
    background(tester);
    await resume(tester);
    expect(usage.reads, 1);
    await tester.pump(const Duration(seconds: 7));
    expect(pending(), isTrue);
    expect(decisions, 0);
  });

  for (final enrolled in [true, false]) {
    testWidgets('pause during routing preserves both launch paths (Superwall: $enrolled)', (tester) async {
      final decision = Completer<bool>();
      PaywallRouter.superwallForTesting = (_, source) {
        decisions++;
        return decision.future;
      };
      await launch(tester);
      expect(decisions, 1);
      background(tester);
      decision.complete(enrolled);
      await tester.pump();
      expect(pending(), isTrue);
      expect(navigator.currentState!.canPop(), isFalse);
      await resume(tester);
      expect(decisions, 2);
      expect(pending(), isFalse);
      expect(enrolled ? find.text('Superwall') : find.byType(TrialPaywallPage), findsOneWidget);
    });
  }

  testWidgets('a sent code with no answer keeps the offer for later, unshown and unused', (tester) async {
    usage.addPendingCode('OMI-TEST-CODE');
    await launch(tester);
    expect(decisions, 0);
    expect(pending(), isTrue);
    expect(find.byType(TrialPaywallPage), findsNothing);
    usage.removePendingCode('OMI-TEST-CODE');
    background(tester);
    await resume(tester);
    expect(find.text('Superwall'), findsOneWidget);
    expect(pending(), isFalse);
  });

  testWidgets('a code sent during the placement check keeps the offer too', (tester) async {
    final decision = Completer<bool>();
    PaywallRouter.superwallForTesting = (_, source) => decision.future;
    await launch(tester);
    usage.addPendingCode('OMI-TEST-CODE');
    decision.complete(true);
    await tester.pumpAndSettle();
    expect(find.text('Superwall'), findsNothing);
    expect(find.byType(TrialPaywallPage), findsNothing);
    expect(pending(), isTrue);
  });

  testWidgets('does not cover a route opened during the placement check', (tester) async {
    final decision = Completer<bool>();
    PaywallRouter.superwallForTesting = (_, source) => decision.future;
    await launch(tester);
    navigator.currentState!.push(MaterialPageRoute<void>(builder: (_) => const Text('Detail')));
    decision.complete(true);
    await tester.pumpAndSettle();
    background(tester);
    await resume(tester);
    expect(find.text('Detail'), findsOneWidget);
    expect(pending(), isTrue);
  });

  testWidgets('does not show over Tasks or during the onboarding launch', (tester) async {
    home.selectedIndex = HomeProvider.tasksTab;
    await launch(tester);
    expect(decisions, 0);
    await tester.pumpWidget(const SizedBox.shrink());
    home.selectedIndex = HomeProvider.homeTab;
    FirstRunLaunch.captureAtLaunch(onboardingCompleted: false);
    await launch(tester);
    background(tester);
    await resume(tester);
    expect(decisions, 0);
    expect(pending(), isTrue);
  });

  testWidgets('eligibility lost while routing suppresses both pages', (tester) async {
    final decision = Completer<bool>();
    PaywallRouter.superwallForTesting = (_, source) => decision.future;
    await launch(tester);
    usage.debugSetSubscription(_plan(eligible: false));
    decision.complete(true);
    await tester.pumpAndSettle();
    expect(navigator.currentState!.canPop(), isFalse);
    expect(pending(), isFalse);
  });

  testWidgets('a prompt held during recording is removed when Home unmounts', (tester) async {
    PromptQueue.instance.blocked = () => true;
    await launch(tester);
    expect(PromptQueue.instance.pendingIds, ['home_next_launch']);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(PromptQueue.instance.pendingIds, isEmpty);
    expect(pending(), isTrue);
  });

  testWidgets('a quick resume shares the in-flight catalog and prepares the SDK once', (tester) async {
    var prepares = 0;
    useSuperwallPage((_) async {
      prepares++;
      return true;
    });
    await launch(tester);
    expect(usage.loads, 1);
    background(tester);
    foreground(tester);
    await tester.pump();
    provideCatalog();
    await tester.pumpAndSettle();
    expect(find.text('Embedded'), findsOneWidget);
    expect(usage.loads, 1);
    expect(prepares, 1);
    expect(decisions, 1);
    navigator.currentState!.pop(true);
    await tester.pumpAndSettle();
  });

  testWidgets('a stale SDK timeout cannot close the resumed Home paywall', (tester) async {
    final first = Completer<bool>();
    var prepares = 0;
    useSuperwallPage((_) => ++prepares == 1 ? first.future : Future.value(true));
    provideCatalog();
    await launch(tester);
    expect(prepares, 1);
    background(tester);
    await tester.pump(const Duration(seconds: 10));
    expect(navigator.currentState!.canPop(), isTrue);
    foreground(tester);
    await tester.pump();
    first.complete(false);
    await tester.pumpAndSettle();
    expect(prepares, 2);
    expect(decisions, 1);
    expect(find.text('Embedded'), findsOneWidget);
    navigator.currentState!.pop(true);
    await tester.pumpAndSettle();
  });

  testWidgets('a real foreground failure still opens the trial page once', (tester) async {
    useSuperwallPage((_) async => false);
    provideCatalog();
    await launch(tester);
    await tester.pumpAndSettle();
    expect(find.byType(TrialPaywallPage), findsOneWidget);
    expect(pending(), isFalse);
    navigator.currentState!.pop(true);
    await tester.pumpAndSettle();
    background(tester);
    await resume(tester);
    expect(decisions, 1);
    expect(find.text('Home'), findsOneWidget);
  });

  testWidgets('a late SDK failure never pops a newer route or stacks a fallback on it', (tester) async {
    final ready = Completer<bool>();
    useSuperwallPage((_) => ready.future);
    provideCatalog();
    await launch(tester);
    navigator.currentState!.push(MaterialPageRoute<void>(builder: (_) => const Text('Detail')));
    ready.complete(false);
    await tester.pumpAndSettle();
    expect(find.text('Detail'), findsOneWidget);
    navigator.currentState!.pop();
    await tester.pumpAndSettle();
    expect(find.text('Home'), findsOneWidget);
  });
}
