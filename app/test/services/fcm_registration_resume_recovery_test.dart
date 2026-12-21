// FCM tokens: a resume re-registers the signed-in owner after a session event revoked admission.
// Own file: FirebaseMessaging.instance caches the first test's platform delegate per isolate.
import 'dart:async';
import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:firebase_messaging_platform_interface/firebase_messaging_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications/notification_service_fcm.dart';

class _Messaging extends FirebaseMessagingPlatform {
  final rotations = StreamController<String>.broadcast();
  var reads = 0;
  var subscriptions = 0;
  @override
  FirebaseMessagingPlatform delegateFor({required FirebaseApp app}) => this;
  @override
  FirebaseMessagingPlatform setInitialValues({bool? isAutoInitEnabled}) => this;
  @override
  Future<RemoteMessage?> getInitialMessage() async => null;
  @override
  Future<String?> getAPNSToken() async {
    reads++;
    return null;
  }

  @override
  Future<String?> getToken({String? vapidKey}) async {
    reads++;
    return null;
  }

  @override
  Stream<String> get onTokenRefresh {
    subscriptions++;
    return rotations.stream;
  }
}

class _Gateway implements AuthTokenGateway {
  AuthUserSnapshot? user = const AuthUserSnapshot(uid: 'alice');
  @override
  AuthUserSnapshot? get currentUser => user;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async {
    user = null;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  testWidgets('a resume restores the push registration a session event revoked while notifications stay on',
      (tester) async {
    SharedPreferences.setMockInitialValues({'notificationsEnabled': true});
    await SharedPreferencesUtil.init();
    setupFirebaseCoreMocks();
    await Firebase.initializeApp(
        options: const FirebaseOptions(
            apiKey: 'fake', appId: '1:1:ios:fake', messagingSenderId: '1', projectId: 'demo-omi-local'));
    final previousOS = AwesomeNotificationsPlatform.operatingSystem;
    AwesomeNotificationsPlatform.operatingSystem = 'ios';
    AwesomeNotificationsPlatform.resetInstance();
    addTearDown(() {
      AwesomeNotificationsPlatform.operatingSystem = previousOS;
      AwesomeNotificationsPlatform.resetInstance();
    });
    final messaging = _Messaging();
    FirebaseMessagingPlatform.instance = messaging;
    final gateway = _Gateway();
    AuthService.installLocalHarnessTokenGateway(gateway);
    AuthService.instance.markAuthenticatedUser('alice');
    var allowed = true;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('awesome_notifications'), (call) async {
      if (call.method == 'getBadgeCount') return 0;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      if (call.method == 'isNotificationAllowed') return allowed;
      return true;
    });
    final service = createNotificationService();
    final observer = service as WidgetsBindingObserver;
    addTearDown(() async {
      gateway.user = null;
      AuthService.instance.handleAuthUserChanged(null);
      WidgetsBinding.instance.removeObserver(observer);
      await messaging.rotations.close();
    });
    Future<void> resume() async {
      observer.didChangeAppLifecycleState(AppLifecycleState.resumed);
      for (var i = 0; i < 5; i++) {
        await tester.pump();
      }
    }

    await service.initialize();
    await service.register();
    final admitted = messaging.reads;
    // Cold start: sign-in settles after the first registration began and revokes its admission.
    AuthService.instance.markAuthenticatedUser('alice');
    messaging.rotations.add('rotated');
    await tester.pump();
    expect(messaging.reads, admitted, reason: 'a token event still cannot admit anyone');

    SharedPreferencesUtil().notificationsEnabled = false;
    await resume();
    expect(messaging.reads, admitted, reason: 'notifications are off: Home owns turning them on');

    SharedPreferencesUtil().notificationsEnabled = true;
    allowed = false;
    await resume();
    expect(messaging.reads, admitted, reason: 'no OS permission, no registration');

    allowed = true;
    await resume();
    expect(messaging.reads, greaterThan(admitted), reason: 'the signed-in owner registers again');

    // End the session so no registration retry outlives the test.
    AuthService.instance.markAuthenticatedUser('alice');
    await tester.pump(const Duration(minutes: 2));
  });
}
