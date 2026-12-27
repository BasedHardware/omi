import 'dart:async';

import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging_platform_interface/firebase_messaging_platform_interface.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';

import '../support/crashlytics_recorder.dart';

class _Messaging extends FirebaseMessagingPlatform {
  int subscriptions = 0;
  int initialMessages = 0;

  @override
  FirebaseMessagingPlatform delegateFor({required FirebaseApp app}) => this;
  @override
  FirebaseMessagingPlatform setInitialValues({bool? isAutoInitEnabled}) => this;
  @override
  Stream<String> get onTokenRefresh {
    subscriptions++;
    return const Stream.empty();
  }

  @override
  Future<RemoteMessage?> getInitialMessage() async {
    initialMessages++;
    return null;
  }
}

class _StartupBinding extends AutomatedTestWidgetsFlutterBinding {
  late Completer<void> rasterized;

  @override
  Future<void> get waitUntilFirstFrameRasterized => rasterized.future;
}

void main() {
  final binding = _StartupBinding();
  const channel = MethodChannel('awesome_notifications');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final messaging = _Messaging();

  late CrashlyticsRecorder crashlytics;
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    crashlytics = await installCrashlyticsRecorder();
    FirebaseMessagingPlatform.instance = messaging;
    AwesomeNotificationsPlatform.operatingSystem = 'android';
    AwesomeNotificationsPlatform.resetInstance();
  });

  tearDown(NotificationService.reset);

  testWidgets('missing Android core defers local notifications without blocking FCM or duplicating listeners',
      (tester) async {
    final calls = <String>[];
    var available = false;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      if (!available) {
        throw PlatformException(
            code: 'INITIALIZATION_EXCEPTION',
            message: 'private-sentinel',
            details: 'initialization.awesomeNotifications.core');
      }
      if (call.method == 'getBadgeCount') return 2;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      return true;
    });
    final service = NotificationService.instance;
    final observer = service as WidgetsBindingObserver;
    addTearDown(() => WidgetsBinding.instance.removeObserver(observer));

    await service.initialize();
    await NotificationUtil.initializeNotificationsEventListeners();
    await tester.pump();
    expect(messaging.subscriptions, 1);
    expect(messaging.initialMessages, 1);
    expect(await service.createNotification(), isFalse);
    expect(await service.requestNotificationPermissions(), isFalse);
    expect(calls, ['initialize']);

    observer.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await tester.pump();
    expect(calls, ['initialize', 'initialize']);
    final diagnostic = crashlytics.recordErrors.single.arguments as Map;
    expect(diagnostic['fatal'], isFalse);
    expect(diagnostic['exception'], contains('initialization.awesomeNotifications.core'));
    expect(diagnostic.toString(), isNot(contains('private-sentinel')));

    available = true;
    observer.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await tester.pump();
    await service.initialize();
    await service.showNotification(id: 1, title: 'test', body: 'test');
    expect(calls.where((e) => e == 'setEventHandles'), hasLength(1));
    expect(calls.where((e) => e == 'getBadgeCount'), hasLength(1));
    expect(calls.where((e) => e == 'resetBadge'), hasLength(1));
    expect(calls.last, 'createNewNotification');
    expect(messaging.subscriptions, 1);
    expect(messaging.initialMessages, 1);
  });

  testWidgets('an accepted post counts even when recovery cancels it before the plugin replies', (tester) async {
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil()..uid = 'owner';
    final posted = Completer<bool>();
    final posts = <Map>[];
    final ids = <int>[];
    var allowed = false;
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'getBadgeCount') return 0;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      if (call.method == 'isNotificationAllowed') return allowed;
      if (call.method == 'cancelNotification') ids.add(call.arguments as int);
      if (call.method == 'createNewNotification') {
        posts.add((call.arguments as Map)['content'] as Map);
        return posts.length == 1 ? posted.future : true;
      }
      return true;
    });
    final service = NotificationService.instance;
    addTearDown(() => WidgetsBinding.instance.removeObserver(service as WidgetsBindingObserver));
    await service.initialize();
    await tester.pump();
    ids.clear();
    var now = DateTime(2026, 12, 26);
    final notice = FullPhoneNotice(now: () => now, lifecycle: () => AppLifecycleState.paused);
    void warn() => notice.onSoundRefused(capture: 'mic', microphone: true, stillBlocked: () async => true);
    warn();
    await tester.pump();
    expect(posts, isEmpty);
    now = now.add(const Duration(minutes: 10));
    allowed = true;
    warn();
    await tester.pump();
    expect(posts, hasLength(1));
    notice.onFrameAccepted();
    posted.complete(true);
    await tester.pump();
    expect(ids, [15502]);
    expect(prefs.getInt(FullPhoneNoticeKind.recordingPaused.shownAtKey), now.millisecondsSinceEpoch);
    now = now.add(const Duration(minutes: 11));
    warn();
    await tester.pump();
    expect(posts, hasLength(1));
    expect(posts[0]['payload'], {'navigate_to': '/offline-sync'});
  });
  testWidgets('a storage alert respects a delayed permission check, post result, payload and cancellation id',
      (tester) async {
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil()..uid = 'owner';
    final permission = Completer<bool>();
    final posted = Completer<bool>();
    final ids = <int>[];
    final posts = <Map>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'getBadgeCount') return 0;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      if (call.method == 'isNotificationAllowed') return permission.future;
      if (call.method == 'cancelNotification') ids.add(call.arguments as int);
      if (call.method == 'createNewNotification') {
        posts.add((call.arguments as Map)['content'] as Map);
        return posts.length == 1 ? posted.future : true;
      }
      return true;
    });
    final service = NotificationService.instance;
    addTearDown(() => WidgetsBinding.instance.removeObserver(service as WidgetsBindingObserver));
    await service.initialize();
    await tester.pump();
    expect(ids, [15502]);
    ids.clear();
    var now = DateTime(2026, 12, 26);
    var state = AppLifecycleState.paused;
    final notice = FullPhoneNotice(now: () => now, lifecycle: () => state);
    void warn() => notice.onRecordingSaved(low: true, stillLow: () async => true);
    warn();
    state = AppLifecycleState.resumed;
    permission.complete(true);
    await tester.pump();
    expect(posts, isEmpty);
    state = AppLifecycleState.paused;
    now = now.add(const Duration(minutes: 10));
    warn();
    await tester.pump();
    expect(posts.single['id'], 15502);
    expect(posts.single['payload'], {'navigate_to': '/offline-sync'});
    final key = FullPhoneNoticeKind.almostFull.shownAtKey;
    // The slot must be durable before posting, and released on a definite refusal.
    expect(prefs.getInt(key), now.millisecondsSinceEpoch);
    posted.complete(false);
    await tester.pump();
    expect(prefs.getInt(key), 0);
    now = now.add(const Duration(minutes: 10));
    warn();
    await tester.pump();
    expect(prefs.getInt(key), now.millisecondsSinceEpoch);
    notice.reset();
    await tester.pump();
    expect(ids, [15502]);
  });

  testWidgets('a notification asks its owner last, waits for the phone, and a session change ends the pause reminder',
      (tester) async {
    await SharedPreferencesUtil.init();
    final calls = <MethodCall>[];
    var permission = Completer<bool>()..complete(true);
    final taken = Completer<bool>();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      if (call.method == 'getBadgeCount') return 0;
      if (call.method == 'isNotificationAllowed') return permission.future;
      if (call.method == 'createNewNotification') return taken.future;
      return true;
    });
    Iterable<MethodCall> named(String method) => calls.where((call) => call.method == method);
    final service = NotificationService.instance;
    addTearDown(() => WidgetsBinding.instance.removeObserver(service as WidgetsBindingObserver));
    await service.initialize();

    permission = Completer<bool>();
    var current = true;
    final refused = service.createNotification(title: 'test', canPost: () => current);
    await tester.pump();
    current = false;
    permission.complete(true);
    expect(await refused, isFalse);
    expect(named('createNewNotification'), isEmpty);

    bool? posted;
    unawaited(service.createNotification(title: 'test').then((value) => posted = value));
    await tester.pump();
    expect(named('createNewNotification'), hasLength(1));
    expect(posted, isNull);
    taken.complete(true);
    await tester.pump();
    expect(posted, isTrue);

    AuthService.instance.handleAuthUserChanged('someone');
    await tester.pump();
    expect(named('cancelNotification').map((call) => call.arguments), contains(PausedPendantReminder.notificationId));
  });

  testWidgets('unrelated initialization errors still reach startup diagnostics', (tester) async {
    messenger.setMockMethodCallHandler(channel, (_) async {
      throw PlatformException(code: 'INITIALIZATION_EXCEPTION', details: 'arguments.required.channelList');
    });
    await expectLater(NotificationService.instance.initialize(), throwsA(isA<PlatformException>()));
  });

  testWidgets('iOS notification startup and interaction do not wait for badge service', (tester) async {
    final calls = <String>[];
    AwesomeNotificationsPlatform.operatingSystem = 'ios';
    AwesomeNotificationsPlatform.resetInstance();
    final initialMessages = messaging.initialMessages;
    final stalled = Completer<void>();
    binding.rasterized = Completer<void>();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      return true;
    });
    messenger.setMockMethodCallHandler(const MethodChannel('com.omi/launch'), (call) async {
      calls.add(call.method);
      await stalled.future;
      return null;
    });
    final service = NotificationService.instance;
    addTearDown(() => WidgetsBinding.instance.removeObserver(service as WidgetsBindingObserver));
    await service.initialize();
    await NotificationUtil.initializeNotificationsEventListeners();
    var taps = 0;
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: GestureDetector(onTap: () => taps++, child: const Text('Sign in')),
    ));
    binding.rasterized.complete();
    await tester.pump();
    expect(calls, isNot(contains('getBadgeCount')));
    expect(calls, isNot(contains('resetBadge')));
    expect(calls, isNot(contains('clearLaunchBadge')));
    final clear = NotificationUtil.clearLaunchBadge();
    await tester.pump();
    await tester.tap(find.text('Sign in'));
    await tester.pump(const Duration(seconds: 60));
    expect(taps, 1);
    expect(calls, contains('setEventHandles'));
    expect(messaging.initialMessages, initialMessages + 1);
    expect(calls, isNot(contains('requestNotifications')));
    await NotificationUtil.clearLaunchBadge();
    expect(calls.where((method) => method == 'clearLaunchBadge'), hasLength(1));
    stalled.complete();
    await clear;
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
}
