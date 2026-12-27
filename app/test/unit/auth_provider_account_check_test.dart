// The app's own account check, asked while sign-in is still writing its session.
import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('an account check turned away by the session write is asked again', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(_Gateway());
    final provider = _Provider();
    addTearDown(provider.dispose);

    expect(await provider.checkAccountDeletion(), isA<ApiSuccess<AccountDeletionStatus>>());
    expect(provider.asked, 2);
  });
}

class _Provider extends AuthenticationProvider {
  _Provider() : super(initializeListeners: false);
  int asked = 0;

  @override
  FirebaseAuth get firebaseAuth => _Firebase();

  @override
  Future<ApiResult<AccountDeletionStatus>> requestDeletionStatus({required bool allowCachedOfflineAccount}) async {
    if (++asked > 1) return const ApiSuccess(AccountDeletionStatus());
    AuthService.instance.markAuthenticatedUser('new-user');
    return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
  }
}

class _Firebase implements FirebaseAuth {
  @override
  User? get currentUser => _User();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User implements User {
  @override
  String get uid => 'new-user';
  @override
  bool get isAnonymous => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Gateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'new-user');
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async {}
}
