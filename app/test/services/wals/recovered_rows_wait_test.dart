@Timeout(Duration(minutes: 3))
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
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

  Set<String> files(List<Wal> rows) => rows.map((wal) => wal.fileBasename).toSet();

  /// A new process with the app in the foreground.
  Future<LocalWalSyncImpl> launch([LocalWalSyncImpl? previous, Future<void> Function(List<Wal>)? persist]) async {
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
      persistWals: persist,
      jobStatusFetcher: (id) async =>
          SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'failed', error: 'temporary')),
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
    // The start also scans for recordings and then sorts all rows. No test may mistake that for its own result.
    await phone.intakeNativeRecordings();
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
    // The stopped ledger can still finish a write while the folder goes.
    for (var tries = 0;; tries++) {
      try {
        await dir.delete(recursive: true);
        break;
      } on FileSystemException {
        if (tries == 40) rethrow;
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
    }
  });

  test('only the server confirming the upload or a proven owner ends the wait', () {
    for (final status in WalStatus.values) {
      for (final stamps in [0, 1]) {
        for (final (recovered, proven) in [(true, false), (true, true), (false, false)]) {
          final wal = Wal.fromJson(row(0, {
            'status': status.name,
            'uploaded_at': stamps,
            'synced_at': stamps,
            'recovered_orphan': recovered,
            'owner_proven': proven,
          }));
          expect(wal.ownerUnproven, recovered && !proven && status != WalStatus.synced, reason: '$status $stamps');
        }
      }
    }
  });

  test('a changed proof is a changed row', () {
    Wal recovered(bool proven) => Wal.fromJson(row(0, {'recovered_orphan': true, 'owner_proven': proven}));
    expect(recovered(true).persistentFingerprint, isNot(recovered(false).persistentFingerprint));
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
      final waiting = [name(0), name(1000), name(2000), name(3000)], late = {name(10000), name(11000), name(12000)};

      var phone = await launch();
      expect(phone.testWals.map((wal) => wal.fileBasename).toSet(), late);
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

    test('$store: an earlier upload proves no owner', () async {
      final tried = [
        {'status': 'miss', 'uploaded_at': start + 99},
        {'status': 'miss', 'synced_at': start + 99},
        {'status': 'uploadRejected', 'uploaded_at': start + 99},
        {'status': 'uploadRejected', 'synced_at': start + 99},
        {'status': 'uploaded'},
        {'status': 'uploaded', 'uploaded_at': start + 99, 'job_id': 'job'},
      ];
      await seed([
        for (final (i, state) in tried.indexed) ...[
          row(i * 1000, {'recovered_orphan': true, ...state}),
          row(i * 1000 + 100000, state),
        ],
        row(200000, {'recovered_orphan': true, 'status': 'synced', 'synced_at': start + 99}),
      ], sqlite);
      final waiting = {for (var i = 0; i < tried.length; i++) name(i * 1000)};

      online = true;
      LocalWalSyncImpl? phone;
      for (var i = 0; i < 2; i++) {
        phone = await launch(phone);
        expect(files(phone.testForeignWals), waiting);
        expect(files(phone.testWals), contains(name(200000)), reason: 'the server has confirmed this one');
        await phone.reconcileUploadedWals();
        await syncAll(phone);
      }
      expect(sent.toSet().intersection(waiting), isEmpty);
      expect(sent, containsAll([name(100000), name(101000), name(104000)]),
          reason: 'the same rows of an own recording');
      for (final file in waiting) {
        expect(await File('${dir.path}/$file').exists(), isTrue, reason: file);
      }
    });

    test('$store: a job that fails while the app runs parks the recording at once', () async {
      await seed([
        row(0, {'recovered_orphan': true, 'status': 'uploaded', 'uploaded_at': start + 99, 'job_id': 'job'}),
        row(1000),
      ], sqlite);
      var phone = await launch();
      final wal = phone.testForeignWals.single;
      phone.testWals = [...phone.testWals, wal];
      phone.testForeignWals.clear();
      final revision = phone.heldRevision.value;

      await phone.reconcileUploadedWals();
      expect(wal.status, WalStatus.miss);
      expect(phone.testForeignWals, [wal]);
      expect(files(phone.testWals), {name(1000)});
      expect(phone.heldRevision.value, greaterThan(revision), reason: 'an open list drops it');

      online = true;
      phone = await launch(phone);
      await syncAll(phone);
      expect(sent, [name(1000)]);
    });

    const confirmed = {'recovered_orphan': true, 'status': 'synced', 'conversation_id': 'conversation'};
    test('$store: a confirmed recording waits again when its transcript has to be repaired', () async {
      await seed([row(0, confirmed)], sqlite);
      final phone = await launch();
      final wal = phone.testWals.single;
      await phone.confirmSessionTranscription(start, 'conversation');
      expect(wal.status, WalStatus.miss);
      expect(phone.testForeignWals, [wal]);
      expect(phone.testWals, isEmpty);
    });

    test('$store: a confirmed recording waits again when the phone cannot write its transcript down', () async {
      await seed([row(0, confirmed)], sqlite);
      var full = false;
      final phone = await launch(null, (rows) async {
        if (full) throw const FileSystemException('disk full');
        await WalFileManager.saveWals(rows);
      });
      final wal = phone.testWals.single;
      full = true;
      await expectLater(
          phone.confirmSessionTranscription(start, 'conversation', transcriptSpans: [(start - 1, start + 2)]),
          throwsA(isA<FileSystemException>()));
      full = false;
      expect(wal.status, WalStatus.miss);
      expect(phone.testForeignWals, [wal]);
      expect(phone.testWals, isEmpty);
    });

    test('$store: the upload itself refuses a recording without a proven owner', () async {
      await seed([
        row(0, {'recovered_orphan': true})
      ], sqlite);
      final phone = await launch();
      final wal = phone.testForeignWals.single;
      online = true;
      for (final send in [phone.syncAll, () => phone.syncWal(wal: wal)]) {
        phone.testForeignWals.clear();
        phone.testWals = [wal];
        try {
          await send();
        } catch (_) {}
        expect(sent, isEmpty);
        expect(await File('${dir.path}/${name(0)}').exists(), isTrue);
      }
    });

    test('$store: a second row for the same file does not send it', () async {
      await seed([
        row(0, {'recovered_orphan': true}),
        row(500, {'file_path': name(0)}),
        row(1000),
      ], sqlite);
      online = true;
      final phone = await launch();
      for (final wal in [...phone.testWals]) {
        try {
          await phone.syncWal(wal: wal);
        } catch (_) {}
      }
      await syncAll(phone);
      expect(sent, [name(1000)]);
    });

    test('$store: deleting the account keeps the sound of recordings without a proven owner', () async {
      final rows = [
        recoveredBy621(0),
        row(1000, {'recovered_orphan': true, 'status': 'uploaded', 'uploaded_at': start + 99, 'job_id': 'job'}),
        row(2000, {'recovered_orphan': true, 'uploaded_at': start + 99}),
        row(3000),
        row(4000, {'recovered_orphan': true, 'owner_proven': true}),
      ];
      await seed(rows, sqlite);
      final phone = await launch();
      await phone.purgeAccountWals('owner');
      expect([...phone.testWals, ...phone.testForeignWals, ...phone.testRetiredWals], isEmpty);
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      expect([
        for (final row in rows)
          if (await File('${dir.path}/${row['file_path']}').exists()) row['file_path'],
      ], [
        name(0),
        name(1000),
        name(2000)
      ]);
    });

    test('$store: a deletion finished at the next start keeps that sound too', () async {
      await seed([recoveredBy621(0), row(1000)], sqlite);
      SharedPreferencesUtil().uid = 'next';
      await saveDeletedAccountUids(['owner']);
      final phone = await launch();
      expect([...phone.testWals, ...phone.testForeignWals], isEmpty);
      expect(await File('${dir.path}/${name(0)}').exists(), isTrue);
      expect(await File('${dir.path}/${name(1000)}').exists(), isFalse);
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
