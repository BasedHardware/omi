import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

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
  var cleared = 0;
  @override
  Future<bool> clearUserData({bool accountDeleted = false}) async => ++cleared > 0;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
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
        final uid = accountToDelete();
        if (gone) await tester.pumpWidget(const SizedBox());
        await tester.runAsync(() async {
          expect(uid, _asked);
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
          await clearFinishedDeletion(screen, uid, phone: phone);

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
  }
}
