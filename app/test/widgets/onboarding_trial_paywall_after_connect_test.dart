import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/onboarding/ai_tools/ai_tools_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_flow.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_waiting_room.dart';
import 'package:omi/pages/onboarding/first_memory/first_memory_step.dart';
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
import 'package:omi/services/experiments/onboarding_paywall_hard_position.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/services.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/enums.dart';

// The experiment that offers the trial after the Connect step (and the `both` arm that offers it at
// sign-up and again after Connect), through the real wrapper, the real analytics manager, a
// subscription the test controls and a fake of the server that assigns the arm:
//  - only the server's answer on the consent screen enrolls a run, and only an enrolled run is an
//    exposure;
//  - after Connect the same paywall and downsell show once, to a reader who is still eligible and
//    still in the arm on the server, and a relaunch at any point neither repeats Connect nor counts
//    an offer twice.
// The shipped sign-up order is pinned on its own in onboarding_signup_order_parity_test.dart.
//
// The last group is the hard/soft, start/end test on the same wrapper: where its plan puts the
// paywall, and that a hard one holds the reader only while the server keeps saying so.

const _flag = 'onboarding-trial-paywall-after-connect';
const _hardFlag = 'onboarding-paywall-hard-position';
const _softStart =
    OnboardingPaywallPlan(arm: 'soft_start', position: OnboardingPaywallPosition.start, dismissible: true);
const _hardStart =
    OnboardingPaywallPlan(arm: 'hard_start', position: OnboardingPaywallPosition.start, dismissible: false);
const _hardAfterConnect = OnboardingPaywallPlan(
    arm: 'hard_after_connect', position: OnboardingPaywallPosition.afterConnect, dismissible: false);
const _softEnd = OnboardingPaywallPlan(arm: 'soft_end', position: OnboardingPaywallPosition.end, dismissible: true);
const _hardEnd = OnboardingPaywallPlan(arm: 'hard_end', position: OnboardingPaywallPosition.end, dismissible: false);

/// The last onboarding step (AI tools); leaving it finishes onboarding.
const _lastStep = 8;
// The server splits enrolled accounts; the fake below puts these accounts in these arms.
const _afterConnectUid = 'u3';
const _signupUid = 'u1';
const _bothUid = 'u9';
const _serverArms = {_afterConnectUid: 'after_connect', 'u6': 'after_connect', _bothUid: 'both'};
const _pairingStep = 4;
const _firstMemoryStep = 5;

/// With no Omi connected the flow goes past the first-memory step (it could only ask to pair again).
const _foundOmiStep = 6;

String _placementKey(String uid) => 'onboarding/trialPaywallPlacement/$uid';
String _paywallKey(String uid) => 'onboarding/signupPaywall/$uid';
String _upsellKey(String uid) => 'onboarding/trialUpsell/$uid';
String _secondPaywallKey(String uid) => 'onboarding/secondPaywall/$uid';
String _planKey(String uid) => 'onboarding/paywallPlan/$uid';
String _resumeKey(String uid) => 'onboarding/pocket/v3/resumeStep/$uid';
String _bypassKey(String uid) => 'onboarding/pocket/v3/voiceStepBypassed/$uid';

/// No session: onboarding's completion cannot be saved, so a run that reaches its end stays on its
/// last step instead of routing Home.
final class _NoSessionGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => null;

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

final class _SignedInGateway implements AuthTokenGateway {
  _SignedInGateway(this.uid);
  final String uid;

  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);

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

/// The first-memory step reads these when an Omi connected; without one the flow goes past it. A
/// connected Omi streams, with nothing said yet.
class _IdleCapture extends ChangeNotifier implements CaptureProvider {
  @override
  RecordingState get recordingState => RecordingState.deviceRecord;

  @override
  List<TranscriptSegment> get segments => const [];

  @override
  bool get isPaused => false;

  @override
  bool suppressShortCaptureNotice = false;

  @override
  Future<void> suspendBatchModeForOnboarding() async {}

  @override
  Future<void> restoreBatchModeAfterOnboarding() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoConversations extends ChangeNotifier implements ConversationProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

UserSubscriptionResponse _subscription({PlanType plan = PlanType.basic, bool trialEligible = true}) =>
    UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
    );

/// The catalog is what the test's [_World] has; nothing is fetched.
class _Usage extends UsageProvider {
  _Usage(this.world) : super(subscriptionRequest: world.account.read);
  final _World world;

  @override
  Future<void> loadAvailablePlans() async {
    if (world.catalog != null) debugSetAvailablePlans(world.catalog);
  }
}

/// The account's plan on the server, as the app's subscription read sees it.
class _Account {
  UserSubscriptionResponse? plan = _subscription();
  bool offline = false;
  Completer<void>? hold;
  int reads = 0;

  Future<UserSubscriptionResponse?> read() async {
    reads++;
    await hold?.future;
    if (offline) throw Exception('offline');
    return plan;
  }
}

/// The flag store behind the analytics manager: what the last good reload kept for the account
/// ([cached]) and what the next reload does ([reload]: true stored a fresh answer, false failed).
class _FlagStore
    implements
        AnalyticsAdapter,
        AnalyticsDeliveryAdapter,
        AnalyticsIdentityAdapter,
        AnalyticsFeatureFlagAdapter,
        AnalyticsBooleanFlagAdapter,
        AnalyticsResolvedFlagAdapter {
  bool cached = false;
  Future<bool> Function() reload = () async => true;
  int reloads = 0;
  final events = <(String, Map<String, Object>)>[];

  /// Holds the analytics identity unsettled until completed.
  Completer<void>? identityHold;

  /// The identity the SDK ends up with, when it is not the account that signed in.
  String? settlesAs;
  bool _initialized = false;

  /// The rule is active and enrolls this account.
  void enroll() => this
    ..cached = true
    ..reload = () async => true;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async => _initialized = true;

  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      events.add((eventName, Map.of(properties ?? {})));

  @override
  Future<void> deliver({required String eventName, required Map<String, Object> properties}) async =>
      events.add((eventName, Map.of(properties)));

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async {
    await identityHold?.future;
    return settlesAs ?? identity ?? 'anonymous';
  }

  @override
  bool isBooleanFeatureEnabledCached(String key) => key == _flag && cached;

  @override
  Future<bool> isBooleanFeatureEnabled(String key) async => isBooleanFeatureEnabledCached(key);

  @override
  Future<bool> isFeatureEnabled(String key) async => isBooleanFeatureEnabledCached(key);

  /// The store answers every registered key, so the kept answer is never "unknown".
  @override
  Future<bool?> resolvedFeatureEnabled(String key) async => key == _flag ? cached : null;

  @override
  Future<bool> reloadFeatureFlags() {
    reloads++;
    return reload();
  }

  @override
  Future<Object?> getFeatureFlagPayload(String key) async => null;

  @override
  Future<String?> getFeatureFlagVariant(String key) async => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The server's experiment arms for the account (`POST /v1/payments/onboarding-paywall-tests`): [arm]
/// while the rule enrolls it, null otherwise. Every read is recorded with whether it may assign.
class _Server {
  String? arm;

  /// The hard/soft, start/end plan while its rule enrolls the account; the server then sends no [arm].
  OnboardingPaywallPlan? plan;
  bool offline = false;
  Completer<void>? hold;
  final asks = <bool>[];

  Future<OnboardingPaywallArms?> read({required bool assign}) async {
    asks.add(assign);
    await hold?.future;
    if (offline) return null;
    return OnboardingPaywallArms(placement: plan == null ? arm : null, hardPosition: plan);
  }
}

class _World {
  _World(this.uid);
  final String uid;
  final account = _Account();
  final flags = _FlagStore();
  final server = _Server();

  /// The rule is active and enrolls this account, in the arm the server's split gives it.
  void enroll() => server.arm = _serverArms[uid] ?? 'signup';
  late UsageProvider usage;

  /// The pendant connection as the app sees it; it lives as long as one launch, like the app's.
  late DeviceProvider devices;

  /// The Omi is connected when the next launch starts.
  bool omiAtLaunch = false;

  /// A phone-sized surface. The first-memory step's rows are laid out in the test font, whose glyphs
  /// are wider than the app's, so tests that open it use a wider one.
  Size surface = const Size(1179, 2556);

  /// The Omi is connected (true) or gone (false), as when it connects or drops mid-step.
  void omi(bool connected) {
    devices.connectedDevice = connected ? BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40) : null;
    // Through the provider's setter, so listeners (the pairing step) hear it as they do in the app.
    devices.setIsConnected(connected);
  }

  /// Stripe's catalog as the app can load it; null is a catalog that does not load.
  Map<String, dynamic>? catalog = _plans;

  String stored(String Function(String) key) => SharedPreferencesUtil().getString(key(uid));

  /// Every key onboarding keeps on disk for the account.
  Future<Set<String>> keys() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    return {
      for (final key in prefs.getKeys())
        if (key.startsWith('onboarding/') && key != _resumeKey(uid)) key,
    };
  }

  int get resumeStep => SharedPreferencesUtil().getInt(_resumeKey(uid), defaultValue: -1);
  int count(String event) => flags.events.where((e) => e.$1 == event).length;
  List<Object?> get exposures => exposuresOf(_flag);
  List<Object?> exposuresOf(String flag) => [
        for (final e in flags.events)
          if (e.$1 == r'$feature_flag_called' && e.$2[r'$feature_flag'] == flag) e.$2[r'$feature_flag_response'],
      ];
}

Future<void> _settle(WidgetTester tester, [int ticks = 20]) async {
  for (var i = 0; i < ticks; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// Delivers what the app tracked so far to [_FlagStore.events].
Future<void> _deliver(WidgetTester tester) async {
  for (var i = 0; i < 5 && AnalyticsManager.queuedEventCountForTesting > 0; i++) {
    await AnalyticsManager.flushPending(force: true);
    await tester.pump();
  }
}

/// One app launch for a signed-in account: a new process has no subscription until it reads one.
/// [subscriptionRead] false leaves that read to the app (the launch-time read has not landed yet).
Future<void> _boot(WidgetTester tester, _World world, {bool subscriptionRead = true}) async {
  // A phone-sized surface: the wake screen's Not Now sits below the default 800x600 test window.
  tester.view.physicalSize = world.surface;
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  AuthService.installLocalHarnessTokenGateway(_SignedInGateway(world.uid));
  world.usage = _Usage(world);
  world.devices = DeviceProvider();
  if (world.omiAtLaunch) world.omi(true);
  if (world.catalog != null) world.usage.debugSetAvailablePlans(world.catalog);
  if (subscriptionRead) await world.usage.fetchSubscription();
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<UsageProvider>.value(value: world.usage),
      ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHomeProvider()),
      ChangeNotifierProvider<DeviceProvider>.value(value: world.devices),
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

/// A new account's first launch of this onboarding run. [consent] false starts on the consent
/// screen (where enrollment is looked up); true starts where a relaunch after consent does.
Future<_World> _launch(
  WidgetTester tester, {
  String uid = _signupUid,
  bool consent = true,
  int? step,
  Map<String Function(String), Object> stored = const {},
  void Function(_World world)? arrange,
  bool subscriptionRead = true,
}) async {
  final world = _World(uid);
  // A run that already has its arm on the phone is in that arm on the server too, unless a test says.
  final storedArm = stored[_placementKey];
  if (storedArm is String) world.server.arm = storedArm;
  final storedPlan = stored[_planKey];
  if (storedPlan is String) world.server.plan = OnboardingPaywallPlan.decode(storedPlan);
  arrange?.call(world);
  OnboardingPaywallTests.debugRead = world.server.read;
  SharedPreferences.setMockInitialValues({});
  await SharedPreferencesUtil.init();
  SharedPreferencesUtil().uid = uid;
  SharedPreferencesUtil().aiConsentGiven = consent;
  SharedPreferencesUtil().onboardingCompleted = false;
  if (step != null) await SharedPreferencesUtil().saveInt(_resumeKey(uid), step);
  for (final entry in stored.entries) {
    final value = entry.value;
    if (value is bool) await SharedPreferencesUtil().saveBool(entry.key(uid), value);
    if (value is String) await SharedPreferencesUtil().saveString(entry.key(uid), value);
  }
  AnalyticsManager.resetForTesting();
  PackageInfo.setMockInitialValues(
      appName: 'Test', packageName: 'test', version: '1', buildNumber: '1', buildSignature: '');
  AnalyticsManager.configure(world.flags);
  await tester.runAsync(() async {
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity(uid);
    await Future<void>.delayed(Duration.zero);
  });
  await _boot(tester, world, subscriptionRead: subscriptionRead);
  return world;
}

/// The app is killed and opened again: what reached storage stays, everything in memory is gone.
Future<void> _relaunch(WidgetTester tester, _World world, {bool subscriptionRead = true}) async {
  await tester.pumpWidget(const SizedBox.shrink());
  final prefs = await SharedPreferences.getInstance();
  SharedPreferences.setMockInitialValues({for (final key in prefs.getKeys()) key: prefs.get(key)!});
  await SharedPreferencesUtil.init();
  await _boot(tester, world, subscriptionRead: subscriptionRead);
}

/// The analytics identity, held so far, settles.
Future<void> _identitySettles(WidgetTester tester, _World world) async {
  world.flags.identityHold!.complete();
  await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
  await _settle(tester, 3);
}

Future<void> _agree(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('ai_consent_agree')));
  await tester.pump();
}

Future<void> _skipPairing(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('pairing_wake_not_now')));
  await _settle(tester);
}

Future<void> _close(WidgetTester tester, [Object? result]) async {
  globalNavigatorKey.currentState!.pop(result);
  await _settle(tester);
}

const _afterConnect = <String Function(String), Object>{_placementKey: 'after_connect'};

void _wide(_World world) => world.surface = const Size(2400, 2556);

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
    RetentionTuning.resetForTesting();
    AnalyticsManager.resetForTesting();
    OnboardingTrialPaywallPlacement.resetForTesting();
    OnboardingPaywallHardPosition.resetForTesting();
    OnboardingPaywallTests.debugRead = null;
  });

  group('offer after the Connect step', () {
    testWidgets('no paywall at sign-up: the run opens on its step', (tester) async {
      await _launch(tester, step: _pairingStep, stored: _afterConnect);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
    });

    testWidgets('skipping pairing shows the paywall, and the next step waits for it', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(tester.widget<TrialPaywallPage>(find.byType(TrialPaywallPage)).source, 'onboarding');
      expect(find.byType(FoundOmiWidget), findsNothing);
      // Connect is done and the offer is on screen, each stored on its own: a kill here comes back
      // to this paywall, not to Connect.
      expect(world.resumeStep, _firstMemoryStep);
      expect(world.stored(_paywallKey), 'presented');
    });

    testWidgets('pairing an Omi shows the same paywall', (tester) async {
      await _launch(tester, step: _pairingStep, stored: _afterConnect);
      tester.widget<PocketPairingStep>(find.byType(PocketPairingStep)).onDone(true);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(FoundOmiWidget), findsNothing);
    });

    testWidgets('leaving pairing twice in a row shows one paywall and nothing on top of it', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      final pairing = tester.widget<PocketPairingStep>(find.byType(PocketPairingStep));
      pairing.onDone(false);
      pairing.onDone(false);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(TrialUpsellContent), findsNothing);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Onboarding Step Pairing Completed'), 1);
    });

    testWidgets('system Back to Connect after both offers, then Not Now again: on to the next step, nothing twice',
        (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      await _close(tester);
      await _close(tester, false);
      expect(find.byType(FoundOmiWidget), findsOneWidget);

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(find.byType(FoundOmiWidget), findsNothing);

      await _skipPairing(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(find.byType(PocketPairingStep), findsNothing);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
      // The reader left Connect twice, one tap each time.
      expect(world.count('Onboarding Step Pairing Completed'), 2);
    });

    testWidgets('system Back to Connect while the paywall has no answer yet: leaving Connect again goes on',
        (tester) async {
      // Prices never loaded, so closing the paywall is not an answer and there is no downsell.
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect, arrange: (w) => w.catalog = null);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await _close(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_paywallKey), 'presented');

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      await _skipPairing(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
    });

    testWidgets('closing it offers the 30-day downsell, then the first-memory step', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      await _close(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(world.stored(_paywallKey), 'closed');
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      expect(find.byType(FoundOmiWidget), findsNothing);

      await _close(tester, false);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(SharedPreferencesUtil().getBool(_upsellKey(world.uid)), isTrue);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.resumeStep, _foundOmiStep);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Paywall Variant Shown'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
    });

    testWidgets('a relaunch on Connect after both were left does not offer them again', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {
        _placementKey: 'after_connect',
        _paywallKey: 'closed',
        _upsellKey: true,
      });
      expect(find.byType(TrialPaywallPage), findsNothing);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });
  });

  group('a relaunch after leaving Connect', () {
    testWidgets('killed while the plan was being read: the paywall comes first, counted once', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      // The plan is read again when the reader leaves Connect; the app dies while that is in flight.
      final held = world.account.hold = Completer<void>();
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(world.resumeStep, _firstMemoryStep);
      expect(world.stored(_paywallKey), isEmpty);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 0);

      world.account.hold = null;
      await tester.pumpWidget(const SizedBox.shrink());
      held.complete();
      await _relaunch(tester, world);
      expect(find.byType(PocketPairingStep), findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(FoundOmiWidget), findsNothing);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Paywall Variant Shown'), 1);
    });

    testWidgets('killed right after the paywall rendered: the same paywall, no Connect, no second impression',
        (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);

      await _relaunch(tester, world);
      expect(find.byType(PocketPairingStep), findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(world.stored(_placementKey), 'after_connect');
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Paywall Variant Shown'), 1);
      expect(world.count('Onboarding Device Choice'), 1);

      // It is still the unanswered offer: closing it is stored and leads to the downsell.
      await _close(tester);
      expect(world.stored(_paywallKey), 'closed');
      expect(find.byType(TrialUpsellContent), findsOneWidget);
    });

    testWidgets('killed with the downsell open: the same sheet, no paywall, no Connect, counted once', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      await _close(tester);
      expect(find.byType(TrialUpsellContent), findsOneWidget);

      await _relaunch(tester, world);
      expect(find.byType(PocketPairingStep), findsNothing);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
      expect(world.count('Onboarding Device Choice'), 1);

      await _close(tester, false);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await _deliver(tester);
      expect(world.count('Trial Upsell Declined'), 1);
    });

    testWidgets('killed after the downsell was declined: straight to the next step, no plan read', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      await _close(tester);
      await _close(tester, false);
      expect(find.byType(FoundOmiWidget), findsOneWidget);

      final reads = world.account.reads;
      await _relaunch(tester, world, subscriptionRead: false);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.account.reads, reads);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
    });

    testWidgets('killed after a purchase: no offer again', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      world.account.plan = _subscription(plan: PlanType.unlimitedV2, trialEligible: false);
      await _close(tester, true);
      expect(world.stored(_paywallKey), 'purchased');
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);

      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });

    testWidgets('killed while the paywall waits for its prices: the same presentation comes back, counted once',
        (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect, arrange: (w) => w.catalog = null);
      await _skipPairing(tester);
      // The route is open with no price on it yet. It is already stored, with its arm, where it
      // was counted.
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.textContaining('269.91'), findsNothing);
      expect(await world.keys(), {_placementKey(world.uid), _paywallKey(world.uid)});
      expect(world.stored(_paywallKey), 'presented');
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Paywall Variant Shown'), 1);

      // The next launch has prices.
      world.catalog = _plans;
      await _relaunch(tester, world);
      expect(find.byType(PocketPairingStep), findsNothing);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.textContaining('269.91'), findsWidgets);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Paywall Variant Shown'), 1);

      await _close(tester);
      expect(world.stored(_paywallKey), 'closed');
      expect(find.byType(TrialUpsellContent), findsOneWidget);
    });

    testWidgets('a paywall that never showed a price is not an answer: closing it stores none, and no downsell',
        (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect, arrange: (w) => w.catalog = null);
      await _skipPairing(tester);
      await _close(tester);
      expect(world.stored(_paywallKey), 'presented');
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await _deliver(tester);
      expect(world.count('Trial Upsell Shown'), 0);
    });

    testWidgets('the enrolled sign-up arm keeps the same books: killed on its paywall, counted once', (tester) async {
      // The manager counts an exposure once per account and arm for the whole process: a fresh account.
      final world = await _launch(tester, uid: 'signup-books', step: _pairingStep, stored: {_placementKey: 'signup'});
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(world.stored(_paywallKey), 'presented');

      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Paywall Variant Shown'), 1);

      await _close(tester);
      expect(world.stored(_paywallKey), 'closed');
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _relaunch(tester, world);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _deliver(tester);
      expect(world.count('Trial Upsell Shown'), 1);
      await _close(tester, false);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(world.stored(_placementKey), 'signup');
    });
  });

  group('the plan changed while the reader was on Connect', () {
    testWidgets('the plan is read again when the reader leaves Connect', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      final reads = world.account.reads;
      await _skipPairing(tester);
      expect(world.account.reads, reads + 1);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
    });

    for (final (name, plan) in [
      ('subscribed on another device', _subscription(plan: PlanType.unlimitedV2, trialEligible: false)),
      // Trialing, past due, a scheduled cancellation, a redeemed prepaid code and a Google Play
      // subscriber all come back from the server as not eligible for a trial.
      ('is no longer eligible for a trial', _subscription(trialEligible: false)),
    ]) {
      testWidgets('a reader who $name gets no trial offer and no downsell', (tester) async {
        final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
        expect(world.usage.subscription!.trialEligible, isTrue); // what sign-up saw
        world.account.plan = plan;
        await _skipPairing(tester);
        expect(find.byType(TrialPaywallPage), findsNothing);
        expect(find.byType(TrialUpsellContent), findsNothing);
        expect(find.byType(FoundOmiWidget), findsOneWidget);
        expect(world.stored(_paywallKey), isEmpty);
        expect(SharedPreferencesUtil().getBool(_upsellKey(world.uid)), isFalse);
        await _deliver(tester);
        expect(world.count('Paywall Opened'), 0);
        expect(world.count('Trial Upsell Shown'), 0);
      });
    }

    testWidgets('a read that does not answer in time offers nothing, and its late answer opens nothing',
        (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      final held = world.account.hold = Completer<void>();
      await _skipPairing(tester);
      expect(find.byType(FoundOmiWidget), findsNothing);
      await _settle(tester, 25);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_paywallKey), isEmpty);

      held.complete();
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });

    testWidgets('a failed read offers nothing and stores nothing; the next launch asks again', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      world.account.offline = true;
      await _skipPairing(tester);
      // The plan from sign-up still says eligible, but it is not a fresh answer.
      expect(world.usage.subscription!.trialEligible, isTrue);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_paywallKey), isEmpty);

      world.account.offline = false;
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(FoundOmiWidget), findsNothing);
    });
  });

  group('both: at sign-up, and again after Connect', () {
    testWidgets('sign-up paywall and downsell, then the same paywall once more after Connect, no second downsell',
        (tester) async {
      final world = await _launch(tester, uid: _bothUid, consent: false, arrange: (world) => world.enroll());
      expect(world.stored(_placementKey), 'both');
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await _close(tester);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _close(tester, false);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);

      await SharedPreferencesUtil().saveInt(_resumeKey(world.uid), _pairingStep);
      await _relaunch(tester, world);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(tester.widget<TrialPaywallPage>(find.byType(TrialPaywallPage)).source, 'onboarding');
      await _close(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_secondPaywallKey), 'closed');
      await _deliver(tester);
      expect(world.exposures, ['both']);
      expect(world.count('Paywall Opened'), 2);
      expect(world.count('Trial Upsell Shown'), 1);
      expect(world.count('Onboarding Second Paywall Shown'), 1);
      expect(world.count('Onboarding Second Paywall Answered'), 1);
    });

    testWidgets('a purchase at sign-up: no second paywall', (tester) async {
      final world = await _launch(tester,
          uid: _bothUid, step: _pairingStep, stored: {_placementKey: 'both', _paywallKey: 'purchased'});
      world.account.plan = _subscription(plan: PlanType.unlimitedV2, trialEligible: false);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_secondPaywallKey), isEmpty);
    });

    testWidgets('a trial started from the downsell: the fresh plan read says so, no second paywall', (tester) async {
      final world = await _launch(tester,
          uid: _bothUid, step: _pairingStep, stored: {_placementKey: 'both', _paywallKey: 'closed', _upsellKey: true});
      world.account.plan = _subscription(plan: PlanType.unlimitedV2, trialEligible: false);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });

    testWidgets('killed on the second paywall: it comes back before the next step, counted once', (tester) async {
      final world = await _launch(tester,
          uid: _bothUid, step: _pairingStep, stored: {_placementKey: 'both', _paywallKey: 'closed', _upsellKey: true});
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(PocketPairingStep), findsNothing);
      await _close(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
      await _deliver(tester);
      expect(world.count('Onboarding Second Paywall Shown'), 1);
    });

    testWidgets('the rule switched off: no second paywall', (tester) async {
      final world = await _launch(tester,
          uid: _bothUid,
          step: _pairingStep,
          stored: {_placementKey: 'both', _paywallKey: 'closed', _upsellKey: true},
          arrange: (world) => world.server.arm = null);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_secondPaywallKey), isEmpty);
    });
  });

  group('enrollment', () {
    testWidgets('a fresh answer from an active rule enrolls the run; this account lands after Connect', (tester) async {
      final world = await _launch(tester, uid: _afterConnectUid, consent: false, arrange: (world) => world.enroll());
      // Decided while the reader is still on the consent screen.
      expect(world.stored(_placementKey), 'after_connect');
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      await _deliver(tester);
      expect(world.exposures, ['after_connect']);
    });

    testWidgets('the other half of the enrolled accounts keeps the sign-up order, as the measured control',
        (tester) async {
      final world = await _launch(tester, uid: _signupUid, consent: false, arrange: (world) => world.enroll());
      expect(world.stored(_placementKey), 'signup');
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await _deliver(tester);
      expect(world.exposures, ['control'], reason: 'the sign-up order is exposed as PostHog\'s control');
    });

    testWidgets('an inactive rule, or one that leaves the account out, is not an exposure', (tester) async {
      // The server answers with no arm for both.
      final world = await _launch(tester, uid: _afterConnectUid, consent: false);
      expect(world.server.asks, contains(true));
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(await world.keys(), isEmpty);
      await _deliver(tester);
      expect(world.exposures, isEmpty);
    });

    testWidgets('a failed read never enrolls', (tester) async {
      final world = await _launch(tester,
          uid: _afterConnectUid,
          consent: false,
          arrange: (world) => world
            ..enroll()
            ..server.offline = true);
      expect(world.server.asks, contains(true));
      expect(world.stored(_placementKey), isEmpty);
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(await world.keys(), isEmpty);
      await _deliver(tester);
      expect(world.exposures, isEmpty);
    });

    testWidgets('a rule turned off mid-run still shows the deferred offer once, after Connect, never at sign-up',
        (tester) async {
      final world = await _launch(tester, uid: 'u6', consent: false, arrange: (world) => world.enroll());
      expect(world.stored(_placementKey), 'after_connect');
      // Off before the reader even agrees, and off on every later launch.
      world.server.arm = null;
      await _relaunch(tester, world);
      expect(world.stored(_placementKey), 'after_connect');
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);

      await SharedPreferencesUtil().saveInt(_resumeKey(world.uid), _pairingStep);
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
      await _skipPairing(tester);
      // This reader has had no paywall: the one deferred past Connect is not lost with the rule.
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await _close(tester, false);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _close(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      // Once: a relaunch past Connect does not offer it again.
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
    });

    testWidgets('an arm that cannot be read offers nothing after Connect; the next launch asks again', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      world.server.offline = true;
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.stored(_paywallKey), isEmpty);

      world.server.offline = false;
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
    });

    testWidgets('a run that already started is not enrolled later', (tester) async {
      // Mid-onboarding in the sign-up order when the rule is turned on.
      final world = await _launch(tester,
          uid: _afterConnectUid,
          step: _pairingStep,
          stored: {_paywallKey: 'closed', _upsellKey: true},
          arrange: (world) => world.enroll());
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(await world.keys(), {_paywallKey(world.uid), _upsellKey(world.uid), _bypassKey(world.uid)});
      expect(world.server.asks, isEmpty);
      await _deliver(tester);
      expect(world.exposures, isEmpty);
    });

    testWidgets('the window closes when the reader agrees: a late answer assigns nothing', (tester) async {
      final world = await _launch(tester,
          uid: _afterConnectUid,
          consent: false,
          arrange: (world) => world
            ..enroll()
            ..server.hold = Completer<void>());
      await _agree(tester);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);

      // The server answers now: nothing is assigned.
      world.server.hold!.complete();
      await _settle(tester, 3);
      expect(await world.keys(), isEmpty);
      await _deliver(tester);
      expect(world.exposures, isEmpty);
    });
  });

  group('exposure', () {
    testWidgets('an identity that settles after the reader entered: counted then, with the time of entry',
        (tester) async {
      final world = await _launch(tester,
          uid: 'late-identity',
          step: _pairingStep,
          stored: _afterConnect,
          arrange: (world) => world.flags.identityHold = Completer<void>());
      final entered = clock.now().toUtc();
      expect(find.byType(PocketPairingStep), findsOneWidget);
      await _deliver(tester);
      expect(world.exposures, isEmpty);

      await tester.pump(const Duration(seconds: 40));
      await _identitySettles(tester, world);
      await _deliver(tester);
      expect(world.exposures, ['after_connect']);
      final exposure =
          world.flags.events.singleWhere((e) => e.$1 == r'$feature_flag_called' && e.$2[r'$feature_flag'] == _flag);
      final occurred = DateTime.parse(exposure.$2['occurred_at'] as String);
      expect(entered.difference(occurred).abs(), lessThan(const Duration(seconds: 5)));
      // Sent well after it happened.
      expect(clock.now().toUtc().difference(occurred), greaterThan(const Duration(seconds: 30)));
    });

    testWidgets('an identity that settles as someone else: no exposure', (tester) async {
      final world = await _launch(tester,
          uid: 'other-identity',
          step: _pairingStep,
          stored: _afterConnect,
          arrange: (world) => world.flags
            ..identityHold = Completer<void>()
            ..settlesAs = 'someone-else');
      await _identitySettles(tester, world);
      await _deliver(tester);
      expect(world.exposures, isEmpty);
    });
  });

  group('the sign-up order runs as before', () {
    testWidgets('a slow server does not hold the paywall back, and its late answer moves nothing', (tester) async {
      final answer = Completer<void>();
      final world = await _launch(tester,
          uid: _afterConnectUid,
          consent: false,
          arrange: (world) => world
            ..enroll()
            ..server.hold = answer);
      await _agree(tester);
      // On screen with the frames that follow the tap, while the server has not answered.
      await _settle(tester, 3);
      expect(answer.isCompleted, isFalse);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(await world.keys(), isEmpty);

      answer.complete();
      await _settle(tester);
      expect(await world.keys(), isEmpty);
      await _close(tester);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _close(tester, false);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      await _deliver(tester);
      expect(world.exposures, isEmpty);
      expect(world.count('Paywall Opened'), 1);
    });

    testWidgets('paywall, downsell, then the steps, with one plan read when none has landed', (tester) async {
      final world = await _launch(tester, step: _pairingStep, subscriptionRead: false);
      expect(world.account.reads, 1);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
      await _close(tester);
      expect(world.stored(_paywallKey), 'closed');
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _close(tester, false);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(world.account.reads, 1);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.account.reads, 1);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
      expect(world.exposures, isEmpty);
    });

    testWidgets('no plan read is added when the plan is already there', (tester) async {
      final world = await _launch(tester, step: _pairingStep);
      expect(world.account.reads, 1); // the launch-time read, none from the wrapper
      expect(find.byType(TrialPaywallPage), findsOneWidget);
    });

    // Killed with the downsell open at sign-up: the next launch offers it only if the plan has
    // landed by the time the steps are entered, and never waits for it. Same as before.
    testWidgets('downsell left open at a kill: not offered when the plan has not landed, and nothing waits',
        (tester) async {
      final answer = Completer<bool>();
      final world = await _launch(tester,
          uid: _afterConnectUid,
          step: _pairingStep,
          stored: {_paywallKey: 'closed'},
          subscriptionRead: false,
          arrange: (world) => world.flags
            ..cached = true
            ..reload = () => answer.future);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(world.account.reads, 0);

      // The plan lands later in the launch: the downsell does not appear on top of the step.
      await world.usage.fetchSubscription();
      await _settle(tester);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(SharedPreferencesUtil().getBool(_upsellKey(world.uid)), isFalse);
      answer.complete(true);
      await _settle(tester);
      expect(await world.keys(), {_paywallKey(world.uid)});
    });

    testWidgets('downsell left open at a kill: offered when the plan has landed', (tester) async {
      await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed'});
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
    });

    testWidgets('leaving pairing shows no paywall', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed', _upsellKey: true});
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.account.reads, 1);
    });
  });

  group('no Omi after Connect', () {
    testWidgets('Not Now on Connect never asks to pair again; Back returns to Connect', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed', _upsellKey: true});
      await _skipPairing(tester);
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byKey(const Key('voice_profile_connect_device')), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.resumeStep, _foundOmiStep);
      await _deliver(tester);
      expect(world.count('Onboarding Step Pairing Completed'), 1);
      expect(world.count('Onboarding First Memory Skipped'), 0);

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(find.byType(FirstMemoryStep), findsNothing);
    });

    testWidgets('a relaunch saved on the first-memory step resumes past it and stores that', (tester) async {
      final world = await _launch(tester, step: _firstMemoryStep, stored: {_paywallKey: 'closed', _upsellKey: true});
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byKey(const Key('voice_profile_needs_device')), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.resumeStep, _foundOmiStep);

      // The Omi reconnects before the next launch: the reader already reached the survey and stays there.
      world.omiAtLaunch = true;
      await _relaunch(tester, world);
      expect(world.devices.isConnected, isTrue);
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.resumeStep, _foundOmiStep);
    });
  });

  group('Back after going past the first-memory step', () {
    testWidgets('an Omi that connects on the survey: Back opens Connect and Connect stays', (tester) async {
      final world =
          await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed', _upsellKey: true}, arrange: _wide);
      SharedPreferencesUtil().deviceOnboardingCompleted = true;
      await _skipPairing(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      world.omi(true);

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(world.resumeStep, _pairingStep);
      await _deliver(tester);
      expect(world.count('Onboarding Step Pairing Completed'), 1);

      // Leaving Connect again is a new choice, made from the connection now.
      await _skipPairing(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
      expect(SharedPreferencesUtil().getBool(_bypassKey(world.uid)), isFalse);
    });

    testWidgets('relaunched on the survey with an Omi connected: Back opens Connect and Connect stays', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed', _upsellKey: true});
      await _skipPairing(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(SharedPreferencesUtil().getBool(_bypassKey(world.uid)), isTrue);

      world.omiAtLaunch = true;
      await _relaunch(tester, world);
      expect(world.devices.isConnected, isTrue);
      expect(find.byType(FoundOmiWidget), findsOneWidget);

      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(find.byType(FirstMemoryStep), findsNothing);

      // Killed on Connect: the next launch keeps it open too.
      await _relaunch(tester, world);
      expect(find.byType(PocketPairingStep), findsOneWidget);
      expect(find.byType(FirstMemoryStep), findsNothing);
    });
  });

  group('the connection when the next step opens', () {
    testWidgets('an Omi connected at Connect opens the first-memory step; Back from the survey reopens it',
        (tester) async {
      final world =
          await _launch(tester, step: _pairingStep, stored: {_paywallKey: 'closed', _upsellKey: true}, arrange: _wide);
      // The button walkthrough was already seen, so Skip goes straight to the survey.
      SharedPreferencesUtil().deviceOnboardingCompleted = true;
      world.omi(true);
      tester.widget<PocketPairingStep>(find.byType(PocketPairingStep)).onDone(true);
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
      expect(world.resumeStep, _firstMemoryStep);

      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsOneWidget);

      // Gone by the next Back: the step could only ask to pair, so Back is Connect.
      await tester.tap(find.byKey(const Key('first_memory_skip')));
      await _settle(tester);
      world.omi(false);
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
    });

    testWidgets('an Omi that connects while the offer is open opens the first-memory step', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect, arrange: _wide);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      world.omi(true);
      await _close(tester);
      await _close(tester, false);
      expect(find.byType(FirstMemoryStep), findsOneWidget);
      expect(find.byType(FoundOmiWidget), findsNothing);
      expect(world.resumeStep, _firstMemoryStep);
    });

    testWidgets('an Omi that drops while the offer is open goes past the first-memory step; Back goes to Connect',
        (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      world.omi(true);
      tester.widget<PocketPairingStep>(find.byType(PocketPairingStep)).onDone(true);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      world.omi(false);
      await _close(tester);
      await _close(tester, false);
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
      expect(world.resumeStep, _foundOmiStep);

      // The reader came past the first-memory step, so Back is Connect.
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(FirstMemoryStep), findsNothing);
      expect(find.byType(PocketPairingStep), findsOneWidget);
    });
  });

  group('a sent code still has no answer when the reader leaves Connect', () {
    // The second paywall exists only for a run in the `both` arm that left its first one.
    for (final (name, uid, stored) in [
      ('the paywall and its downsell', _afterConnectUid, _afterConnect),
      ('the second paywall', _bothUid, {_placementKey: 'both', _paywallKey: 'closed', _upsellKey: true}),
    ]) {
      testWidgets('$name stay away, nothing is counted or used up, and the next launch asks again', (tester) async {
        final world = await _launch(tester, uid: uid, step: _pairingStep, stored: stored);
        final kept = await world.keys();
        world.usage.addPendingCode('OMI-TEST-CODE');
        await _skipPairing(tester);
        expect(find.byType(TrialPaywallPage), findsNothing);
        expect(find.byType(TrialUpsellContent), findsNothing);
        expect(find.byKey(const ValueKey('code_check')), findsNothing, reason: 'setup goes on');
        expect(find.byType(FoundOmiWidget), findsOneWidget);
        expect((await world.keys())..remove(_bypassKey(world.uid)), kept);
        await _deliver(tester);
        for (final event in [
          'Paywall Opened',
          'Paywall Variant Shown',
          'Trial Upsell Shown',
          'Onboarding Second Paywall Shown',
          'Onboarding Second Paywall Answered',
        ]) {
          expect(world.count(event), 0, reason: event);
        }
        await _relaunch(tester, world);
        expect(find.byType(TrialPaywallPage), findsOneWidget);
      });
    }

    testWidgets('no downsell follows a paywall that was left while a code has no answer', (tester) async {
      final world = await _launch(tester, step: _pairingStep, stored: _afterConnect);
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      world.usage.addPendingCode('OMI-TEST-CODE');
      await _close(tester);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(SharedPreferencesUtil().getBool(_upsellKey(world.uid)), isFalse);
      expect(find.byType(FoundOmiWidget), findsOneWidget);
    });
  });

  group('hard or soft, start or end', () {
    Map<String Function(String), Object> planned(OnboardingPaywallPlan plan) => {_planKey: plan.encode()};
    final close = find.byKey(const Key('trial_paywall_close'));

    Future<void> leaveLastStep(WidgetTester tester) async {
      tester.widget<AiToolsStep>(find.byType(AiToolsStep)).goNext();
      await _settle(tester);
    }

    testWidgets('the server\'s answer on the consent screen puts the run in its plan, not in a placement arm',
        (tester) async {
      final world = await _launch(tester, consent: false, arrange: (world) {
        world.server.arm = 'both';
        world.server.plan = _hardEnd;
      });
      expect(world.server.asks, [true]);
      expect(world.stored(_planKey), 'hard_end|end|hard');
      expect(world.stored(_placementKey), isEmpty);
      await _agree(tester);
      await _settle(tester);
      // An end arm: nothing at sign-up, and entering the steps is the exposure.
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      await _deliver(tester);
      expect(world.exposuresOf(_hardFlag), ['hard_end']);
      expect(world.exposures, isEmpty);
    });

    testWidgets('soft_start is the shipped order, counted as control', (tester) async {
      final world = await _launch(tester, stored: planned(_softStart));
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(tester.widget<TrialPaywallPage>(find.byType(TrialPaywallPage)).source, 'onboarding');
      expect(close, findsOneWidget);
      await _deliver(tester);
      expect(world.exposuresOf(_hardFlag), ['control']);
      await tester.tap(close);
      await _settle(tester);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _close(tester);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      expect(world.stored(_paywallKey), 'closed');
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
    });

    Future<_World> atDeviceGate(WidgetTester tester) => _launch(tester, stored: {
          ...planned(_hardAfterConnect),
          DeviceGateFlow.resumeKey: DeviceGateFlowStep.connect.name,
        });

    testWidgets('hard_after_connect: Waiting Room survives relaunch without a paywall until pairing', (tester) async {
      final world = await atDeviceGate(tester);
      expect(find.byType(DeviceGateFlow), findsOneWidget);
      expect(find.byType(TrialPaywallPage), findsNothing);
      await tester.tap(find.byKey(const Key('pairing_wake_exit')));
      await _settle(tester);
      expect(find.byType(DeviceWaitingRoom), findsOneWidget);
      await _relaunch(tester, world);
      expect(find.byType(DeviceWaitingRoom), findsOneWidget);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(world.stored(_paywallKey), isEmpty);
      await _deliver(tester);
      expect(world.exposuresOf(_hardFlag), ['hard_after_connect']);
      expect(world.count('Paywall Opened'), 0);

      await tester.tap(find.byKey(const Key('waiting_room_have_omi')));
      await _settle(tester);
      tester.widget<DeviceGateStep>(find.byType(DeviceGateStep)).onDone(true);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
      expect(world.stored(_paywallKey), 'presented');
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
      await _deliver(tester);
      expect(world.count('Paywall Opened'), 1);
      expect(world.exposuresOf(_hardFlag), ['hard_after_connect']);
      world.server.plan = null;
      await tester.pump(const Duration(seconds: 20));
      await _settle(tester);
      expect(close, findsOneWidget);
      expect(world.server.asks.last, isFalse);
    });

    testWidgets('hard_after_connect: an unanswered offer reopens even after training', (tester) async {
      final world = await atDeviceGate(tester);
      tester.widget<DeviceGateStep>(find.byType(DeviceGateStep)).onDone(true);
      await _settle(tester);
      world.usage.addPendingCode('OMI-TEST-CODE');
      await _close(tester, false);
      expect(world.stored(_paywallKey), 'presented');
      expect(DeviceGateFlow.savedStep(world.uid)!.index, greaterThan(DeviceGateFlowStep.training.index));
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
    });

    testWidgets('hard_after_connect: an allowed skip never starts a hold, even on relaunch', (tester) async {
      final world = await atDeviceGate(tester);
      await tester.tap(find.byKey(const Key('pairing_wake_exit')));
      await _settle(tester);
      expect(find.byType(DeviceWaitingRoom), findsOneWidget);
      RetentionTuning.apply({'onboarding_connect_first': 0});
      await _settle(tester);
      await tester.tap(find.byKey(const Key('waiting_room_not_now')));
      await _settle(tester);
      expect(find.byType(DeviceWaitingRoom), findsNothing);
      expect(find.byType(TrialPaywallPage), findsNothing);
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(world.stored(_paywallKey), isEmpty);
    });

    testWidgets('hard_after_connect: the first server read failing leaves the paired reader a close', (tester) async {
      final world = await atDeviceGate(tester);
      world.server.offline = true;
      tester.widget<DeviceGateStep>(find.byType(DeviceGateStep)).onDone(true);
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsOneWidget);
    });

    testWidgets('hard_start: no close, back does nothing, a relaunch comes back to it, buying goes on', (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
      // Everything else the paywall has stays.
      expect(find.byKey(const Key('trial_paywall_restore')), findsOneWidget);
      expect(find.byKey(const Key('trial_paywall_cta')), findsOneWidget);
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
      expect(world.stored(_paywallKey), 'presented');

      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
      expect(world.count('Paywall Opened'), 1); // the same presentation, not a second impression
      await _deliver(tester);
      expect(world.exposuresOf(_hardFlag), ['hard_start']);

      await _close(tester, true); // what a finished checkout or a restore pops
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      expect(world.stored(_paywallKey), 'purchased');
    });

    testWidgets('a held paywall left while a code has no answer lets setup go on, and comes back at the next launch',
        (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      world.usage.addPendingCode('OMI-TEST-CODE');
      await _close(tester, false);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      expect(world.stored(_paywallKey), 'presented');
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
    });

    testWidgets('a held reader who still gets out without buying is not through: the paywall comes back',
        (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      await _close(tester, false);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(world.stored(_paywallKey), 'presented');
      expect(world.count('Paywall Opened'), 1);
      await _close(tester, true);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
    });

    /// What signing out and a finished deletion do: the auth screen replaces every page.
    Future<void> leaveAccount(WidgetTester tester) async {
      unawaited(globalNavigatorKey.currentState!
          .pushAndRemoveUntil(MaterialPageRoute<void>(builder: (_) => const Text('sign in')), (_) => false));
      await _settle(tester);
      expect(find.text('sign in'), findsOneWidget);
    }

    testWidgets('Account is on a held paywall only, and leaving the account from it ends the run', (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      expect(find.byKey(const Key('held_account')), findsOneWidget);
      await leaveAccount(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsNothing);
      expect(world.stored(_paywallKey), 'presented'); // not an answer: the same account comes back to it
      expect(world.count('Paywall Opened'), 1);
    });

    testWidgets('Account opened, sign-out and deletion are counted apart', (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      List<Object?> actions() => [
            for (final e in world.flags.events)
              if (e.$1 == 'Superwall Paywall Action') e.$2['action'],
          ];
      await tester.tap(find.byKey(const Key('held_account')));
      await _settle(tester);
      expect(actions(), ['account_opened']);
      await tester.tap(find.byKey(const Key('held_account_sign_out')));
      await _settle(tester);
      expect(find.text(lookupAppLocalizations(const Locale('en')).signOutConfirmation), findsOneWidget);
      expect(actions(), ['account_opened']); // asked, not answered
      await tester.tap(find.text('Cancel'));
      await _settle(tester);
      await tester.tap(find.byKey(const Key('held_account')));
      await _settle(tester);
      await tester.tap(find.byKey(const Key('held_account_delete')));
      await _settle(tester);
      expect(actions(), ['account_opened', 'account_opened', 'account_delete']);
    });

    testWidgets('leaving the account from the end paywall does not finish onboarding', (tester) async {
      final world = await _launch(tester, step: _lastStep, stored: planned(_hardEnd));
      await leaveLastStep(tester);
      expect(find.byKey(const Key('held_account')), findsOneWidget);
      await leaveAccount(tester);
      expect(SharedPreferencesUtil().onboardingCompleted, isFalse);
      expect(world.stored(_paywallKey), 'presented');
    });

    group('signing out while held', () {
      tearDown(() {
        OnboardingWrapper.signOutForTesting = null;
        OnboardingWrapper.reopenForTesting = null;
      });

      Future<void> confirmSignOut(WidgetTester tester) async {
        await tester.tap(find.byKey(const Key('held_account')));
        await _settle(tester);
        await tester.tap(find.byKey(const Key('held_account_sign_out')));
        await _settle(tester);
        await tester.tap(find.text('Sign Out').last);
        await _settle(tester);
      }

      testWidgets('stops the hold\'s reads, takes Account away and stores no answer, not even a purchase',
          (tester) async {
        final world = await _launch(tester, stored: planned(_hardStart));
        final signedOut = Completer<void>();
        OnboardingWrapper.signOutForTesting = () => signedOut.future;
        await confirmSignOut(tester);
        expect(find.byKey(const Key('held_account')), findsNothing);
        final asked = world.server.asks.length;
        await tester.pump(const Duration(minutes: 2));
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        await _settle(tester);
        expect(world.server.asks, hasLength(asked));
        await _close(tester, true);
        expect(world.stored(_paywallKey), 'presented');
        signedOut.complete();
        await _settle(tester);
      });

      testWidgets('a failed sign-out opens the app again instead of a page that can be closed', (tester) async {
        final world = await _launch(tester, stored: planned(_hardStart));
        var tries = 0;
        OnboardingWrapper.signOutForTesting = () async => ++tries == 1 ? throw StateError('offline') : null;
        OnboardingWrapper.reopenForTesting = () => unawaited(globalNavigatorKey.currentState!.pushAndRemoveUntil(
            MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('opened again'))), (_) => false));
        await confirmSignOut(tester);
        expect(find.text('opened again'), findsOneWidget);
        expect(find.byType(TrialPaywallPage), findsNothing);
        expect(find.byType(TrialUpsellContent), findsNothing);
        expect(world.stored(_paywallKey), 'presented');
        await tester.tap(find.text('Try Again')); // signs out again, with the setup page long gone
        await _settle(tester);
        expect(tries, 2);
        expect(tester.takeException(), isNull);
        await tester.pump(const Duration(seconds: 10));
      });
    });

    testWidgets('a paywall that can be closed has no Account', (tester) async {
      await _launch(tester, stored: planned(_softStart));
      expect(find.byKey(const Key('held_account')), findsNothing);
    });

    testWidgets('a held paywall that keeps closing at once stops holding instead of looping', (tester) async {
      await _launch(tester, stored: planned(_hardStart));
      // The first one had been open for a while; the next three close within a moment of opening.
      for (var i = 0; i < 4; i++) {
        globalNavigatorKey.currentState!.pop(false);
        await tester.pump(const Duration(milliseconds: 100));
        await tester.pump(const Duration(milliseconds: 100));
      }
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      await _close(tester); // the downsell, as after any close
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
    });

    testWidgets('the rule switched off frees a held reader at the next read: the close control is back',
        (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      expect(close, findsNothing);
      world.server.plan = null; // the kill switch: the server no longer returns a hard arm
      await tester.pump(PaywallHold.defaultEvery);
      await _settle(tester);
      expect(close, findsOneWidget);
      expect(world.server.asks.last, isFalse); // a hold only reads, it never enrolls
      await tester.tap(close);
      await _settle(tester);
      // From here it is the soft paywall: the downsell, then the steps, and it does not come back.
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      await _close(tester);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      expect(world.stored(_paywallKey), 'closed');
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
    });

    testWidgets('a server that cannot be read never holds: a hard arm opens as the soft paywall', (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart), arrange: (world) => world.server.offline = true);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsOneWidget);
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(world.stored(_paywallKey), 'closed');
      await _close(tester);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
    });

    testWidgets('a server that stops answering while the paywall is open releases after two reads', (tester) async {
      final world = await _launch(tester, stored: planned(_hardStart));
      world.server.offline = true;
      await tester.pump(PaywallHold.defaultEvery);
      await tester.pump();
      expect(close, findsNothing); // one lost read is not yet "cannot be read"
      await tester.pump(PaywallHold.defaultRetry);
      await _settle(tester);
      expect(close, findsOneWidget);
      world.server.offline = false;
      await tester.pump(PaywallHold.defaultEvery);
      await _settle(tester);
      expect(close, findsNothing); // readable again and still hard
      await _close(tester, true);
    });

    testWidgets('a hard paywall with no prices to show keeps its close control', (tester) async {
      await _launch(tester, stored: planned(_hardStart), arrange: (world) => world.catalog = null);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsOneWidget);
      await tester.tap(close);
      await _settle(tester);
    });

    testWidgets('a reader who cannot get a trial is never held: no paywall, straight to the steps', (tester) async {
      await _launch(tester,
          stored: planned(_hardStart), arrange: (world) => world.account.plan = _subscription(trialEligible: false));
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
    });

    testWidgets('soft_end: nothing at sign-up; after the last step the paywall, its downsell, then onboarding ends',
        (tester) async {
      final world = await _launch(tester, stored: planned(_softEnd));
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(PocketOnboardingFlow), findsOneWidget);
      await _deliver(tester);
      expect(world.exposuresOf(_hardFlag), ['soft_end']); // on entering the steps, like every arm

      await SharedPreferencesUtil().saveInt(_resumeKey(world.uid), _lastStep);
      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsNothing);
      final reads = world.account.reads;
      await leaveLastStep(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(tester.widget<TrialPaywallPage>(find.byType(TrialPaywallPage)).source, 'onboarding');
      expect(close, findsOneWidget);
      expect(world.account.reads, reads + 1); // the plan is read again before the end paywall
      // Onboarding is not complete while its last offer is open.
      expect(SharedPreferencesUtil().onboardingCompleted, isFalse);
      expect(world.stored(_paywallKey), 'presented');
      await tester.tap(close);
      await _settle(tester);
      expect(find.byType(TrialUpsellContent), findsOneWidget);
      expect(SharedPreferencesUtil().onboardingCompleted, isFalse);
      expect(world.count('Paywall Opened'), 1);
      expect(world.count('Trial Upsell Shown'), 1);
    });

    testWidgets('soft_end: a reader who paid during onboarding gets no end paywall', (tester) async {
      final world = await _launch(tester, step: _lastStep, stored: planned(_softEnd));
      world.account.plan = _subscription(plan: PlanType.unlimited, trialEligible: false);
      AuthService.installLocalHarnessTokenGateway(_NoSessionGateway());
      await leaveLastStep(tester);
      expect(find.byType(TrialPaywallPage), findsNothing);
      expect(find.byType(TrialUpsellContent), findsNothing);
      await _settle(tester, 60); // the "could not save" notice comes and goes
    });

    testWidgets('hard_end: no close after the last step, and a relaunch comes straight back to the paywall',
        (tester) async {
      final world = await _launch(tester, step: _lastStep, stored: planned(_hardEnd));
      expect(find.byType(TrialPaywallPage), findsNothing);
      await leaveLastStep(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsNothing);
      await tester.binding.handlePopRoute();
      await _settle(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(SharedPreferencesUtil().onboardingCompleted, isFalse);

      await _relaunch(tester, world);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(find.byType(AiToolsStep), findsNothing);
      expect(close, findsNothing);
      expect(world.count('Paywall Opened'), 1);
      expect(SharedPreferencesUtil().onboardingCompleted, isFalse);
    });

    testWidgets('hard_end with the rule switched off before the end: the paywall still comes, soft', (tester) async {
      final world = await _launch(tester, step: _lastStep, stored: planned(_hardEnd));
      world.server.plan = null;
      await leaveLastStep(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsOneWidget);
    });

    testWidgets('hard_end when the plan cannot be read at the end: the paywall opens soft', (tester) async {
      final world = await _launch(tester, step: _lastStep, stored: planned(_hardEnd));
      world.account.offline = true;
      await leaveLastStep(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsOneWidget);
    });

    testWidgets('a run that already started in the placement test is not moved into a plan', (tester) async {
      final world = await _launch(tester,
          step: _pairingStep, stored: _afterConnect, arrange: (world) => world.server.plan = _hardEnd);
      expect(world.stored(_planKey), isEmpty);
      // The server now sends no placement arm for the account. The reader has had no paywall, so
      // the one deferred past Connect still shows, once, with its close control.
      await _skipPairing(tester);
      expect(find.byType(TrialPaywallPage), findsOneWidget);
      expect(close, findsOneWidget);
      await _deliver(tester);
      expect(world.exposuresOf(_hardFlag), isEmpty);
    });
  });
}
