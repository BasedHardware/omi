import 'dart:async';

import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging_platform_interface/firebase_messaging_platform_interface.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/services/notifications.dart';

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

  testWidgets('unrelated initialization errors still reach startup diagnostics', (tester) async {
    messenger.setMockMethodCallHandler(channel, (_) async {
      throw PlatformException(code: 'INITIALIZATION_EXCEPTION', details: 'arguments.required.channelList');
    });
    await expectLater(NotificationService.instance.initialize(), throwsA(isA<PlatformException>()));
  });

  testWidgets('iOS renders the first frame while the badge service is unresponsive', (tester) async {
    final calls = <String>[];
    final stalled = Completer<void>();
    binding.rasterized = Completer<void>();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      if (call.method == 'getBadgeCount' || call.method == 'resetBadge') {
        await stalled.future;
        return call.method == 'getBadgeCount' ? 2 : null;
      }
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      return true;
    });
    final service = NotificationService.instance;
    addTearDown(() => WidgetsBinding.instance.removeObserver(service as WidgetsBindingObserver));
    await service.initialize();
    expect(calls, isNot(contains('resetBadge')));
    await tester.pumpWidget(const Text('Ready', textDirection: TextDirection.ltr));
    expect(find.text('Ready'), findsOneWidget);
    expect(calls, isNot(contains('resetBadge')));
    binding.rasterized.complete();
    await tester.pump();
    await tester.pump(const Duration(seconds: 60));
    expect(calls, isNot(contains('getBadgeCount')));
    expect(calls.where((method) => method == 'resetBadge'), hasLength(1));
    stalled.complete();
    await tester.pump();
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
}
