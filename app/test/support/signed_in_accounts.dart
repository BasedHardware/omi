import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

/// Who is signed in on the phone, for code that asks [AuthService.instance].
class SignedInAccounts implements AuthTokenGateway {
  SignedInAccounts._(this._uid);

  /// Signs [uid] in on the shared service. Needs the preferences to be ready.
  static SignedInAccounts install(String uid) {
    if (!_environmentReady) {
      Env.init(_LocalEnv());
      _environmentReady = true;
    }
    final accounts = SignedInAccounts._(uid);
    AuthService.installLocalHarnessTokenGateway(accounts);
    AuthService.instance.markAuthenticatedUser(uid);
    SharedPreferencesUtil().uid = uid;
    return accounts;
  }

  static bool _environmentReady = false;
  String? _uid;

  void leave() {
    _uid = null;
    AuthService.instance.handleAuthUserChanged(null);
  }

  void arrive(String uid) {
    _uid = uid;
    AuthService.instance.handleAuthUserChanged(uid);
    AuthService.instance.markAuthenticatedUser(uid);
    SharedPreferencesUtil().uid = uid;
  }

  @override
  AuthUserSnapshot? get currentUser => _uid == null ? null : AuthUserSnapshot(uid: _uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async => _uid = null;
}

class _LocalEnv implements EnvFields {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}
