import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

/// Replaces Firebase token I/O, retaining AuthService's real session epochs and
/// refresh handling for the Developer Settings production request path.
class DeveloperWebhookAuthFixture implements AuthTokenGateway {
  late final service = AuthService.forTesting(tokenGateway: this);
  String? uid = 'account-a';
  int refreshCalls = 0;
  Future<RefreshedAuthToken?> Function()? refresh;

  ApiExecutionSeams get unavailableExecution => ApiExecutionSeams(
        auth: service,
        headers: (_) async => {'Authorization': 'Bearer fixture-$uid'},
        transport: (_) async => http.Response('{}', 503),
      );

  void switchTo(String? nextUid) {
    uid = nextUid;
    service.handleAuthUserChanged(nextUid);
  }

  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    refreshCalls++;
    if (refresh != null) return refresh!();
    return RefreshedAuthToken(
      token: 'fixture-refreshed-token-$uid',
      expirationTime: DateTime.now().add(const Duration(hours: 1)),
    );
  }

  @override
  Future<void> signOut() async => switchTo(null);
}
