import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_control.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/startup_auth.dart';

// The app start asks the server about the account before anything is on screen. After ten seconds the
// app opens without the answer, and the question goes on in the background.

const _noAnswer = AccountCutoverFetchResult.transportFailure();
const _busy = AccountCutoverFetchResult.unavailable(busy: true);
const _brokenRecord = AccountCutoverFetchResult.unavailable();

AccountCutoverFetchResult _allowed(int generation) => AccountCutoverFetchResult.success(_control(generation));

AccountCutoverControl _control(int generation, {bool moving = false}) => AccountCutoverControl.fromJson({
      'state': moving ? 'migrating' : 'legacy',
      'account_generation': generation,
      'ui_generation': 0,
      'api_generation': 0,
      'client_action': moving ? 'migration_maintenance' : 'none',
      'offline_queue_instruction': moving ? 'quarantine' : 'none',
      'product_traffic_allowed': !moving,
      'legacy_writes_allowed': !moving,
      'auth_bootstrap_reachable': true,
      'stranded_new_data': false,
    });

/// The longest the first repeat can take: 30 seconds and a fifth.
const _firstRepeat = Duration(seconds: 36);

/// Every request waits until the test answers it.
class _Server {
  final requests = <Completer<AccountCutoverFetchResult>>[];

  late final client = AccountCutoverControlClient(fetch: () {
    requests.add(Completer());
    return requests.last.future;
  });

  Future<void> answer(WidgetTester tester, AccountCutoverFetchResult result) async {
    requests.last.complete(result);
    await tester.pump();
    await tester.pump();
  }
}

void main() {
  final runtime = AccountCutoverRuntime.instance;
  final app = find.text('the app');
  late _Server server;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    runtime.resetForTesting();
    server = _Server();
  });
  tearDown(runtime.resetForTesting);

  /// The start of main.dart: it waits for the check, then shows the app.
  Future<void> startWithoutAnswer(WidgetTester tester, {bool onScreen = true}) async {
    if (onScreen) tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    var started = false;
    unawaited(runtime
        .bindAuthenticatedOwner('owner-a', client: server.client, waitAtMost: startupAuthTimeout)
        .then((_) => started = true));
    await tester.pump(startupAuthTimeout - const Duration(seconds: 1));
    expect(started, isFalse);
    await tester.pump(const Duration(seconds: 1));
    expect(started, isTrue);
    await tester.pumpWidget(const MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: [Locale('en')],
      home: AccountCutoverBlockingGate(child: Text('the app')),
    ));
    expect(app, findsOneWidget);
  }

  testWidgets('the first question goes on, and its late answer is used', (tester) async {
    await startWithoutAnswer(tester);
    await tester.pump(const Duration(seconds: 40));
    expect(server.requests, hasLength(1));

    await server.answer(tester, _allowed(5));
    expect(runtime.hasAuthoritativeControl, isTrue);
    expect(runtime.control.accountGeneration, 5);
    expect(app, findsOneWidget);
  });

  testWidgets('the question is repeated at growing gaps until the server answers', (tester) async {
    await startWithoutAnswer(tester);
    await server.answer(tester, _noAnswer);
    for (final gap in [30, 60, 120, 240, 300, 300]) {
      final asked = server.requests.length;
      await tester.pump(Duration(seconds: gap * 8 ~/ 10 - 1));
      expect(server.requests, hasLength(asked), reason: 'before $gap s');
      await tester.pump(Duration(seconds: gap * 4 ~/ 10 + 1));
      expect(server.requests, hasLength(asked + 1), reason: 'after $gap s');
      expect(app, findsOneWidget);
      await server.answer(tester, gap == 300 && asked == 6 ? _allowed(5) : _noAnswer);
      expect(app, findsOneWidget);
    }
    expect(runtime.control.accountGeneration, 5);

    final asked = server.requests.length;
    await tester.pump(const Duration(hours: 1));
    expect(server.requests, hasLength(asked));
  });

  testWidgets('nothing is asked while the app is in the background', (tester) async {
    addTearDown(() => tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed));
    await startWithoutAnswer(tester);
    await server.answer(tester, _noAnswer);
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump(const Duration(hours: 1));
    expect(server.requests, hasLength(1));

    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    unawaited(runtime.refresh(client: server.client)); // What main.dart does on return.
    await server.answer(tester, _noAnswer);
    await tester.pump(_firstRepeat);
    expect(server.requests, hasLength(3));
    await server.answer(tester, _allowed(5));
  });

  testWidgets('nothing is asked again after a start without a screen', (tester) async {
    expect(tester.binding.lifecycleState, isNull);
    await startWithoutAnswer(tester, onScreen: false);
    await server.answer(tester, _noAnswer);
    await tester.pump(const Duration(hours: 1));
    expect(server.requests, hasLength(1));
    runtime.resetForTesting();
  });

  testWidgets('a server that is busy right away does not keep the app closed', (tester) async {
    AccountCutoverRuntime.controlClientOverrideForTesting = server.client;
    unawaited(runtime.bindAuthenticatedOwner('owner-a', waitAtMost: startupAuthTimeout));
    await server.answer(tester, _busy);
    expect(runtime.decision, AccountCutoverGateDecision.allowProductTraffic);
    expect(runtime.hasAuthoritativeControl, isFalse);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump(_firstRepeat);
    expect(server.requests, hasLength(2));
    await server.answer(tester, _allowed(5));
    expect(runtime.control.accountGeneration, 5);
  });

  testWidgets('after a first good answer a busy server changes nothing', (tester) async {
    AccountCutoverRuntime.controlClientOverrideForTesting = server.client;
    await startWithoutAnswer(tester);
    await server.answer(tester, _allowed(5));
    unawaited(runtime.refresh(client: server.client));
    await server.answer(tester, _busy);
    expect(app, findsOneWidget);
    expect(runtime.control.accountGeneration, 5);
    expect(runtime.allowsOfflineQueueUpload, isTrue);

    // It opens nothing either: no unreadable record, no account that is moving, and no next account.
    for (final (answer, reason) in [
      (_brokenRecord, AccountCutoverBlockingReason.controlUnavailable),
      (AccountCutoverFetchResult.success(_control(6, moving: true)), AccountCutoverBlockingReason.confirmedMigration),
    ]) {
      for (final next in [answer, _busy]) {
        unawaited(runtime.refresh(client: server.client));
        await server.answer(tester, next);
        expect(app, findsNothing);
        expect(runtime.blockingReason, reason);
      }
    }
    unawaited(runtime.bindAuthenticatedOwner('owner-b', client: server.client));
    await server.answer(tester, _busy);
    expect(app, findsNothing);
    expect(runtime.blockingReason, AccountCutoverBlockingReason.connectionUnavailable);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a busy server does not close an app in use; an account that is moving does', (tester) async {
    await startWithoutAnswer(tester);
    await server.answer(tester, _busy);
    expect(app, findsOneWidget);

    await tester.pump(_firstRepeat);
    await server.answer(tester, _busy);
    expect(app, findsOneWidget);

    // The sign-in listener and a return to the app ask the same question.
    unawaited(runtime.bindAuthenticatedOwner('owner-a', client: server.client));
    await server.answer(tester, _busy);
    expect(app, findsOneWidget);

    await tester.pump(_firstRepeat);
    await server.answer(tester, AccountCutoverFetchResult.success(_control(6, moving: true)));
    expect(app, findsNothing);
    expect(find.text('Migration in Progress'), findsOneWidget);
    expect(runtime.allowsOfflineQueueUpload, isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('an account record the server cannot read closes the app until the first good answer', (tester) async {
    AccountCutoverRuntime.controlClientOverrideForTesting = server.client;
    await startWithoutAnswer(tester);
    await server.answer(tester, _brokenRecord);
    expect(app, findsNothing);
    expect(find.text('Connection Error'), findsOneWidget);
    expect(runtime.allowsOfflineQueueUpload, isFalse);

    // The screen asks again by itself. Nothing is tapped and the app is not restarted.
    for (final stillNoGoodAnswer in [_brokenRecord, _busy, _noAnswer]) {
      final asked = server.requests.length;
      await tester.pump(const Duration(seconds: 30));
      expect(server.requests, hasLength(asked + 1));
      await server.answer(tester, stillNoGoodAnswer);
      expect(app, findsNothing);
    }
    await tester.pump(const Duration(seconds: 30));
    await server.answer(tester, _allowed(5));
    expect(app, findsOneWidget);
    expect(runtime.allowsOfflineQueueUpload, isTrue);
  });

  testWidgets('another account waits for its own answer, and never gets a late one of the first', (tester) async {
    await startWithoutAnswer(tester);
    final first = server.requests.last;

    unawaited(runtime.bindAuthenticatedOwner('owner-b', client: server.client));
    await tester.pump();
    expect(app, findsNothing);
    first.complete(_allowed(7));
    await tester.pump(const Duration(seconds: 1));
    expect(app, findsNothing);
    expect(runtime.control.accountGeneration, 0);

    await server.answer(tester, _allowed(2));
    expect(app, findsOneWidget);
    expect(runtime.ownerUid, 'owner-b');
    expect(runtime.control.accountGeneration, 2);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('recordings upload for the account they belong to, and none for the next one', (tester) async {
    final sentFor = <String>[];
    final uploads = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      uploader: (
        files, {
        onUploadProgress,
        conversationId,
        captureEvidence,
        recordingSessionId,
        audioStartSeconds,
        audioEndSeconds,
        claimLiveCapture = false,
        geolocation,
      }) async {
        sentFor.add(SharedPreferencesUtil().uid);
        return UploadFilesResult.queued('job');
      },
    );
    await startWithoutAnswer(tester);
    await tester.runAsync(() => uploads.upload([File('recording.bin')]));
    expect(sentFor, ['owner-a']);

    // Another account signs in before the server has said anything about it.
    SharedPreferencesUtil().uid = 'owner-b';
    unawaited(runtime.bindAuthenticatedOwner('owner-b', client: server.client));
    await tester.runAsync(() => expectLater(
          uploads.upload([File('recording.bin')]),
          throwsA(isA<SyncOfflineQueueQuarantinedException>()),
        ));
    expect(sentFor, ['owner-a']);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
