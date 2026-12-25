// Real Google and Apple sign-in, with the account check already on its way: Firebase reports the user,
// the check starts, and sign-in writes its session about 40 ms later.
import 'dart:convert';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_sign_in/google_sign_in.dart';
import 'package:google_sign_in_platform_interface/google_sign_in_platform_interface.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

const _appleChannel = MethodChannel('com.aboutyou.dart_packages.sign_in_with_apple');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _Firebase firebase;
  late _Server server;
  late AuthService auth;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      _appleChannel,
      (call) async => call.method == 'performAuthorizationRequest'
          ? {
              'type': 'appleid',
              'userIdentifier': 'apple-user',
              'identityToken': 'apple-id-token',
              'authorizationCode': 'apple-code',
            }
          : null,
    );
    GoogleSignInPlatform.instance = _Google();
    firebase = _Firebase();
    server = _Server();
    auth = AuthService.forTesting(
      tokenGateway: _Gateway(firebase),
      firebaseAuth: firebase,
      refreshDelay: (_) async {},
      signInWithGoogle: () => GoogleSignIn().signIn(),
    );
  });

  tearDown(() =>
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(_appleChannel, null));

  Future<ApiResult<AccountDeletionStatus>> check() => executeApi(
        request: const ApiRequest(url: 'https://omi.test/v1/users/deletion-status', method: 'GET'),
        execution: ApiExecutionSeams(
          transport: server.answer,
          headers: (_) async => {'Authorization': await getAuthHeader(authService: auth)},
          auth: auth,
        ),
        decode: (body) => AccountDeletionStatus.fromJson(jsonDecode(body) as Map<String, dynamic>),
      );

  Future<ApiResult<AccountDeletionStatus>> settledCheck() => readForSettledSession(
        read: check,
        session: () => auth.captureSessionSnapshot(expectedUid: 'new-user'),
        isCurrent: auth.isSessionSnapshotCurrent,
      );

  for (final (name, signIn) in <(String, Future<Object?> Function())>[
    ('Google', () => auth.signInWithGoogleMobile()),
    ('Apple', () => auth.signInWithAppleMobile()),
  ]) {
    Future<ApiResult<AccountDeletionStatus>> during(Future<ApiResult<AccountDeletionStatus>> Function() read) async {
      late Future<ApiResult<AccountDeletionStatus>> result;
      firebase.onUser = () => result = read();
      expect(await signIn(), isNotNull);
      return result;
    }

    test('$name: a single check is turned away by the session write and never reaches the server', () async {
      final result = await during(check);
      expect((result as ApiFailure<AccountDeletionStatus>).problem.kind, ApiProblemKind.authTerminal);
      expect(server.calls, 0);
    });

    test('$name: the sign-in check asks again and gets the answer', () async {
      expect(await during(settledCheck), isA<ApiSuccess<AccountDeletionStatus>>());
      expect(server.calls, 1);
    });

    test('$name: an account being deleted is still reported as that', () async {
      server.body = '{"pending_deletion": true}';
      final result = await during(settledCheck);
      expect((result as ApiSuccess<AccountDeletionStatus>).data.pendingDeletion, isTrue);
    });

    test('$name: a server that is down stays a failure', () async {
      server.status = 503;
      final result = await during(settledCheck);
      expect((result as ApiFailure<AccountDeletionStatus>).problem.kind, ApiProblemKind.server);
    });
  }
}

class _Server {
  int calls = 0;
  int status = 200;
  String body = '{"pending_deletion": false}';
  Future<http.Response> answer(ApiRequest request) async {
    calls++;
    return http.Response(body, status);
  }
}

class _Firebase implements FirebaseAuth {
  User? user;
  void Function()? onUser;

  @override
  User? get currentUser => user;

  @override
  Future<UserCredential> signInWithCredential(AuthCredential credential) async {
    user = _User();
    onUser?.call();
    await Future<void>.delayed(const Duration(milliseconds: 40));
    return _Credential(user!);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User implements User {
  @override
  String get uid => 'new-user';
  @override
  bool get isAnonymous => false;
  @override
  String? get email => 'new-user@local.test';
  @override
  String? get displayName => 'New User';
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Credential implements UserCredential {
  _Credential(this.user);
  @override
  final User user;
  @override
  AdditionalUserInfo? get additionalUserInfo => null;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A token refresh is a network call: it is still running when sign-in writes the session.
class _Gateway implements AuthTokenGateway {
  _Gateway(this.firebase);
  final _Firebase firebase;
  @override
  AuthUserSnapshot? get currentUser => firebase.user == null ? null : AuthUserSnapshot(uid: firebase.user!.uid);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    await Future<void>.delayed(const Duration(milliseconds: 150));
    return RefreshedAuthToken(token: 'token', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  }

  @override
  Future<void> signOut() async => firebase.user = null;
}

class _Google extends GoogleSignInPlatform {
  @override
  Future<void> initWithParams(SignInInitParameters params) async {}
  @override
  Future<GoogleSignInUserData?> signIn() async => GoogleSignInUserData(email: 'new-user@local.test', id: 'google-user');
  @override
  Future<GoogleSignInTokenData> getTokens({required String email, bool? shouldRecoverAuth}) async =>
      GoogleSignInTokenData(idToken: 'google-id-token', accessToken: 'google-access-token');
  @override
  Future<GoogleSignInUserData?> signInSilently() async => null;
  @override
  Future<void> signOut() async {}
  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isSignedIn() async => false;
}
