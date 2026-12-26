@Timeout(Duration(minutes: 3))
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../support/custody_test_helpers.dart';

/// Rows as earlier versions stored them, read by this one after an update.
void main() {
  late Directory dir;
  late int start;
  var online = false;
  final sent = <String>[];

  String name(int second) => 'audio_pendant_opus_fs320_16000_1_fs320_${start + second}.bin';
  Map<String, Object?> row(int second, [Map<String, Object?> more = const {}]) => {
        'file_path': name(second),
        'timer_start': start + second,
        'codec': 'opus_fs320',
        'storage': 'disk',
        'status': 'miss',
        'owner_uid': 'owner',
        'device': 'pendant',
        'seconds': 1,
        'total_frames': 50,
        ...more,
      };

  /// What 1.0.621 stored for a recording its recovery took in, field by field; [held] when the phone had local-only
  /// recordings before.
  Map<String, Object?> recoveredBy621(int second, {bool held = false}) => {
        'timer_start': start + second,
        'codec': 'opus_fs320',
        'channel': 1,
        'sample_rate': 16000,
        'status': 'miss',
        'storage': 'disk',
        'on_device_only': false,
        'hold_for_user': held,
        'recovered_orphan': true,
        'on_device_conversation': null,
        'file_path': name(second),
        'seconds': 1,
        'device': 'pendant',
        'device_model': null,
        'storage_offset': 0,
        'storage_total_bytes': 250,
        'file_num': 1,
        'total_frames': 50,
        'frame_size': 320,
        'synced_frame_offset': 0,
        'original_storage': null,
        'conversation_id': null,
        'recording_session_id': null,
        'owner_uid': 'owner',
        'geolocation': null,
        'retry_count': 0,
        'last_retry_at': 0,
        'job_id': null,
        'uploaded_at': 0,
        'job_pending_confirmed_at': 0,
        'synced_at': 0,
        'upload_rejection_status_code': 400,
        'upload_rejected_at': 0,
        'upload_refusal_last_attempt_at': 0,
      };

  Future<void> seed(List<Map<String, Object?>> rows, bool sqlite) async {
    final frames = List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((bytes) => bytes).toList();
    for (final row in rows) {
      await File('${dir.path}/${row['file_path']}').writeAsBytes(frames);
    }
    await File('${dir.path}/wals.json').writeAsString(jsonEncode({'wals': rows}));
    walSqliteStoreOverride = sqlite;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
  }

  /// A new process with the app in the foreground.
  Future<LocalWalSyncImpl> launch([LocalWalSyncImpl? previous]) async {
    if (previous != null) {
      await previous.stop();
      (await previous.indexWorkerForTesting)?.close();
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
    }
    SyncRateLimiter.instance.clear();
    final phone = LocalWalSyncImpl(
      CustodyListener(),
      freeDiskBytes: () async => 4 * 1024 * 1024 * 1024,
      orphanForeground: () => false,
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
            if (!online) throw const SocketException('offline');
            sent.addAll(files.map((file) => file.path.split('/').last));
            return UploadFilesResult.queued('job');
          }),
    );
    addTearDown(() async {
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
    });
    phone.start();
    await phone.walReady;
    return phone;
  }

  Future<void> syncAll(LocalWalSyncImpl phone) async {
    try {
      await phone.syncAll();
    } catch (_) {
      expect(online, isFalse, reason: 'a failed upload while the phone is online');
    }
  }

  setUp(() async {
    dir = await custodyDirectory();
    start = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 86400;
    online = false;
    sent.clear();
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    WidgetsBinding.instance.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  });
  tearDown(() async {
    walSqliteStoreOverride = false;
    LiveWalReceipt.syncDirectoryForTesting = null;
    await WalFileManager.resetIndexStoreForTesting();
    await dir.delete(recursive: true);
  });

  for (final sqlite in [false, true]) {
    final store = sqlite ? 'wal_index.sqlite' : 'wals.json';

    test('$store: after the update from 1.0.621 recovered recordings wait on the phone and late uploads go on',
        () async {
      const recovered = {'recovered_orphan': true};
      await seed([
        recoveredBy621(0),
        row(1000, {...recovered, 'status': 'uploadRejected'}),
        recoveredBy621(2000, held: true),
        row(3000, {...recovered, 'status': 'uploaded', 'uploaded_at': start + 4000, 'job_id': 'job'}),
        row(10000), // Recorded without network.
        row(11000, {'owner_uid': null}), // From before rows had an account.
        row(12000, {'retry_count': 2}), // Already tried.
      ], sqlite);
      final waiting = [name(0), name(1000), name(2000)], late = {name(10000), name(11000), name(12000)};

      var phone = await launch();
      expect(phone.testWals.map((wal) => wal.fileBasename).toSet(), {...late, name(3000)});
      await syncAll(phone);
      expect(sent, isEmpty);

      online = true;
      phone = await launch(phone);
      await syncAll(phone);
      expect(sent.toSet(), late);

      final kept = {for (final wal in await WalFileManager.loadIndexedWals()) wal.fileBasename: wal};
      for (final file in waiting) {
        expect(await File('${dir.path}/$file').exists(), isTrue, reason: file);
        expect(kept[file]!.ownerUnproven, isTrue, reason: file);
      }
    });

    test('$store: a recovered recording is sent once its owner is proven', () async {
      await seed([
        row(0, {'recovered_orphan': true, 'owner_proven': true})
      ], sqlite);
      online = true;
      final phone = await launch();
      await syncAll(phone);
      expect(sent, [name(0)]);
      expect((await WalFileManager.loadIndexedWals()).single.ownerProven, isTrue);
    });
  }
}
