import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/account_deletion_data.dart';

/// The account a phone was already using when the app started, with the real "is it being deleted?" check
/// and [answer] in place of the server.
class KnownAccountAuth extends AuthenticationProvider {
  KnownAccountAuth(String uid, {required this.answer}) : session = FakeSession(uid);

  final FakeSession session;
  Future<http.Response> Function() answer;
  int asked = 0;
  final fallbacks = <ApiFallbackReason>[];

  @override
  FirebaseAuth get firebaseAuth => session;

  @override
  Future<ApiResult<AccountDeletionStatus>> requestDeletionStatus({required bool allowCachedOfflineAccount}) =>
      readAccountDeletionForSignIn(
        api: AccountDeletionApi(
          baseUrl: 'http://fixture',
          send: (_) {
            asked++;
            return answer();
          },
        ),
        fallback: (event) => fallbacks.add(event.reason),
        allowCachedOfflineAccount: allowCachedOfflineAccount,
      );
}

/// Firebase still names [uid] as the signed-in user.
class KnownAccountGateway implements AuthTokenGateway {
  const KnownAccountGateway(this.uid);
  final String uid;
  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async {}
}

Future<http.Response> serverSaysNothing() => Completer<http.Response>().future;

/// The signed-in user of the phone. Only [change] is reported to listeners, as Firebase does later.
class FakeSession implements FirebaseAuth {
  FakeSession(String uid) : _user = _User(uid);
  User? _user;
  final _changes = StreamController<User?>.broadcast();

  void change(String? uid) {
    _user = uid == null ? null : _User(uid);
    _changes.add(_user);
  }

  @override
  User? get currentUser => _user;
  @override
  Stream<User?> authStateChanges() => _changes.stream;
  @override
  Stream<User?> idTokenChanges() => const Stream.empty();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User implements User {
  _User(this.uid);
  @override
  final String uid;
  @override
  bool get isAnonymous => false;
  @override
  String? get email => null;
  @override
  String? get displayName => null;
  @override
  UserMetadata get metadata => UserMetadata(null, null);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
