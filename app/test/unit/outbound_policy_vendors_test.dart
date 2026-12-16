// Intercom and Klaviyo follow OutboundPolicy: neither starts off Omi's data plane, and a live
// switch away ends their sessions without orphaning an anonymous support conversation.
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/outbound_policy.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications/klaviyo_push_service.dart';
import 'package:omi/utils/analytics/intercom.dart';

class _Env implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => 'https://api.omi.me/';
  @override
  String? get intercomAppId => 'test-app';
  @override
  String? get intercomIOSApiKey => 'test-key';
  @override
  String? get intercomAndroidApiKey => 'test-key';
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

class _Gateway implements AuthTokenGateway {
  AuthUserSnapshot? user = const AuthUserSnapshot(uid: 'uid-1');
  @override
  AuthUserSnapshot? get currentUser => user;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async => user = null;
}

class _Klaviyo implements KlaviyoSdkAdapter {
  final calls = <String>[];
  @override
  Future<void> setLoggingEnabled(bool enabled) async => calls.add('setLoggingEnabled');
  @override
  Future<void> initialize(String apiKey) async => calls.add('initialize');
  @override
  Future<void> setProfile({required String externalId, String? email, String? firstName, String? lastName}) async =>
      calls.add('setProfile');
  @override
  Future<void> setPushToken(String token) async => calls.add('setPushToken');
  @override
  Future<void> resetProfile() async => calls.add('resetProfile');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_Env()));
  tearDown(() => OutboundPolicy.debugThirdPartyServicesAllowed = true);

  group('Intercom', () {
    const channel = MethodChannel('maido.io/intercom');
    final calls = <String>[];
    late IntercomManager manager;
    String? nativeUser; // null: nobody; '': anonymous; else the user id.

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      final auth = AuthService.forTesting(tokenGateway: _Gateway())..handleAuthUserChanged('uid-1');
      manager = IntercomManager.forTesting(auth);
      calls.clear();
      nativeUser = null;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call.method);
        switch (call.method) {
          case 'logout':
            nativeUser = null;
          case 'loginUnidentifiedUser':
            nativeUser = '';
          case 'loginIdentifiedUserWithUserId':
            nativeUser = (call.arguments as Map)['userId'] as String;
          case 'isUserLoggedIn':
            return nativeUser != null;
          case 'fetchLoggedInUserAttributes':
            return {'user_id': nativeUser == '' ? null : nativeUser};
        }
        return null;
      });
    });
    tearDown(() async {
      await manager.disposeForTesting();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
    });

    test('is not initialized off Omi\'s data plane, and support reports itself unavailable', () async {
      OutboundPolicy.debugThirdPartyServicesAllowed = false;

      await manager.initIntercom();

      expect(calls, isNot(contains('initialize')));
      expect(manager.isIntercomEnabled, isFalse);
    });

    test('a live switch away ends an identified session', () async {
      await manager.initIntercom();
      SharedPreferencesUtil().uid = 'uid-1';
      await manager.syncCurrentUser();
      expect(nativeUser, 'uid-1');

      OutboundPolicy.debugThirdPartyServicesAllowed = false;
      await manager.endSessionForPolicy();

      expect(calls, contains('logout'));
      expect(nativeUser, isNull);
      expect(manager.isIntercomEnabled, isFalse, reason: 'no dead support button after the switch');
    });

    test('a live switch away keeps an anonymous user logged in, so their conversation survives', () async {
      await manager.initIntercom();
      await manager.loginUnidentifiedUser();
      expect(nativeUser, '');
      calls.clear();

      OutboundPolicy.debugThirdPartyServicesAllowed = false;
      await manager.endSessionForPolicy();

      expect(calls, isNot(contains('logout')));
      expect(nativeUser, '');
    });
  });

  group('Klaviyo', () {
    test('neither starts nor syncs identity and token off Omi\'s data plane', () async {
      final sdk = _Klaviyo();
      var allowed = false;
      final klaviyo = KlaviyoPushService.forTesting(adapter: sdk, isThirdPartyAllowed: () => allowed);

      await klaviyo.initialize();
      await klaviyo.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'token');

      expect(klaviyo.isEnabled, isFalse);
      expect(sdk.calls, isEmpty);
    });

    test('a live switch away clears the profile it had synced', () async {
      final sdk = _Klaviyo();
      var allowed = true;
      final klaviyo = KlaviyoPushService.forTesting(adapter: sdk, isThirdPartyAllowed: () => allowed);
      await klaviyo.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'token');
      expect(sdk.calls, containsAll(['initialize', 'setProfile', 'setPushToken']));

      allowed = false;
      sdk.calls.clear();
      await klaviyo.resetProfile(); // the step PlatformManager.stopThirdPartyServices runs
      await klaviyo.syncIdentityAndPushToken(uid: 'uid-1', pushToken: 'token-2');

      expect(sdk.calls, ['resetProfile']);
    });
  });
}
