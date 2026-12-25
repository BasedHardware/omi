import 'dart:async';
import 'dart:convert';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/http/api/support_chat.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/intercom.dart';

/// Support chat logs in with a signed token when it can get one, and opens as before when not.

class _Env implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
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

/// Every point where the login waits: before and after each SDK call, each write of the stored
/// login, the token request and the connectivity check. [at] runs when the wait number [stop] is reached.
class _Waits {
  int passed = 0;
  int? stop;
  Future<void> Function()? at;

  Future<void> pass() async {
    if (passed++ == stop) await at!();
  }

  void arm([int? stop, Future<void> Function()? at]) {
    passed = 0;
    this.stop = stop;
    this.at = at;
  }
}

class _Store extends InMemorySharedPreferencesStore {
  _Store(this.waits) : super.empty();
  final _Waits waits;

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    if (!key.contains('supportChatLogin')) return super.setValue(valueType, key, value);
    await waits.pass();
    final done = await super.setValue(valueType, key, value);
    await waits.pass();
    return done;
  }

  @override
  Future<bool> remove(String key) async {
    if (!key.contains('supportChatLogin')) return super.remove(key);
    await waits.pass();
    final done = await super.remove(key);
    await waits.pass();
    return done;
  }
}

typedef _Identity = ({String uid, String jwt});

/// The Intercom SDK as its source reads: the token stays with the identity, logout keeps the last
/// identity aside, and the same person logging in again without a new token gets it back, unasked.
class _Sdk {
  _Sdk(this.waits, this.signedIn);
  final _Waits waits;

  /// The account signed in to the app right now, '' for none.
  final String Function() signedIn;

  /// Things that must never happen, whatever is interrupted.
  final wrongs = <String>[];
  bool _tokenFits(String uid) => jwt.isEmpty || jwt.startsWith('jwt-$uid');

  /// The app process ended: what the SDK holds only in memory is gone.
  void restart() => kept = null;

  final calls = <MethodCall>[];
  _Identity? live;
  _Identity? kept;
  String jwt = '';
  bool online = true;
  bool setJwtFails = false;

  /// An SDK call that fails, by name.
  String? failing;

  /// Anonymous chats the SDK was told to forget.
  int lostChats = 0;
  Future<void> Function(String uid)? beforeLogin;

  /// What Intercom's servers answer to a request carrying this token.
  bool Function(String jwt) accepts = (_) => true;

  List<String> get methods => [for (final call in calls) call.method];

  Future<Object?> handle(MethodCall call) async {
    final asker = signedIn();
    await waits.pass();
    try {
      return await _answer(call, asker);
    } finally {
      await waits.pass();
    }
  }

  /// [asker] was signed in when the app made the call. One already made cannot be taken back.
  Future<Object?> _answer(MethodCall call, String asker) async {
    calls.add(call);
    if (call.method == failing) throw PlatformException(code: 'failed');
    final args = call.arguments is Map ? call.arguments as Map : const {};
    switch (call.method) {
      case 'setUserJwt':
        final next = args['jwt'] as String;
        if (setJwtFails) throw PlatformException(code: 'jwt');
        if (next.isEmpty) return null;
        if (kept != null && kept!.jwt != next) kept = null;
        jwt = next;
        if (live != null) live = (uid: live!.uid, jwt: next);
      case 'logout':
        if (live?.uid == '') lostChats++;
        if (live != null) kept = (uid: live!.uid, jwt: jwt);
        live = null;
        jwt = '';
      case 'isUserLoggedIn':
        return live != null;
      case 'fetchLoggedInUserAttributes':
        return {'user_id': live!.uid.isEmpty ? null : live!.uid};
      case 'loginUnidentifiedUser':
        live = (uid: '', jwt: jwt);
      case 'loginIdentifiedUserWithUserId':
        final uid = args['userId'] as String;
        if (uid != asker) wrongs.add('login of $uid while $asker is signed in');
        if (!_tokenFits(uid)) wrongs.add('login of $uid with $jwt');
        await beforeLogin?.call(uid);
        if (kept?.uid == uid) {
          jwt = kept!.jwt;
          if (!_tokenFits(uid)) wrongs.add('restored $uid with $jwt');
          live = kept;
          kept = null;
          return null;
        }
        live = (uid: uid, jwt: jwt);
        kept = null;
        if (!online || (jwt.isNotEmpty && !accepts(jwt))) throw PlatformException(code: 'login_failed');
      case 'sendTokenToIntercom' || 'displayMessenger':
        // Someone who asked while signed out may still get an anonymous chat.
        final anonymousChat = call.method == 'displayMessenger' && live?.uid == '';
        if (live?.uid != asker && !anonymousChat) wrongs.add('${call.method} for ${live?.uid} as $asker');
      case 'updateUser':
        if (live?.uid != args['userId']) wrongs.add('profile of ${args['userId']} for ${live?.uid}');
    }
    return null;
  }
}

ApiResult<SupportChatToken> _token(String value) => ApiSuccess(SupportChatToken(value, const Duration(hours: 1)));
const ApiResult<SupportChatToken> _notAvailable = ApiFailure(ApiProblem(ApiProblemKind.notFound, statusCode: 404));
const ApiResult<SupportChatToken> _unreachable = ApiFailure(ApiProblem(ApiProblemKind.transport));

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('maido.io/intercom');
  late _Gateway gateway;
  late AuthService auth;
  late _Sdk sdk;
  late IntercomManager manager;
  late List<String> fetched;
  late Future<ApiResult<SupportChatToken>> Function(String uid) answer;
  late DateTime now;
  late bool online;
  late _Waits waits;

  IntercomManager newManager() => IntercomManager.forTesting(
        auth,
        fetchToken: (uid, {canSend}) async {
          fetched.add(uid);
          await waits.pass();
          return answer(uid);
        },
        online: () async {
          await waits.pass();
          return online;
        },
        now: () => now,
      );

  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    waits = _Waits();
    SharedPreferences.setMockInitialValues({});
    SharedPreferencesStorePlatform.instance = _Store(waits);
    await SharedPreferencesUtil.init();
    gateway = _Gateway();
    auth = AuthService.forTesting(tokenGateway: gateway)..handleAuthUserChanged('uid-1');
    SharedPreferencesUtil().uid = 'uid-1';
    sdk = _Sdk(waits, () => gateway.user?.uid ?? '');
    fetched = [];
    now = DateTime.utc(2027, 3, 1, 12);
    online = true;
    answer = (uid) async => _token('jwt-$uid-${fetched.length}');
    manager = newManager();
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, sdk.handle);
  });

  tearDown(() async {
    await manager.disposeForTesting();
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  void switchTo(String uid) {
    gateway.user = uid.isEmpty ? null : AuthUserSnapshot(uid: uid);
    auth.handleAuthUserChanged(uid.isEmpty ? null : uid);
    SharedPreferencesUtil().uid = uid;
  }

  /// The app was closed and opened again: the SDK's identity and the preferences outlive it.
  Future<void> relaunch() async {
    await manager.disposeForTesting();
    sdk.restart();
    SharedPreferences.resetStatic();
    await SharedPreferencesUtil.init();
    // The first auth event of a launch reports the restored account.
    auth = AuthService.forTesting(tokenGateway: gateway);
    manager = newManager();
    await manager.initIntercom();
    sdk.calls.clear();
    await manager.finishSignOut();
    auth.handleAuthUserChanged(gateway.user?.uid);
    fetched.clear();
  }

  /// Futures belong to the zone that made them, so the manager has to be made under the fake clock.
  void inFakeTime(void Function(FakeAsync async) body) {
    final real = manager;
    fakeAsync((async) {
      manager = newManager();
      body(async);
      unawaited(manager.disposeForTesting());
      async.flushMicrotasks();
    });
    manager = real;
  }

  int opened() => sdk.methods.where((m) => m == 'displayMessenger').length;

  test('the token reaches the SDK before the login', () async {
    await manager.displayMessenger();
    expect(sdk.methods.where((m) => m == 'setUserJwt' || m.startsWith('login')).toList(),
        ['setUserJwt', 'loginIdentifiedUserWithUserId']);
    expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-uid-1-1'));
    expect(opened(), 1);
    await manager.displayMessenger();
    expect(fetched, hasLength(1), reason: 'a live token is not fetched again');
  });

  for (final (name, reply) in <(String, Future<ApiResult<SupportChatToken>> Function(String))>[
    ('an old server or one without a key', (_) async => _notAvailable),
    ('no network to the server', (_) async => _unreachable),
    ('a failing server', (_) async => const ApiFailure(ApiProblem(ApiProblemKind.server, statusCode: 500))),
    ('an unreadable answer', (_) async => const ApiFailure(ApiProblem(ApiProblemKind.decode))),
    ('an unexpected error', (_) async => throw StateError('boom')),
  ]) {
    test('$name: chat opens with exactly the calls it made before', () async {
      answer = reply;
      await manager.displayMessenger();
      expect(sdk.methods, ['isUserLoggedIn', 'loginIdentifiedUserWithUserId', 'updateUser', 'displayMessenger']);
      expect(sdk.live, (uid: 'uid-1', jwt: ''));
    });
  }

  test('a server that never answers holds chat back for seconds, not for good', () {
    inFakeTime((async) {
      answer = (_) => Completer<ApiResult<SupportChatToken>>().future;
      unawaited(manager.displayMessenger());
      async.elapse(const Duration(seconds: 4));
      expect(opened(), 1);
      unawaited(manager.displayMessenger());
      async.elapse(const Duration(milliseconds: 1500));
      expect(opened(), 2);
      unawaited(manager.displayMessenger());
      async.flushMicrotasks();
      expect(opened(), 3, reason: 'having waited once, chat opens at once for a while');
      expect(fetched, hasLength(1), reason: 'the login that got no answer already said so');
    });
  });

  test('a token Intercom refuses: chat opens without it, and it is not tried again', () async {
    sdk.accepts = (_) => false;
    await manager.displayMessenger();
    await manager.displayMessenger();
    expect(sdk.live, (uid: 'uid-1', jwt: ''));
    expect(opened(), 2);
    expect(fetched, hasLength(1));
  });

  test('a server without a key is asked once an hour, by whichever account is signed in', () async {
    answer = (_) async => _notAvailable;
    await manager.displayMessenger();
    await manager.displayMessenger();
    switchTo('uid-2');
    await manager.displayMessenger();
    expect(opened(), 3);
    expect(fetched, ['uid-1']);
    answer = (uid) async => _token('jwt-$uid');
    now = now.add(const Duration(minutes: 61));
    await manager.displayMessenger();
    expect(sdk.live, (uid: 'uid-2', jwt: 'jwt-uid-2'));
  });

  test('a login without a token is signed once the server offers one, and push follows', () async {
    answer = (_) async => _notAvailable;
    await manager.syncCurrentUser();
    await manager.sendTokenToIntercom('push');
    answer = (_) async => _token('jwt-uid-1-late');
    now = now.add(const Duration(minutes: 61));
    sdk.calls.clear();
    await manager.displayMessenger();
    expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-uid-1-late'));
    expect(sdk.methods, containsAllInOrder(['loginIdentifiedUserWithUserId', 'sendTokenToIntercom']));
  });

  test('the push registration waits for a login still fetching its token', () async {
    final reply = Completer<ApiResult<SupportChatToken>>();
    answer = (_) => reply.future;
    final login = manager.syncCurrentUser();
    final push = manager.sendTokenToIntercom('push');
    await pumpEventQueue();
    expect(sdk.methods, isNot(contains('sendTokenToIntercom')));
    reply.complete(_token('jwt-uid-1'));
    await Future.wait([login, push]);
    expect(sdk.methods, containsAllInOrder(['loginIdentifiedUserWithUserId', 'sendTokenToIntercom']));
  });

  for (final (what, stored, native) in [
    ('the stored login', 'uid-9', 'uid-1'),
    ('the SDK', 'uid-1', 'uid-9'),
  ]) {
    test('$what names another account: the messenger is cleared, then logged in', () async {
      online = sdk.online = false;
      answer = (_) async => _unreachable;
      sdk.live = (uid: native, jwt: sdk.jwt = 'jwt-$stored');
      final later = now.add(const Duration(hours: 1)).millisecondsSinceEpoch;
      await SharedPreferencesUtil()
          .saveString('supportChatLogin', jsonEncode({'uid': stored, 'expires_at': later, 'settled': true}));
      await manager.syncCurrentUser();
      final login = sdk.methods.indexOf('loginIdentifiedUserWithUserId');
      expect(sdk.methods.sublist(0, login), containsAllInOrder(['logout', 'setUserJwt', 'logout']));
      expect(sdk.wrongs, isEmpty);
    });
  }

  test('push waits for this launch to log in, even when the SDK kept the account', () async {
    sdk.live = (uid: 'uid-1', jwt: '');
    await manager.sendTokenToIntercom('push');
    expect(sdk.calls, isEmpty);
    await manager.syncCurrentUser();
    expect(sdk.methods, containsAllInOrder(['loginIdentifiedUserWithUserId', 'sendTokenToIntercom']));
  });

  for (final (wipe, run) in [
    ('Sign Out', clearPreferencesForSignOut),
    ('Use a Different Account', () => SharedPreferencesUtil().clear()),
  ]) {
    /// Both flows wipe the preferences first and sign out after.
    Future<void> signOut() async {
      await run();
      gateway.user = null;
      auth.handleAuthUserChanged(null);
      await pumpEventQueue();
    }

    test('$wipe clears the token along with the login', () async {
      await manager.syncCurrentUser();
      await signOut();
      expect((sdk.live, sdk.kept, sdk.jwt), (null, null, ''));
      expect(SharedPreferencesUtil().getString('supportChatLogin'), isEmpty);
    });

    for (final failing in ['logout', 'setUserJwt']) {
      test('$wipe while $failing fails: the next start clears the login', () async {
        await manager.syncCurrentUser();
        sdk.failing = failing;
        await signOut();
        expect(SharedPreferencesUtil().getString('supportChatLogin'), isNotEmpty);
        sdk.failing = null;
        await relaunch();
        await pumpEventQueue();
        expect(sdk.methods, ['logout', 'setUserJwt', 'logout']);
        expect((sdk.live, sdk.kept, sdk.jwt), (null, null, ''));
        expect(SharedPreferencesUtil().getString('supportChatLogin'), isEmpty);
      });
    }

    test('$wipe, the app closed before the SDK is told: the next start clears the login', () async {
      await manager.syncCurrentUser();
      await run();
      gateway.user = null;
      await relaunch();
      await pumpEventQueue();
      expect((sdk.live, sdk.kept, sdk.jwt), (null, null, ''));
    });
  }

  test('an anonymous chat begun after a failed clear is kept at the next start', () async {
    await manager.syncCurrentUser();
    sdk.failing = 'setUserJwt';
    switchTo('');
    await pumpEventQueue();
    await manager.displayMessenger();
    sdk.failing = null;
    await relaunch();
    await manager.displayMessenger();
    expect((sdk.live, sdk.lostChats), ((uid: '', jwt: ''), 0));
  });

  test('one failed identity lookup: the next sync of the session registers push, once', () async {
    await manager.syncCurrentUser();
    sdk.failing = 'fetchLoggedInUserAttributes';
    await manager.sendTokenToIntercom('push');
    expect(sdk.methods, isNot(contains('sendTokenToIntercom')));
    sdk.failing = null;
    await manager.syncCurrentUser();
    await manager.syncCurrentUser();
    expect(sdk.methods.where((m) => m == 'sendTokenToIntercom'), hasLength(1));
    expect(sdk.wrongs, isEmpty);
  });

  test('a lookup that fails during login: push is registered at the next sync', () async {
    final login = manager.syncCurrentUser();
    final push = manager.sendTokenToIntercom('push');
    sdk.beforeLogin = (_) async => sdk.failing = 'fetchLoggedInUserAttributes';
    await Future.wait([login, push]);
    expect(sdk.methods, isNot(contains('sendTokenToIntercom')));
    sdk.failing = null;
    await manager.syncCurrentUser();
    expect(sdk.methods.where((m) => m == 'sendTokenToIntercom'), hasLength(1));
  });

  test('a pending push registration ends with its session', () async {
    await manager.syncCurrentUser();
    sdk.failing = 'isUserLoggedIn';
    await manager.sendTokenToIntercom('push');
    sdk.failing = null;
    switchTo('uid-2');
    await manager.syncCurrentUser();
    expect(sdk.methods, isNot(contains('sendTokenToIntercom')));
  });

  test('push is registered only while the SDK reports the signed-in account', () async {
    await manager.syncCurrentUser();
    sdk.live = (uid: 'uid-9', jwt: '');
    await manager.sendTokenToIntercom('push');
    expect(sdk.methods, isNot(contains('sendTokenToIntercom')));
    expect(sdk.live, isNull);
    await manager.displayMessenger();
    expect(sdk.live!.uid, 'uid-1');
    expect(sdk.methods, containsAllInOrder(['loginIdentifiedUserWithUserId', 'sendTokenToIntercom']));
    expect(sdk.wrongs, isEmpty);
  });

  test('sign-out during the fetch: the late answer reaches nobody', () async {
    final reply = Completer<ApiResult<SupportChatToken>>();
    answer = (_) => reply.future;
    final login = manager.syncCurrentUser();
    await pumpEventQueue();
    expect(fetched, ['uid-1']);
    switchTo('');
    await login.timeout(const Duration(seconds: 1));
    reply.complete(_token('jwt-late'));
    await pumpEventQueue();
    expect(sdk.methods, isNot(contains('setUserJwt')));
    expect(sdk.methods, isNot(contains('loginIdentifiedUserWithUserId')));
    expect(sdk.live, isNull);
  });

  test('A to B to A: only the newest session logs in, with its own token', () async {
    final replies = <Completer<ApiResult<SupportChatToken>>>[];
    answer = (_) => (replies..add(Completer())).last.future;
    final logins = [manager.syncCurrentUser()];
    await pumpEventQueue();
    switchTo('uid-2');
    logins.add(manager.syncCurrentUser());
    await pumpEventQueue();
    switchTo('uid-1');
    logins.add(manager.syncCurrentUser());
    await pumpEventQueue();
    expect(fetched, ['uid-1', 'uid-2', 'uid-1']);
    replies[2].complete(_token('jwt-uid-1-newest'));
    replies[1].complete(_token('jwt-uid-2-other'));
    replies[0].complete(_token('jwt-uid-1-oldest'));
    await Future.wait(logins);
    await pumpEventQueue();
    expect(sdk.methods.where((m) => m == 'loginIdentifiedUserWithUserId'), hasLength(1));
    expect(
        sdk.calls.where((c) => c.method == 'setUserJwt').map((c) => (c.arguments as Map)['jwt']), ['jwt-uid-1-newest']);
    expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-uid-1-newest'));
  });

  test('an account switch while an unsigned login asks for a token sends nothing more for the old one', () async {
    answer = (_) async => _notAvailable;
    await manager.syncCurrentUser();
    now = now.add(const Duration(minutes: 61));
    sdk.calls.clear();
    answer = (_) => Completer<ApiResult<SupportChatToken>>().future;
    final again = manager.syncCurrentUser();
    await pumpEventQueue();
    switchTo('uid-2');
    await again;
    expect(sdk.methods, isNot(contains('updateUser')));
  });

  test('sign-out during a signed login clears the late identity and its token', () async {
    final started = Completer<void>();
    final release = Completer<void>();
    sdk.beforeLogin = (_) {
      started.complete();
      return release.future;
    };
    final login = manager.syncCurrentUser();
    await started.future;
    switchTo('');
    release.complete();
    await login;
    await pumpEventQueue();
    expect((sdk.live, sdk.kept, sdk.jwt), (null, null, ''));
  });

  test('the next account never logs in with the previous one\'s token', () async {
    await manager.syncCurrentUser();
    answer = (_) async => _notAvailable;
    switchTo('uid-2');
    await manager.displayMessenger();
    expect(sdk.live, (uid: 'uid-2', jwt: ''));
  });

  test('the token is renewed before it runs out, without a new login', () {
    inFakeTime((async) {
      final start = now;
      unawaited(manager.syncCurrentUser());
      async.flushMicrotasks();
      sdk.calls.clear();
      now = start.add(const Duration(minutes: 54));
      async.elapse(const Duration(minutes: 54));
      expect(sdk.methods, ['setUserJwt']);
      expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-uid-1-2'));
    });
  });

  test('a renewal that fails is retried and never closes the chat', () {
    inFakeTime((async) {
      final start = now;
      unawaited(manager.syncCurrentUser());
      async.flushMicrotasks();
      sdk.calls.clear();
      answer = (_) async => _unreachable;
      now = start.add(const Duration(minutes: 54));
      async.elapse(const Duration(minutes: 54));
      now = start.add(const Duration(hours: 3));
      async.elapse(const Duration(hours: 2));
      expect(sdk.methods, isEmpty);
      expect(fetched.length, inInclusiveRange(4, 10), reason: 'retries slow down');
      answer = (_) async => _token('jwt-uid-1-back');
      async.elapse(const Duration(hours: 1));
      expect(sdk.methods, contains('setUserJwt'));
      expect(sdk.methods, isNot(contains('logout')));
      expect(sdk.live!.jwt, 'jwt-uid-1-back');
    });
  });

  test('a renewal the SDK does not take is tried again', () {
    inFakeTime((async) {
      final start = now;
      unawaited(manager.syncCurrentUser());
      async.flushMicrotasks();
      sdk.setJwtFails = true;
      now = start.add(const Duration(minutes: 54));
      async.elapse(const Duration(minutes: 54));
      expect(sdk.live!.jwt, 'jwt-uid-1-1');
      sdk.setJwtFails = false;
      async.elapse(const Duration(minutes: 1));
      expect(sdk.live!.jwt, 'jwt-uid-1-3');
      expect(sdk.methods, isNot(contains('logout')));
    });
  });

  test('returning to the app renews a token that ran out while the phone slept', () async {
    addTearDown(() => binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed));
    await manager.syncCurrentUser();
    sdk.calls.clear();
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    now = now.add(const Duration(hours: 8));
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpEventQueue();
    expect(sdk.methods, ['setUserJwt']);
  });

  test('a renewal answered after sign-out is dropped', () async {
    await manager.syncCurrentUser();
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    now = now.add(const Duration(hours: 8));
    final reply = Completer<ApiResult<SupportChatToken>>();
    answer = (_) => reply.future;
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpEventQueue();
    switchTo('');
    reply.complete(_token('jwt-late'));
    await pumpEventQueue();
    expect((sdk.live, sdk.kept, sdk.jwt), (null, null, ''));
    expect(sdk.calls.map((c) => c.arguments).where((a) => a is Map && a['jwt'] == 'jwt-late'), isEmpty);
  });

  group('the app is opened again with yesterday\'s token in the SDK', () {
    setUp(() async {
      await manager.syncCurrentUser();
      now = now.add(const Duration(days: 1));
      sdk.accepts = (jwt) => jwt != 'jwt-uid-1-1';
      await relaunch();
    });

    test('and no new one: chat opens without a token, not with the expired one', () async {
      answer = (_) async => _notAvailable;
      await manager.displayMessenger();
      expect(sdk.live, (uid: 'uid-1', jwt: ''));
      expect(opened(), 1);
    });

    test('and no network: chat still opens, and is signed when the network is back', () async {
      online = sdk.online = false;
      answer = (_) async => _unreachable;
      await manager.displayMessenger();
      expect(opened(), 1);
      expect(sdk.live!.uid, 'uid-1');
      online = sdk.online = true;
      answer = (_) async => _token('jwt-uid-1-new');
      await manager.displayMessenger();
      expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-uid-1-new'));
    });

    test('and a new one: chat opens with the new one', () async {
      answer = (_) async => _token('jwt-uid-1-new');
      await manager.displayMessenger();
      expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-uid-1-new'));
    });
  });

  /// Everything the app does with the messenger for the account that is signed in.
  Future<void> useChat() async {
    await Future.wait([
      manager.syncCurrentUser(),
      manager.sendTokenToIntercom('push'),
      manager.displayMessenger(),
    ].map((step) => step.catchError((Object _) {})));
  }

  Future<void> renewOnResume() async {
    binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    now = now.add(const Duration(minutes: 55));
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpEventQueue(times: 60);
  }

  Future<void> yesterdaysToken() async {
    await useChat();
    now = now.add(const Duration(days: 1));
    await relaunch();
  }

  /// What the messenger may hold once everything has come to rest.
  void expectAtRest(String account, String at) {
    expect(sdk.wrongs, isEmpty, reason: at);
    if (account.isEmpty) {
      expect((sdk.live?.uid ?? '', sdk.jwt), ('', ''), reason: at);
      return;
    }
    expect(sdk.live?.uid, account, reason: at);
    expect(sdk.jwt, anyOf('', startsWith('jwt-$account')), reason: at);
  }

  final scenarios = <String, ({Future<void> Function() before, Future<void> Function() run})>{
    'a signed login': (before: () async {}, run: () => useChat()),
    'a login without a token': (before: () async => answer = (_) async => _notAvailable, run: () => useChat()),
    'a sign-out': (
      before: () => useChat(),
      run: () async {
        switchTo('');
        await useChat();
      }
    ),
    'an anonymous chat': (before: () async => switchTo(''), run: () => useChat()),
    'a refused token': (before: () async => sdk.accepts = (_) => false, run: () => useChat()),
    'a token the SDK does not take': (before: () async => sdk.setJwtFails = true, run: () => useChat()),
    'a login that gets its token later': (
      before: () async {
        answer = (_) async => _notAvailable;
        await useChat();
        now = now.add(const Duration(hours: 2));
        answer = (uid) async => _token('jwt-$uid-late');
      },
      run: () => useChat()
    ),
    'a renewal': (before: () => useChat(), run: () => renewOnResume()),
    'an expired token, opened again': (
      before: () async {
        await useChat();
        now = now.add(const Duration(hours: 2));
      },
      run: () => useChat()
    ),
    'an expired token and no new one': (
      before: () async {
        await yesterdaysToken();
        answer = (_) async => _notAvailable;
      },
      run: () => useChat()
    ),
    'a kept login, offline': (
      before: () async {
        await yesterdaysToken();
        online = sdk.online = false;
        answer = (_) async => _unreachable;
      },
      run: () => useChat()
    ),
  };

  for (final MapEntry(key: name, value: scenario) in scenarios.entries) {
    /// Runs the scenario from a clean phone, stopped at wait number [stop]. False past the last one.
    Future<bool> replay(int? stop, Future<void> Function() at) async {
      await SharedPreferencesUtil().remove('supportChatLogin');
      waits.arm();
      sdk = _Sdk(waits, () => gateway.user?.uid ?? '');
      binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, sdk.handle);
      gateway = _Gateway();
      auth = AuthService.forTesting(tokenGateway: gateway)..handleAuthUserChanged('uid-1');
      SharedPreferencesUtil().uid = 'uid-1';
      fetched.clear();
      now = DateTime.utc(2027, 3, 1, 12);
      online = true;
      answer = (uid) async => _token('jwt-$uid-${fetched.length}');
      manager = newManager();
      await scenario.before();
      var reached = false;
      waits.arm(stop, () async {
        reached = true;
        await at();
      });
      unawaited(scenario.run());
      await pumpEventQueue(times: 90);
      return reached;
    }

    void backToNormal() {
      online = sdk.online = true;
      sdk.setJwtFails = false;
      sdk.accepts = (_) => true;
    }

    for (final (change, accounts) in [
      ('sign-out', ['']),
      ('a switch', ['uid-2']),
      ('a switch there and back', ['uid-2', 'uid-1']),
    ]) {
      for (final late in [false, true]) {
        test('$name, $change at every wait${late ? ', the auth event later' : ''}', () async {
          var stop = 0;
          while (true) {
            Future<void> react() async {
              for (final account in accounts) {
                switchTo(account);
                if (account.isNotEmpty) unawaited(useChat());
              }
            }

            final reached = await replay(stop, () async {
              sdk.online = true;
              if (late) {
                gateway.user = accounts.first.isEmpty ? null : AuthUserSnapshot(uid: accounts.first);
              } else {
                await react();
              }
            });
            if (!reached) break;
            if (late) await react();
            await pumpEventQueue(times: 90);
            expectAtRest(accounts.last, 'wait $stop');
            await manager.disposeForTesting();
            stop++;
          }
          await manager.disposeForTesting();
          expect(stop, greaterThan(4));
        });
      }
    }

    for (final next in ['uid-1', 'uid-2']) {
      test('$name, the app closed at every step, then opened by $next', () async {
        var stop = 0;
        while (true) {
          var closed = false;
          final reached = await replay(stop, () {
            closed = true;
            return Completer<void>().future;
          });
          if (!reached) break;
          expect(closed, isTrue);
          waits.arm();
          sdk.restart();
          backToNormal();
          SharedPreferences.resetStatic();
          await SharedPreferencesUtil.init();
          // The closed app must not come back to life when one of its timeouts ends.
          gateway.user = null;
          gateway = _Gateway()..user = AuthUserSnapshot(uid: next);
          SharedPreferencesUtil().uid = next;
          auth = AuthService.forTesting(tokenGateway: gateway);
          manager = newManager();
          await manager.initIntercom();
          await manager.finishSignOut();
          auth.handleAuthUserChanged(next);
          answer = (_) async => _notAvailable;
          sdk.calls.clear();
          await useChat();
          await pumpEventQueue(times: 50);
          expectAtRest(next, 'step $stop');
          expect(opened(), 1, reason: 'step $stop');
          await manager.disposeForTesting();
          stop++;
        }
        await manager.disposeForTesting();
        expect(stop, greaterThan(4));
      });
    }
  }

  for (final signed in [true, false]) {
    for (final next in ['uid-1', '']) {
      test(
          'an anonymous person signing in ${signed ? 'with' : 'without'} a token, stopped at every step, '
          'then ${next.isEmpty ? 'signed out' : 'signed in again'}: the chat is kept', () async {
        var kept = 0;
        for (var stop = 0;; stop++) {
          await SharedPreferencesUtil().remove('supportChatLogin');
          waits.arm();
          sdk = _Sdk(waits, () => gateway.user?.uid ?? '')..live = (uid: '', jwt: '');
          binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, sdk.handle);
          gateway = _Gateway();
          auth = AuthService.forTesting(tokenGateway: gateway)..handleAuthUserChanged('uid-1');
          SharedPreferencesUtil().uid = 'uid-1';
          answer = (uid) async => signed ? _token('jwt-$uid') : _notAvailable;
          manager = newManager();
          var reached = false;
          waits.arm(stop, () {
            reached = true;
            return Completer<void>().future;
          });
          unawaited(manager.syncCurrentUser());
          await pumpEventQueue(times: 90);
          if (!reached) break;
          final stillAnonymous = sdk.live?.uid == '';
          final heldToken = sdk.jwt.isNotEmpty;
          waits.arm();
          gateway.user = null;
          gateway = _Gateway()..user = next.isEmpty ? null : AuthUserSnapshot(uid: next);
          SharedPreferences.resetStatic();
          sdk.restart();
          await SharedPreferencesUtil.init();
          SharedPreferencesUtil().uid = next;
          final marker = SharedPreferencesUtil().getString('supportChatLogin');
          final tokenGiven = marker.isNotEmpty && !marker.contains('"expires_at":0');
          auth = AuthService.forTesting(tokenGateway: gateway);
          manager = newManager();
          await manager.initIntercom();
          await manager.finishSignOut();
          auth.handleAuthUserChanged(gateway.user?.uid);
          answer = (_) async => _notAvailable;
          await manager.displayMessenger();
          expect(sdk.live?.uid, next, reason: 'step $stop');
          expect(sdk.wrongs, isEmpty, reason: 'step $stop');
          if (stillAnonymous && (next.isNotEmpty || !tokenGiven)) {
            kept++;
            expect(sdk.lostChats, 0, reason: 'step $stop');
          }
          // Signed out, nobody chats with a token that was made for an account.
          if (next.isEmpty && heldToken) expect(sdk.jwt, isEmpty, reason: 'step $stop');
          await manager.disposeForTesting();
        }
        expect(kept, greaterThan(4));
        await manager.disposeForTesting();
      });
    }
  }

  test('an anonymous person whose sign-in is undone before the login keeps the chat', () async {
    answer = (_) async => _notAvailable;
    for (var stop = 0;; stop++) {
      await manager.disposeForTesting();
      await SharedPreferencesUtil().remove('supportChatLogin');
      switchTo('uid-1');
      sdk
        ..live = (uid: '', jwt: '')
        ..kept = null
        ..lostChats = 0
        ..calls.clear();
      manager = newManager();
      waits.arm(stop, () async => switchTo(''));
      await manager.syncCurrentUser();
      await pumpEventQueue();
      if (sdk.methods.contains('loginIdentifiedUserWithUserId')) break;
      expect((sdk.live?.uid, sdk.lostChats), ('', 0), reason: 'wait $stop');
    }
  });

  test('a token route that never answers, and an account change meanwhile', () {
    inFakeTime((async) {
      answer = (_) => Completer<ApiResult<SupportChatToken>>().future;
      unawaited(manager.displayMessenger().catchError((Object _) {}));
      async.elapse(const Duration(seconds: 1));
      switchTo('uid-2');
      unawaited(manager.displayMessenger());
      async.elapse(const Duration(seconds: 4));
      expect(sdk.live, (uid: 'uid-2', jwt: ''));
      expect(opened(), 1, reason: 'the first account asked for its own chat, not this one');
      expect(sdk.wrongs, isEmpty);
    });
  });

  group('fetchSupportChatToken', () {
    final body = jsonEncode({'token': 'jwt', 'user_id': 'uid-1', 'expires_in': 3600});

    Future<ApiResult<SupportChatToken>> fetch(http.Response response, {String uid = 'uid-1'}) => fetchSupportChatToken(
          uid,
          execution: ApiExecutionSeams(
            headers: (_) async => const {},
            auth: auth,
            transport: (request) async {
              expect(request.method, 'POST');
              expect(request.url, endsWith('/v1/users/support-chat-token'));
              expect(request.body, isEmpty, reason: 'the caller cannot ask for an account');
              return response;
            },
          ),
        );

    test('reads the token and its lifetime', () async {
      final result = await fetch(http.Response(body, 200)) as ApiSuccess<SupportChatToken>;
      expect((result.data.value, result.data.lifetime), ('jwt', const Duration(hours: 1)));
    });

    test('refuses a token signed for another account', () async {
      final result = await fetch(http.Response(body, 200), uid: 'uid-2') as ApiFailure<SupportChatToken>;
      expect(result.problem.kind, ApiProblemKind.decode);
    });

    test('a refused session does not sign the person out', () async {
      final generation = auth.captureSessionSnapshot();
      expect(await fetch(http.Response('{}', 401)), isA<ApiFailure<SupportChatToken>>());
      expect(auth.isSessionSnapshotCurrent(generation!), isTrue);
    });
  });
}
