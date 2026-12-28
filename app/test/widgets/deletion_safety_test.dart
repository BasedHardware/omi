import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/delete_account.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/auth/deletion_answer.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/ui/ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../helpers/real_fonts.dart';

Widget deletionTestHost(Widget child, {GlobalKey<NavigatorState>? navigatorKey, double textScale = 1}) => MaterialApp(
      navigatorKey: navigatorKey,
      builder: (context, child) =>
          MediaQuery(data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)), child: child!),
      theme: buildOmiTheme(brightness: Brightness.light),
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      supportedLocales: const [Locale('en')],
      home: child,
    );

Future<void> confirmStep(WidgetTester tester, DeletionPendingData data,
    [Widget Function(Widget child) host = deletionTestHost]) async {
  await tester.pumpWidget(host(DeleteAccount(loadPendingData: () async => data)));
  await tester.tap(find.text('Privacy concerns'));
  await tester.pump();
  await tester.tap(find.text('Continue'));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Continue'));
  await tester.pumpAndSettle();
}

class _Phone extends Fake implements LocalWalSync {
  @override
  Future<List<Wal>> getAllWals() async => [];
}

class _Session extends Fake implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => AuthUserSnapshot(uid: uid);
  String uid = 'owner';
  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'token', expirationTime: DateTime.now().add(const Duration(hours: 1)));
}

void main() {
  setUpAll(loadFonts); // The widths of the real letters.
  late _Session session;
  setUp(() {
    phoneForDeletionTesting = _Phone();
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    AuthService.installLocalHarnessTokenGateway(session = _Session());
  });

  testWidgets('an accepted deletion erases nothing until the server has confirmed it', (tester) async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    await tester.pumpWidget(deletionTestHost(RestoreAccount(
      status: const AccountDeletionStatus(pendingDeletion: true),
      finish: () async {
        session.uid = SharedPreferencesUtil().uid = 'next';
        return const ApiSuccess(true);
      },
      onRestored: () {},
      onFinished: () {},
    )));
    await tester.tap(find.byKey(const Key('finish_deleting')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Erase my account now').last);
    // Erasing the audio waits for real files, which the clock of the test does not move.
    await tester.pump(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 5));
    expect(await readDeletedAccountUids(), isEmpty);
    expect(SharedPreferencesUtil().uid, 'next');
  });

  for (final (scale, held) in [(1.0, true), (1.35, true), (53 / 17, true), (53 / 17, false)]) {
    testWidgets('restore page on a 320 pt phone, text x${scale.toStringAsFixed(2)}, held: $held: buttons stay usable',
        (tester) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      await tester.pumpWidget(deletionTestHost(
          RestoreAccount(
            status: held
                ? const AccountDeletionStatus(standing: AccountStanding.onHold)
                : AccountDeletionStatus(
                    pendingDeletion: true,
                    standing: AccountStanding.deleting,
                    wipeAt: DateTime.now().add(const Duration(days: 12, hours: 3))),
            restore: () async => const ApiFailure(ApiProblem(ApiProblemKind.server)),
            onRestored: () {},
            onFinished: () {},
          ),
          textScale: scale));
      final restore = find.byKey(const Key('restore_my_account'));
      final signOut = find.byKey(const Key('restore_page_sign_out'));
      expect(signOut, held ? findsOneWidget : findsNothing);
      void expectWhole(Iterable<Finder> buttons) {
        for (final button in buttons) {
          expect(button.hitTestable(), findsOneWidget);
          expect(tester.getRect(button).bottom, lessThanOrEqualTo(568));
          final label =
              tester.renderObject<RenderParagraph>(find.descendant(of: button, matching: find.byType(RichText)).first);
          expect(label.didExceedMaxLines, isFalse, reason: '${label.text.toPlainText()} is cut off');
        }
      }

      final finish = find.byKey(const Key('finish_deleting'));
      expectWhole([restore, finish, if (held) signOut]);
      await tester.tap(finish);
      await tester.pumpAndSettle();
      expectWhole([restore, find.byKey(const Key('finish_deleting_confirm')), if (held) signOut]);

      await tester.tap(restore);
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(find.byType(SnackBar), findsOneWidget);
      // The message can be closed, and goes away by itself after eight seconds.
      expect(
          find.descendant(of: find.byType(SnackBar), matching: find.byType(IconButton)).hitTestable(), findsOneWidget);
      await tester.pump(const Duration(seconds: 8));
      await tester.pumpAndSettle();
      expect(find.byType(SnackBar), findsNothing);
      if (!held) return;
      await tester.tap(signOut);
      await tester.pump(); // The button turns while its question is open, so nothing settles.
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('Sign Out?'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('grace keeps server recordings and delays erasure; only phone audio warns of loss', (tester) async {
    await confirmStep(tester, const DeletionPendingData(processingCount: 14, notUploadedCount: 3, gracePeriodDays: 14));
    expect(find.textContaining('14 recordings are still processing. They’re kept with your account for 14 days.'),
        findsOneWidget);
    expect(find.textContaining("3 recordings haven't uploaded yet. Deleting now loses them"), findsOneWidget);
    expect(find.text('Your memories and conversations will be erased after 14 days.'), findsOneWidget);
    expect(find.text('Sign in again within 14 days to restore your account.'), findsOneWidget);
    expect(find.textContaining('Deleting now loses'), findsOneWidget);
    expect(find.text('Your apps and integrations disconnect immediately.'), findsOneWidget);
    expect(find.text('Your subscription is cancelled immediately.'), findsOneWidget);
  });

  testWidgets('no policy means immediate loss for processing and phone audio, no restore promise', (tester) async {
    await confirmStep(tester, const DeletionPendingData(processingCount: 2, notUploadedCount: 1, gracePeriodDays: 0));
    expect(find.textContaining('recordings still processing. Deleting now loses them.'), findsOneWidget);
    expect(find.textContaining("1 recording hasn't uploaded yet. Deleting now loses it"), findsOneWidget);
    expect(find.textContaining('Sign in again within'), findsNothing);
    expect(find.textContaining('will be erased after'), findsNothing);
  });

  testWidgets('server-only grace never warns that recordings are lost immediately', (tester) async {
    await confirmStep(tester, const DeletionPendingData(processingCount: 1, notUploadedCount: 0, gracePeriodDays: 7));
    expect(find.textContaining('kept with your account for 7 days'), findsOneWidget);
    expect(find.textContaining('Deleting now loses'), findsNothing);
  });

  testWidgets('one-day backend policy uses singular retention and erasure copy', (tester) async {
    await confirmStep(tester, const DeletionPendingData(processingCount: 1, notUploadedCount: 0, gracePeriodDays: 1));
    expect(find.textContaining('kept with your account for 1 day.'), findsOneWidget);
    expect(find.text('Your memories and conversations will be erased after 1 day.'), findsOneWidget);
    expect(find.textContaining('Deleting now loses'), findsNothing);
  });

  for (final reason in ['Just taking a break', 'Too many technical issues']) {
    testWidgets('$reason pause awaits capture then leaves the flow', (tester) async {
      final paused = Completer<void>();
      var calls = 0;
      await tester.pumpWidget(deletionTestHost(Builder(
          builder: (context) => Scaffold(
                body: TextButton(
                    onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
                          builder: (_) => DeleteAccount(pauseRecording: () {
                            calls++;
                            return paused.future;
                          }),
                        )),
                    child: const Text('Open')),
              ))));
      await tester.tap(find.text('Open'));
      await tester.pumpAndSettle();
      await tester.tap(find.text(reason));
      await tester.pump();
      await tester.tap(find.text('Continue'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Your subscription continues unchanged.'), findsOneWidget);
      await tester.tap(find.byKey(const Key('delete_pause_omi')));
      await tester.pump();
      expect(calls, 1);
      expect(find.text('Pause Omi Instead?'), findsOneWidget);
      paused.complete();
      await tester.pumpAndSettle();
      expect(find.text('Open'), findsOneWidget);
      expect(find.text('Pause Omi Instead?'), findsNothing);
    });
  }

  testWidgets('pause failure keeps the user on the choice screen; continue still works', (tester) async {
    await tester.pumpWidget(deletionTestHost(DeleteAccount(pauseRecording: () async => throw StateError('capture'))));
    await tester.tap(find.text('Just taking a break'));
    await tester.pump();
    await tester.tap(find.text('Continue'));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('delete_pause_omi')));
    await tester.pumpAndSettle();
    expect(find.text('Pause Omi Instead?'), findsOneWidget);
    await tester.pump(const Duration(seconds: 9));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('delete_continue_deleting')));
    await tester.pumpAndSettle();
    expect(find.byType(TextField), findsOneWidget);
  });

  testWidgets('restore requires server success; finish is a separate explicit choice', (tester) async {
    var restored = 0;
    var calls = 0;
    await tester.pumpWidget(deletionTestHost(RestoreAccount(
      status:
          AccountDeletionStatus(pendingDeletion: true, wipeAt: DateTime.now().add(const Duration(days: 7, hours: 1))),
      restore: () async {
        calls++;
        return calls == 1 ? const ApiFailure(ApiProblem(ApiProblemKind.server)) : const ApiSuccess(true);
      },
      onRestored: () => restored++,
      onFinished: () {},
    )));
    expect(find.text('Restore my account'), findsOneWidget);
    expect(find.text('Finish deleting'), findsOneWidget);
    await tester.tap(find.byKey(const Key('restore_my_account')));
    await tester.pumpAndSettle();
    expect(restored, 0);
    await tester.pump(const Duration(seconds: 9));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('finish_deleting')));
    await tester.pumpAndSettle();
    expect(find.text('Erase my account now'), findsOneWidget);
    expect(find.textContaining('This ends the restore window.'), findsNothing);
    await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
    await tester.pumpAndSettle();
    expect(find.textContaining('This ends the restore window.'), findsOneWidget);
    expect(find.text('Erase Your Account?'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(find.textContaining('This ends the restore window.'), findsNothing);
    await tester.tap(find.byKey(const Key('restore_my_account')));
    await tester.pumpAndSettle();
    expect(restored, 1);
  });

  testWidgets('restore deadline copy uses whole wipe_at days and hides unknown or expired deadlines', (tester) async {
    final now = DateTime.now();

    Future<void> show(AccountDeletionStatus status) async {
      await tester.pumpWidget(deletionTestHost(RestoreAccount(
        status: status,
        onRestored: () {},
        onFinished: () {},
      )));
      await tester.pumpAndSettle();
    }

    await show(AccountDeletionStatus(pendingDeletion: true, wipeAt: now.add(const Duration(days: 9, hours: 1))));
    expect(find.text('You have 9 days left to restore your account.'), findsOneWidget);
    expect(find.textContaining('14 days'), findsNothing);

    await show(AccountDeletionStatus(pendingDeletion: true, wipeAt: now.add(const Duration(days: 1, hours: 1))));
    expect(find.text('You have 1 day left to restore your account.'), findsOneWidget);

    await show(AccountDeletionStatus(pendingDeletion: true, wipeAt: now.add(const Duration(hours: 23))));
    expect(find.text('You have less than a day left to restore your account.'), findsOneWidget);

    await show(const AccountDeletionStatus(pendingDeletion: true, gracePeriodDays: 14));
    expect(find.textContaining('left to restore your account'), findsNothing);

    await show(AccountDeletionStatus(pendingDeletion: true, wipeAt: now.subtract(const Duration(minutes: 1))));
    expect(find.textContaining('left to restore your account'), findsNothing);
  });

  testWidgets('finish deletion puts progress on erase, leaves restore idle, and retains errors', (tester) async {
    final response = Completer<ApiResult<bool>>();
    var calls = 0;
    await tester.pumpWidget(deletionTestHost(RestoreAccount(
      status: const AccountDeletionStatus(pendingDeletion: true),
      finish: () {
        calls++;
        return response.future;
      },
      onRestored: () {},
      onFinished: () {},
    )));
    await tester.tap(find.byKey(const Key('finish_deleting')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
    await tester.pumpAndSettle();
    expect(calls, 0);
    await tester.tap(find.text('Erase my account now').last);
    await tester.pump();
    expect(calls, 1);
    expect(tester.widget<OmiButton>(find.byKey(const Key('finish_deleting_confirm'))).isLoading, isTrue);
    expect(tester.widget<OmiButton>(find.byKey(const Key('restore_my_account'))).isLoading, isFalse);
    response.complete(const ApiFailure(ApiProblem(ApiProblemKind.server)));
    await tester.pumpAndSettle();
    expect(find.text('Erase my account now'), findsOneWidget);
    expect(calls, 1);
  });

  // An answer that confirms the deletion finishes it, so it must never replace a page the person is using.
  for (final drawn in [false, true]) {
    testWidgets(
        'an answer that confirms the deletion waits while a question is open'
        '${drawn ? '' : ', also one that is not drawn yet'}', (tester) async {
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      final wipeAt = DateTime.utc(2100);
      await putOffDeletion('owner', '', wipeAt);
      addTearDown(() => dropPutOffDeletion('owner'));
      final confirmed =
          AccountDeletionStatus(standing: AccountStanding.deleting, pendingDeletion: true, wipeAt: wipeAt);
      expect(confirmsPutOffDeletion(confirmed), isTrue);
      const unclear = AccountDeletionStatus(pendingDeletion: true);
      var answer = Future<ApiResult<AccountDeletionStatus>>.value(const ApiSuccess(unclear));
      Widget app() => deletionTestHost(AccountDeletionGate(
            check: ({bool refresh = false}) => answer,
            productBuilder: (_) => const Text('PRODUCT'),
            onFinished: () => fail('the deletion was finished'),
            onRestored: () {},
          ));
      await tester.pumpWidget(app());
      await tester.pump();
      void openQuestion() => unawaited(showDialog<void>(
          context: tester.element(find.byType(RestoreAccount)), builder: (_) => const Text('QUESTION')));

      final newer = Completer<ApiResult<AccountDeletionStatus>>();
      answer = newer.future;
      await tester.pumpWidget(app()); // The app asks again.
      if (drawn) {
        openQuestion();
        await tester.pump();
      }
      newer.complete(ApiSuccess(confirmed));
      await tester.idle();
      if (!drawn) openQuestion();
      await tester.pump();
      await tester.pump(); // The page takes the answer one frame later.

      expect(find.text('QUESTION'), findsOneWidget);
      expect(find.byType(RestoreAccount, skipOffstage: false), findsOneWidget);
      expect(find.byType(FinishPutOffDeletion, skipOffstage: false), findsNothing);
    });
  }

  testWidgets('pending gate never builds product; failed status offers retry', (tester) async {
    var productBuilds = 0;
    var checks = 0;
    await tester.pumpWidget(deletionTestHost(AccountDeletionGate(
      check: ({bool refresh = false}) async {
        checks++;
        return checks == 1
            ? const ApiFailure(ApiProblem(ApiProblemKind.transport))
            : const ApiSuccess(AccountDeletionStatus(pendingDeletion: true));
      },
      productBuilder: (_) {
        productBuilds++;
        return const Text('Product');
      },
      onFinished: () {},
      onRestored: () {},
    )));
    await tester.pumpAndSettle();
    expect(productBuilds, 0);
    await tester
        .tap(find.descendant(of: find.byKey(const Key('deletion_status_retry')), matching: find.byType(OmiButton)));
    await tester.pumpAndSettle();
    expect(productBuilds, 0);
    expect(find.text('Restore my account'), findsOneWidget);
  });

  // The gate asks `check` for the account's latest answer whenever its parent rebuilds, as the app does
  // when sign-in finishes.
  group('a newer account check', () {
    late Future<ApiResult<AccountDeletionStatus>> latest;
    late List<ApiProblemKind> errors;
    late int restarts;
    late int setups;
    late int admissions;
    setUp(() {
      errors = [];
      admissions = 0;
      restarts = 0;
      setups = 0;
    });
    const down = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.server));
    const turnedAway = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.authTerminal));
    const active = ApiSuccess(AccountDeletionStatus());
    const deleting = ApiSuccess(AccountDeletionStatus(pendingDeletion: true));

    Future<void> show(WidgetTester tester, Future<ApiResult<AccountDeletionStatus>> check) async {
      latest = check;
      await tester.pumpWidget(deletionTestHost(AccountDeletionGate(
        check: ({bool refresh = false}) => latest,
        productBuilder: (_) => _Product(onSetup: () => setups++),
        onFinished: () {},
        onRestored: () => restarts++,
        onAdmitted: () => admissions++,
        onErrorShown: errors.add,
      )));
      // The loading page never settles, so advance by hand.
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 20));
      }
    }

    Future<void> build(WidgetTester tester, ApiResult<AccountDeletionStatus> answer) =>
        show(tester, Future.value(answer));

    final errorPage = find.byKey(const Key('deletion_status_retry'));

    testWidgets('that succeeds replaces a failed one, with no tap', (tester) async {
      await build(tester, turnedAway);
      expect(errorPage, findsOneWidget);
      expect(find.text('Product'), findsNothing);
      await build(tester, active);
      expect(errorPage, findsNothing);
      expect(find.text('Product'), findsOneWidget);
      expect((restarts, setups, admissions), (0, 1, 1));
      expect(errors, [ApiProblemKind.authTerminal]);
    });

    testWidgets('that says the account is being deleted wins over a failed one', (tester) async {
      await build(tester, turnedAway);
      await build(tester, deleting);
      expect(find.text('Restore my account'), findsOneWidget);
      expect(find.text('Product'), findsNothing);
      expect((restarts, admissions), (0, 0));
    });

    testWidgets('that fails too lets nobody in and keeps Try Again', (tester) async {
      await build(tester, down);
      await build(tester, down);
      expect(errorPage, findsOneWidget);
      expect(find.text('Product'), findsNothing);
      expect((restarts, admissions), (0, 0));
      expect(errors, [ApiProblemKind.server]);
    });

    testWidgets('never replaces an answer that the account is being deleted', (tester) async {
      await build(tester, deleting);
      await build(tester, active);
      expect(find.text('Restore my account'), findsOneWidget);
      expect(find.text('Product'), findsNothing);
      expect(errors, isEmpty);
    });

    testWidgets('that answers first opens the app once, whatever the slower check says', (tester) async {
      final running = Completer<ApiResult<AccountDeletionStatus>>();
      await show(tester, running.future);
      final newer = Future.value(active);
      await show(tester, newer);
      await tester.tap(find.text('Product'));
      await tester.pump();
      expect(find.text('Opened'), findsOneWidget);
      running.complete(turnedAway);
      await show(tester, newer);
      // Later rebuilds, as after any sign-in change, leave the opened screen alone.
      await build(tester, active);
      await build(tester, turnedAway);
      expect(find.text('Opened'), findsOneWidget);
      expect((restarts, setups, admissions), (0, 1, 1));
      expect(errors, isEmpty);
    });

    testWidgets('that says "being deleted" closes the app an earlier check opened a moment before', (tester) async {
      final running = Completer<ApiResult<AccountDeletionStatus>>();
      await show(tester, running.future);
      final newer = Completer<ApiResult<AccountDeletionStatus>>();
      await show(tester, newer.future);
      running.complete(active);
      await show(tester, newer.future);
      expect(find.text('Product'), findsOneWidget);
      newer.complete(deleting);
      await show(tester, newer.future);
      expect(find.text('Product'), findsNothing);
      expect(find.text('Restore my account'), findsOneWidget);
    });

    testWidgets('that says "being deleted" closes the app even when it starts after "active" arrived', (tester) async {
      await build(tester, active);
      expect(find.text('Product'), findsOneWidget);
      await build(tester, deleting);
      expect(find.text('Product'), findsNothing);
      expect(find.text('Restore my account'), findsOneWidget);
      // And nothing newer brings the app back without a restore.
      await build(tester, active);
      expect(find.text('Restore my account'), findsOneWidget);
      expect((restarts, setups, admissions), (0, 1, 1));
    });

    testWidgets('after Try Again, only the restart loads the account', (tester) async {
      await build(tester, down);
      latest = Future.value(active);
      await tester.tap(find.descendant(of: errorPage, matching: find.byType(OmiButton)));
      await build(tester, active);
      expect((restarts, admissions), (1, 0));
    });

    testWidgets('that says "being deleted" does not wait, and an older "active" cannot undo it', (tester) async {
      final running = Completer<ApiResult<AccountDeletionStatus>>();
      await show(tester, running.future);
      await build(tester, deleting);
      expect(find.text('Restore my account'), findsOneWidget);
      running.complete(active);
      await build(tester, deleting);
      expect(find.text('Restore my account'), findsOneWidget);
      expect(find.text('Product'), findsNothing);
      expect((restarts, admissions), (0, 0));
    });
  });
}

/// Stands for the app behind the gate: counts its setup and has one screen to open.
class _Product extends StatefulWidget {
  const _Product({required this.onSetup});
  final VoidCallback onSetup;

  @override
  State<_Product> createState() => _ProductState();
}

class _ProductState extends State<_Product> {
  bool _opened = false;

  @override
  void initState() {
    super.initState();
    widget.onSetup();
  }

  @override
  Widget build(BuildContext context) => GestureDetector(
        onTap: () => setState(() => _opened = true),
        child: Text(_opened ? 'Opened' : 'Product'),
      );
}
