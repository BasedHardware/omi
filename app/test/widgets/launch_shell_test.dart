import 'dart:async';
import 'dart:convert';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_control.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/startup/launch_shell.dart';

final _noAnswer = find.byKey(const Key('launch_no_answer'));

Widget _host(Widget child) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: child,
    );

AccountCutoverControl _control({required bool allowed}) => AccountCutoverControl.fromJson({
      'state': allowed ? 'legacy' : 'migrating',
      'account_generation': 1,
      'ui_generation': 1,
      'api_generation': 1,
      'client_action': allowed ? 'none' : 'migration_maintenance',
      'offline_queue_instruction': allowed ? 'none' : 'quarantine',
      'product_traffic_allowed': allowed,
      'legacy_writes_allowed': allowed,
      'auth_bootstrap_reachable': true,
      'stranded_new_data': false,
    });

/// The product, with a page already open on top of it.
class _ProductWithPage extends StatelessWidget {
  const _ProductWithPage();
  @override
  Widget build(BuildContext context) => TextButton(
        onPressed: () =>
            Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const Text('A conversation'))),
        child: const Text('Product'),
      );
}

Future<void> _openPage(WidgetTester tester) async {
  await tester.tap(find.text('Product'));
  await tester.pumpAndSettle();
  expect(find.text('A conversation'), findsOneWidget);
}

void main() {
  group('launch checks', () {
    test('Try Again asks the running check again, and the newest answer decides', () async {
      final asked = <Completer<String>>[];
      final wait = LaunchWait();
      final answer = wait.run(() => (asked..add(Completer())).last.future);
      wait.askAgain();
      expect(asked, hasLength(2));
      asked[0].complete('old');
      await pumpEventQueue();
      asked[1].complete('new');
      expect(await answer, 'new');
      wait.askAgain(); // Nothing is waiting any more.
      expect(asked, hasLength(2));
    });

    test('a check that fails still fails the launch step', () async {
      await expectLater(LaunchWait().run<void>(() => Future.error(StateError('x'))), throwsStateError);
    });
  });

  testWidgets('no answer says so, and Try Again waits once more', (tester) async {
    var retries = 0;
    await tester.pumpWidget(LaunchShell(onRetry: () => retries++));
    await tester.pump(launchAnswerLimit - const Duration(seconds: 1));
    expect(_noAnswer, findsNothing);
    await tester.pump(const Duration(seconds: 1));
    expect(find.text("Can't connect right now."), findsOneWidget);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    expect((retries, _noAnswer.evaluate().length), (1, 0));
    await tester.pump(launchAnswerLimit);
    expect(_noAnswer, findsOneWidget);
    expect(find.byType(Navigator), findsNothing, reason: 'nothing can open over the shell');
  });

  testWidgets('a running account check says when there is no answer', (tester) async {
    final checks = <bool>[];
    await tester.pumpWidget(_host(AccountDeletionGate(
      check: ({bool refresh = false}) {
        checks.add(refresh);
        return Completer<ApiResult<AccountDeletionStatus>>().future;
      },
      productBuilder: (_) => const Text('Product'),
      onFinished: () {},
      onRestored: () {},
    )));
    await tester.pump(launchAnswerLimit);
    expect(_noAnswer, findsOneWidget);
    expect(find.text('Product'), findsNothing);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    expect(checks, [false, true]);
    expect(find.text('Product'), findsNothing);
  });

  testWidgets('an account found to be deleted closes the page that was open over it', (tester) async {
    final newer = Completer<ApiResult<AccountDeletionStatus>>();
    final running = Completer<ApiResult<AccountDeletionStatus>>();
    var latest = running.future;
    Widget gate() => _host(AccountDeletionGate(
          check: ({bool refresh = false}) => latest,
          productBuilder: (_) => const _ProductWithPage(),
          onFinished: () {},
          onRestored: () {},
        ));
    await tester.pumpWidget(gate());
    latest = newer.future;
    await tester.pumpWidget(gate());
    running.complete(const ApiSuccess(AccountDeletionStatus()));
    await tester.pumpAndSettle();
    await _openPage(tester);
    newer.complete(const ApiSuccess(AccountDeletionStatus(pendingDeletion: true)));
    await tester.pumpAndSettle();
    expect(find.text('A conversation'), findsNothing);
    expect(find.text('Restore my account'), findsOneWidget);
  });

  group('the account move', () {
    final runtime = AccountCutoverRuntime.instance;
    setUp(runtime.resetForTesting);
    tearDown(runtime.resetForTesting);

    Future<void> answer(AccountCutoverFetchResult result) =>
        runtime.bindAuthenticatedOwner('a', client: AccountCutoverControlClient(fetch: () async => result));

    testWidgets('closes the page that was open over the app', (tester) async {
      await answer(AccountCutoverFetchResult.success(_control(allowed: true)));
      await tester.pumpWidget(_host(const AccountCutoverBlockingGate(child: _ProductWithPage())));
      await _openPage(tester);
      await answer(AccountCutoverFetchResult.success(_control(allowed: false)));
      await tester.pumpAndSettle();
      expect(find.text('A conversation'), findsNothing);
      expect(find.text('Migration in Progress'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('that only could not be read leaves the open page alone', (tester) async {
      await answer(AccountCutoverFetchResult.success(_control(allowed: true)));
      await tester.pumpWidget(_host(const AccountCutoverBlockingGate(child: _ProductWithPage())));
      await _openPage(tester);
      await answer(const AccountCutoverFetchResult.unavailable());
      await tester.pumpAndSettle();
      expect(find.text('A conversation'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('still being checked says when there is no answer', (tester) async {
      unawaited(runtime.bindAuthenticatedOwner('a',
          client: AccountCutoverControlClient(fetch: () => Completer<AccountCutoverFetchResult>().future)));
      await tester.pumpWidget(_host(const AccountCutoverBlockingGate(child: Text('Product'))));
      await tester.pump(launchAnswerLimit);
      expect(_noAnswer, findsOneWidget);
      expect(find.text('Product'), findsNothing);
      AccountCutoverRuntime.controlClientOverrideForTesting =
          AccountCutoverControlClient(fetch: () async => AccountCutoverFetchResult.success(_control(allowed: true)));
      await tester.tap(find.text('Try Again'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Product'), findsOneWidget);
    });
  });

  group('saved conversations', () {
    Map<String, dynamic> row(String title, {bool locked = false, bool discarded = false, String status = 'completed'}) {
      return ServerConversation(
        id: title,
        createdAt: DateTime(2026, 12, 20, 9),
        startedAt: DateTime(2026, 12, 20, 9),
        finishedAt: DateTime(2026, 12, 20, 9, 14),
        structured: Structured(title, 'Overview', emoji: '📅'),
        isLocked: locked,
        discarded: discarded,
        status: ConversationStatus.values.byName(status),
      ).toJson();
    }

    Future<void> save({String savedFor = 'a', String signedIn = 'a'}) async {
      SharedPreferences.setMockInitialValues({
        'uid': signedIn,
        'cachedConversationsOwner': savedFor,
        'cachedConversations': [
          jsonEncode(row('Weekly Sync')),
          jsonEncode(row('Locked One', locked: true)),
          jsonEncode(row('Discarded One', discarded: true)),
          jsonEncode(row('Unfinished One', status: 'processing')),
        ],
      });
      await SharedPreferencesUtil.init();
    }

    testWidgets('are listed while waiting, open nothing and stay when there is no answer', (tester) async {
      await save();
      final before = SharedPreferences.getInstance().then((p) => {for (final k in p.getKeys()) k: '${p.get(k)}'});
      await tester.pumpWidget(LaunchShell(onRetry: () {}, savedOwner: 'a'));
      await tester.pump();
      expect(find.text('Weekly Sync'), findsOneWidget);
      expect(find.text('Loading…'), findsOneWidget);
      for (final other in ['Locked One', 'Discarded One', 'Unfinished One']) {
        expect(find.text(other), findsNothing);
      }
      await tester.tap(find.text('Weekly Sync'));
      await tester.longPress(find.text('Weekly Sync'));
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.byType(Navigator), findsNothing);
      await tester.pump(launchAnswerLimit);
      expect(_noAnswer, findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);
      expect(find.text('Weekly Sync'), findsOneWidget);
      final after = await SharedPreferences.getInstance();
      expect({for (final k in after.getKeys()) k: '${after.get(k)}'}, await before, reason: 'nothing is written');
    });

    for (final (name, savedFor, signedIn) in [
      ('saved for another account', 'b', 'a'),
      ('when another account signed in since', 'a', 'b'),
      ('saved before accounts were named', '', 'a'),
    ]) {
      testWidgets('$name never show', (tester) async {
        await save(savedFor: savedFor, signedIn: signedIn);
        await tester.pumpWidget(LaunchShell(onRetry: () {}, savedOwner: 'a'));
        await tester.pump();
        expect(find.text('Weekly Sync'), findsNothing);
        expect(find.text('Loading…'), findsOneWidget);
      });
    }

    testWidgets('go when the account is being deleted or its check is refused', (tester) async {
      await save();
      for (final (answer, shown) in <(ApiResult<AccountDeletionStatus>, String)>[
        (const ApiSuccess(AccountDeletionStatus(pendingDeletion: true)), 'Restore my account'),
        (const ApiFailure(ApiProblem(ApiProblemKind.authTerminal)), 'Try Again'),
      ]) {
        final check = Completer<ApiResult<AccountDeletionStatus>>();
        await tester.pumpWidget(_host(AccountDeletionGate(
          key: UniqueKey(),
          savedOwner: 'a',
          check: ({bool refresh = false}) => check.future,
          productBuilder: (_) => const Text('Product'),
          onFinished: () {},
          onRestored: () {},
        )));
        await tester.pump();
        expect(find.text('Weekly Sync'), findsOneWidget);
        check.complete(answer);
        await tester.pumpAndSettle();
        expect(find.text('Weekly Sync'), findsNothing);
        expect(find.text('Product'), findsNothing);
        expect(find.text(shown), findsOneWidget);
      }
    });

    testWidgets('go when the account moved', (tester) async {
      await save();
      final runtime = AccountCutoverRuntime.instance..resetForTesting();
      addTearDown(runtime.resetForTesting);
      final control = Completer<AccountCutoverFetchResult>();
      unawaited(runtime.bindAuthenticatedOwner('a', client: AccountCutoverControlClient(fetch: () => control.future)));
      await tester.pumpWidget(_host(const AccountCutoverBlockingGate(savedOwner: 'a', child: Text('Product'))));
      await tester.pump();
      expect(find.text('Weekly Sync'), findsOneWidget);
      control.complete(AccountCutoverFetchResult.success(_control(allowed: false)));
      await tester.pump();
      await tester.pump();
      expect(find.text('Weekly Sync'), findsNothing);
      expect(find.text('Product'), findsNothing);
      expect(find.text('Migration in Progress'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  test('only the onboarded account last signed in here, with no known deletion, waits on the shell', () async {
    Future<bool> known(User? user, {bool onboarded = true, List<String> deleting = const []}) async {
      SharedPreferences.setMockInitialValues({
        'uid': 'a',
        'onboardingCompleted': onboarded,
        'pendingDeletionOwnerUids': deleting,
      });
      await SharedPreferencesUtil.init();
      return AuthenticationProvider.isKnownAccount(user);
    }

    expect(await known(_User('a')), isTrue);
    expect(await known(null), isFalse);
    expect(await known(_User('b')), isFalse);
    expect(await known(_User('a', anonymous: true)), isFalse);
    expect(await known(_User('a'), onboarded: false), isFalse);
    expect(await known(_User('a'), deleting: ['a']), isFalse);
  });
}

class _User implements User {
  _User(this.uid, {bool anonymous = false}) : isAnonymous = anonymous;
  @override
  final String uid;
  @override
  final bool isAnonymous;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
