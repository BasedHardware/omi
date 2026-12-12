import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

class PrivateCloudSyncAuthFixture implements AuthTokenGateway {
  late final service = AuthService.forTesting(tokenGateway: this);
  int refreshCalls = 0;
  String? owner = 'account-a';

  void switchTo(String uid) {
    owner = uid;
    service.handleAuthUserChanged(uid);
  }

  @override
  AuthUserSnapshot? get currentUser => owner == null ? null : AuthUserSnapshot(uid: owner!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    refreshCalls++;
    return RefreshedAuthToken(
      token: 'fresh-token-for-$owner',
      expirationTime: DateTime.now().add(const Duration(hours: 1)),
    );
  }

  @override
  Future<void> signOut() async => owner = null;
}
