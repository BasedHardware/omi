import 'dart:async';
import 'dart:convert';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/support_chat.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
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

typedef _Identity = ({String uid, String jwt});

/// The Intercom SDK as its source reads: the token stays with the identity, logout keeps the last
/// identity aside, and the same person logging in again without a new token gets it back, unasked.
class _Sdk {
  final calls = <MethodCall>[];
  _Identity? live;
  _Identity? kept;
  String jwt = '';
  bool online = true;
  Future<void> Function(String uid)? beforeLogin;

  /// What Intercom's servers answer to a request carrying this token.
  bool Function(String jwt) accepts = (_) => true;

  List<String> get methods => [for (final call in calls) call.method];

  Future<Object?> handle(MethodCall call) async {
    calls.add(call);
    final args = call.arguments is Map ? call.arguments as Map : const {};
    switch (call.method) {
      case 'setUserJwt':
        final next = args['jwt'] as String;
        if (next.isEmpty) return null;
        if (kept != null && kept!.jwt != next) kept = null;
        jwt = next;
        if (live != null) live = (uid: live!.uid, jwt: next);
      case 'logout':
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
        await beforeLogin?.call(uid);
        if (kept?.uid == uid) {
          jwt = kept!.jwt;
          live = kept;
          kept = null;
          return null;
        }
        live = (uid: uid, jwt: jwt);
        if (!online || (jwt.isNotEmpty && !accepts(jwt))) throw PlatformException(code: 'login_failed');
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

  IntercomManager newManager() => IntercomManager.forTesting(
        auth,
        fetchToken: (uid, {canSend}) {
          fetched.add(uid);
          return answer(uid);
        },
        online: () async => online,
        now: () => now,
      );

  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    gateway = _Gateway();
    auth = AuthService.forTesting(tokenGateway: gateway)..handleAuthUserChanged('uid-1');
    SharedPreferencesUtil().uid = 'uid-1';
    sdk = _Sdk();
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
    sdk.kept = null;
    manager = newManager();
    sdk.calls.clear();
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

  test('a login without a token is signed once the server offers one, and push follows', () async {
    answer = (_) async => _notAvailable;
    await manager.syncCurrentUser();
    await manager.sendTokenToIntercom('push');
    answer = (_) async => _token('jwt-late');
    sdk.calls.clear();
    await manager.displayMessenger();
    expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-late'));
    expect(sdk.methods, containsAllInOrder(['loginIdentifiedUserWithUserId', 'sendTokenToIntercom']));
  });

  test('the push registration waits for a login still fetching its token', () async {
    final reply = Completer<ApiResult<SupportChatToken>>();
    answer = (_) => reply.future;
    final login = manager.syncCurrentUser();
    final push = manager.sendTokenToIntercom('push');
    await pumpEventQueue();
    expect(sdk.methods, isNot(contains('sendTokenToIntercom')));
    reply.complete(_token('jwt'));
    await Future.wait([login, push]);
    expect(sdk.methods, containsAllInOrder(['loginIdentifiedUserWithUserId', 'sendTokenToIntercom']));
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
    replies[2].complete(_token('jwt-newest'));
    replies[1].complete(_token('jwt-other'));
    replies[0].complete(_token('jwt-oldest'));
    await Future.wait(logins);
    await pumpEventQueue();
    expect(sdk.methods.where((m) => m == 'loginIdentifiedUserWithUserId'), hasLength(1));
    expect(sdk.calls.where((c) => c.method == 'setUserJwt').map((c) => (c.arguments as Map)['jwt']), ['jwt-newest']);
    expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-newest'));
  });

  test('an account switch while an unsigned login asks for a token sends nothing more for the old one', () async {
    answer = (_) async => _notAvailable;
    await manager.syncCurrentUser();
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
      answer = (_) async => _token('jwt-back');
      async.elapse(const Duration(hours: 1));
      expect(sdk.methods, contains('setUserJwt'));
      expect(sdk.methods, isNot(contains('logout')));
      expect(sdk.live!.jwt, 'jwt-back');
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
      answer = (_) async => _token('jwt-new');
      await manager.displayMessenger();
      expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-new'));
    });

    test('and a new one: chat opens with the new one', () async {
      answer = (_) async => _token('jwt-new');
      await manager.displayMessenger();
      expect(sdk.live, (uid: 'uid-1', jwt: 'jwt-new'));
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
