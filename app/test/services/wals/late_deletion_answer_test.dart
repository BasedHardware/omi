import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/auth/settle_deleted_account.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import '../../widgets/deletion_safety_test.dart' show deletionTestHost;

const _start = 1794873600;
const _asked = 'owner'; // Asked for its deletion.
const _next = 'next'; // Signs in before the clean-up is through.

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _Session implements AuthTokenGateway {
  String? uid = _asked;
  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async => uid = null;
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  _Capture([this.retiring]);
  final Future<void> Function()? retiring;
  var cleared = 0;
  @override
  Future<bool> clearUserData({bool accountDeleted = false, String? ownerUid}) async {
    cleared++;
    await retiring?.call();
    return true;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Runs [listed] while the list of deleted accounts is being written.
class _Store extends InMemorySharedPreferencesStore {
  _Store(super.data, this.listed) : super.withData();
  Future<void> Function()? listed;
  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    final saved = await super.setValue(valueType, key, value);
    final run = key == 'flutter.$deletedAccountUidsKey' ? listed : null;
    if (run != null) {
      listed = null;
      await run();
    }
    return saved;
  }
}

/// The part of the provider clean-up that touches recordings.
class _SignedIn extends AuthenticationProvider {
  _SignedIn(this.phone, this.retired) : super(initializeListeners: false);
  final LocalWalSyncImpl phone;
  final void Function()? retired;
  @override
  Future<void> retireUserState(BuildContext context, {Future<bool>? captureRetirement}) async {
    phone.clearUserData(ownerUid: _asked);
    retired?.call();
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late _Session session;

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

  Future<LocalWalSyncImpl> launch() async {
    final phone = LocalWalSyncImpl(_Listener(), now: () => DateTime.fromMillisecondsSinceEpoch((_start + 6000) * 1000));
    addTearDown(() async {
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
    });
    phone.start();
    await phone.walReady;
    return phone;
  }

  void signInNext() {
    session.uid = SharedPreferencesUtil().uid = _next;
    AuthService.instance.markAuthenticatedUser(_next);
    SharedPreferencesUtil().email = 'next@sample.org';
  }

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues({});
    SharedPreferences.setMockInitialValues({'uid': _asked});
    await SharedPreferencesUtil.init();
    session = _Session();
    AuthService.installLocalHarnessTokenGateway(session);
    AuthService.instance.markAuthenticatedUser(_asked);
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    dir = await Directory.systemTemp.createTemp('late-answer-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
  });
  tearDown(() async {
    walSqliteStoreOverride = false;
    LiveWalReceipt.syncDirectoryForTesting = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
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

  for (final sqlite in [false, true]) {
    for (final (late, gone, next) in [
      (true, false, _next),
      (false, false, _next),
      (true, true, _next),
      (true, true, null),
    ]) {
      testWidgets(
          '${sqlite ? 'wal_index.sqlite' : 'wals.json'}: ${next == null ? 'nobody signed in' : 'an account that signs in'} '
          '${late ? 'before the answer' : 'during the clean-up'}${gone ? ', the page is gone' : ''}: '
          'only the deleted recordings go', (tester) async {
        late LocalWalSyncImpl phone;
        late BuildContext screen;
        final capture = _Capture();
        await tester.runAsync(() async {
          for (final second in [0, 1]) {
            await File('${dir.path}/${name(second)}').writeAsBytes([
              for (var i = 0; i < 50; i++) ...const [1, 0, 0, 0, 7],
            ]);
          }
          await File('${dir.path}/wals.json').writeAsString(
            jsonEncode({
              'wals': [row(0, _next), row(1, _asked)],
            }),
          );
          walSqliteStoreOverride = sqlite;
          await WalFileManager.resetIndexStoreForTesting();
          await WalFileManager.init();
          phone = await launch();
        });
        await tester.pumpWidget(
          MultiProvider(
            providers: [
              ChangeNotifierProvider<CaptureProvider>.value(value: capture),
              ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _SignedIn(phone, late ? null : signInNext)),
            ],
            child: Builder(
              builder: (context) {
                screen = context;
                return const SizedBox();
              },
            ),
          ),
        );
        final asked = accountToDelete();
        if (gone) await tester.pumpWidget(const SizedBox());
        await tester.runAsync(() async {
          if (late) {
            phone.clearUserData(ownerUid: _asked);
            if (next == null) {
              session.uid = null;
              SharedPreferencesUtil().uid = '';
            } else {
              signInNext();
            }
            await phone.rehydrateForCurrentUser();
          }
          await clearFinishedDeletion(screen, asked, confirmed: true, phone: phone);

          final prefs = SharedPreferencesUtil();
          expect([session.uid, prefs.uid, prefs.email], [next, next ?? '', next == null ? '' : 'next@sample.org']);
          expect(capture.cleared, late ? 0 : 1, reason: 'the capture of the account that is signed in goes on');
          expect(await readDeletedAccountUids(), [_asked]);
          Future<List<bool>> onDisk() async => [
                for (final second in [0, 1]) await File('${dir.path}/${name(second)}').exists(),
              ];
          expect(await onDisk(), [true, false]);

          // The next start, with only what is on disk.
          await phone.stop();
          (await phone.indexWorkerForTesting)?.close();
          await WalFileManager.resetIndexStoreForTesting();
          await SharedPreferencesUtil.init();
          await WalFileManager.init();
          phone = await launch();
          if (next != null) expect(phone.testWals.map((wal) => wal.fileBasename), [name(0)]);
          expect(await onDisk(), [true, false]);
        });
      });
    }

    testWidgets(
        '${sqlite ? 'wal_index.sqlite' : 'wals.json'}: the account signs in again during the clean-up: '
        'what it records then is kept', (tester) async {
      late LocalWalSyncImpl phone;
      late BuildContext screen;
      Future<void> audio(int second) => File('${dir.path}/${name(second)}').writeAsBytes([
            for (var i = 0; i < 50; i++) ...const [1, 0, 0, 0, 7],
          ]);
      await tester.runAsync(() async {
        await audio(1);
        await File('${dir.path}/wals.json').writeAsString(
          jsonEncode({
            'wals': [row(1, _asked)],
          }),
        );
        walSqliteStoreOverride = sqlite;
        await WalFileManager.resetIndexStoreForTesting();
        await WalFileManager.init();
        phone = await launch();
      });
      void signInAgain() {
        session.uid = SharedPreferencesUtil().uid = _asked;
        AuthService.instance.markAuthenticatedUser(_asked);
        SharedPreferencesUtil().email = 'back@sample.org';
      }

      await tester.pumpWidget(
        MultiProvider(
          providers: [
            ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
            ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _SignedIn(phone, signInAgain)),
          ],
          child: Builder(
            builder: (context) {
              screen = context;
              return const SizedBox();
            },
          ),
        ),
      );
      await tester.runAsync(() async {
        await clearFinishedDeletion(screen, accountToDelete(), confirmed: true, phone: phone);

        final prefs = await SharedPreferences.getInstance();
        expect([session.uid, prefs.getString('uid'), prefs.getString('email')], [_asked, _asked, 'back@sample.org']);
        expect(prefs.getString('unfinishedAccountDeletionUid'), isNull);
        expect(await File('${dir.path}/${name(1)}').exists(), isFalse);

        await audio(200);
        await phone.addExternalWal(Wal.fromJson(row(200, _asked)), admittedGeneration: phone.sessionGeneration);
        for (var start = 0; start < 2; start++) {
          await phone.stop();
          (await phone.indexWorkerForTesting)?.close();
          await WalFileManager.resetIndexStoreForTesting();
          await SharedPreferencesUtil.init();
          await WalFileManager.init();
          phone = await launch();
          expect(await File('${dir.path}/${name(200)}').length(), 250);
          expect(phone.testWals.map((wal) => wal.fileBasename), [name(200)]);
        }
      });
    });

    final store = sqlite ? 'wal_index.sqlite' : 'wals.json';
    Future<void> write(int second) => File('${dir.path}/${name(second)}').writeAsBytes([
          for (var i = 0; i < 50; i++) ...const [1, 0, 0, 0, 7],
        ]);
    Future<LocalWalSyncImpl> firstLaunch() async {
      await write(1);
      await File('${dir.path}/wals.json').writeAsString(
        jsonEncode({
          'wals': [row(1, _asked)],
        }),
      );
      walSqliteStoreOverride = sqlite;
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
      return launch();
    }

    Future<LocalWalSyncImpl> coldStart(LocalWalSyncImpl phone) async {
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
      await WalFileManager.resetIndexStoreForTesting();
      await SharedPreferencesUtil.init();
      await WalFileManager.init();
      return launch();
    }

    Widget host(LocalWalSyncImpl phone, Widget child, {Future<void> Function()? retiring}) => MultiProvider(
          providers: [
            ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture(retiring)),
            ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _SignedIn(phone, null)),
          ],
          child: child,
        );
    void signInAgain() {
      session.uid = SharedPreferencesUtil().uid = _asked;
      AuthService.instance.markAuthenticatedUser(_asked);
      SharedPreferencesUtil().email = 'back@sample.org';
    }

    testWidgets('$store: a restore answered in a later sign-in does not stop the deletion asked for there',
        (tester) async {
      OmiColors.active = OmiColors.forBrightness(Brightness.light);
      late LocalWalSyncImpl phone;
      await tester.runAsync(() async => phone = await firstLaunch());
      final restored = Completer<ApiResult<bool>>();
      await tester.pumpWidget(host(
        phone,
        deletionTestHost(RestoreAccount(
          status: const AccountDeletionStatus(pendingDeletion: true),
          restore: () => restored.future,
          onRestored: () {},
          onFinished: () {},
        )),
      ));
      await tester.tap(find.byKey(const Key('restore_my_account')));
      await tester.pump();
      signInAgain();
      final asked = accountToDelete();
      restored.complete(const ApiSuccess(true));
      await tester.pumpAndSettle();
      final page = tester.element(find.byType(RestoreAccount));

      await tester.runAsync(() async {
        await clearFinishedDeletion(page, asked, confirmed: true, phone: phone);

        final prefs = await SharedPreferences.getInstance();
        expect([session.uid, prefs.getString('uid'), prefs.getString('email')], [null, null, null]);
        for (var start = 0; start < 2; start++) {
          expect(await readDeletedAccountUids(), [_asked]);
          expect(await File('${dir.path}/${name(1)}').exists(), isFalse);
          phone = await coldStart(phone);
        }
        expect(phone.testWals, isEmpty);
      });
    });

    for (final (cutOff, killed) in [(false, false), (false, true), (true, false), (true, true)]) {
      testWidgets(
          '$store: restored${killed ? ', closed before the app used the answer' : ''}, then offline: what is recorded '
          'next is kept${cutOff ? ', also when the deletion had been cut off' : ''}', (tester) async {
        OmiColors.active = OmiColors.forBrightness(Brightness.light);
        late LocalWalSyncImpl phone;
        await tester.runAsync(() async {
          await saveDeletedAccountUids([_asked]);
          if (!cutOff) await endUnfinishedDeletion(_asked);
          phone = await firstLaunch();
        });
        final restored = Completer<ApiResult<bool>>();
        var left = false;
        await tester.pumpWidget(deletionTestHost(RestoreAccount(
          status: const AccountDeletionStatus(pendingDeletion: true),
          restore: () => restored.future,
          onRestored: () => left = true,
          onFinished: () {},
          phone: phone,
        )));
        await tester.tap(find.byKey(const Key('restore_my_account')));
        await tester.pump();
        if (!killed) restored.complete(const ApiSuccess(true));
        // The page runs on the clock of the test, its files do not.
        for (var i = 0; i < 200 && !killed && !left; i++) {
          await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 10)));
          await tester.pump(const Duration(milliseconds: 10));
        }
        await tester.runAsync(() async {
          if (killed) phone = await coldStart(phone);
          await phone.onAudioCodecChanged(BleAudioCodec.opusFS320);
          phone.setDeviceInfo('pendant', 'Omi DevKit');
          phone.setActiveRecordingSessionId('after-restore');
          for (var i = 0; i < 100; i++) {
            phone.onFrameCaptured(WalFrame(payload: const [7], syncKey: FrameSyncKey([i, 0, 0])),
                captureRoot: 'after-restore');
          }
          await phone.finalizeCurrentSession();

          final recorded = phone.testWals.singleWhere((wal) => wal.recordingSessionId == 'after-restore').fileBasename;
          for (var start = 0; start < 3; start++) {
            if (start > 0) phone = await coldStart(phone);
            expect(await File('${dir.path}/$recorded').length(), 500);
            expect(phone.testWals.map((wal) => wal.fileBasename), contains(recorded));
          }
          expect([
            left,
            await readDeletedAccountUids()
          ], [
            !killed,
            killed ? [_asked] : isEmpty
          ]);
        });
      });
    }

    for (final during in ['the list is read', 'the capture ends', 'the paired devices are forgotten']) {
      testWidgets('$store: the account signs in again while $during: it keeps its settings and what it records',
          (tester) async {
        final listed = during != 'the list is read';
        final erased = during == 'the paired devices are forgotten';
        late LocalWalSyncImpl phone;
        late BuildContext screen;
        Future<void> signInAndRecord({bool back = false}) async {
          if (!back) signInAgain();
          await phone.rehydrateForCurrentUser();
          await write(200);
          await phone.addExternalWal(Wal.fromJson(row(200, _asked)), admittedGeneration: phone.sessionGeneration);
        }

        /// Listed already, so the server's answer to the new sign-in has to end that during the clean-up.
        Future<void> signInAndSettle() async {
          while ((await readDeletedAccountUids()).isEmpty) {
            await Future<void>.delayed(const Duration(milliseconds: 1));
          }
          signInAgain();
          await settleDeletedAccount(_asked, AccountStanding.active, phone: phone);
          await signInAndRecord(back: true);
        }

        var forgotten = 0;
        final accessories = AccessorySetup.instance;
        addTearDown(() => AccessorySetup.instance = accessories);
        AccessorySetup.instance = AccessorySetup(
          isIOS: true,
          debugLog: (_) {},
          invoke: (method, [_]) async {
            forgotten++;
            expect(session.uid, isNull);
            await signInAndSettle();
            return null;
          },
        );
        await tester.runAsync(() async => phone = await firstLaunch());
        await tester.pumpWidget(host(
          phone,
          retiring: during == 'the capture ends' ? signInAndSettle : null,
          Builder(builder: (context) {
            screen = context;
            return const SizedBox();
          }),
        ));
        await tester.runAsync(() async {
          final cleanUp = clearFinishedDeletion(screen, accountToDelete(), confirmed: true, phone: phone);
          if (!listed) await signInAndRecord();
          await cleanUp;
          expect(forgotten, erased ? 1 : 0);

          for (var start = 0; start < 3; start++) {
            if (start > 0) phone = await coldStart(phone);
            final prefs = await SharedPreferences.getInstance();
            expect(
                [session.uid, prefs.getString('uid'), prefs.getString('email')], [_asked, _asked, 'back@sample.org']);
            expect(await readDeletedAccountUids(), isEmpty);
            expect(prefs.getString('unfinishedAccountDeletionUid'), isNull);
            expect(await File('${dir.path}/${name(200)}').length(), 250);
            expect(await File('${dir.path}/${name(1)}').exists(), !erased);
            expect(phone.testWals.map((wal) => wal.fileBasename), unorderedEquals([if (!erased) name(1), name(200)]));
          }
        });
      });
    }

    testWidgets('$store: the page is closed and the account signs in again while it is listed: nothing is erased',
        (tester) async {
      late LocalWalSyncImpl phone;
      late BuildContext screen;
      await tester.runAsync(() async => phone = await firstLaunch());
      await tester.pumpWidget(host(
        phone,
        Builder(builder: (context) {
          screen = context;
          return const SizedBox();
        }),
      ));
      final asked = accountToDelete();
      await tester.pumpWidget(const SizedBox());
      await tester.runAsync(() async {
        phone.clearUserData(ownerUid: _asked);
        session.uid = null;
        SharedPreferencesUtil().uid = '';
        final kept = SharedPreferencesStorePlatform.instance;
        final back = _Store(await kept.getAll(), () async {
          signInAgain();
          await phone.rehydrateForCurrentUser();
          await write(200);
          await phone.addExternalWal(Wal.fromJson(row(200, _asked)), admittedGeneration: phone.sessionGeneration);
        });
        SharedPreferencesStorePlatform.instance = back;
        addTearDown(() => SharedPreferencesStorePlatform.instance = kept);
        await clearFinishedDeletion(screen, asked, confirmed: true, phone: phone);
        expect(back.listed, isNull);

        for (var start = 0; start < 3; start++) {
          if (start > 0) phone = await coldStart(phone);
          expect([session.uid, SharedPreferencesUtil().uid], [_asked, _asked]);
          for (final second in [1, 200]) {
            expect(await File('${dir.path}/${name(second)}').length(), 250);
          }
          expect(phone.testWals.map((wal) => wal.fileBasename), unorderedEquals([name(1), name(200)]));
        }
        // The server's answer to the new sign-in ends the list.
        await settleDeletedAccount(_asked, AccountStanding.active, phone: phone);
        expect(await readDeletedAccountUids(), isEmpty);
      });
    });

    for (final (gone, left) in [(false, false), (true, false), (false, true), (true, true)]) {
      testWidgets(
          '${sqlite ? 'wal_index.sqlite' : 'wals.json'}: the account signed in again before the answer'
          '${left ? ' and signed out again' : ''}${gone ? ', the page is gone' : ''}: nothing is erased',
          (tester) async {
        late LocalWalSyncImpl phone;
        late BuildContext screen;
        final capture = _Capture();
        Future<void> audio(int second) => File('${dir.path}/${name(second)}').writeAsBytes([
              for (var i = 0; i < 50; i++) ...const [1, 0, 0, 0, 7],
            ]);
        await tester.runAsync(() async {
          await audio(1);
          await File('${dir.path}/wals.json').writeAsString(
            jsonEncode({
              'wals': [row(1, _asked)],
            }),
          );
          walSqliteStoreOverride = sqlite;
          await WalFileManager.resetIndexStoreForTesting();
          await WalFileManager.init();
          phone = await launch();
        });
        await tester.pumpWidget(
          MultiProvider(
            providers: [
              ChangeNotifierProvider<CaptureProvider>.value(value: capture),
              ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _SignedIn(phone, null)),
            ],
            child: Builder(
              builder: (context) {
                screen = context;
                return const SizedBox();
              },
            ),
          ),
        );
        void signOut() {
          phone.clearUserData(ownerUid: _asked);
          session.uid = null;
          SharedPreferencesUtil().uid = '';
        }

        void signIn() {
          session.uid = SharedPreferencesUtil().uid = _asked;
          AuthService.instance.markAuthenticatedUser(_asked);
        }

        final asked = accountToDelete();
        if (gone) await tester.pumpWidget(const SizedBox());
        await tester.runAsync(() async {
          signOut();
          signIn();
          await phone.rehydrateForCurrentUser();
          await audio(200);
          await phone.addExternalWal(Wal.fromJson(row(200, _asked)), admittedGeneration: phone.sessionGeneration);
          if (left) signOut();
          await clearFinishedDeletion(screen, asked, confirmed: true, phone: phone);

          final prefs = await SharedPreferences.getInstance();
          expect([session.uid, prefs.getString('uid')], left ? [null, ''] : [_asked, _asked]);
          expect(capture.cleared, 0);
          expect(await readDeletedAccountUids(), isEmpty);
          expect(prefs.getString('unfinishedAccountDeletionUid'), isNull);

          for (var start = 0; start < 2; start++) {
            await phone.stop();
            (await phone.indexWorkerForTesting)?.close();
            await WalFileManager.resetIndexStoreForTesting();
            await SharedPreferencesUtil.init();
            if (start == 1 && left) signIn();
            await WalFileManager.init();
            phone = await launch();
            for (final second in [1, 200]) {
              expect(await File('${dir.path}/${name(second)}').length(), 250);
            }
          }
          expect(phone.testWals.map((wal) => wal.fileBasename), unorderedEquals([name(1), name(200)]));
        });
      });
    }
  }
}
