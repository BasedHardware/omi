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
import 'package:omi/app_globals.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_service.dart';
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
const _held = 'blocked_operational_hold'; // The status of an account that the server must not delete now.
const _next = 'next'; // Signs in while the phone waits.
final _first = DateTime.utc(2027, 1, 10, 9, 30, 0, 0, 123), _second = DateTime.utc(2027, 1, 12); // Two requests.

String _token(String uid, {int signedIn = 1000, bool expired = false}) {
  final exp = DateTime.now().add(Duration(hours: expired ? -1 : 1)).millisecondsSinceEpoch ~/ 1000;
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
  Completer<void>? signingOut; // Holds a sign-out right after it has happened.
  @override
  Future<void> signOut() async {
    uid = null;
    await signingOut?.future;
  }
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
  var real = false; // Everything the app itself clears.
  @override
  FirebaseAuth get firebaseAuth => _Auth(session);
  @override
  Future<void> retireUserState(BuildContext context, {Future<bool>? captureRetirement}) async {
    if (real) return super.retireUserState(context, captureRetirement: captureRetirement);
    await captureRetirement;
    phone().clearUserData(ownerUid: _asked);
  }
}

class _NoPhone extends Fake implements LocalWalSync {}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  Future<bool> clearUserData({bool accountDeleted = false, String? ownerUid}) async => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// The parts of the app that sign-out also clears, and that keep nothing about recordings on disk.
abstract class _Cleared extends ChangeNotifier {
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Conversation extends _Cleared implements ConversationProvider {}

class _Message extends _Cleared implements MessageProvider {}

class _App extends _Cleared implements AppProvider {}

class _People extends _Cleared implements PeopleProvider {}

class _ActionItems extends _Cleared implements ActionItemsProvider {}

class _Usage extends _Cleared implements UsageProvider {}

class _PhoneCall extends _Cleared implements PhoneCallProvider {}

class _LocalRecordings extends _Cleared implements LocalRecordingsProvider {}

class _Device extends _Cleared implements DeviceProvider {}

class _TaskIntegration extends _Cleared implements TaskIntegrationProvider {}

class _Integration extends _Cleared implements IntegrationProvider {}

class _VoiceRecorder extends ChangeNotifier implements VoiceRecorderProvider {
  @override
  Future<void> clearUserData() async {}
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

bool _expired(HttpRequest request) {
  final parts = (request.headers.value('authorization') ?? '').split('.');
  if (parts.length != 3) return false;
  final exp = (jsonDecode(utf8.decode(base64Url.decode(parts[1]))) as Map)['exp'] as int;
  return exp * 1000 < DateTime.now().millisecondsSinceEpoch;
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
  late List<String> requests; // All of them.
  var expiredSent = 0; // Requests with a token whose time is over.
  bool? pendingSaid; // Instead of what goes with the status.
  late void Function() onErase; // "Erase my account now" is accepted.
  var onlyFirstQuestions = false; // The question right before erasing gets no answer.
  Completer<void>? holdStatus, holdRestore, holdErase;
  var restoreFails = false;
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

  /// An error notice lies over the buttons for a while.
  Future<void> noticeGone(WidgetTester tester) async {
    for (var seconds = 0; seconds < 15; seconds++) {
      await tester.pump(const Duration(seconds: 1));
    }
    await tester.pumpAndSettle();
  }

  Future<void> serve() async {
    HttpOverrides.global = null;
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      final response = request.response..persistentConnection = false;
      requests.add('${request.method} ${request.uri.path}');
      if (_expired(request)) expiredSent++;
      if (request.uri.path == '/v1/users/deletion-status') {
        final uid = _of(request);
        statusAsked.add(uid);
        final said = standing[uid];
        final wipeAt = date;
        afterStatus?.call();
        afterStatus = null;
        final held = holdStatus;
        if (held != null) await held.future;
        if (said == null || onlyFirstQuestions && request.uri.hasQuery) response.statusCode = 503;
        if (signedOff) response.statusCode = 401;
        final pending = pendingSaid ?? said == 'pending_deletion';
        response.write(jsonEncode(
            {'pending_deletion': pending, 'status': said, 'wipe_at': pending ? wipeAt.toIso8601String() : null}));
      } else if (request.uri.path == '/v1/users/delete-account') {
        expectSync(jsonDecode(await utf8.decodeStream(request)), {'erase_now': true});
        await holdErase?.future;
        onErase();
        if (standing[_asked] == _held) response.statusCode = 403;
        response.write(jsonEncode({'status': 'ok', 'message': '', 'pending_deletion': false, 'wipe_at': null}));
      } else if (request.uri.path == '/v1/users/restore-account') {
        await holdRestore?.future;
        if (standing[_asked] == _held || restoreFails) {
          response.statusCode = 409;
        } else {
          standing[_asked] = 'cancelled';
        }
        response.write(jsonEncode({'status': 'restored', 'restored': true}));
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
      pendingSaid = null;
      onErase = () => standing[_asked] = 'pending';
      statusAsked = [];
      requests = [];
      expiredSent = 0;
      onlyFirstQuestions = false;
      holdStatus = holdRestore = holdErase = null;
      restoreFails = false;
      afterStatus = null;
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

  var finished = 0, shown = 0; // How often the deletion was finished, and the app itself shown.
  late List<String> let; // How the app let the account in.
  Key? opened;
  Future<void> openApp(WidgetTester tester, {bool again = false}) async {
    if (!again) {
      finished = shown = 0;
      let = [];
      opened = UniqueKey();
    }
    await tester.pumpWidget(KeyedSubtree(
        key: opened,
        child: host(AccountDeletionGate(
          check: auth.checkAccountDeletion,
          productBuilder: (_) {
            shown++;
            return const Text('product');
          },
          onFinished: () => finished++,
          onRestored: () => let.add('restored'),
          onAdmitted: () => let.add('admitted'),
        ))));
  }

  /// The restore page inside the app that can sign out for real: its navigator, its services for recordings.
  Future<void> openRestorePage(WidgetTester tester) async {
    late SyncProvider sync;
    await drive(tester, () async {
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
      final service = WalService(phoneNow: () => DateTime.fromMillisecondsSinceEpoch((_start + 6000) * 1000));
      service.start();
      phone = phoneForDeletionTesting = service.syncs.phone;
      await phone.walReady;
      sync = SyncProvider(walService: service, startBackgroundSync: false);
    });
    auth = _SignIn(session, () => phone)..real = true;
    await tester.pumpWidget(MultiProvider(
      key: UniqueKey(),
      providers: [
        ChangeNotifierProvider<ConversationProvider>(create: (_) => _Conversation()),
        ChangeNotifierProvider<MessageProvider>(create: (_) => _Message()),
        ChangeNotifierProvider<AppProvider>(create: (_) => _App()),
        ChangeNotifierProvider<PeopleProvider>(create: (_) => _People()),
        ChangeNotifierProvider<ActionItemsProvider>(create: (_) => _ActionItems()),
        ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
        ChangeNotifierProvider<PhoneCallProvider>(create: (_) => _PhoneCall()),
        ChangeNotifierProvider<LocalRecordingsProvider>(create: (_) => _LocalRecordings()),
        ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device()),
        ChangeNotifierProvider<TaskIntegrationProvider>(create: (_) => _TaskIntegration()),
        ChangeNotifierProvider<IntegrationProvider>(create: (_) => _Integration()),
        ChangeNotifierProvider<VoiceRecorderProvider>(create: (_) => _VoiceRecorder()),
        ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
        ChangeNotifierProvider<SyncProvider>(create: (_) => sync),
        ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
      ],
      child: deletionTestHost(
        AccountDeletionGate(
          check: auth.checkAccountDeletion,
          productBuilder: (_) => const Text('product'),
          onFinished: () {},
          onRestored: () {},
        ),
        navigatorKey: globalNavigatorKey,
      ),
    ));
    await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
    await tester.pumpAndSettle();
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
        expect(let, isEmpty);
        await expectErased(tester);
      });
    }

    check('put off and no longer to be undone, answered at the app start: finished, never let in', (tester) async {
      standing[_asked] = 'pending';
      await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, null));
      await openApp(tester);
      await until(tester, () => finished > 0);
      expect((finished, shown), (1, 0));
      expect(let, isEmpty);
      await expectErased(tester);
    });

    for (final (said, outcome) in [
      ('pending', 'finished'),
      ('pending_deletion', 'finished'),
      ('cancelled', 'restored'),
      (null, 'waiting'),
    ]) {
      check('put off, Retry pressed, the server says $said: $outcome, and nothing else', (tester) async {
        final retry =
            find.descendant(of: find.byKey(const Key('deletion_status_retry')), matching: find.byType(OmiButton));
        standing[_asked] = null;
        await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
        await openApp(tester);
        await until(tester, () => retry.evaluate().isNotEmpty);
        expect((finished, shown), (0, 0));
        standing[_asked] = said;
        final before = statusAsked.length;
        await tester.tap(retry);
        await until(
            tester,
            () =>
                said == null ? statusAsked.length > before && retry.evaluate().isNotEmpty : finished + let.length > 0);
        // Whatever still comes by itself.
        for (var minutes = 0; minutes < 3; minutes++) {
          await tester.pump(putOffDeletionRepeat);
          await until(tester, () => false, tries: 40);
        }
        expect([finished, ...let], switch (outcome) { 'finished' => [1], 'restored' => [0, 'restored'], _ => [0] });
        expect(shown > 0, outcome == 'restored');
        expect(deletionPutOff, outcome == 'waiting');
        await (outcome == 'finished' ? expectErased : expectKept)(tester);
      });
    }

    check('put off, and the server holds the deletion: nothing is erased, the choice stays', (tester) async {
      standing[_asked] = _held;
      onErase = () {};
      await ask(tester);
      accept();
      await until(tester, () => cleared && statusAsked.length > 1);
      await expectKept(tester);
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      expect((finished, shown), (0, 0));
      expect(let, isEmpty);
      expect(deletionPutOff, isTrue);
      await drive(tester, coldStart);
      await expectKept(tester);

      // The server refuses both. The person hears that, and can sign out.
      await tester.tap(find.byKey(const Key('restore_my_account')));
      await until(tester, () => find.text('Something went wrong! Please try again later.').evaluate().isNotEmpty);
      expect(find.text('Something went wrong! Please try again later.'), findsOneWidget);
      await noticeGone(tester);
      await tester.tap(find.byKey(const Key('finish_deleting')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Erase my account now').last);
      await until(tester, () => find.text('Could not delete your account. Please try again.').evaluate().isNotEmpty);
      expect(find.text('Could not delete your account. Please try again.'), findsOneWidget);
      await noticeGone(tester);
      expect([finished, shown, ...let], [0, 0]);
      await expectKept(tester);
      await tester.tap(find.byKey(const Key('restore_page_sign_out')));
      await until(tester, () => find.text('Sign Out?').evaluate().isNotEmpty);
      await tester.pump(const Duration(seconds: 1));
      await tester.tap(find.text('Sign Out').last);
      await until(tester, () => session.uid == null && SharedPreferencesUtil().uid.isEmpty);
      await expectKept(tester, signedIn: null);
    });

    check('the token expired while the app slept: a new one is fetched before the last question', (tester) async {
      standing[_asked] = null;
      await ask(tester);
      accept();
      await until(tester, () => cleared);
      standing[_asked] = 'pending';
      // Between the answer that leads to the finishing page and its own question.
      afterStatus = () => SharedPreferencesUtil().authToken = _token(_asked, expired: true);
      await openApp(tester);
      await until(tester, () => finished > 0);
      expect((finished, shown), (1, 0));
      expect(expiredSent, 0);
      await expectErased(tester);
    });

    check('no last answer: the finishing page asks less and less often', (tester) async {
      await ask(tester);
      standing[_asked] = null;
      accept();
      await until(tester, () => cleared);
      standing[_asked] = 'pending';
      onlyFirstQuestions = true;
      await openApp(tester);
      await until(tester, () => find.byType(FinishPutOffDeletion).evaluate().isNotEmpty);
      statusAsked.clear();
      await until(tester, () => false, tries: 900, step: 200); // Three minutes.
      expect(statusAsked.length, inInclusiveRange(8, 32), reason: 'every four seconds it would be 180');
      expect((finished, shown), (0, 0));
      await expectKept(tester);
      onlyFirstQuestions = false;
      await until(tester, () => finished > 0, step: 200);
      expect(finished, 1);
    });

    for (final said in [_held, 'failed', 'some later status']) {
      check('$said on the restore page: it is asked again every minute, never under the finger', (tester) async {
        await ask(tester);
        standing[_asked] = said;
        accept();
        await until(tester, () => cleared);
        await openApp(tester);
        await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
        await tester.pumpAndSettle();

        // No answer leaves the page as it is.
        standing[_asked] = null;
        statusAsked.clear();
        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => statusAsked.isNotEmpty);
        await until(tester, () => false, tries: 100);
        expect(find.byType(RestoreAccount), findsOneWidget);

        // With a question open nothing is asked, and nothing changes.
        standing[_asked] = 'pending';
        await tester.tap(find.byKey(const Key('finish_deleting')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
        await tester.pumpAndSettle();
        statusAsked.clear();
        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => false, tries: 100);
        expect(statusAsked, isEmpty);
        expect(find.byType(RestoreAccount), findsOneWidget);
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();
        await expectKept(tester);

        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => finished > 0);
        expect((finished, shown), (1, 0));
        await expectErased(tester);
      });
    }

    /// The restore page for an unclear answer, with a clear one asked for and held back.
    Future<Completer<void>> openWithAnswerOnItsWay(WidgetTester tester, String said) async {
      await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
      standing[_asked] = 'failed';
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      await tester.pumpAndSettle();
      final held = holdStatus = Completer<void>();
      standing[_asked] = said;
      statusAsked.clear();
      await tester.pump(putOffDeletionRepeat);
      await until(tester, () => statusAsked.isNotEmpty);
      holdStatus = null;
      return held;
    }

    for (final redrawn in [false, true]) {
      check('an answer that comes while a question is open changes nothing${redrawn ? ', also redrawn' : ''}',
          (tester) async {
        final held = await openWithAnswerOnItsWay(tester, 'pending');
        await tester.tap(find.byKey(const Key('finish_deleting')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
        await tester.pumpAndSettle();
        if (redrawn) await openApp(tester, again: true);
        held.complete();
        await until(tester, () => false, tries: 100);
        expect(find.byType(RestoreAccount), findsOneWidget);
        expect(finished, 0);
        await expectKept(tester);
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();
        expect(finished, 0);
        await (redrawn ? openApp(tester, again: true) : tester.pump(putOffDeletionRepeat)); // It isn't lost.
        await until(tester, () => finished > 0, tries: 200);
        expect(finished, 1);
        await expectErased(tester);
      });

      check(
          'an answer that comes while the account is being restored finishes nothing${redrawn ? ', also redrawn' : ''}',
          (tester) async {
        final held = await openWithAnswerOnItsWay(tester, 'pending_deletion');
        final restoring = holdRestore = Completer<void>();
        await tester.tap(find.byKey(const Key('restore_my_account')));
        await until(tester, () => requests.last.endsWith('restore-account'));
        if (redrawn) await openApp(tester, again: true);
        held.complete();
        await until(tester, () => false, tries: 100);
        await expectKept(tester);
        restoring.complete();
        await until(tester, () => let.isNotEmpty);
        for (var minutes = 0; minutes < 2; minutes++) {
          await tester.pump(putOffDeletionRepeat);
          await until(tester, () => false, tries: 40);
        }
        expect([finished, ...let], [0, 'restored']);
        await expectKept(tester);
      });
    }

    for (final redrawn in [false, true]) {
      check(
          '"Restore my account" tapped while the deletion is being finished: only that${redrawn ? ', also redrawn' : ''}',
          (tester) async {
        await openApp(tester);
        await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
        await tester.tap(find.byKey(const Key('finish_deleting')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
        await tester.pumpAndSettle();
        final erasing = holdErase = Completer<void>();
        await tester.tap(find.text('Erase my account now').last);
        final restore = find.byKey(const Key('restore_my_account'));
        var taps = 0;
        Future<bool> tapped(bool Function() done) async {
          if (done()) return true;
          if (restore.evaluate().isNotEmpty) {
            await tester.tap(restore, warnIfMissed: false);
            taps++;
          }
          return false;
        }

        for (var i = 0; i < 400 && !await tapped(() => requests.last.endsWith('delete-account')); i++) {
          await until(tester, () => false, tries: 1);
        }
        expect(requests.last, endsWith('delete-account'));
        if (redrawn) await openApp(tester, again: true);
        final before = taps;
        for (var i = 0; i < 60; i++) {
          await tapped(() => false);
          await until(tester, () => false, tries: 1);
        }
        expect(taps - before, 60);
        await expectKept(tester); // The server has not answered yet.
        erasing.complete();
        final answered = taps;
        for (var i = 0; i < 600 && !await tapped(() => finished > 0); i++) {
          await until(tester, () => false, tries: 1);
        }
        expect(taps, greaterThan(answered));
        await until(tester, () => false, tries: 40);
        expect([finished, ...let], [1]);
        expect(requests.where((request) => request.endsWith('restore-account')), isEmpty);
        await expectErased(tester);
      });
    }

    check('the account works again while a question is open: it opens only once the question is closed',
        (tester) async {
      final held = await openWithAnswerOnItsWay(tester, 'cancelled');
      await tester.tap(find.byKey(const Key('finish_deleting')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
      await tester.pumpAndSettle();
      held.complete();
      await until(tester, () => false, tries: 100);
      expect(find.text('Cancel'), findsOneWidget);
      expect([finished, ...let], [0]);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      await tester.pump(putOffDeletionRepeat); // It isn't lost.
      await until(tester, () => let.isNotEmpty);
      expect([finished, ...let], [0, 'restored']);
      await expectKept(tester);
    });

    check('"Restore my account" tapped before the answer that is here is drawn: finishes nothing', (tester) async {
      final held = await openWithAnswerOnItsWay(tester, 'pending_deletion');
      final restoring = holdRestore = Completer<void>();
      await tester.pumpAndSettle();
      held.complete();
      for (var i = 0; i < 400 && !tester.binding.hasScheduledFrame; i++) {
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 5)));
        await tester.idle();
      }
      expect(tester.binding.hasScheduledFrame, isTrue);
      await tester.tap(find.byKey(const Key('restore_my_account')));
      await until(tester, () => requests.last.endsWith('restore-account'));
      await until(tester, () => false, tries: 100);
      await expectKept(tester);
      restoring.complete();
      await until(tester, () => let.isNotEmpty);
      await until(tester, () => false, tries: 40);
      expect([finished, ...let], [0, 'restored']);
      await expectKept(tester);
    });

    check('restoring failed: the deletion never finishes by itself, only when it is asked for again', (tester) async {
      final held = await openWithAnswerOnItsWay(tester, 'pending_deletion');
      restoreFails = true;
      await tester.tap(find.byKey(const Key('restore_my_account')));
      held.complete();
      await until(tester, () => requests.last.endsWith('restore-account'));
      await until(tester, () => false, tries: 40);
      await noticeGone(tester);
      for (var start = 0; start < 3; start++) {
        if (start == 1) await openApp(tester, again: true);
        if (start == 2) {
          await drive(tester, coldStart);
          await openApp(tester);
          await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
        }
        statusAsked.clear();
        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => statusAsked.isNotEmpty);
        await until(tester, () => false, tries: 40);
        expect(statusAsked, isNotEmpty);
        expect(find.byType(RestoreAccount), findsOneWidget);
        expect(finished, 0);
        await expectKept(tester);
      }
      await tester.tap(find.byKey(const Key('finish_deleting')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Erase my account now').last);
      await until(tester, () => finished > 0);
      expect(finished, 1);
      await expectErased(tester);
    });

    check('behind a locked screen the restore page asks nothing', (tester) async {
      await ask(tester);
      standing[_asked] = _held;
      accept();
      await until(tester, () => cleared);
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      final app = tester.binding;
      [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]
          .forEach(app.handleAppLifecycleStateChanged);
      statusAsked.clear();
      await tester.pump(putOffDeletionRepeat * 3);
      await until(tester, () => false, tries: 40);
      expect(statusAsked, isEmpty);
      [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]
          .forEach(app.handleAppLifecycleStateChanged);
      await tester.pump(putOffDeletionRepeat);
      await until(tester, () => statusAsked.isNotEmpty);
      expect(statusAsked, [_asked]);
      await expectKept(tester);
    });

    check('an unclear answer does not say that the account is back', (tester) async {
      await drive(tester, () async {
        final before = accountToDelete();
        for (final (said, back) in [('some later status', false), ('billing_failed', true), ('cancelled', true)]) {
          await SharedPreferencesUtil().saveStringList('pendingDeletionOwnerUids', [_asked]);
          standing[_asked] = said;
          final asked = accountToDelete();
          await auth.checkAccountDeletion(refresh: true);
          expectSync(accountToDelete() != asked, back, reason: said);
        }
        expectSync(accountToDelete().uid, before.uid);
      });
    });

    Future<void> signOutOnRestorePage(WidgetTester tester) async {
      standing[_asked] = _held;
      onErase = () {};
      await ask(tester);
      accept();
      await until(tester, () => cleared && statusAsked.length > 1);
      expect(deletionPutOff, isTrue);
      await openRestorePage(tester);
      requests.clear();
      session.signingOut = Completer();
      await tester.tap(find.byKey(const Key('restore_page_sign_out')));
      await until(tester, () => find.text('Sign Out?').evaluate().isNotEmpty);
      await tester.pump(const Duration(seconds: 1));
      await tester.tap(find.text('Sign Out').last);
      await until(tester, () => session.uid == null);
      expect(session.uid, isNull);
      expect(tester.widget<OmiButton>(find.byKey(const Key('restore_my_account'))).onPressed, isNull);
      // The start page that comes now is not part of this.
      await tester.pumpWidget(const SizedBox());
      session.signingOut!.complete();
      await tester.pump(const Duration(seconds: 1));
    }

    check('Sign Out on the restore page erases no recording, also after two starts and a new sign-in', (tester) async {
      await signOutOnRestorePage(tester);
      expect(phone.testWals, isEmpty, reason: 'nobody is signed in');
      await expectKept(tester, signedIn: null);
      await drive(tester, coldStart);
      await expectKept(tester, signedIn: null);
      await drive(tester, () async {
        signIn(_asked, signedIn: 2000);
        await coldStart();
      });
      await expectKept(tester);
      final kept = phone.testWals.single;
      expect((kept.fileBasename, kept.ownerUid, kept.status, kept.seconds), (name(1), _asked, WalStatus.miss, 1));
    });

    check('Sign Out on the restore page asks the server for nothing: the request to delete stays', (tester) async {
      await signOutOnRestorePage(tester);
      expect(requests.where((request) => request.endsWith('-account')), isEmpty, reason: '$requests');
      expect(standing[_asked], _held);
      // The hold ends, and the person signs in again: still the choice, and still the same request.
      standing[_asked] = 'pending_deletion';
      signIn(_asked, signedIn: 2000);
      await drive(tester, () => auth.checkAccountDeletion(refresh: true)); // As every sign-in does.
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      expect(find.byType(RestoreAccount), findsOneWidget);
      expect((finished, shown), (0, 0));
      expect(requests.where((request) => request.endsWith('-account')), isEmpty, reason: '$requests');
      await expectKept(tester);
    });

    check('erasing is not offered while nobody can say what it loses', (tester) async {
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      expect(find.byKey(const Key('restore_page_sign_out')), findsNothing, reason: 'the server clearly deletes it');
      phoneForDeletionTesting = _NoPhone();
      await tester.tap(find.byKey(const Key('finish_deleting')));
      await tester.pump();
      expect(find.text('Something went wrong! Please try again later.'), findsOneWidget);
      expect(find.byKey(const Key('finish_deleting_confirm')), findsNothing);
      phoneForDeletionTesting = phone;
      await noticeGone(tester);
      await tester.tap(find.byKey(const Key('finish_deleting')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('finish_deleting_confirm')), findsOneWidget);
      await expectKept(tester);
    });

    check('"Restore my account" while a deletion waits: restored once, never finished', (tester) async {
      await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
      date = _second;
      await openApp(tester);
      await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
      // The account is asked about before the restore, and that answer comes after it.
      final held = holdStatus = Completer<void>();
      final before = statusAsked.length;
      unawaited(auth.checkAccountDeletion(refresh: true));
      await openApp(tester, again: true);
      await until(tester, () => statusAsked.length > before);
      await tester.tap(find.byKey(const Key('restore_my_account')));
      await until(tester, () => let.isNotEmpty);
      holdStatus = null;
      held.complete();
      for (var minutes = 0; minutes < 3; minutes++) {
        await tester.pump(putOffDeletionRepeat);
        await until(tester, () => false, tries: 40);
      }
      expect(let, ['restored']);
      expect(finished, 0);
      await expectKept(tester);
    });

    for (final (pending, said) in [
      for (final said in ['cancelled', 'a new one', 'pending']) (true, said),
      for (final said in ['pending_deletion', 'a new one']) (false, said),
    ]) {
      check('to be deleted: $pending, status: "$said" is no clear word: nothing is erased, and it waits',
          (tester) async {
        pendingSaid = pending;
        standing[_asked] = said;
        await ask(tester);
        accept();
        await until(tester, () => cleared && statusAsked.length > 3);
        await expectKept(tester);
        await openApp(tester);
        await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
        expect((finished, shown), (0, 0));
        await expectKept(tester);
        expect(deletionPutOff, isTrue);
        pendingSaid = null;
        standing[_asked] = 'pending_deletion';
        await drive(tester, () => auth.checkAccountDeletion(refresh: true));
        await openApp(tester);
        await until(tester, () => finished > 0);
        expect((finished, shown), (1, 0));
        await expectErased(tester);
      });
    }

    check('put off and no longer to be undone, answered after the app has opened: finished', (tester) async {
      standing[_asked] = 'cancelled';
      await openApp(tester);
      await until(tester, () => find.text('product').evaluate().isNotEmpty);
      expect(let, ['admitted']);
      standing[_asked] = 'pending';
      await drive(tester, () async {
        await putOffDeletion(_asked, SharedPreferencesUtil().authToken, null);
        await auth.checkAccountDeletion(refresh: true);
      });
      await openApp(tester, again: true);
      await until(tester, () => finished > 0);
      expect(finished, 1);
      expect(let, ['admitted']);
      await expectErased(tester);
    });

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

    for (final (said, restarted) in [('pending_deletion', true), ('pending', false), (null, false), (null, true)]) {
      check(
          '"Restore my account", then deleted again ${restarted ? 'after a start' : 'at once'}, '
          'the server says ${said ?? 'nothing before the next start'}: finished once', (tester) async {
        await drive(tester, () => putOffDeletion(_asked, SharedPreferencesUtil().authToken, _first));
        standing[_asked] = 'failed'; // Unclear: the restore page.
        await openApp(tester);
        await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('restore_my_account')));
        await until(tester, () => let.isNotEmpty);
        expect([finished, ...let], [0, 'restored']);
        expect(requests.where((request) => request.endsWith('restore-account')), hasLength(1));
        await expectKept(tester);
        if (restarted) {
          await drive(tester, coldStart);
          await openApp(tester);
          await until(tester, () => find.text('product').evaluate().isNotEmpty);
          expect((finished, deletionPutOff), (0, false));
          await expectKept(tester);
        }

        // The same sign-in, another request.
        date = _second;
        standing[_asked] = said;
        await ask(tester);
        await drive(tester, () async => token = await tokenToDelete()); // As the page does; it can be gone by then.
        asked = accountToDelete();
        accept(_second);
        if (said == null) {
          await until(tester, () => cleared && statusAsked.length > 3);
          expect(deletionPutOff, isTrue);
          await expectKept(tester);
          await drive(tester, coldStart);
          await openApp(tester);
          await until(tester, () => find.byKey(const Key('deletion_status_retry')).evaluate().isNotEmpty);
          await expectKept(tester);
          standing[_asked] = 'pending_deletion';
          await tester.pump(putOffDeletionRepeat);
          await until(tester, () => finished > 0);
          expect([finished, ...let], [1]);
        } else {
          await until(tester, () => cleared);
        }
        await expectErased(tester);
      });
    }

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
        expect([finished, ...let], [0, if (what == 'restored') 'restored']);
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

    for (final (said, token) in [('pending', 'kept'), ('pending', 'gone'), ('cancelled', 'kept'), (null, 'kept')]) {
      check('"Erase my account now", the server says $said, the token is $token', (tester) async {
        standing[_asked] = said;
        if (token == 'gone') SharedPreferencesUtil().dropExpiredAuthToken();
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

    for (final other in [false, true]) {
      check('"Erase my account now" ${other ? 'answered while another deletion runs: the choice again' : ''}',
          (tester) async {
        if (other) onErase = () => date = _second; // Restored and deleted again in between: it can still be undone.
        await openApp(tester);
        await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
        await tester.tap(find.byKey(const Key('finish_deleting')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('finish_deleting_confirm')));
        await tester.pumpAndSettle();
        expect(find.textContaining('Not uploaded yet\nDeleting loses this audio for good.'), findsOneWidget);
        await tester.tap(find.text('Erase my account now').last);
        await until(tester, () => finished > 0);
        expect((finished, shown), (1, 0));
        if (other) {
          // The app starts again, with the account signed in.
          await openApp(tester);
          await until(tester, () => find.byType(RestoreAccount).evaluate().isNotEmpty);
          expect(find.byKey(const Key('finish_deleting')), findsOneWidget);
          await expectKept(tester);
          expect((deletionPutOff, putOffDeletionDate), (true, null));
          // Later that one can't be undone any more either.
          standing[_asked] = 'pending';
          await drive(tester, () => auth.checkAccountDeletion(refresh: true));
          await openApp(tester);
          await until(tester, () => finished > 0);
          expect((finished, shown), (1, 0));
        }
        await expectErased(tester);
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
        final stands = deletionStands(SharedPreferencesUtil().authToken, _first);
        await Future<void>.delayed(const Duration(milliseconds: 100));
        older.complete();
        await first;
        expectSync(await stands, isTrue);
      });
    });

    for (final (seconds, counts) in [(10, true), (11, false), (3 * 60 * 60, false)]) {
      check('an answer after $seconds s ${counts ? 'counts' : 'is asked for again'}', (tester) async {
        final times = [DateTime(2027), DateTime(2027).add(Duration(seconds: seconds))];
        deletionAnswerClock = () => times.length > 1 ? times.removeAt(0) : times.single;
        await drive(tester, () async {
          expectSync(await deletionStands(SharedPreferencesUtil().authToken, _first), isTrue);
        });
        expect(statusAsked, counts ? [_asked] : [_asked, _asked]);
      });
    }

    check('two sign-ins without a time are not the same one', (tester) async {
      await drive(tester, () async {
        SharedPreferencesUtil().authToken = 'opaque';
        await putOffDeletion(_asked, 'opaque', null);
        expectSync(deletionPutOff, isFalse);
      });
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
