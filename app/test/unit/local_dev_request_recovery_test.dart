import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/flavors.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

/// Authenticated requests refresh through [AuthService.refreshIdToken], not [AuthService.getIdToken].
/// Before this, a local_dev build re-minted its session only from getIdToken, which startup calls
/// once. If that single attempt ran while iOS was still blocking the local network, every later
/// request, and every Try Again, failed on the same dead refresh. A local_dev build now re-mints
/// after each failed refresh. Any other build keeps a failed refresh a failed refresh.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Environment originalEnv;

  setUp(() async {
    originalEnv = F.env;
    // The dev flavour without a profile define resolves to local_dev, which the existing recovery
    // gate requires; the new request-path trigger additionally needs the local_dev define.
    F.env = Environment.dev;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  tearDown(() => F.env = originalEnv);

  Future<void> settle() async {
    for (var i = 0; i < 5; i++) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  test('local_dev build: every failed request refresh schedules a re-mint, not only the first', () async {
    var remints = 0;
    final service = AuthService.forTesting(
      tokenGateway: _UnreachableEmulatorGateway(),
      refreshDelay: (_) async {},
      localDevProfileBuild: true,
      localDevRecovery: () async => remints++,
    );

    expect(await service.refreshIdToken(), isA<AuthTokenTransientFailure>());
    await settle();
    expect(remints, 1);

    // The first re-mint failed too (the prompt was still up). The next request tries again.
    expect(await service.refreshIdToken(), isA<AuthTokenTransientFailure>());
    await settle();
    expect(remints, 2);
  });

  test('local_dev build: concurrent failures share one re-mint', () async {
    final remint = Completer<void>();
    var remints = 0;
    final service = AuthService.forTesting(
      tokenGateway: _UnreachableEmulatorGateway(),
      refreshDelay: (_) async {},
      localDevProfileBuild: true,
      localDevRecovery: () {
        remints++;
        return remint.future;
      },
    );

    await service.refreshIdToken();
    await settle();
    await service.refreshIdToken();
    await settle();
    expect(remints, 1, reason: 'a re-mint in flight answers for later failures too');
    remint.complete();
    await settle();
  });

  test('any other build: a failed request refresh never re-mints', () async {
    var remints = 0;
    final service = AuthService.forTesting(
      tokenGateway: _UnreachableEmulatorGateway(),
      refreshDelay: (_) async {},
      localDevRecovery: () async => remints++,
    );

    expect(await service.refreshIdToken(), isA<AuthTokenTransientFailure>());
    await service.refreshIdToken();
    await settle();
    expect(remints, 0);
  });

  test('local_dev build: a terminal refresh failure does not re-mint', () async {
    var remints = 0;
    final service = AuthService.forTesting(
      tokenGateway: _UnreachableEmulatorGateway(code: 'user-disabled'),
      refreshDelay: (_) async {},
      localDevProfileBuild: true,
      localDevRecovery: () async => remints++,
    );

    expect(await service.refreshIdToken(), isA<AuthTokenTerminalFailure>());
    await settle();
    expect(remints, 0);
  });
}

final class _UnreachableEmulatorGateway implements AuthTokenGateway {
  _UnreachableEmulatorGateway({this.code = 'network-request-failed'});

  final String code;

  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'local-dev-user');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => throw FirebaseAuthException(code: code);

  @override
  Future<void> signOut() async {}
}
