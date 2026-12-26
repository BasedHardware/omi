import 'dart:async';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/auth/auth_token_result.dart';

import 'package:omi/env/env.dart';
import 'package:omi/utils/analytics/intercom.dart';

/// What `IntercomManager.updateUser` hands the Intercom SDK. The app sends the stored email and
/// name on every signed-in launch, so a returning user's support conversation says who they are.
/// The SDK writes "" as a real value, so a missing email or name must go as null, never as "".

/// The running platform's Intercom SDK key; null models a build without one.
String? _platformKey = 'test-key';

class _Env implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  String? get intercomAppId => 'test-app';
  @override
  String? get intercomIOSApiKey => _platformKey;
  @override
  String? get intercomAndroidApiKey => _platformKey;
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
  AuthUserSnapshot? user = const AuthUserSnapshot(uid: 'uid-1', email: 'ada@example.com', displayName: 'Ada Lovelace');
  @override
  AuthUserSnapshot? get currentUser => user;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async => user = null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('maido.io/intercom');
  final calls = <MethodCall>[];
  late _Gateway gateway;
  late AuthService auth;
  late IntercomManager manager;

  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    gateway = _Gateway();
    auth = AuthService.forTesting(tokenGateway: gateway);
    auth.handleAuthUserChanged('uid-1');
    manager = IntercomManager.forTesting(auth);
    SharedPreferencesUtil().uid = 'uid-1';
    calls.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return null;
    });
  });

  tearDown(() async {
    await manager.disposeForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  /// Native SDK state as the plugin reports it: null is nobody, '' is anonymous, else the user id.
  String? nativeUser;
  void statefulNative({Future<void> Function()? beforeAnonymousLogin}) {
    nativeUser = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      switch (call.method) {
        case 'logout':
          nativeUser = null;
        case 'loginUnidentifiedUser':
          await beforeAnonymousLogin?.call();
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
  }

  Map<Object?, Object?> sent() => calls.singleWhere((c) => c.method == 'updateUser').arguments as Map;

  test('sends the email, name and uid it is given', () async {
    SharedPreferencesUtil()
      ..email = 'ada@example.com'
      ..givenName = 'Ada'
      ..familyName = 'Lovelace';
    await manager.syncCurrentUser();

    expect(sent()['email'], 'ada@example.com');
    expect(sent()['name'], 'Ada Lovelace');
    expect(sent()['userId'], 'uid-1');
  });

  test('a missing email or name goes as null, so it cannot erase what Intercom already has', () async {
    gateway.user = const AuthUserSnapshot(uid: 'uid-1');
    await manager.syncCurrentUser();

    expect(sent()['email'], isNull);
    expect(sent()['name'], isNull);
    expect(sent()['userId'], 'uid-1');
  });
  test('attributes follow a confirmed login for the captured account', () async {
    final prefs = SharedPreferencesUtil()
      ..uid = 'uid-1'
      ..email = 'ada@example.com'
      ..givenName = 'Ada';
    await manager.syncCurrentUser();
    expect(calls.map((call) => call.method), ['isUserLoggedIn', 'loginIdentifiedUserWithUserId', 'updateUser']);
    expect(sent()['email'], prefs.email);
    expect(sent()['userId'], 'uid-1');
  });

  test('failed login sends no profile attributes into the previous session', () async {
    SharedPreferencesUtil()
      ..uid = 'uid-1'
      ..email = 'ada@example.com';
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'loginIdentifiedUserWithUserId') throw PlatformException(code: 'login_failed');
      return null;
    });
    await manager.syncCurrentUser();
    expect(calls.where((call) => call.method == 'updateUser'), isEmpty);
  });

  for (final replacementUid in ['', 'uid-2']) {
    test('late login after sign-out or account switch cannot send attributes ($replacementUid)', () async {
      final prefs = SharedPreferencesUtil()
        ..uid = 'uid-1'
        ..email = 'ada@example.com';
      final login = Completer<void>();
      final started = Completer<void>();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        if (call.method == 'loginIdentifiedUserWithUserId') {
          started.complete();
          await login.future;
        }
        return null;
      });
      final sync = manager.syncCurrentUser();
      await started.future;
      gateway.user = replacementUid.isEmpty ? null : AuthUserSnapshot(uid: replacementUid);
      auth.handleAuthUserChanged(gateway.user?.uid);
      prefs
        ..uid = replacementUid
        ..email = 'other@example.com';
      login.complete();
      await sync;
      expect(calls.where((call) => call.method == 'updateUser'), isEmpty);
      await manager.disposeForTesting();
      final afterLogin = calls.map((call) => call.method).skipWhile((m) => m != 'loginIdentifiedUserWithUserId');
      expect(afterLogin.elementAt(1), 'logout', reason: 'late native identity is cleared');
    });
  }
  test('account B cannot complete before pending native login A; final SDK identity is B', () async {
    var nativeUid = '';
    final loginA = Completer<void>();
    final startedA = Completer<void>();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'logout') nativeUid = '';
      if (call.method == 'loginIdentifiedUserWithUserId') {
        final uid = (call.arguments as Map)['userId'] as String;
        if (uid == 'uid-1') {
          startedA.complete();
          await loginA.future;
        }
        nativeUid = uid;
      }
      return null;
    });
    final first = manager.syncCurrentUser();
    await startedA.future;
    gateway.user = const AuthUserSnapshot(uid: 'uid-2', email: 'second@example.com');
    auth.handleAuthUserChanged('uid-2');
    SharedPreferencesUtil()
      ..uid = 'uid-2'
      ..email = 'second@example.com';
    final second = manager.syncCurrentUser();
    await Future<void>.delayed(Duration.zero);
    expect(calls.where((c) => c.method == 'loginIdentifiedUserWithUserId'), hasLength(1));
    loginA.complete();
    await Future.wait([first, second]);
    expect(nativeUid, 'uid-2');
    expect(sent()['userId'], 'uid-2');
    expect(sent()['email'], 'second@example.com');
  });

  test('A to B to A uses a new session and drops stale profile attributes', () async {
    final login = Completer<void>();
    final started = Completer<void>();
    var attempts = 0;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'loginIdentifiedUserWithUserId' && ++attempts == 1) {
        started.complete();
        await login.future;
      }
      return null;
    });
    SharedPreferencesUtil().email = 'old@example.com';
    final old = manager.syncCurrentUser();
    await started.future;
    gateway.user = const AuthUserSnapshot(uid: 'uid-2');
    auth.handleAuthUserChanged('uid-2');
    gateway.user = const AuthUserSnapshot(uid: 'uid-1', email: 'new@example.com');
    auth.handleAuthUserChanged('uid-1');
    SharedPreferencesUtil().email = 'new@example.com';
    final current = manager.syncCurrentUser();
    login.complete();
    await Future.wait([old, current]);
    expect(attempts, 2);
    expect(sent()['email'], 'new@example.com');
  });

  test('sign-out clears an already established native identity', () async {
    await manager.syncCurrentUser();
    calls.clear();
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    await manager.disposeForTesting();
    expect(calls.map((call) => call.method), ['logout']);
  });

  test('messenger refuses a failed native identity instead of opening an old account', () async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'loginIdentifiedUserWithUserId') throw PlatformException(code: 'login_failed');
      return null;
    });
    await expectLater(manager.displayMessenger(), throwsStateError);
    expect(calls.where((call) => call.method == 'displayMessenger'), isEmpty);
  });
  test('account B with no profile cannot inherit cached account A email or surname', () async {
    SharedPreferencesUtil()
      ..uid = 'uid-2'
      ..email = 'old-account@example.com'
      ..givenName = 'Old'
      ..familyName = 'Surname';
    gateway.user = const AuthUserSnapshot(uid: 'uid-2');
    auth.handleAuthUserChanged('uid-2');
    await manager.syncCurrentUser();
    expect(sent()['userId'], 'uid-2');
    expect(sent()['email'], isNull);
    expect(sent()['name'], isNull);
  });
  test('reopening anonymous support preserves the existing anonymous session', () async {
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    await manager.displayMessenger();
    await manager.displayMessenger();
    expect(calls.where((call) => call.method == 'loginUnidentifiedUser'), hasLength(1));
    expect(calls.where((call) => call.method == 'logout'), hasLength(1));
    expect(calls.where((call) => call.method == 'displayMessenger'), hasLength(2));
  });

  test('failed anonymous login cannot open the messenger', () async {
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'loginUnidentifiedUser') throw PlatformException(code: 'login_failed');
      return null;
    });
    await expectLater(manager.displayMessenger(), throwsStateError);
    expect(calls.where((call) => call.method == 'displayMessenger'), isEmpty);
  });

  test('signing in after anonymous support keeps that user, so Intercom merges it into the account', () async {
    statefulNative();
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    await manager.displayMessenger();
    expect(nativeUser, '');
    calls.clear();
    gateway.user = const AuthUserSnapshot(uid: 'uid-1', email: 'ada@example.com');
    auth.handleAuthUserChanged('uid-1');
    SharedPreferencesUtil().uid = 'uid-1';
    await manager.syncCurrentUser();
    expect(calls.where((call) => call.method == 'logout'), isEmpty);
    expect(nativeUser, 'uid-1');
  });

  test('an anonymous user the SDK kept from an earlier launch is reused, not logged out', () async {
    statefulNative();
    nativeUser = '';
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    await manager.displayMessenger();
    expect(calls.where((call) => call.method == 'logout' || call.method == 'loginUnidentifiedUser'), isEmpty);
    expect(calls.where((call) => call.method == 'displayMessenger'), hasLength(1));
  });

  for (final failedLookup in ['isUserLoggedIn', 'fetchLoggedInUserAttributes']) {
    for (final signedIn in [false, true]) {
      test('failed $failedLookup cannot open support when signedIn=$signedIn', () async {
        if (!signedIn) {
          gateway.user = null;
          auth.handleAuthUserChanged(null);
          SharedPreferencesUtil().uid = '';
        }
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel,
            (call) async {
          calls.add(call);
          if (call.method == failedLookup) throw PlatformException(code: 'identity_lookup_failed');
          if (call.method == 'isUserLoggedIn') return true;
          return null;
        });
        await expectLater(manager.displayMessenger(), throwsA(isA<PlatformException>()));
        expect(calls.where((call) => call.method == 'displayMessenger' || call.method == 'updateUser'), isEmpty);
      });
    }
  }

  test('an identified SDK user from an earlier launch is cleared before anonymous support', () async {
    statefulNative();
    nativeUser = 'previous-owner';
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    await manager.displayMessenger();
    expect(calls.map((call) => call.method), [
      'isUserLoggedIn',
      'fetchLoggedInUserAttributes',
      'logout',
      'loginUnidentifiedUser',
      'displayMessenger',
    ]);
    expect(nativeUser, '');
  });

  test('signing out of an identified account still logs it out before anonymous support', () async {
    statefulNative();
    await manager.syncCurrentUser();
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    await manager.displayMessenger();
    expect(calls.map((call) => call.method).skipWhile((m) => m != 'updateUser').skip(1).first, 'logout');
    expect(nativeUser, '');
  });

  test('signing in while the anonymous login is in flight keeps that user for the merge', () async {
    final started = Completer<void>();
    final release = Completer<void>();
    statefulNative(beforeAnonymousLogin: () {
      started.complete();
      return release.future;
    });
    gateway.user = null;
    auth.handleAuthUserChanged(null);
    SharedPreferencesUtil().uid = '';
    final anonymous = manager.loginUnidentifiedUser();
    await started.future;
    gateway.user = const AuthUserSnapshot(uid: 'uid-1', email: 'ada@example.com');
    auth.handleAuthUserChanged('uid-1');
    SharedPreferencesUtil().uid = 'uid-1';
    release.complete();
    await anonymous;
    await manager.syncCurrentUser();
    expect(calls.map((call) => call.method).skipWhile((m) => m != 'loginUnidentifiedUser'), isNot(contains('logout')));
    expect(nativeUser, 'uid-1');
  });

  test('a build without the platform SDK key never initializes Intercom or offers support chat', () async {
    _platformKey = null;
    addTearDown(() => _platformKey = 'test-key');
    await manager.initIntercom();
    await manager.displayMessenger();
    expect(calls, isEmpty);
    expect(manager.isIntercomEnabled, isFalse);
  });

  group('an app started in the background', () {
    List<String> methods() => [for (final call in calls) call.method];

    // Each test may reach `resumed`; the next one starts off screen again.
    tearDown(() {
      final binding = TestWidgetsFlutterBinding.instance;
      if (binding.lifecycleState == null) return;
      for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
        binding.handleAppLifecycleStateChanged(state);
      }
    });

    test('starts Intercom only when allowed, then signs in and hands over the push token', () async {
      statefulNative();
      unawaited(manager.initIntercom());
      final signedIn = manager.syncCurrentUser();
      final token = manager.sendTokenToIntercom('push-token');
      await pumpEventQueue();
      expect(calls, isEmpty);
      expect(manager.isIntercomEnabled, isTrue);

      manager.allowStart();
      await Future.wait([signedIn, token]);
      expect(methods().first, 'initialize');
      expect(methods(), containsAll(['loginIdentifiedUserWithUserId', 'updateUser', 'sendTokenToIntercom']));
      expect(nativeUser, 'uid-1');
    });

    test('opening support chat starts Intercom and shows the chat for the signed-in user', () async {
      statefulNative();
      unawaited(manager.initIntercom());
      await manager.displayMessenger();
      expect(methods().first, 'initialize');
      expect(methods().last, 'displayMessenger');
      expect(nativeUser, 'uid-1');
    });

    test('opening a help article starts Intercom first', () async {
      unawaited(manager.initIntercom());
      await manager.displayFirmwareUpdateArticle();
      expect(methods(), ['initialize', 'displayArticle']);
    });

    test('an account change before the start signs in only the new account', () async {
      statefulNative();
      unawaited(manager.initIntercom());
      final first = manager.syncCurrentUser();
      gateway.user = const AuthUserSnapshot(uid: 'uid-2');
      auth.handleAuthUserChanged('uid-2');
      SharedPreferencesUtil().uid = 'uid-2';
      final second = manager.syncCurrentUser();
      manager.allowStart();
      await Future.wait([first, second]);
      expect([
        for (final call in calls)
          if (call.method == 'loginIdentifiedUserWithUserId') (call.arguments as Map)['userId']
      ], [
        'uid-2'
      ]);
      expect(nativeUser, 'uid-2');
    });

    test('coming on screen starts Intercom', () async {
      final started = manager.initIntercom();
      await pumpEventQueue();
      expect(calls, isEmpty);
      TestWidgetsFlutterBinding.instance.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      TestWidgetsFlutterBinding.instance.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await started;
      expect(methods(), ['initialize']);
    });

    test('an SDK that fails to start neither throws nor offers support chat', () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (_) async => throw PlatformException(code: 'failed'));
      manager.allowStart();
      await manager.initIntercom();
      expect(manager.isIntercomEnabled, isFalse);
    });
  });
}
