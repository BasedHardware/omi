// Owns one rule: an accepted deletion is finished on the phone for the account that asked, also when its page is gone,
// and neither does anything for an account that has signed in since, also when it is the same one again.

import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'deletion_safety_test.dart' show confirmStep, deletionTestHost;

class _Phone extends Fake implements LocalWalSync {
  @override
  Future<List<Wal>> getAllWals() async => [];
}

class _Session implements AuthTokenGateway {
  String? uid = 'owner';
  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'token', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async => uid = null;
}

class _Local implements EnvFields {
  @override
  String apiBaseUrl = '';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final local = _Local();
  late _Session session;
  // The server confirms a deletion it has accepted. A test answers the request to delete itself.
  late List<HttpRequest> asked;
  setUpAll(() => Env.init(local));
  setUp(() async {
    phoneForDeletionTesting = _Phone();
    HttpOverrides.global = null;
    asked = [];
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(() => server.close(force: true));
    server.listen((request) {
      if (request.method == 'DELETE') return asked.add(request);
      final response = request.response..persistentConnection = false;
      response.write('{"pending_deletion":false,"status":"pending"}');
      response.close();
    });
    local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AuthService.installLocalHarnessTokenGateway(session = _Session());
    AuthService.instance.markAuthenticatedUser('owner');
  });

  void signIn(String? uid) {
    session.uid = uid;
    SharedPreferencesUtil().uid = uid ?? '';
    if (uid != null) AuthService.instance.markAuthenticatedUser(uid);
  }

  /// The request runs over a real socket, the page on the clock of the test.
  Future<void> until(WidgetTester tester, Future<bool> Function() done, {int tries = 500}) async {
    for (var i = 0; i < tries && !await done(); i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 10)));
      await tester.pump(const Duration(milliseconds: 10));
    }
  }

  testWidgets('a restore ends an earlier request to delete, in the same sign-in', (tester) async {
    final calls = <String>[];
    final request = accountToDelete();
    await tester.pumpWidget(deletionTestHost(RestoreAccount(
      status: const AccountDeletionStatus(pendingDeletion: true),
      restore: () async => const ApiSuccess(true),
      onRestored: () => calls.add('restored'),
      onFinished: () => calls.add('finished'),
    )));
    final page = tester.element(find.byType(RestoreAccount));
    await tester.tap(find.byKey(const Key('restore_my_account')));
    await tester.pumpAndSettle();
    expect(calls, ['restored']);

    await clearFinishedDeletion(page, request);
    expect(await readDeletedAccountUids(), isEmpty);
    expect([session.uid, SharedPreferencesUtil().uid], ['owner', 'owner']);
  });

  for (final next in ['next', 'owner']) {
    testWidgets('restoring, answered after $next signed in: the page restarts nothing', (tester) async {
      final answer = Completer<ApiResult<bool>>();
      final calls = <String>[];
      await tester.pumpWidget(deletionTestHost(RestoreAccount(
        status: const AccountDeletionStatus(pendingDeletion: true),
        restore: () => answer.future,
        onRestored: () => calls.add('restored'),
        onFinished: () => calls.add('finished'),
      )));
      await tester.tap(find.byKey(const Key('restore_my_account')));
      await tester.pump();
      signIn(next);
      final current = accountToDelete();
      answer.complete(const ApiSuccess(true));
      await tester.pumpAndSettle();
      expect(calls, isEmpty);
      expect(accountToDeleteReplaced(current), isFalse, reason: 'what the new sign-in asks for still counts');
    });
  }

  const failed = 'Could not delete your account. Please try again.';
  for (final gone in [false, true]) {
    for (final next in ['next', 'owner', if (gone) null]) {
      final when = '${gone ? 'with its page gone' : 'on its page'} and ${next ?? 'nobody'} signed in';
      final erased = next == 'owner' ? isEmpty : ['owner'];

      for (final accepted in [true, false]) {
        testWidgets('finishing now, ${accepted ? 'accepted' : 'refused'} $when', (tester) async {
          final answer = Completer<ApiResult<bool>>();
          final calls = <String>[];
          await tester.pumpWidget(deletionTestHost(RestoreAccount(
            status: const AccountDeletionStatus(pendingDeletion: true),
            finish: () => answer.future,
            onRestored: () => calls.add('restored'),
            onFinished: () => calls.add('finished'),
          )));
          await tester.tap(find.byKey(const Key('finish_deleting')));
          await tester.pumpAndSettle();
          await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
          await tester.pumpAndSettle();
          await tester.tap(find.text('Erase my account now').last);
          await tester.pump(const Duration(seconds: 1));
          signIn(next);
          if (gone) {
            await tester.pumpWidget(KeyedSubtree(key: UniqueKey(), child: deletionTestHost(const Text('Next'))));
          }
          answer.complete(ApiSuccess(accepted));
          await until(tester, () async => accepted && (await readDeletedAccountUids()).isNotEmpty, tries: 50);
          await tester.pump();
          await tester.pump(const Duration(seconds: 1));
          expect(await readDeletedAccountUids(), accepted ? erased : isEmpty);
          expect([session.uid, SharedPreferencesUtil().uid], [next, next ?? '']);
          expect(calls, isEmpty);
          expect(find.text(failed, skipOffstage: false), findsNothing);
        });

        testWidgets('deleting, ${accepted ? 'accepted' : 'refused'} $when', (tester) async {
          await confirmStep(
              tester, const DeletionPendingData(processingCount: 0, notUploadedCount: 0, gracePeriodDays: 0));
          await tester.enterText(find.byKey(const Key('delete_account_confirm_field')), 'DELETE');
          await tester.pump();
          await tester.tap(find.byWidgetPredicate((w) => w is OmiButton && w.label == 'Delete Account'));
          await until(tester, () async => asked.isNotEmpty);
          expect(asked, hasLength(1));
          signIn(next);
          if (gone) {
            await tester.pumpWidget(KeyedSubtree(key: UniqueKey(), child: deletionTestHost(const Text('Next'))));
          }
          await tester.runAsync(() async {
            final response = asked.single.response
              ..statusCode = accepted ? 200 : 400
              ..persistentConnection = false;
            response.write('{"status":"ok","message":"","pending_deletion":false}');
            await response.close();
          });
          await until(tester, () async => accepted && (await readDeletedAccountUids()).isNotEmpty, tries: 50);
          await tester.pump();
          await tester.pump(const Duration(seconds: 1));
          expect(await readDeletedAccountUids(), accepted ? erased : isEmpty);
          expect([session.uid, SharedPreferencesUtil().uid], [next, next ?? '']);
          expect(find.byType(AppShell, skipOffstage: false), findsNothing);
          expect(find.text(failed, skipOffstage: false), findsNothing);
        });
      }
    }
  }
}
