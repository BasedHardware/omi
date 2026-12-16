// Push follows OutboundPolicy: off Omi's data plane there is no APNS/FCM token request, no upload
// and no token-refresh or message listener; on it, registration runs as before.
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
import 'package:omi/env/outbound_policy.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications/notification_interface.dart';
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
  Future<void> signOut() async => user = null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<(NotificationInterface, _Messaging)> signedInService() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    setupFirebaseCoreMocks();
    await Firebase.initializeApp(
        options: const FirebaseOptions(
            apiKey: 'fake', appId: '1:1:ios:fake', messagingSenderId: '1', projectId: 'demo-omi-local'));
    final previousOS = AwesomeNotificationsPlatform.operatingSystem;
    AwesomeNotificationsPlatform.operatingSystem = 'ios';
    AwesomeNotificationsPlatform.resetInstance();
    final messaging = _Messaging();
    FirebaseMessagingPlatform.instance = messaging;
    final gateway = _Gateway();
    AuthService.installLocalHarnessTokenGateway(gateway);
    AuthService.instance.markAuthenticatedUser('alice');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('awesome_notifications'), (call) async {
      if (call.method == 'getBadgeCount') return 0;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      return true;
    });
    final service = createNotificationService();
    addTearDown(() async {
      OutboundPolicy.debugThirdPartyServicesAllowed = true;
      gateway.user = null;
      AuthService.instance.handleAuthUserChanged(null);
      if (service is WidgetsBindingObserver) WidgetsBinding.instance.removeObserver(service as WidgetsBindingObserver);
      AwesomeNotificationsPlatform.operatingSystem = previousOS;
      AwesomeNotificationsPlatform.resetInstance();
      await messaging.rotations.close();
    });
    return (service, messaging);
  }

  testWidgets("off Omi's data plane nothing is requested, uploaded or listened for", (tester) async {
    OutboundPolicy.debugThirdPartyServicesAllowed = false;
    final (service, messaging) = await signedInService();

    await service.initialize();
    await service.register();
    service.saveNotificationToken();
    await service.saveFcmToken('rotated');
    await tester.pump();

    expect(messaging.reads, 0, reason: 'no APNS or FCM token request');
    expect(messaging.subscriptions, 0, reason: 'no token-refresh listener');
  });

  testWidgets("on Omi's data plane registration runs as on main", (tester) async {
    final (service, messaging) = await signedInService();

    await service.initialize();
    await service.register();
    await tester.pump();

    expect(messaging.subscriptions, 1);
    expect(messaging.reads, greaterThan(0));
    // No APNS token in this fake, so registration schedules retries; signing out cancels them.
    AuthService.instance.handleAuthUserChanged(null);
    await tester.pump(const Duration(minutes: 2));
  });
}
