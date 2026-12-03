import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/flavors.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

/// Local-dev session re-mint, driven from the request path.
///
/// Authenticated requests refresh through [AuthService.refreshIdToken], not [AuthService.getIdToken].
/// A local_dev build used to re-mint only from getIdToken, which startup calls once; if that attempt
/// ran while iOS was still blocking the local network, every later request and every Try Again kept
/// failing. A local_dev build now re-mints after a failed refresh, at most once per
/// [AuthService.localDevRecoveryInterval], only for the principal that is still signed in, and never
/// over a sign-out or account switch that lands while the harness round trip is in flight. Any other
/// build keeps a failed refresh a failed refresh.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Environment originalEnv;

  setUp(() async {
    originalEnv = F.env;
    // The dev flavour without a profile define resolves to local_dev, which the existing recovery
    // gate requires; the request-path trigger additionally needs the local_dev build flag.
    F.env = Environment.dev;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  tearDown(() => F.env = originalEnv);

  Future<void> settle() async {
    for (var i = 0; i < 10; i++) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  final expiry = DateTime(2030, 1, 1);

  group('when it runs', () {
    test('local_dev build: a failed request refresh re-mints, then again once the interval has passed', () async {
      var now = DateTime(2026, 11, 28, 12);
      final fetched = <String>[];
      final service = _service(
        _Gateway('local-dev-user'),
        localDevProfileBuild: true,
        clock: () => now,
        customToken: (uid) async {
          fetched.add(uid);
          throw StateError('stack down');
        },
      );

      expect(await service.refreshIdToken(), isA<AuthTokenTransientFailure>());
      await settle();
      expect(fetched, ['local-dev-user']);

      // A stack that is down fails every request: no attempt per failure inside the interval.
      now = now.add(const Duration(seconds: 3));
      await service.refreshIdToken();
      await settle();
      expect(fetched, hasLength(1));

      // The first attempt failed; once the interval has passed, the next failing request tries again.
      now = now.add(AuthService.localDevRecoveryInterval);
      await service.refreshIdToken();
      await settle();
      expect(fetched, hasLength(2));
    });

    test('local_dev build: concurrent failures share one re-mint', () async {
      final pending = Completer<String>();
      var fetches = 0;
      final service = _service(
        _Gateway('local-dev-user'),
        localDevProfileBuild: true,
        customToken: (_) {
          fetches++;
          return pending.future;
        },
      );

      await service.refreshIdToken();
      await settle();
      await service.refreshIdToken();
      await settle();
      expect(fetches, 1, reason: 'a re-mint in flight answers for later failures too');
      pending.completeError(StateError('stack down'));
      await settle();
    });

    test('any other build: a failed request refresh never re-mints', () async {
      var fetches = 0;
      final service = _service(_Gateway('local-dev-user'), customToken: (_) async {
        fetches++;
        return 'custom';
      });

      expect(await service.refreshIdToken(), isA<AuthTokenTransientFailure>());
      await service.refreshIdToken();
      await settle();
      expect(fetches, 0);
    });

    test('local_dev build: a terminal refresh failure does not re-mint', () async {
      var fetches = 0;
      final service = _service(_Gateway('local-dev-user', code: 'user-disabled'), localDevProfileBuild: true,
          customToken: (_) async {
        fetches++;
        return 'custom';
      });

      expect(await service.refreshIdToken(), isA<AuthTokenTerminalFailure>());
      await settle();
      expect(fetches, 0);
    });

    test('local_dev build: no signed-in uid when it is scheduled means no re-mint', () async {
      // The user disappears during the failing refresh, so the transient result arrives with no user.
      final gateway = _Gateway('local-dev-user')..signOutOnRefresh = true;
      var fetches = 0;
      final service = _service(gateway, localDevProfileBuild: true, customToken: (_) async {
        fetches++;
        return 'custom';
      });

      expect(await service.refreshIdToken(), isA<AuthTokenTransientFailure>());
      await settle();
      expect(fetches, 0);
    });
  });

  group('what it does', () {
    test('re-mints the signed-in uid and stores the token with its expiry', () async {
      final signedInWith = <String>[];
      final service = _service(
        _Gateway('fixture-uid'),
        localDevProfileBuild: true,
        customToken: (uid) async => 'custom-for-$uid',
        signIn: (customToken) async {
          signedInWith.add(customToken);
          return (uid: 'fixture-uid', token: 'fresh-token', expirationTime: expiry);
        },
      );

      await service.refreshIdToken();
      await settle();

      expect(signedInWith, ['custom-for-fixture-uid'], reason: 'never the default local-dev-user');
      expect(SharedPreferencesUtil().authToken, 'fresh-token');
      expect(
        SharedPreferencesUtil().tokenExpirationTime,
        expiry.millisecondsSinceEpoch,
        reason: 'a missing expiry reads as expired, and the next check refreshes and re-mints again',
      );
    });

    test('loses to a sign-out that completes during the harness round trip', () async {
      final gateway = _Gateway('local-dev-user');
      final fetch = Completer<String>();
      var signIns = 0;
      final service = _service(
        gateway,
        localDevProfileBuild: true,
        customToken: (_) => fetch.future,
        signIn: (_) async {
          signIns++;
          return (uid: 'local-dev-user', token: 'fresh-token', expirationTime: expiry);
        },
      );

      await service.refreshIdToken();
      await settle();
      await service.signOut();
      fetch.complete('custom');
      await settle();

      expect(signIns, 0, reason: 'the queued re-mint must not sign the old uid back in');
      expect(gateway.currentUser, isNull);
      expect(SharedPreferencesUtil().authToken, isEmpty);
    });

    test('loses to a sign-out queued ahead of its sign-in (checked inside the mutation)', () async {
      final gateway = _Gateway('local-dev-user');
      final fetch = Completer<String>();
      final siriPrepared = Completer<void>();
      var signIns = 0;
      final service = _service(
        gateway,
        localDevProfileBuild: true,
        prepareSiriSignOut: () => siriPrepared.future,
        customToken: (_) => fetch.future,
        signIn: (_) async {
          signIns++;
          return (uid: 'local-dev-user', token: 'fresh-token', expirationTime: expiry);
        },
      );

      await service.refreshIdToken();
      await settle();
      // The sign-out has started (it holds the account-mutation queue) but not yet signed out when
      // the custom token arrives, so the check before queueing passes; the one inside must not.
      final signOut = service.signOut();
      await settle();
      fetch.complete('custom');
      await settle();
      expect(gateway.currentUser, isNotNull);
      siriPrepared.complete();
      await signOut;
      await settle();

      expect(signIns, 0);
      expect(gateway.currentUser, isNull);
    });

    test('loses to a switch to another account during the round trip', () async {
      final gateway = _Gateway('local-dev-user');
      final fetch = Completer<String>();
      var signIns = 0;
      final service = _service(
        gateway,
        localDevProfileBuild: true,
        customToken: (_) => fetch.future,
        signIn: (_) async {
          signIns++;
          return (uid: 'local-dev-user', token: 'fresh-token', expirationTime: expiry);
        },
      );

      await service.refreshIdToken();
      await settle();
      gateway.uid = 'someone-else';
      service.handleAuthUserChanged('someone-else');
      fetch.complete('custom');
      await settle();

      expect(signIns, 0);
      expect(gateway.currentUser?.uid, 'someone-else');
    });
  });
}

AuthService _service(
  _Gateway gateway, {
  bool localDevProfileBuild = false,
  DateTime Function()? clock,
  Future<void> Function()? prepareSiriSignOut,
  required LocalDevCustomTokenFetcher customToken,
  LocalDevTokenSignIn? signIn,
}) =>
    AuthService.forTesting(
      tokenGateway: gateway,
      refreshDelay: (_) async {},
      localDevProfileBuild: localDevProfileBuild,
      clock: clock,
      prepareSiriSignOut: prepareSiriSignOut,
      localDevCustomToken: customToken,
      localDevTokenSignIn: signIn ?? (_) async => throw StateError('unexpected sign-in'),
    );

final class _Gateway implements AuthTokenGateway {
  _Gateway(this.uid, {this.code = 'network-request-failed'});

  String? uid;
  final String code;
  bool signOutOnRefresh = false;

  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    if (signOutOnRefresh) uid = null;
    throw FirebaseAuthException(code: code);
  }

  @override
  Future<void> signOut() async => uid = null;
}
