import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';

/// The account that was signed in when some work began. Requests are signed for whoever is signed in when they
/// leave the phone, so work that waits asks [isCurrent] before it sends or keeps anything more.
class SignedInAccount {
  SignedInAccount()
      : uid = SharedPreferencesUtil().uid,
        _signingUid = AuthService.instance.signingUid;

  final String uid;

  /// Null where Firebase does not run.
  final String? _signingUid;

  /// On a sign-in the saved uid follows Firebase a moment later; until both name [uid] nothing is current.
  bool get isCurrent =>
      SharedPreferencesUtil().uid == uid &&
      AuthService.instance.signingUid == _signingUid &&
      (_signingUid ?? uid) == uid;

  void ensureCurrent() {
    if (!isCurrent) throw const AccountChangedException();
  }
}

/// Another account signed in, or this one signed out, before the work was done.
class AccountChangedException implements Exception {
  const AccountChangedException();

  @override
  String toString() => 'AccountChangedException';
}
