// "Is this account being deleted?" is asked before Home opens. A server that gives no clear answer must not
// keep an account out that this phone already used. An answer that says "deleted" always does.
import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/account_cutover/account_cutover_control.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/startup_auth.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/known_account_auth.dart';

Future<http.Response> _busy() async => http.Response('<html>Service Unavailable</html>', 503);
Future<http.Response> _cannotRenew() async => throw AuthTokenUnavailableException(
    const AuthTokenTransientFailure(failureClass: 'firebase_transient', code: 'network-request-failed'));
Future<http.Response> _active() async => http.Response('{"pending_deletion": false}', 200);
Future<http.Response> _deleting() async => http.Response('{"pending_deletion": true}', 200);
Future<http.Response> _refused(String code) async =>
    http.Response('{"detail": {"code": "$code", "status": "x", "retryable": false}}', 403);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  PlatformManager.initializeForLocalHarness();
  final cutover = AccountCutoverRuntime.instance;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'known', 'onboardingCompleted': true});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(const KnownAccountGateway('known'));
    cutover.resetForTesting();
    AccountCutoverRuntime.controlClientOverrideForTesting = AccountCutoverControlClient(
        fetch: () async => AccountCutoverFetchResult.success(AccountCutoverControl.legacyDefault()));
  });
  tearDown(cutover.resetForTesting);

  /// What the start gets: the account's status, or null while the app stays closed.
  Future<AccountDeletionStatus?> start(KnownAccountAuth auth) async => switch (await auth.checkAccountDeletion()) {
        ApiSuccess(:final data) => data,
        ApiFailure() => null,
      };

  Future<KnownAccountAuth> openWithoutAnswer(WidgetTester tester) async {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    final auth = KnownAccountAuth('known', answer: _busy);
    await tester.pump();
    expect((await start(auth))!.answered, isFalse);
    return auth;
  }

  for (final (name, answer, reason) in <(String, Future<http.Response> Function(), ApiFallbackReason)>[
    ('no connection', () async => throw http.ClientException('offline'), ApiFallbackReason.offline),
    ('a sign-in too old to renew offline', _cannotRenew, ApiFallbackReason.offline),
    ('a busy server', _busy, ApiFallbackReason.error),
    ('a broken server', () async => http.Response('', 500), ApiFallbackReason.error),
    ('too many requests', () async => http.Response('', 429), ApiFallbackReason.error),
    ('a request nobody understands', () async => http.Response('{}', 422), ApiFallbackReason.error),
    ('a refusal that does not name the account', () async => http.Response('<html>', 403), ApiFallbackReason.error),
    ('a page that is not ours', () async => http.Response('<html>', 200), ApiFallbackReason.error),
  ]) {
    test('$name lets a known account in, and nobody else', () async {
      final auth = KnownAccountAuth('known', answer: answer);
      addTearDown(auth.dispose);
      final status = await start(auth);
      expect((status!.answered, status.pendingDeletion), (false, false));
      expect(status.unanswered, reason);
      expect(auth.fallbacks, [reason]);

      final someoneElse = KnownAccountAuth('new', answer: answer);
      addTearDown(someoneElse.dispose);
      expect(await start(someoneElse), isNull);

      SharedPreferencesUtil().onboardingCompleted = false;
      final notSetUp = KnownAccountAuth('known', answer: answer);
      addTearDown(notSetUp.dispose);
      expect(await start(notSetUp), isNull);
    });
  }

  testWidgets('a silent server holds a known account for ten seconds, and everybody else until it answers',
      (tester) async {
    final known = KnownAccountAuth('known', answer: serverSaysNothing);
    final other = KnownAccountAuth('new', answer: serverSaysNothing);
    AccountDeletionStatus? opened;
    var otherDone = false;
    unawaited(start(known).then((status) => opened = status));
    unawaited(start(other).then((_) => otherDone = true));
    await tester.pump(startupAuthTimeout - const Duration(seconds: 1));
    expect(opened, isNull);
    await tester.pump(const Duration(seconds: 1));
    expect(opened!.answered, isFalse);
    expect(known.fallbacks, [ApiFallbackReason.timeout]);
    await tester.pump(const Duration(minutes: 1));
    expect(otherDone, isFalse);
    known.dispose();
    other.dispose();
  });

  for (final (name, answer) in <(String, Future<http.Response> Function())>[
    ('"being deleted"', _deleting),
    ('a refusal because it is being deleted', () => _refused('account_pending_deletion')),
    ('a refusal because it is deleted', () => _refused('account_deletion_in_progress')),
  ]) {
    test('$name keeps a known account out, also when the server is busy afterwards', () async {
      final auth = KnownAccountAuth('known', answer: answer);
      addTearDown(auth.dispose);
      expect((await start(auth))!.pendingDeletion, isTrue);

      final next = KnownAccountAuth('known', answer: _busy);
      addTearDown(next.dispose);
      expect(await start(next), isNull);

      // Restored in the meantime: the next clear answer lets it in again.
      next.answer = _active;
      expect(await next.checkAccountDeletion(refresh: true), isA<ApiSuccess<AccountDeletionStatus>>());
      final later = KnownAccountAuth('known', answer: _busy);
      addTearDown(later.dispose);
      expect((await start(later))!.answered, isFalse);
    });
  }

  test('a refused session, as for a blocked account, is an answer too', () async {
    final auth = KnownAccountAuth('known', answer: () async => http.Response('{"detail": "Invalid token"}', 401));
    addTearDown(auth.dispose);
    expect(await start(auth), isNull);
  });

  test('a "no" from the server counts, also when the sign-in cannot be renewed after it', () async {
    for (final (status, opens) in [(401, false), (null, true)]) {
      final result = await readAccountDeletionForSignIn(
        api: _FailingApi(ApiProblem(ApiProblemKind.authTransient, statusCode: status)),
        fallback: (_) {},
        allowCachedOfflineAccount: true,
      );
      expect(result is ApiSuccess<AccountDeletionStatus>, opens, reason: 'server status $status');
    }
  });

  testWidgets('it asks on, and closes the whole app once the server says "being deleted"', (tester) async {
    final auth = await openWithoutAnswer(tester);
    final (navigator, generation) = (globalNavigatorKey, auth.accountGeneration!);
    var notified = 0;
    auth.addListener(() => notified++);
    // 30 and then 60 seconds, each up to a fifth shorter or longer.
    await tester.pump(const Duration(seconds: 36));
    expect((auth.asked, notified), (2, 0));

    auth.answer = _deleting;
    await tester.pump(const Duration(seconds: 35));
    expect(auth.asked, 2);
    await tester.pump(const Duration(seconds: 37));
    await tester.pump();
    expect((auth.asked, notified), (3, 1));
    expect((await start(auth))!.pendingDeletion, isTrue);
    // A new key for the account's data and a new navigator: no page stays open on top.
    expect(auth.accountGeneration, generation + 1);
    expect(globalNavigatorKey, isNot(same(navigator)));

    await tester.pump(const Duration(hours: 1));
    expect(auth.asked, 3);
    auth.dispose();
  });

  for (final (name, missing) in [('is busy', _busy), ('says nothing', serverSaysNothing)]) {
    testWidgets('an account deleted here and restored stays listed while the server $name, until it answers',
        (tester) async {
      await SharedPreferencesUtil().saveStringList(deletedAccountUidsKey, ['known']);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      final auth = KnownAccountAuth('known', answer: missing);
      AccountDeletionStatus? opened;
      unawaited(start(auth).then((status) => opened = status));
      await tester.pump(startupAuthTimeout);
      expect(opened!.answered, isFalse);
      expect(await readDeletedAccountUids(), ['known']);
      expect(await readErasableAccountUids(), isEmpty);

      auth.answer = () async => http.Response('{"pending_deletion": false, "status": "cancelled"}', 200);
      await tester.pump(const Duration(seconds: 36));
      expect(auth.asked, 2);
      expect(await readDeletedAccountUids(), isEmpty);
      auth.dispose();
    });
  }

  testWidgets('it stops asking once the server says the account is fine, and nothing moves', (tester) async {
    final auth = await openWithoutAnswer(tester);
    final (navigator, generation) = (globalNavigatorKey, auth.accountGeneration);
    auth
      ..addListener(() => fail('nothing changed'))
      ..answer = _active;
    await tester.pump(const Duration(hours: 1));
    expect(auth.asked, 2);
    expect(auth.accountGeneration, generation);
    expect(globalNavigatorKey, same(navigator));
    auth.dispose();
  });

  testWidgets('it asks nothing without a screen', (tester) async {
    final auth = await openWithoutAnswer(tester);
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump(const Duration(hours: 1));
    expect(auth.asked, 1);
    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    auth.answer = _active;
    await tester.pump(const Duration(minutes: 6));
    expect(auth.asked, 2);
    auth.dispose();
  });

  for (final next in ['another-account', null]) {
    testWidgets('it stops asking about an account after ${next == null ? 'a sign-out' : 'a switch'}', (tester) async {
      final auth = await openWithoutAnswer(tester);
      auth.session.change(next);
      await tester.pump(const Duration(hours: 1));
      expect(auth.asked, 1);
      auth.dispose();
    });
  }

  testWidgets('a slow answer about the last account never closes the next one', (tester) async {
    final auth = await openWithoutAnswer(tester);
    final late = Completer<http.Response>();
    auth.answer = () => late.future;
    await tester.pump(const Duration(seconds: 36));
    expect(auth.asked, 2);
    auth.session.change('another-account');
    await tester.pump();
    final generation = auth.accountGeneration;
    late.complete(await _deleting());
    await tester.pump(const Duration(seconds: 1));
    expect(auth.accountGeneration, generation);
    auth.dispose();
  });

  test('an account the server signed out as deleted stays out while the server is busy', () async {
    final auth = KnownAccountAuth('known', answer: _busy);
    addTearDown(auth.dispose);
    addTearDown(() => AuthService.instance.markAuthenticatedUser('known'));
    await pumpEventQueue();
    await AuthService.instance
        .expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.accountDeleted));
    await pumpEventQueue();
    expect(await auth.checkAccountDeletion(refresh: true), isA<ApiFailure<AccountDeletionStatus>>());
  });

  testWidgets('the sign-in listener waits as long for the account check as the start does', (tester) async {
    AccountCutoverRuntime.controlClientOverrideForTesting =
        AccountCutoverControlClient(fetch: () => Completer<AccountCutoverFetchResult>().future);
    final auth = KnownAccountAuth('known', answer: serverSaysNothing);
    await tester.pump();
    auth.session.change('known');
    await tester.pump(startupAuthTimeout - const Duration(seconds: 1));
    expect(cutover.decision, AccountCutoverGateDecision.migrationMaintenance);
    await tester.pump(const Duration(seconds: 1));
    expect(cutover.decision, AccountCutoverGateDecision.allowProductTraffic);
    auth.dispose();
  });
}

class _FailingApi extends AccountDeletionApi {
  const _FailingApi(this.problem);
  final ApiProblem problem;
  @override
  Future<ApiResult<AccountDeletionStatus>> status() async => ApiFailure(problem);
}
