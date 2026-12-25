import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/mobile/mobile_app.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/pages/paywall/superwall_paywall_page.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/announcement_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/locale_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_control.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/services.dart';
import 'package:omi/startup_auth.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../../integration_test/journeys/support/hermetic_boot.dart';
import '../helpers/known_account_auth.dart';
import '../support/recording_analytics.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<void> boot(WidgetTester tester) async {
    _stubPlugins(permissionStatusDelay: const Duration(milliseconds: 50));
    setupFirebaseCoreMocks();
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp(
        options: const FirebaseOptions(
          apiKey: 'fake',
          appId: '1:1:ios:fake',
          messagingSenderId: '1',
          projectId: 'demo-omi-local',
        ),
      );
    }
    AccountCutoverRuntime.instance.resetForTesting();
    await tester.runAsync(() async {
      await JourneyHermeticBoot.start(
        extraPrefs: {'onboardingCompleted': true, 'aiConsentGiven': true},
      );
      try {
        await ServiceManager.init();
      } catch (_) {}
    });
    addTearDown(JourneyHermeticBoot.stop);
    addTearDown(AccountCutoverRuntime.instance.resetForTesting);
  }

  final silent = AccountCutoverControlClient(fetch: () => Completer<AccountCutoverFetchResult>().future);
  final allows = AccountCutoverControlClient(
      fetch: () async => AccountCutoverFetchResult.success(AccountCutoverControl.legacyDefault()));

  // The report names the questions that had no answer, and there is none when both had one.
  for (final (name, answer, control, reported)
      in <(String, Future<http.Response> Function(), AccountCutoverControlClient, Map<String, String>?)>[
    ('says nothing', serverSaysNothing, silent, {'account_state': 'missing', 'deletion': 'slow'}),
    ('is too busy', () async => http.Response('', 503), silent, {'account_state': 'missing', 'deletion': 'error'}),
    ('answers', () async => http.Response('{"pending_deletion": false}', 200), allows, null),
  ]) {
    testWidgets('a start while the server $name opens Home: no setup, no sign-in, no paywall', (tester) async {
      await boot(tester);
      final analytics = RecordingAnalytics();
      AnalyticsManager.resetForTesting();
      AnalyticsManager.configure(analytics.adapter);
      addTearDown(AnalyticsManager.resetForTesting);
      final uid = SharedPreferencesUtil().uid;
      unawaited(
          AccountCutoverRuntime.instance.bindAuthenticatedOwner(uid, client: control, waitAtMost: startupAuthTimeout));
      await tester.pump(startupAuthTimeout);

      // The server says nothing about the plan either.
      final auth = KnownAccountAuth(uid, answer: answer);
      await JourneyHermeticBoot.pumpPage(tester,
          page: const MobileApp(), providers: _homeProviders(auth: auth, capture: _NoRecording()));
      if (answer == serverSaysNothing) {
        await tester.pump(startupAuthTimeout - const Duration(seconds: 1));
        expect(find.byType(HomePage), findsNothing);
      }
      await tester.pump(const Duration(seconds: 5));
      await tester.pump(const Duration(seconds: 5));

      expect(find.byType(HomePage), findsOneWidget);
      expect(find.byType(OnboardingWrapper), findsNothing);
      for (final paywall in [SuperwallPaywallPage, TrialPaywallPage, PlansSheet]) {
        expect(find.byType(paywall), findsNothing);
      }
      expect(auth.requiresReauthentication, isFalse);
      expect(SharedPreferencesUtil().uid, uid);
      expect(SharedPreferencesUtil().onboardingCompleted, isTrue);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.runAsync(() async {
        await AnalyticsManager.init();
        await AnalyticsManager.flushPending(force: true);
      });
      if (reported == null) {
        expect(analytics.names, isNot(contains('App Opened Without Account Answer')));
      } else {
        analytics.expectSingle('App Opened Without Account Answer', reported);
      }
      // Home keeps asking for a push token until the session ends.
      AuthService.installLocalHarnessTokenGateway(ScriptableGateway(user: null));
      await NotificationService.instance.register();
      await tester.pump(const Duration(milliseconds: 2100));
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('an account that is being deleted gets no Home, whatever the other check says', (tester) async {
    await boot(tester);
    final auth = KnownAccountAuth(
      SharedPreferencesUtil().uid,
      answer: () async => http.Response('{"pending_deletion": true}', 200),
    );
    await JourneyHermeticBoot.pumpPage(tester, page: const MobileApp(), providers: _homeProviders(auth: auth));
    await tester.pump(const Duration(seconds: 5));
    expect(find.byType(RestoreAccount), findsOneWidget);
    expect(find.byType(HomePage), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('HomePageWrapper does not enable notifications after dispose during permission await', (tester) async {
    await boot(tester);
    expect(SharedPreferencesUtil().notificationsEnabled, isFalse);

    await JourneyHermeticBoot.pumpPage(tester, page: const HomePageWrapper(), providers: _homeProviders());
    expect(find.byType(HomePage), findsOneWidget);

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    // Complete the held Permission.notification.isGranted Future after unmount.
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.byType(HomePage), findsNothing);
    expect(SharedPreferencesUtil().notificationsEnabled, isFalse);

    // Flush HomePage work that origin/main still leaves pending (2s announcement
    // Future.delayed and <1s prewarm Timers). This is not the assertion.
    await tester.pump(const Duration(milliseconds: 2100));
    expect(tester.takeException(), isNull);
  });
}

/// Home starts a recording that waits for a file, and would go on after the test has closed Home.
class _NoRecording extends CaptureProvider {
  _NoRecording() : super(localSegmentStore: LocalSegmentStore.disabled());
  @override
  Future streamDeviceRecording({BtDevice? device, bool userInitiated = false}) async {}
}

List<SingleChildWidget> _homeProviders({AuthenticationProvider? auth, CaptureProvider? capture}) {
  return [
    ChangeNotifierProvider(create: (_) => auth ?? AuthenticationProvider(initializeListeners: false)),
    ChangeNotifierProvider(create: (_) => capture ?? CaptureProvider(localSegmentStore: LocalSegmentStore.disabled())),
    ChangeNotifierProvider(create: (_) => LocalRecordingsProvider(initialize: false)),
    ChangeNotifierProvider(
      create: (_) => DeviceProvider(
        bleDiagnosticsLoader: (_) async => throw StateError('fixture: BLE diagnostics unused'),
        findDeviceRunner: (_) async => false,
      ),
    ),
    ChangeNotifierProvider(create: (_) => AnnouncementProvider()),
    ChangeNotifierProvider(create: (_) => ActionItemsProvider()),
    ChangeNotifierProvider(create: (_) => SyncProvider(startBackgroundSync: false)),
    ChangeNotifierProvider(create: (_) => TaskIntegrationProvider()),
    ChangeNotifierProvider(create: (_) => PhoneCallProvider.forTesting()),
    ChangeNotifierProvider(create: (_) => GoalsProvider()),
    ChangeNotifierProxyProvider<AppProvider, AddAppProvider>(
      create: (_) => AddAppProvider(),
      update: (_, app, previous) => (previous?..setAppProvider(app)) ?? (AddAppProvider()..setAppProvider(app)),
    ),
    ChangeNotifierProvider(
      create: (_) =>
          UserProvider(privateCloudSyncFetcher: () async => false, privateCloudSyncSetter: (_) async => true),
    ),
    ChangeNotifierProvider(create: (_) => MemoriesProvider()),
    ChangeNotifierProvider(create: (_) => PeopleProvider()),
    ChangeNotifierProvider(create: (_) => LocaleProvider()),
    // Home embeds the conversation list; its speaker-tag card fetches through this seam, so no I/O.
    ChangeNotifierProvider(
      create: (_) => SpeakerTagPromptsProvider(
        fetchPrompts: () async => const ApiSuccess(GeneratedSpeakerTagPromptsResponse()),
      ),
    ),
  ];
}

void _stubPlugins({required Duration permissionStatusDelay}) {
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channels = [
    'flutter_foreground_task/methods',
    'flutter.baseflow.com/geolocator',
    'dev.fluttercommunity.plus/connectivity',
    'dev.fluttercommunity.plus/connectivity_status',
    'xyz.luan/audioplayers',
    'plugins.flutter.io/path_provider',
    'plugins.flutter.io/shared_preferences',
    'plugins.flutter.io/firebase_messaging',
    'com.omi/phone_calls',
    'com.omi/phone_calls/events',
  ];
  for (final name in channels) {
    messenger.setMockMethodCallHandler(MethodChannel(name), (call) async {
      switch (call.method) {
        case 'check':
          return ['wifi'];
        case 'checkPermission':
        case 'checkServiceStatus':
          return 1;
        case 'getAll':
          return <String, Object>{};
        case 'getApplicationDocumentsDirectory':
        case 'getTemporaryDirectory':
        case 'getApplicationSupportDirectory':
          return '/tmp/omi-home-mounted-guard';
        default:
          return null;
      }
    });
  }
  messenger.setMockMethodCallHandler(const MethodChannel('flutter.baseflow.com/permissions/methods'), (call) async {
    if (call.method == 'checkPermissionStatus' || call.method == 'checkPermission') {
      await Future<void>.delayed(permissionStatusDelay);
      return 1;
    }
    if (call.method == 'checkServiceStatus') return 1;
    return null;
  });
  messenger.setMockStreamHandler(
    const EventChannel('com.omi/phone_calls/events'),
    MockStreamHandler.inline(onListen: (args, sink) {}, onCancel: (args) {}),
  );
}
