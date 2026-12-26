// Two people share one phone. Only the person signed in may get its notifications, and that person
// always gets them.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:awesome_notifications/awesome_notifications_platform_interface.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:firebase_messaging_platform_interface/firebase_messaging_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications/notification_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The push SDK. A deleted token reaches nobody any more.
class _Messaging extends FirebaseMessagingPlatform {
  final rotations = StreamController<String>.broadcast();
  Completer<void>? deletion;
  bool offline = false;
  int count = 1;
  String get token => 'token-$count';

  @override
  FirebaseMessagingPlatform delegateFor({required FirebaseApp app}) => this;
  @override
  FirebaseMessagingPlatform setInitialValues({bool? isAutoInitEnabled}) => this;
  @override
  Future<RemoteMessage?> getInitialMessage() async => null;
  @override
  Future<String?> getAPNSToken() async => 'apns';
  @override
  Stream<String> get onTokenRefresh => rotations.stream;
  @override
  Future<String?> getToken({String? vapidKey}) async => token;
  @override
  Future<void> deleteToken() async {
    if (offline) throw StateError('offline');
    await deletion?.future;
    count++;
  }
}

/// The server's list of accounts per token. [moves] is the new rule: the last account to register a
/// token is the only one that keeps it.
class _Server extends HttpOverrides {
  final rows = <String, Set<String>>{};
  final registrations = <String>[];
  bool moves = true;

  void register(String uid, String token) {
    registrations.add('$uid $token');
    if (moves) rows.remove(token);
    rows.putIfAbsent(token, () => {}).add(uid);
  }

  @override
  HttpClient createHttpClient(SecurityContext? context) => _Client(this);
}

class _Client implements HttpClient {
  _Client(this.server);
  final _Server server;
  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async => _Request(server, url);
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Request implements HttpClientRequest {
  _Request(this.server, this.url);
  final _Server server;
  final Uri url;
  final body = <int>[];
  @override
  final _Headers headers = _Headers();
  @override
  Future<void> addStream(Stream<List<int>> stream) => stream.forEach(body.addAll);
  @override
  Future<HttpClientResponse> close() async {
    if (url.path.endsWith('v1/users/fcm-token')) {
      final uid = headers.values['authorization']!.split('Bearer of-').last;
      server.register(uid, (jsonDecode(utf8.decode(body)) as Map)['fcm_token'] as String);
    }
    return _Response();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Headers implements HttpHeaders {
  final values = <String, String>{};
  @override
  void set(String name, Object value, {bool preserveHeaderCase = false}) => values[name.toLowerCase()] = '$value';
  @override
  void forEach(void Function(String name, List<String> values) action) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Response extends Stream<List<int>> implements HttpClientResponse {
  final _body = Stream.value(utf8.encode('{"status":"Ok"}'));
  @override
  int get statusCode => 200;
  @override
  int get contentLength => -1;
  @override
  bool get isRedirect => false;
  @override
  bool get persistentConnection => false;
  @override
  String get reasonPhrase => 'OK';
  @override
  List<RedirectInfo> get redirects => const [];
  @override
  final HttpHeaders headers = _Headers();
  @override
  StreamSubscription<List<int>> listen(void Function(List<int>)? onData,
          {Function? onError, void Function()? onDone, bool? cancelOnError}) =>
      _body.listen(onData, onError: onError, onDone: onDone, cancelOnError: cancelOnError);
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _User implements User {
  _User(this.uid);
  @override
  final String uid;
  @override
  bool get isAnonymous => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Firebase implements FirebaseAuth {
  final events = StreamController<User?>.broadcast();
  @override
  User? currentUser;
  set user(User? next) => events.add(currentUser = next);
  @override
  Stream<User?> authStateChanges() => Stream.multi((out) {
        out.add(currentUser);
        out.addStream(events.stream);
      });
  @override
  Stream<User?> idTokenChanges() => const Stream.empty();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Provider extends AuthenticationProvider {
  _Provider(this.firebaseAuth);
  @override
  final FirebaseAuth firebaseAuth;
}

class _Gateway implements AuthTokenGateway {
  _Gateway(this.firebase);
  final _Firebase firebase;
  @override
  AuthUserSnapshot? get currentUser =>
      firebase.currentUser == null ? null : AuthUserSnapshot(uid: firebase.currentUser!.uid);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'of-${currentUser!.uid}', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async => firebase.user = null;
}

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.example.test/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  // One test: the SDK, the HTTP pool and the auth service are singletons bound to a test's clock.
  testWidgets('a shared phone reaches only the person signed in', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    setupFirebaseCoreMocks();
    await Firebase.initializeApp(
        options: const FirebaseOptions(
            apiKey: 'fake', appId: '1:1:ios:fake', messagingSenderId: '1', projectId: 'demo-omi-local'));
    final previousOS = AwesomeNotificationsPlatform.operatingSystem;
    AwesomeNotificationsPlatform.operatingSystem = 'ios';
    AwesomeNotificationsPlatform.resetInstance();
    final channels = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    channels.setMockMethodCallHandler(const MethodChannel('awesome_notifications'), (call) async {
      if (call.method == 'getBadgeCount') return 0;
      if (call.method.endsWith('TimeZoneIdentifier')) return 'UTC';
      return true;
    });
    channels.setMockMethodCallHandler(const MethodChannel('flutter_timezone'), (_) async => 'UTC');
    // No folder: real file access could not finish on the test's clock.
    channels.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'), (_) async => throw PlatformException(code: 'none'));
    final previousHttp = HttpOverrides.current;
    PlatformManager.initializeForLocalHarness();
    Env.init(_Env());
    final server = _Server();
    HttpOverrides.global = server;
    final sdk = _Messaging();
    FirebaseMessagingPlatform.instance = sdk;
    final firebase = _Firebase();
    AuthService.installLocalHarnessTokenGateway(_Gateway(firebase));
    final auth = AuthService.instance;
    _Provider? app;

    void enter(AppLifecycleState state) => tester.binding.handleAppLifecycleStateChanged(state);
    void stop() {
      app?.dispose();
      WidgetsBinding.instance.removeObserver(NotificationService.instance as WidgetsBindingObserver);
      NotificationService.reset();
    }

    addTearDown(() async {
      HttpOverrides.global = previousHttp;
      AwesomeNotificationsPlatform.operatingSystem = previousOS;
      AwesomeNotificationsPlatform.resetInstance();
      firebase.currentUser = null;
      auth.handleAuthUserChanged(null);
      stop();
      await sdk.rotations.close();
      await firebase.events.close();
    });

    Future<void> wait([int seconds = 1]) async {
      for (var i = 0; i < seconds * 10; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
    }

    /// The accounts whose notifications reach this phone now.
    String reached() => (server.rows[sdk.token] ?? {}).join(' and ');

    Future<void> start({AppLifecycleState state = AppLifecycleState.resumed}) async {
      enter(state);
      await NotificationService.instance.initialize();
      app = _Provider(firebase);
      await wait();
    }

    Future<void> restart({AppLifecycleState state = AppLifecycleState.resumed}) {
      stop();
      return start(state: state);
    }

    Future<void> resume() {
      enter(AppLifecycleState.paused);
      enter(AppLifecycleState.resumed);
      return wait();
    }

    Future<void> signIn(String uid, {int seconds = 1}) async {
      firebase.user = _User(uid);
      auth.markAuthenticatedUser(uid);
      unawaited(NotificationService.instance.register());
      await wait(seconds);
    }

    Future<void> signOut() {
      unawaited(auth.signOut());
      return wait(3);
    }

    await start();
    // A to B, a late request of A, and back to A. The rule on the server is not needed for any of it.
    for (final newServer in [false, true]) {
      server.moves = newServer;
      await signIn('alice');
      expect(reached(), 'alice');
      final old = sdk.token;
      await signOut();
      expect((reached(), sdk.token == old), ('', false));
      await signIn('bob');
      server.register('alice', old);
      expect(reached(), 'bob', reason: 'new server: $newServer');
      await signOut();
      await signIn('alice');
      expect(reached(), 'alice', reason: 'new server: $newServer');
      await signOut();
      await signIn('alice');
      expect(reached(), 'alice', reason: 'the same person again');
    }

    // Nothing is deleted while somebody is signed in, whatever happens to the app.
    var kept = sdk.token;
    await resume();
    await restart();
    expect((reached(), sdk.token), ('alice', kept));

    // Offline sign-out. The next start with a connection deletes the token, and so does a return.
    for (final next in [restart, resume]) {
      sdk.offline = true;
      await signOut();
      await restart();
      await resume();
      expect(reached(), 'alice', reason: 'still offline');
      sdk.offline = false;
      await next();
      expect(reached(), '');
      await signIn('alice');
    }

    // iOS starts the app in the background before the first unlock: Alice is signed in, but not known yet.
    firebase.currentUser = null;
    kept = sdk.token;
    await restart(state: AppLifecycleState.paused);
    expect(sdk.token, kept);
    firebase.user = _User('alice');
    await resume();
    expect((reached(), sdk.token), ('alice', kept));

    // The deletion hangs. Bob waits 5 seconds, not longer, and registers again when it ends. The switch
    // that Home reads is off here: nothing saved decides about it.
    sdk.deletion = Completer<void>();
    await signOut();
    SharedPreferencesUtil().notificationsEnabled = false;
    await signIn('bob', seconds: 4);
    expect(reached(), 'alice', reason: 'he does not use a token that is being deleted');
    await wait(2);
    expect(reached(), 'bob');
    kept = sdk.token;
    sdk.deletion!.complete();
    sdk.deletion = null;
    await wait();
    expect((reached(), sdk.token == kept), ('bob', false));

    // It ends after Bob left as well: nobody is registered.
    sdk.deletion = Completer<void>();
    await signOut();
    await signIn('alice', seconds: 6);
    await signOut();
    server.registrations.clear();
    sdk.deletion!.complete();
    sdk.deletion = null;
    await wait();
    expect((reached(), server.registrations.length), ('', 0));

    // An expired session and a change of provider leave like a sign-out, also with an old server.
    server.moves = false;
    for (final leave in [
      () => auth.expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken)),
      auth.signOutForAccountSwitch,
    ]) {
      await signIn('bob');
      expect(reached(), 'bob');
      unawaited(leave());
      await wait(3);
      expect(reached(), '');
    }

    // The next person signs in while the deletion still fails: the server moves the token.
    server.moves = true;
    await signIn('bob');
    sdk.offline = true;
    await signOut();
    await signIn('alice');
    expect(reached(), 'alice');
    await signOut();
    await tester.pump(HttpPoolManager.retiredClientGrace + const Duration(minutes: 1));
  });
}
