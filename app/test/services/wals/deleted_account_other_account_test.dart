import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api/conversations.dart' show UploadFilesResult;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/auth/settle_deleted_account.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

const _deleted = 'owner-a';
const _other = 'owner-b';
const _start = 1794873600;

/// The final deletion of one account on a phone that another account uses too: the other account's recordings are
/// still listed for it and go to the server once.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late List<String> sent; // The files of every upload, over all starts.

  String name(int second) => 'audio_pendant_opus_fs320_16000_1_fs320_${_start + second}.bin';
  final frames = List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((bytes) => bytes).toList();
  Future<bool> onDisk(int second) => File('${dir.path}/${name(second)}').exists();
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

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': _deleted});
    FlutterSecureStorage.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    sent = [];
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    dir = await Directory.systemTemp.createTemp('deleted-account-other-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
  });
  tearDown(() async {
    walSqliteStoreOverride = false;
    LiveWalReceipt.syncDirectoryForTesting = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(seconds: 30);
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

  Future<LocalWalSyncImpl> launch() async {
    SyncRateLimiter.instance.clear();
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => DateTime.fromMillisecondsSinceEpoch((_start + 6000) * 1000),
      uploadGate: SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          sent.addAll(files.map((file) => file.path.split('/').last));
          return UploadFilesResult.queued('job');
        },
      ),
    );
    addTearDown(() async {
      await sync.stop();
      (await sync.indexWorkerForTesting)?.close();
    });
    sync.start();
    await sync.walReady;
    await sync.deletedAccountReceiptPurgeForTesting;
    return sync;
  }

  /// A new process with [uid] signed in: only what is on disk is left.
  Future<LocalWalSyncImpl> relaunch(LocalWalSyncImpl previous, String uid) async {
    await previous.stop();
    (await previous.indexWorkerForTesting)?.close();
    await WalFileManager.resetIndexStoreForTesting();
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = uid;
    await WalFileManager.init();
    return launch();
  }

  for (final sqlite in [false, true]) {
    group(sqlite ? 'wal_index.sqlite' : 'wals.json', () {
      Future<LocalWalSyncImpl> start(List<Map<String, Object?>> rows) async {
        for (final row in rows) {
          await File('${dir.path}/${row['file_path']}').writeAsBytes(frames);
        }
        await File('${dir.path}/wals.json').writeAsString(jsonEncode({'wals': rows}));
        walSqliteStoreOverride = sqlite;
        await WalFileManager.resetIndexStoreForTesting();
        await WalFileManager.init();
        expect(WalFileManager.sqliteIndexActive, sqlite);
        return launch();
      }

      Set<String?> listed(LocalWalSyncImpl phone) => {for (final wal in phone.testWals) wal.fileBasename};

      /// What the finished deletion of an account leaves: its name on the list, and no unfinished mark.
      Future<void> deletedEarlier(String uid) async {
        final signedIn = SharedPreferencesUtil().uid;
        SharedPreferencesUtil().uid = '';
        await saveDeletedAccountUids([...await readDeletedAccountUids(), uid]);
        SharedPreferencesUtil().uid = signedIn;
      }

      /// Three starts of the other account. Its recordings are there for it each time and go out once in all.
      Future<LocalWalSyncImpl> otherAccountKeeps(LocalWalSyncImpl phone, List<int> seconds) async {
        for (var starts = 0; starts < 3; starts++) {
          phone = await relaunch(phone, _other);
          expect(listed(phone), {for (final second in seconds) name(second)}, reason: 'start $starts');
          expect([for (final wal in phone.testWals) wal.ownerUid], everyElement(_other));
          for (final second in seconds) {
            expect(await onDisk(second), isTrue, reason: 'start $starts');
          }
          await phone.syncAll();
          expect(sent, unorderedEquals([for (final second in seconds) name(second)]), reason: 'start $starts');
        }
        return phone;
      }

      test('the final deletion erases one account and the other finds and sends its own once', () async {
        await deletedEarlier(_deleted);
        var phone = await start([row(1, _deleted), row(2, _other), row(3, _deleted), row(4, _other)]);
        expect(listed(phone), {name(1), name(3)}, reason: 'the deleted account is signed in again');

        await settleDeletedAccount(_deleted, AccountStanding.deleting, phone: phone);

        expect([await onDisk(1), await onDisk(2), await onDisk(3), await onDisk(4)], [false, true, false, true]);
        expect(listed(phone), isEmpty);
        phone = await otherAccountKeeps(phone, [2, 4]);
        expect(await readDeletedAccountUids(), [_deleted]);
        phone = await relaunch(phone, _deleted);
        expect(listed(phone), isEmpty, reason: 'nothing of either account comes back for the deleted one');
        await phone.syncAll();
        expect(sent, hasLength(2));
      });

      test('a deletion that was cut off is finished at a start of the other account, which keeps its own', () async {
        await saveDeletedAccountUids([_deleted]); // Marked as unfinished: the app was closed right after.
        SharedPreferencesUtil().uid = _other;
        final phone = await start([row(1, _deleted), row(2, _other)]);

        expect([await onDisk(1), await onDisk(2)], [false, true]);
        await otherAccountKeeps(phone, [2]);
      });

      test('marks left from both accounts erase only the one that is not signed in', () async {
        await deletedEarlier(_other);
        await saveDeletedAccountUids([...await readDeletedAccountUids(), _deleted]);
        SharedPreferencesUtil().uid = _other;
        var phone = await start([row(1, _deleted), row(2, _other)]);
        expect(await readDeletedAccountUids(), [_other, _deleted]);
        expect([await onDisk(1), await onDisk(2)], [false, true]);

        phone = await relaunch(phone, _other); // Before the server has said anything.
        expect(listed(phone), {name(2)});
        await settleDeletedAccount(_other, AccountStanding.active, phone: phone);
        expect(await readDeletedAccountUids(), [_deleted]);
        await otherAccountKeeps(phone, [2]);
      });

      test('restored with an old mark left, both accounts send their own once', () async {
        await deletedEarlier(_deleted);
        var phone = await start([row(1, _deleted), row(2, _other)]);
        await settleDeletedAccount(_deleted, AccountStanding.active, phone: phone);
        await phone.syncAll();
        expect(sent, [name(1)]);
        sent.clear();

        phone = await otherAccountKeeps(phone, [2]);

        phone = await relaunch(phone, _deleted);
        expect(listed(phone), {name(1)});
        await phone.syncAll();
        expect(sent, [name(2)], reason: 'the restored account sent its own before');
      });
    });
  }
}
