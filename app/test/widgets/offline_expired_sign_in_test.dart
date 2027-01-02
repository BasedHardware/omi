// A sign-in is valid for an hour. Without a network an older one cannot be renewed, so the question asked before
// Home, "is this account being deleted?", is never sent. The account this phone already used must still get in.

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import 'deletion_safety_test.dart' show deletionTestHost;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  PlatformManager.initializeForLocalHarness();

  late _ExpiredSignIn signIn;
  setUp(() async {
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    SharedPreferences.setMockInitialValues({'uid': 'known', 'authToken': 'expired', 'tokenExpirationTime': 1});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(signIn = _ExpiredSignIn());
    AuthService.instance.markAuthenticatedUser('known');
  });

  final home = find.text('Home');
  final tryAgain = find.byKey(const Key('deletion_status_retry'));

  /// The page a start opens on. Without [answer] the real request is made, which needs a valid sign-in.
  Future<void> start(
    WidgetTester tester, {
    String lastUsedBy = 'known',
    String beingDeleted = '',
    bool setUpFinished = true,
    ApiSend? answer,
  }) async {
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpWidget(deletionTestHost(AccountDeletionGate(
      check: ({bool refresh = false}) => readAccountDeletionForSignIn(
        api: AccountDeletionApi(baseUrl: 'https://api.omi.me', send: answer),
        fallback: (_) {},
        allowCachedOfflineAccount: canUseCachedAccountOffline(
          uid: 'known',
          startupUid: lastUsedBy,
          pendingUid: beingDeleted,
          onboardingCompleted: setUpFinished,
        ),
      ),
      productBuilder: (_) => const Text('Home'),
      onFinished: () {},
      onRestored: () {},
    )));
    // The loading page never settles, so advance by hand.
    for (var i = 0; i < 10; i++) {
      await tester.pump(const Duration(seconds: 1));
    }
  }

  testWidgets('without a network the account this phone already used opens Home', (tester) async {
    await start(tester);
    expect(signIn.renewals, greaterThan(0));
    expect(home, findsOneWidget);
    expect(tryAgain, findsNothing);
    expect(AuthService.instance.captureSessionSnapshot(expectedUid: 'known'), isNotNull);
  });

  testWidgets('without a network nobody else gets in', (tester) async {
    await start(tester, lastUsedBy: 'someone-else');
    expect((home.evaluate().length, tryAgain.evaluate().length), (0, 1), reason: 'another account than before');
    await start(tester, beingDeleted: 'known');
    expect((home.evaluate().length, tryAgain.evaluate().length), (0, 1), reason: 'known as being deleted');
    await start(tester, setUpFinished: false);
    expect((home.evaluate().length, tryAgain.evaluate().length), (0, 1), reason: 'setup not finished');
  });

  testWidgets('a sign-in that is refused still has to sign in again', (tester) async {
    signIn.error = 'user-disabled';
    final ended = <AuthSessionExpirationReason>[];
    final events = AuthService.instance.sessionExpiredEvents.listen((event) => ended.add(event.reason));
    addTearDown(events.cancel);
    await start(tester);
    expect(home, findsNothing);
    expect(ended, [AuthSessionExpirationReason.terminalTokenFailure]);
  });

  testWidgets('the next start with a network asks again and finds a deletion that began meanwhile', (tester) async {
    await start(tester);
    expect(home, findsOneWidget);
    await start(tester, answer: (_) async => http.Response('{"pending_deletion": true}', 200));
    expect(home, findsNothing);
    expect(find.byType(RestoreAccount), findsOneWidget);
  });
}

/// Firebase with an expired token: renewing it ends in [error].
class _ExpiredSignIn implements AuthTokenGateway {
  String error = 'network-request-failed';
  int renewals = 0;

  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'known');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    renewals++;
    throw FirebaseAuthException(code: error);
  }

  @override
  Future<void> signOut() async {}
}
