// Owns one rule: nothing on the phone is erased for a deletion until the server has said, about the account that asked
// for it, that it is being deleted. Without that word the deletion waits and the app asks again.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/auth/deletion_answer.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../widgets/deletion_safety_test.dart' show deletionTestHost;

const _start = 1794873600;
const _asked = 'owner'; // Asked for its deletion.
const _next = 'next'; // Signs in while the phone waits.
final _first = DateTime.utc(2027, 1, 10, 9, 30, 0, 0, 123), _second = DateTime.utc(2027, 1, 12); // Two requests.

String _token(String uid, {int signedIn = 1000}) {
  final exp = DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
  final claims = jsonEncode({'sub': uid, 'exp': exp, 'auth_time': signedIn});
  return 'header.${base64Url.encode(utf8.encode(claims))}.signature';
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _Session implements AuthTokenGateway {
  String? uid = _asked;
  var switchedOff = false;
  var offline = false;
  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => switchedOff || offline
      ? throw FirebaseAuthException(code: offline ? 'network-request-failed' : 'user-disabled')
      : RefreshedAuthToken(token: _token(uid!), expirationTime: DateTime.now().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async => uid = null;
}

class _User implements User {
  _User(this.uid);
  @override
  final String uid;
  @override
  bool get isAnonymous => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Auth implements FirebaseAuth {
  _Auth(this.session);
  final _Session session;
  @override
  User? get currentUser => session.uid == null ? null : _User(session.uid!);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _SignIn extends AuthenticationProvider {
  _SignIn(this.session, this.phone) : super(initializeListeners: false);
  final _Session session;
  final LocalWalSyncImpl Function() phone;
  @override
  FirebaseAuth get firebaseAuth => _Auth(session);
  @override
  Future<void> retireUserState(BuildContext context, {Future<bool>? captureRetirement}) async {
    await captureRetirement;
    phone().clearUserData(ownerUid: _asked);
  }
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  Future<bool> clearUserData({bool accountDeleted = false}) async => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Local implements EnvFields {
  @override
  String apiBaseUrl = '';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Which account a request speaks for.
String? _of(HttpRequest request) {
  final parts = (request.headers.value('authorization') ?? '').split('.');
  if (parts.length != 3) return null;
  return (jsonDecode(utf8.decode(base64Url.decode(parts[1]))) as Map)['sub'] as String;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final local = _Local();
  var started = false;
  late Directory dir;
  late HttpServer server;
  late _Session session;
  late LocalWalSyncImpl phone;
  late AuthenticationProvider auth;
  // The server: what it says about each account (null: it does not answer), and what it was asked.
  late Map<String, String?> standing;
  late DateTime date; // Of the deletion that the server has now.
  var signedOff = false; // The server takes no sign-in of anybody.
  late List<String?> statusAsked;
  Completer<void>? holdStatus;
  void Function()? afterStatus; // Once, when an answer is on its way.

  String name(int second) => 'audio_pendant_opus_fs320_16000_1_fs320_${_start + second}.bin';
  Map<String, Object?> row(int second, String owner) => {
        'file_path': name(second),
        'timer_start': _start + second,
        'codec': 'opus_fs320',
        'storage': 'disk',
        'status': 'miss',
        'owner_uid': owner,
        'device': 'pendant',
        'seconds': 1,
        'total_frames': 50,
      };
  Future<void> audio(int second) => File('${dir.path}/${name(second)}').writeAsBytes([
        for (var i = 0; i < 50; i++) ...const [1, 0, 0, 0, 7],
      ]);
  Future<List<bool>> onDisk() async => [
        for (final second in [0, 1]) await File('${dir.path}/${name(second)}').exists(),
      ];

  Future<void> launch() async {
    final started =
        LocalWalSyncImpl(_Listener(), now: () => DateTime.fromMillisecondsSinceEpoch((_start + 6000) * 1000));
    started.start();
    await started.walReady;
    phone = phoneForDeletionTesting = started;
  }

  Future<void> coldStart() async {
    await phone.stop();
    (await phone.indexWorkerForTesting)?.close();
    await WalFileManager.resetIndexStoreForTesting();
    await SharedPreferencesUtil.init();
    await WalFileManager.init();
    await launch();
  }

  void signIn(String uid, {int signedIn = 1000}) {
    session.uid = SharedPreferencesUtil().uid = uid;
    SharedPreferencesUtil().authToken = _token(uid, signedIn: signedIn);
    AuthService.instance.markAuthenticatedUser(uid);
  }

  /// Real requests and files, on the clock of the test.
  Future<void> until(WidgetTester tester, FutureOr<bool> Function() done, {int tries = 600, int step = 20}) async {
    for (var i = 0; i < tries; i++) {
      if (await tester.runAsync(() async => await done()) == true) return;
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 5)));
      await tester.pump(Duration(milliseconds: step));
    }
  }

  /// [work] waits for what began on the clock of the test and for real files, so both have to go on.
  Future<void> drive(WidgetTester tester, Future<void> Function() work) async {
    var done = false;
    Object? error;
    StackTrace? trace;
    unawaited(work().then((_) => done = true, onError: (Object e, StackTrace s) {
      error = e;
      trace = s;
      done = true;
    }));
    await until(tester, () => done, tries: 2000);
    if (error != null) Error.throwWithStackTrace(error!, trace!);
    expect(done, isTrue, reason: 'still waiting');
  }

  Future<void> serve() async {
    HttpOverrides.global = null;
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      final response = request.response..persistentConnection = false;
      if (request.uri.path == '/v1/users/deletion-status') {
        final uid = _of(request);
        statusAsked.add(uid);
        final said = standing[uid];
        final wipeAt = date;
        afterStatus?.call();
        afterStatus = null;
        final held = holdStatus;
        if (held != null) await held.future;
        if (said == null) response.statusCode = 503;
        if (signedOff) response.statusCode = 401;
        final pending = said == 'pending_deletion';
        response.write(jsonEncode(
            {'pending_deletion': pending, 'status': said, 'wipe_at': pending ? wipeAt.toIso8601String() : null}));
      } else {
        response.statusCode = 503;
      }
      await response.close().catchError((Object _) {});
    });
  }

  Future<void> begin(WidgetTester tester, {required bool sqlite}) async {
    await tester.runAsync(serve);
    await drive(tester, () async {
      OmiColors.active = OmiColors.forBrightness(Brightness.light);
      FlutterSecureStorage.setMockInitialValues({});
      SharedPreferences.setMockInitialValues({'uid': _asked, 'onboardingCompleted': true});
      await SharedPreferencesUtil.init();
      PlatformManager.initializeForLocalHarness();
      if (!started) Env.init(local);
      started = true;
      standing = {_asked: 'pending_deletion', _next: 'cancelled'};
      date = _first;
      signedOff = false;
      statusAsked = [];
      holdStatus = afterStatus = null;
      deletionAnswerClock = DateTime.now;
      local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
      AuthService.installLocalHarnessTokenGateway(session = _Session());
      signIn(_asked);
      LiveWalReceipt.syncDirectoryForTesting = (_) async {};
      dir = await Directory.systemTemp.createTemp('deletion-answer-');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (_) async => dir.path,
      );
      await audio(0);
      await audio(1);
      await File('${dir.path}/wals.json').writeAsString(jsonEncode({
        'wals': [row(0, _next), row(1, _asked)],
      }));
      walSqliteStoreOverride = sqlite;
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
      await launch();
      auth = _SignIn(session, () => phone);
    });
  }

  Future<void> end(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await tester.pump(const Duration(minutes: 11));
    await drive(tester, () async {
      await server.close(force: true);
      await phone.testWalIoQuiescent.timeout(const Duration(seconds: 5), onTimeout: () {});
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
      WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
      await WalFileManager.resetIndexStoreForTesting();
      phoneForDeletionTesting = LiveWalReceipt.syncDirectoryForTesting = null;
      // A write the app does not wait for can still land in the folder.
      for (var tries = 0; dir.existsSync(); tries++) {
        try {
          dir.deleteSync(recursive: true);
        } on FileSystemException {
          if (tries == 50) rethrow;
          await Future<void>.delayed(const Duration(milliseconds: 100));
        }
      }
    });
    await tester.pump(const Duration(minutes: 11));
  }

  Widget host(Widget child) => MultiProvider(providers: [
        ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
        ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
      ], child: deletionTestHost(child));

  late BuildContext page;
  late AccountToDelete asked;
  late String token;
  var cleared = false;

  /// The request to delete, and later its answer with the date [wipeAt]: what the pages do around `clearFinishedDeletion`.
  Future<void> ask(WidgetTester tester) async {
    cleared = false;
    await tester.pumpWidget(host(Builder(builder: (context) {
      page = context;
      return const Text('asked');
    })));
    asked = accountToDelete();
    token = SharedPreferencesUtil().authToken;
  }

  void accept([DateTime? wipeAt]) =>
      unawaited(clearFinishedDeletion(page, asked, token: token, wipeAt: wipeAt ?? _first).then((_) => cleared = true));

  var finished = 0;
  Future<void> openApp(WidgetTester tester) async {
    finished = 0;
    await tester.pumpWidget(KeyedSubtree(
        key: UniqueKey(),
        child: host(AccountDeletionGate(
          check: auth.checkAccountDeletion,
          productBuilder: (_) => const Text('product'),
          onFinished: () => finished++,
          onRestored: () {},
        ))));
  }

  final cases = <String, ({bool sqlite, Future<void> Function(WidgetTester tester) body})>{};
  for (final sqlite in [false, true]) {
    final store = sqlite ? 'wal_index.sqlite' : 'wals.json';
    void check(String what, Future<void> Function(WidgetTester tester) body) =>
        cases['$store: $what'] = (sqlite: sqlite, body: body);

    Future<void> expectKept(WidgetTester tester, {String? signedIn = _asked}) => drive(tester, () async {
          expectSync(await onDisk(), [true, true]);
          expectSync([session.uid, SharedPreferencesUtil().uid], [signedIn, signedIn ?? '']);
          expectSync(await readDeletedAccountUids(), isEmpty);
        });
    Future<void> expectErased(WidgetTester tester) => drive(tester, () async {
          expectSync((await onDisk())[1], isFalse);
          expectSync([session.uid, SharedPreferencesUtil().uid], [null, '']);
          expectSync(await readDeletedAccountUids(), [_asked]);
          expectSync(deletionPutOff, isFalse);
          await coldStart();
          expectSync((await onDisk())[1], isFalse);
        });

    check('restored elsewhere while the page waited: everything is kept, also after two starts', (tester) async {
      await ask(tester);
      standing[_asked] = 'cancelled';
      accept();
      await until(tester, () => cleared && statusAsked.length > 1);
      await expectKept(tester);
      for (var start = 0; start < 2; start++) {
        await drive(tester, coldStart);
        expect(phone.testWals.map((wal) => wal.fileBasename), [name(1)]);
      }
      await expectKept(tester);
      expect(statusAsked.toSet(), {_asked});
      await openApp(tester);
      await until(tester, () => find.text('product').evaluate().isNotEmpty);
      expect(find.text('product'), findsOneWidget);
      expect(deletionPutOff, isFalse);
    });

    check('deleted again after a restore: the second request counts', (tester) async {
      date = _second;
      await ask(tester);
      accept(_second);
      await until(tester, () => cleared);
      await expectErased(tester);
    });

    check('the first request is answered late while a second one runs: the person chooses', (tester) async {
      await ask(tester);
      date = _second;
      accept(_first);
      await until(tester, () => cleared && statusAsked.length > 1);
      await expectKept(tester);
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      expect(find.byType(RestoreAccount), findsOneWidget);
      expect(finished, 0);
      await expectKept(tester);
    });

    check('no network at all: everything is kept, and the deletion waits', (tester) async {
      await ask(tester);
      accept();
      await tester.runAsync(() => server.close(force: true));
      await until(tester, () => cleared, tries: 900);
      await expectKept(tester);
      expect(deletionPutOff, isTrue);
      await drive(tester, coldStart);
      expect(phone.testWals.map((wal) => wal.fileBasename), [name(1)]);
    });

    check('the sign-in was switched off: nothing is erased, also after a start', (tester) async {
      session.switchedOff = signedOff = true;
      await ask(tester);
      accept();
      await until(tester, () => cleared && session.uid == null, tries: 900);
      await drive(tester, () async {
        expectSync(session.uid, isNull);
        expectSync(await onDisk(), [true, true]);
        expectSync(await readDeletedAccountUids(), isEmpty);
        await coldStart();
        expectSync(await onDisk(), [true, true]);
        expectSync(phone.testWals, isEmpty, reason: 'shown to nobody');
      });
    });

    check('being deleted: erased and signed out at once, as before', (tester) async {
      await ask(tester);
      accept();
      await until(tester, () => cleared);
      await expectErased(tester);
      expect(statusAsked, [_asked]);
    });

    for (final said in ['pending_deletion', 'pending']) {
      check('no answer, then a restart without one, then "$said": waits, asks by itself, then erases', (tester) async {
        standing[_asked] = null;
        await ask(tester);
        accept();
        await until(tester, () => cleared && statusAsked.length > 3);
        await expectKept(tester);
        expect(deletionPutOff, isTrue);

        await drive(tester, coldStart);
        // So long without a network that the sign-in has no token any more.
        session.offline = true;
        SharedPreferencesUtil().dropExpiredAuthToken();
        await openApp(tester);
        await until(tester, () => find.byKey(const Key('deletion_status_retry')).evaluate().isNotEmpty);
        expect(find.byKey(const Key('deletion_status_retry')), findsOneWidget);
        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => find.byKey(const Key('deletion_status_retry')).evaluate().isNotEmpty);
        await expectKept(tester);
        session.offline = false;
        expect(find.text('Something went wrong! Please try again later.'), findsOneWidget);
        expect(find.text('product'), findsNothing);
        // For hours.
        for (var minutes = 0; minutes < 3; minutes++) {
          final before = statusAsked.length;
          await tester.pump(putOffDeletionRepeat);
          await until(
              tester,
              () =>
                  statusAsked.length > before && find.byKey(const Key('deletion_status_retry')).evaluate().isNotEmpty);
          expect(statusAsked.length, greaterThan(before));
        }
        await expectKept(tester);

        standing[_asked] = said;
        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => finished > 0);
        expect(finished, 1);
        await expectErased(tester);
      });
    }

    check('the app closes while the server is asked: the next start finishes the deletion', (tester) async {
      holdStatus = Completer<void>();
      await ask(tester);
      accept();
      await until(tester, () => statusAsked.isNotEmpty);
      await expectKept(tester);
      late Map<String, Object> notes;
      await drive(tester, () async {
        final prefs = await SharedPreferences.getInstance();
        notes = {for (final key in prefs.getKeys()) key: prefs.get(key)!};
      });
      await tester.pumpWidget(const SizedBox());
      signIn(_next); // What is left of the first process touches nothing any more.
      holdStatus!.complete();
      holdStatus = null;
      expect(notes['putOffAccountDeletion'], [_asked, '1000', _first.toIso8601String()]);
      signIn(_asked);
      await drive(tester, () => putOffDeletion(_asked, _token(_asked), _first));
      await openApp(tester);
      await until(tester, () => finished > 0);
      await expectErased(tester);
    });

    check('put off, then active: the app opens, and a later deletion is the person\'s choice again', (tester) async {
      await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
      standing[_asked] = 'cancelled';
      await openApp(tester);
      await until(tester, () => find.text('product').evaluate().isNotEmpty);
      expect(deletionPutOff, isFalse);
      standing[_asked] = 'pending_deletion';
      await drive(tester, () => auth.checkAccountDeletion(refresh: true));
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      expect(find.byType(RestoreAccount), findsOneWidget);
      await expectKept(tester);
    });

    for (final (what, change) in [
      ('restored', () => standing[_asked] = 'cancelled'),
      ('deleted again after a restore', () => date = _second),
    ]) {
      check('put off, and $what while the answer to the app start is on its way: nothing is erased', (tester) async {
        await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
        afterStatus = change;
        await openApp(tester);
        final shown = what != 'restored' ? find.byType(RestoreAccount) : find.text('product');
        await until(tester, () => shown.evaluate().isNotEmpty);
        expect(shown, findsOneWidget);
        expect(finished, 0);
        await expectKept(tester);
      });
    }

    check('put off, then signed in again: the person chooses, nothing is erased by itself', (tester) async {
      await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
      signIn(_asked, signedIn: 2000);
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      expect(find.byType(RestoreAccount), findsOneWidget);
      expect(finished, 0);
      await expectKept(tester);
    });

    for (final said in ['pending_deletion', 'cancelled', null]) {
      check('another account signs in while the server is asked, which says $said: it is asked about the first one',
          (tester) async {
        holdStatus = Completer<void>();
        standing[_asked] = said;
        await ask(tester);
        accept();
        await until(tester, () => statusAsked.isNotEmpty);
        await drive(tester, () async {
          phone.clearUserData(ownerUid: _asked);
          signIn(_next);
          await phone.rehydrateForCurrentUser();
        });
        holdStatus!.complete();
        holdStatus = null;
        await until(tester, () => cleared, tries: 900);
        await drive(tester, () async {
          expectSync(await onDisk(), [true, said != 'pending_deletion']);
          expectSync([session.uid, SharedPreferencesUtil().uid], [_next, _next]);
          expectSync(await readDeletedAccountUids(), said == 'pending_deletion' ? [_asked] : isEmpty);
          await coldStart();
          expectSync(phone.testWals.map((wal) => wal.fileBasename), [name(0)]);
          expectSync(await onDisk(), [true, said != 'pending_deletion']);
        });
        expect(statusAsked.toSet(), {_asked});
      });
    }

    for (final said in ['pending', 'cancelled', null]) {
      check('"Erase my account now", the server says $said', (tester) async {
        standing[_asked] = said;
        var calls = 0;
        await tester.pumpWidget(host(RestoreAccount(
          status: const AccountDeletionStatus(pendingDeletion: true, standing: AccountStanding.deleting),
          finish: () async => const ApiSuccess(true),
          onRestored: () {},
          onFinished: () => calls++,
        )));
        await tester.tap(find.byKey(const Key('finish_deleting')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Erase my account now').last);
        await until(tester, () => calls > 0);
        expect(calls, 1);
        if (said == 'pending') {
          await expectErased(tester);
        } else {
          await expectKept(tester);
          await until(tester, () => deletionPutOff == (said == null));
          expect(deletionPutOff, said == null);
        }
      });
    }

    check('an older question about the account does not answer this one', (tester) async {
      final older = holdStatus = Completer<void>();
      standing[_asked] = 'cancelled';
      late Future<Object?> first;
      await drive(tester, () async {
        first = const AccountDeletionApi().status();
        while (statusAsked.isEmpty) {
          await Future<void>.delayed(const Duration(milliseconds: 5));
        }
        holdStatus = null;
        standing[_asked] = 'pending_deletion';
        expectSync(await deletionStands(SharedPreferencesUtil().authToken, _first), isTrue);
        older.complete();
        await first;
      });
    });

    check('an answer from before the app slept is asked for again', (tester) async {
      final times = [DateTime(2027), DateTime(2027, 1, 1, 3)];
      deletionAnswerClock = () => times.length > 1 ? times.removeAt(0) : times.single;
      await drive(tester, () async {
        expectSync(await deletionStands(SharedPreferencesUtil().authToken, _first), isTrue);
      });
      expect(statusAsked, [_asked, _asked]);
    });

    check('a refused request does not sign out while the deletion waits', (tester) async {
      await drive(tester, () async {
        const refused = AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.accountDeleted, code: 'pending');
        await putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first);
        await AuthService.instance.expireSession(refused);
        expectSync(session.uid, _asked);
        await dropPutOffDeletion(_asked);
        await AuthService.instance.expireSession(refused);
        expectSync(session.uid, isNull);
      });
    });
  }

  // The queues of the app outlive a case and go on with the clock it had, so all cases share one clock.
  testWidgets('nothing is erased without the word of the server', (tester) async {
    final failed = <String>[];
    for (final MapEntry(key: what, value: (:sqlite, :body)) in cases.entries) {
      await begin(tester, sqlite: sqlite);
      try {
        await body(tester);
      } catch (error, trace) {
        failed.add(what);
        debugPrint('FAILED $what\n$error\n$trace');
      }
      await end(tester);
    }
    walSqliteStoreOverride = false;
    expect(failed, isEmpty);
  });
}
