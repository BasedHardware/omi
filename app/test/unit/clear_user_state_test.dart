import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging_platform_interface/firebase_messaging_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/home_widgets_service.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/notifications/action_item_notification_handler.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/utils/auth/clear_deleted_account_session.dart';
import 'package:omi/utils/auth/clear_user_state.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../support/crashlytics_recorder.dart';

class _Messaging extends FirebaseMessagingPlatform {
  @override
  FirebaseMessagingPlatform delegateFor({required FirebaseApp app}) => this;
  @override
  FirebaseMessagingPlatform setInitialValues({bool? isAutoInitEnabled}) => this;
  @override
  Stream<String> get onTokenRefresh => const Stream.empty();
  @override
  Future<RemoteMessage?> getInitialMessage() async => null;
  int deletions = 0;
  @override
  Future<void> deleteToken() async => deletions++;
}

final _messaging = _Messaging();

class _User extends Fake implements User {
  _User(this.uid);
  @override
  final String uid;
  @override
  String? get email => null;
  @override
  String? get displayName => null;
  @override
  bool get isAnonymous => false;
}

class _Firebase extends Fake implements FirebaseAuth {
  final _events = StreamController<User?>.broadcast();
  @override
  User? currentUser;
  void change(String? uid) => _events.add(currentUser = uid == null ? null : _User(uid));
  @override
  Stream<User?> authStateChanges() => Stream.multi((out) {
        out.add(currentUser);
        out.addStream(_events.stream);
      });
  @override
  Stream<User?> idTokenChanges() => const Stream.empty();
}

class _Gateway implements AuthTokenGateway {
  _Gateway(this.firebase);
  final _Firebase firebase;
  @override
  AuthUserSnapshot? get currentUser =>
      firebase.currentUser == null ? null : AuthUserSnapshot(uid: firebase.currentUser!.uid);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async => firebase.change(null);
}

class _Auth extends AuthenticationProvider {
  _Auth(this.firebaseAuth);
  @override
  final FirebaseAuth firebaseAuth;
}

/// The rest of the account's state, which only has to be asked to leave.
class _Rest extends ChangeNotifier {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _App extends _Rest implements AppProvider {}

class _Conversations extends _Rest implements ConversationProvider {}

class _Devices extends _Rest implements DeviceProvider {}

class _Integrations extends _Rest implements IntegrationProvider {}

class _Recordings extends _Rest implements LocalRecordingsProvider {}

class _Messages extends _Rest implements MessageProvider {}

class _People extends _Rest implements PeopleProvider {}

class _Calls extends _Rest implements PhoneCallProvider {}

class _TaskIntegrations extends _Rest implements TaskIntegrationProvider {}

class _Usage extends _Rest implements UsageProvider {}

class _Voice extends _Rest implements VoiceRecorderProvider {
  @override
  Future<void> clearUserData({required String ownerUid}) async => left.add(ownerUid);
  final left = <String>[];
}

class _Sync extends _Rest implements SyncProvider {
  @override
  Future<bool> clearUserDataAfterCapture(Future<bool> capture, {required String ownerUid}) {
    left.add(ownerUid);
    return capture;
  }

  final left = <String>[];
}

class _Capture extends _Rest implements CaptureProvider {
  @override
  Future<bool> clearUserData({bool accountDeleted = false}) async => true;
}

void main() {
  // Made here, it keeps the real clock; made in a test it would keep that test's.
  setUpAll(() => AuthService.instance);
  tearDown(NotificationService.reset);

  testWidgets('signing out before the tasks load leaves no task reminder and no sync alert on the phone',
      (tester) async {
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    await installCrashlyticsRecorder();
    FirebaseMessagingPlatform.instance = _messaging;
    AwesomeNotificationsPlatform.operatingSystem = 'android';
    AwesomeNotificationsPlatform.resetInstance();
    final reminder = NotificationModel(
      content: NotificationContent(
          id: 11, channelKey: 'channel', title: 't', body: 'b', payload: {'action_item_id': 'before-restart'}),
      schedule: NotificationCalendar.fromDate(date: DateTime.now().add(const Duration(hours: 1))),
    ).toMap();
    final held = {11, SyncHealthWatchdog.syncStallNotificationId, PausedPendantReminder.notificationId, 7};
    const channel = MethodChannel('awesome_notifications');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'listAllSchedules') return [if (held.contains(11)) reminder];
      if (call.method == 'cancelNotification') held.remove(call.arguments);
      if (call.method == 'getBadgeCount') return 0;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      return true;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));
    await NotificationService.instance.initialize();
    final observer = NotificationService.instance as WidgetsBindingObserver;
    addTearDown(() => WidgetsBinding.instance.removeObserver(observer));

    // The parts a phone build uses; the app has just been reopened and has no tasks yet.
    final tasks = ActionItemsProvider(
      getActionItems: (
              {limit = 50,
              offset = 0,
              completed,
              conversationId,
              startDate,
              endDate,
              dueStartDate,
              dueEndDate}) async =>
          null,
      taskReminders: TaskReminders(
        sync: ActionItemNotificationHandler.syncReminder,
        cancel: ActionItemNotificationHandler.cancelNotification,
        cancelPending: ActionItemNotificationHandler.cancelPendingReminders,
      ),
    );
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
        ChangeNotifierProvider<AppProvider>.value(value: _App()),
        ChangeNotifierProvider<ConversationProvider>.value(value: _Conversations()),
        ChangeNotifierProvider<DeviceProvider>.value(value: _Devices()),
        ChangeNotifierProvider<IntegrationProvider>.value(value: _Integrations()),
        ChangeNotifierProvider<LocalRecordingsProvider>.value(value: _Recordings()),
        ChangeNotifierProvider<MessageProvider>.value(value: _Messages()),
        ChangeNotifierProvider<PeopleProvider>.value(value: _People()),
        ChangeNotifierProvider<PhoneCallProvider>.value(value: _Calls()),
        ChangeNotifierProvider<SyncProvider>.value(value: _Sync()),
        ChangeNotifierProvider<TaskIntegrationProvider>.value(value: _TaskIntegrations()),
        ChangeNotifierProvider<UsageProvider>.value(value: _Usage()),
        ChangeNotifierProvider<VoiceRecorderProvider>.value(value: _Voice()),
      ],
      child: const SizedBox(),
    ));
    final context = tester.element(find.byType(SizedBox));
    await clearAllUserState(context, ownerUid: 'first', captureRetirement: Future.value(true));
    await tester.pump();

    expect(held, {7}, reason: 'other notifications stay');
    await tester.pumpWidget(const SizedBox());
    tasks.dispose();
  });

  test('the clean-up of task reminders ends when they are gone, and says when one is left', () async {
    AwesomeNotificationsPlatform.operatingSystem = 'android';
    AwesomeNotificationsPlatform.resetInstance();
    final reminder = NotificationModel(
      content: NotificationContent(
          id: 11, channelKey: 'channel', title: 't', body: 'b', payload: {'action_item_id': 'before-restart'}),
      schedule: NotificationCalendar.fromDate(date: DateTime.now().add(const Duration(hours: 1))),
    ).toMap();
    final cancelling = Completer<void>();
    const channel = MethodChannel('awesome_notifications');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'listAllSchedules') return [reminder];
      if (call.method == 'cancelNotification') await cancelling.future;
      return true;
    });
    bool? gone;
    final cleaning = ActionItemNotificationHandler.cancelPendingReminders().then((done) => gone = done);
    await pumpEventQueue();
    expect(gone, isNull, reason: 'the cancellation is still running');
    cancelling.complete();
    await cleaning;
    expect(gone, isTrue);

    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'listAllSchedules') return [reminder];
      throw PlatformException(code: 'busy');
    });
    expect(await ActionItemNotificationHandler.cancelPendingReminders(), isFalse);
  });

  group('A clean-up the last run did not finish', () {
    const owed = SharedPreferencesUtil.surfacesOwnerKey;
    const channel = MethodChannel('com.omi.battery_widget');
    late Map<String, Object?> homeScreen;
    late Completer<void> writing;
    late bool refuses;

    /// The app starts with [uid] signed in, on a phone that still shows things of the first account.
    Future<(_Auth, _Firebase)> launch(String? uid, {String savedUid = 'first'}) async {
      SharedPreferences.setMockInitialValues({'uid': savedUid, owed: 'first', 'selectedChatAppId2': 'private-app'});
      await SharedPreferencesUtil.init();
      await installCrashlyticsRecorder();
      PlatformManager.initializeForLocalHarness();
      final firebase = _Firebase()..currentUser = uid == null ? null : _User(uid);
      AuthService.installLocalHarnessTokenGateway(_Gateway(firebase));
      final auth = _Auth(firebase);
      addTearDown(auth.dispose);
      return (auth, firebase);
    }

    setUp(() {
      TestWidgetsFlutterBinding.ensureInitialized();
      homeScreen = {HomeWidgetsService.upNextKey: 'Call the clinic', HomeWidgetsService.latestKey: 'Biopsy results'};
      writing = Completer<void>();
      refuses = false;
      final app = HomeWidgetsService.instance;
      HomeWidgetsService.instance = HomeWidgetsService.testing();
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async {
        await writing.future;
        if (refuses) throw PlatformException(code: 'refused');
        homeScreen[call.arguments['key'] as String] = call.arguments['json'];
        return null;
      });
      addTearDown(() {
        HomeWidgetsService.instance = app;
        messenger.setMockMethodCallHandler(channel, null);
      });
    });

    Future<void> settle() => Future<void>.delayed(const Duration(milliseconds: 50));
    String owner() => SharedPreferencesUtil().getString(owed);

    test('is finished at the start, before the next account is shown', () async {
      final (auth, _) = await launch('second');
      await settle();
      expect(auth.accountGeneration, isNull, reason: 'nobody is shown yet');
      expect(homeScreen.values, everyElement(isNotNull));
      writing.complete();
      await settle();
      expect(homeScreen.values, everyElement(isNull));
      expect(auth.accountGeneration, isNotNull);
      expect(owner(), 'second');
      expect(SharedPreferencesUtil().selectedChatAppId, 'no_selected');
    });

    test('is tried again at the next start when a widget refused, whatever was wiped since', () async {
      refuses = true;
      writing.complete();
      final (auth, _) = await launch('second');
      await settle();
      expect(auth.accountGeneration, isNotNull, reason: 'the next account is not kept out for good');
      await SharedPreferencesUtil().clear();
      expect(owner(), 'first');
      refuses = false;
      await launch('second', savedUid: 'second');
      await settle();
      expect(homeScreen.values, everyElement(isNull));
      expect(owner(), 'second');
    });

    test('is finished when the session had expired and nobody is signed in', () async {
      writing.complete();
      await launch(null, savedUid: '');
      await settle();
      expect(homeScreen.values, everyElement(isNull));
      expect(owner(), isEmpty);
    });

    test('is tried again when the next account signs in, before it is shown', () async {
      refuses = true;
      writing.complete();
      final (auth, firebase) = await launch(null, savedUid: '');
      await settle();
      expect(owner(), 'first');
      refuses = false;
      writing = Completer<void>();
      firebase.change('second');
      await settle();
      expect(auth.accountGeneration, isNull, reason: 'nobody is shown yet');
      writing.complete();
      await settle();
      expect(homeScreen.values, everyElement(isNull));
      expect(auth.accountGeneration, isNotNull);
      expect(owner(), 'second');
    });

    test('is not begun for the account that is still signed in, nor before Firebase knows it', () async {
      writing.complete();
      final (auth, _) = await launch('first');
      expect(auth.accountGeneration, isNotNull);
      final (locked, _) = await launch(null);
      expect(locked.accountGeneration, isNotNull);
      await settle();
      expect(homeScreen.values, everyElement(isNotNull));
      expect(owner(), 'first');
    });

    test('is also done when the account changes while no screen is up', () async {
      expect(globalNavigatorKey.currentContext, isNull);
      writing.complete();
      final (_, firebase) = await launch('first');
      await settle();
      firebase.change('second');
      await settle();
      expect(homeScreen.values, everyElement(isNull));
      expect(owner(), 'second');
    });
  });

  // Each way takes the steps of its screen or service.
  AuthService service() => AuthService.instance;
  Future<void> retire() {
    final root = globalNavigatorKey.currentContext!;
    return root.read<AuthenticationProvider>().retireUserState(root);
  }

  final ways = <String, Future<void> Function(_Firebase firebase)>{
    'Sign Out': (_) async {
      await retire();
      await clearPreferencesForSignOut();
      await service().signOut();
    },
    'Use a Different Account': (_) async {
      await retire();
      await clearPreferencesForDifferentAccount();
      await service().signOut();
    },
    'account deletion': (_) => clearDeletedAccountSession(
        authService: service(),
        purgeAccountAudio: () async {},
        clearUserState: retire,
        clearWal: () async {},
        clearPreferences: SharedPreferencesUtil().clear),
    'a direct change of account': (firebase) async => firebase.change('second'),
    'an expired session': (_) =>
        service().expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken)),
  };

  for (final MapEntry(key: way, value: leave) in ways.entries) {
    testWidgets('$way takes what the phone shows of the account along, not its saved question', (tester) async {
      SharedPreferences.setMockInitialValues({'uid': 'first', 'appearanceMode': 'dark', 'ownSetting': 'on'});
      await SharedPreferencesUtil.init();
      await installCrashlyticsRecorder();
      PlatformManager.initializeForLocalHarness();
      FirebaseMessagingPlatform.instance = _messaging;
      final phone = Directory.systemTemp.createTempSync('ways_out_');
      addTearDown(() => phone.deleteSync(recursive: true));
      const paths = MethodChannel('plugins.flutter.io/path_provider');
      const notifications = MethodChannel('awesome_notifications');
      final messenger = tester.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(paths, (_) async => phone.path);
      final cancelled = <Object?>{};
      messenger.setMockMethodCallHandler(notifications, (call) async {
        if (call.method == 'cancelNotification') cancelled.add(call.arguments);
        if (call.method == 'getBadgeCount') return 0;
        if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
        return call.method == 'listAllSchedules' ? const [] : true;
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(paths, null);
        messenger.setMockMethodCallHandler(notifications, null);
      });
      final question = File('${phone.path}/pendant-voice-pending/1.json')
        ..createSync(recursive: true)
        ..writeAsStringSync(jsonEncode({
          'version': 1,
          'peripheral_uuid': 'pendant',
          'owner_uid': 'first',
          'created_at_ms': DateTime.now().millisecondsSinceEpoch,
          'frames': ['CgsM'],
        }));

      await tester.runAsync(() async {
        final firebase = _Firebase()..currentUser = _User('first');
        AuthService.installLocalHarnessTokenGateway(_Gateway(firebase));
        service().markAuthenticatedUser('first');
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        final auth = _Auth(firebase);
        final voice = _Voice(), sync = _Sync();
        var remindersCancelled = 0;
        final tasks = ActionItemsProvider(
          taskReminders: TaskReminders(
            sync: ActionItemNotificationHandler.syncReminder,
            cancel: ActionItemNotificationHandler.cancelNotification,
            cancelPending: () async => ++remindersCancelled > 0,
          ),
        );
        final widgetClears = HomeWidgetsService.instance.clears;
        final deletions = _messaging.deletions;

        await NotificationService.instance.initialize();
        await tester.pumpWidget(MultiProvider(
          providers: [
            ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
            ChangeNotifierProvider<CaptureProvider>.value(value: _Capture()),
            ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
            ChangeNotifierProvider<AppProvider>.value(value: _App()),
            ChangeNotifierProvider<ConversationProvider>.value(value: _Conversations()),
            ChangeNotifierProvider<DeviceProvider>.value(value: _Devices()),
            ChangeNotifierProvider<IntegrationProvider>.value(value: _Integrations()),
            ChangeNotifierProvider<LocalRecordingsProvider>.value(value: _Recordings()),
            ChangeNotifierProvider<MessageProvider>.value(value: _Messages()),
            ChangeNotifierProvider<PeopleProvider>.value(value: _People()),
            ChangeNotifierProvider<PhoneCallProvider>.value(value: _Calls()),
            ChangeNotifierProvider<SyncProvider>.value(value: sync),
            ChangeNotifierProvider<TaskIntegrationProvider>.value(value: _TaskIntegrations()),
            ChangeNotifierProvider<UsageProvider>.value(value: _Usage()),
            ChangeNotifierProvider<VoiceRecorderProvider>.value(value: voice),
          ],
          child: MaterialApp(navigatorKey: globalNavigatorKey, home: const SizedBox()),
        ));
        Future<void> settle() => Future<void>.delayed(const Duration(milliseconds: 200));
        await settle();
        expect(SharedPreferencesUtil().getString(SharedPreferencesUtil.surfacesOwnerKey), 'first',
            reason: 'written long before the account leaves, for a launch after a killed app');
        final same = service().sameSession();
        await leave(firebase);
        await settle();
        await tester.pump();

        expect(same(), isFalse, reason: 'running work ends');
        expect(voice.left, ['first'], reason: 'the voice note');
        expect(sync.left, ['first'], reason: 'the recordings');
        expect(remindersCancelled, 1);
        expect(HomeWidgetsService.instance.clears, widgetClears + 1);
        expect(cancelled, contains(SyncHealthWatchdog.syncStallNotificationId));

        final expired = way == 'an expired session', switched = way == 'a direct change of account';
        expect(_messaging.deletions - deletions, switched ? 0 : 1, reason: 'after a direct change the server moves it');
        expect(question.existsSync(), isTrue, reason: 'only its account sends it, and only a deleted one loses it');
        final prefs = SharedPreferencesUtil();
        expect(prefs.getString(SharedPreferencesUtil.surfacesOwnerKey), switched ? 'second' : '',
            reason: 'nothing is owed for the first any more');
        expect(prefs.getString('ownSetting'), expired || switched ? 'on' : '');
        expect(prefs.getString('appearanceMode'), expired || switched || way == 'Sign Out' ? 'dark' : '');

        WidgetsBinding.instance.removeObserver(NotificationService.instance as WidgetsBindingObserver);
        await tester.pumpWidget(const SizedBox());
        auth.dispose();
        tasks.dispose();
      });
    });
  }
}
