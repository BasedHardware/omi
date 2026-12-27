@Timeout(Duration(minutes: 3))
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/playback/local_wal_audio_source.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/waiting_audio_file.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_lock.dart';
import 'package:sqlite3/sqlite3.dart';

import '../../support/custody_test_helpers.dart';
import '../../support/wal_audio_proof.dart';

/// Rows as earlier versions stored them, read by this one after an update.
void main() {
  late Directory dir;
  late int start;
  var online = false;

  /// [later]: 90 days on, with the app open and orphan reclaim allowed. [recovery]: open, with recovery allowed.
  var later = false, recovery = false;
  var retentionV2Off = false, existingRetention = false, workerOff = false;
  final sent = <String>[], passes = <Object?>[];
  final frames = List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((bytes) => bytes).toList();
  DateTime now() => later ? DateTime.now().add(const Duration(days: 90)) : DateTime.now();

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
    for (final row in rows) {
      await File('${dir.path}/${'${row['file_path']}'.split('/').last}').writeAsBytes(frames);
    }
    await File('${dir.path}/wals.json').writeAsString(jsonEncode({'wals': rows}));
    walSqliteStoreOverride = sqlite;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
  }

  File audio(int second) => File('${dir.path}/${name(second)}');
  Directory marks() => Directory('${dir.path}/${WaitingAudioFile.directoryName}');

  /// The next launch meets the files as they are then, as a new process does.
  Future<void> closed() => WalFileManager.resetIndexStoreForTesting();

  /// As an earlier version leaves the phone.
  Future<void> withoutMarks() async {
    if (marks().existsSync()) marks().deleteSync(recursive: true);
    await closed();
  }

  /// The marks are there and cannot be read until the returned function ran.
  Future<Future<void> Function()> wall() async {
    final aside = marks().existsSync() ? await marks().rename('${dir.path}/aside') : null;
    final wall = await File(marks().path).create();
    return () async {
      await wall.delete();
      await aside?.rename(marks().path);
    };
  }

  /// A version that restores was here before.
  Future<void> restoredBefore([String budget = '{}']) =>
      File('${dir.path}/${WaitingAudioFile.restoreBudgetName}').writeAsString(budget);

  Set<String> waitingNames() => !marks().existsSync()
      ? {}
      : {
          for (final mark in marks().listSync())
            if (!mark.path.endsWith('/.searched')) mark.path.split('/').last
        };
  Future<Set<String>> exported(LocalWalSyncImpl phone) async =>
      {for (final file in await ownerUnknownAudioForExport(phone, now: now)) file.path.split('/').last};

  Set<String> files(List<Wal> rows) => rows.map((wal) => wal.fileBasename).toSet();

  /// A new process with the app in the foreground.
  /// [loads] is false when the index cannot be taken in, which the app tries again later.
  Future<LocalWalSyncImpl> launch([LocalWalSyncImpl? previous, bool loads = true]) async {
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
      now: now,
      orphanTelemetry: (pass) => passes.add(pass['result']),
      orphanForeground: () => later || recovery,
      orphanRecoveryOff: () async => !recovery,
      orphanReclaimOff: () async => !later,
      retentionV2Off: () => retentionV2Off,
      existingRetentionOff: () async => !existingRetention,
      workerMutationsOff: () => workerOff,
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
    if (!loads) {
      await Future<void>.delayed(const Duration(milliseconds: 300));
      expect(phone.fleetInventoryReady, isFalse);
      return phone;
    }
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
    online = later = recovery = retentionV2Off = existingRetention = workerOff = false;
    sent.clear();
    passes.clear();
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

  test('only a proven owner ends the wait', () {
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
          expect(wal.ownerUnproven, recovered && !proven, reason: '$status $stamps');
        }
      }
    }
    for (final proof in ['true', 1, null]) {
      expect(Wal.fromJson(row(0, {'recovered_orphan': true, 'owner_proven': proof})).ownerUnproven, isTrue);
    }
  });

  test('only a missing mark is a no', () async {
    expect(await WaitingAudioFile.read(), isEmpty);
    expect(WaitingAudioFile.waits(audio(0).path), isFalse);
    await WaitingAudioFile.append([name(0)]);
    await WaitingAudioFile.append([name(0), name(1)]);
    expect(await WaitingAudioFile.read(), {name(0), name(1)});
    expect([for (var i = 0; i < 3; i++) WaitingAudioFile.waits(audio(i).path)], [true, true, false]);
    await File('${marks().path}/${name(1)}').delete();
    await Directory('${marks().path}/${name(1)}').create();
    expect(WaitingAudioFile.waits(audio(1).path), isTrue, reason: 'there, but no file');
    final open = await wall();
    expect([for (var i = 0; i < 3; i++) WaitingAudioFile.waits(audio(i).path)], [true, true, true]);
    await expectLater(WaitingAudioFile.read(), throwsA(isA<FileSystemException>()));
    await expectLater(WaitingAudioFile.append([name(5)]), throwsA(isA<FileSystemException>()));
    await open();
    await Process.run('chmod', ['000', marks().path]);
    if (!File('${marks().path}/${name(0)}').openable) {
      expect(WaitingAudioFile.waits(audio(2).path), isTrue, reason: 'nobody can tell');
    }
    await Process.run('chmod', ['700', marks().path]);
  });

  test('a mark counts only once the folder is on disk to stay', () async {
    final flushed = <String>[];
    LiveWalReceipt.syncDirectoryForTesting = (directory) async {
      expect(File('${marks().path}/${name(0)}').existsSync(), isTrue);
      flushed.add(directory.path);
    };
    await WaitingAudioFile.append([name(0)]);
    expect(flushed, [marks().path, dir.path]);
    LiveWalReceipt.syncDirectoryForTesting = (_) async => throw const FileSystemException('flush');
    await expectLater(WaitingAudioFile.append([name(0)]), throwsException);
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
        {'status': 'synced', 'synced_at': start + 99, 'conversation_id': 'conversation'},
      ];
      await seed([
        for (final (i, state) in tried.indexed) ...[
          row(i * 1000, {'recovered_orphan': true, ...state}),
          row(i * 1000 + 100000, state),
        ],
      ], sqlite);
      final waiting = {for (var i = 0; i < tried.length; i++) name(i * 1000)};

      online = true;
      LocalWalSyncImpl? phone;
      for (var i = 0; i < 2; i++) {
        phone = await launch(phone);
        expect(files(phone.testForeignWals), waiting);
        expect(files(await phone.getAllWals()), {for (var i = 0; i < tried.length; i++) name(i * 1000 + 100000)});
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

    for (final other in [false, true]) {
      test('$store: a second row for the file, of ${other ? 'another' : 'the same'} account, changes nothing',
          () async {
        final uid = other ? 'next' : 'owner';
        await seed([
          row(0, {'recovered_orphan': true, 'status': 'uploaded', 'uploaded_at': start + 99, 'job_id': 'job'}),
          row(5, {'file_path': name(0), 'owner_uid': uid}),
          row(6, {'owner_uid': uid}),
          row(7, {'file_path': '/old/Documents/${name(0)}', 'owner_uid': uid, 'hold_for_user': true}),
        ], sqlite);
        SharedPreferencesUtil().uid = uid;
        online = true;
        LocalWalSyncImpl? phone;
        for (var i = 0; i < 2; i++) {
          phone = await launch(phone);
          expect(files(await phone.getAllWals()), {name(6)});
          final view = LocalRecordingsProvider(ledger: phone, initialize: false);
          await view.refresh();
          expect(view.recordings.map((recording) => recording.id), isNot(contains(name(0))));
          view.dispose();
          for (final wal in [...phone.testForeignWals]) {
            try {
              await phone.syncWal(wal: wal);
            } catch (_) {}
          }
          await syncAll(phone);
        }
        expect(sent, [name(6)], reason: 'the recording beside it still goes');
        expect(await audio(0).exists(), isTrue);
      });
    }

    test('$store: no row and no account gets the file after its row went', () async {
      await seed([
        row(0, {'recovered_orphan': true}),
        row(500, {'file_path': name(0)}),
        row(600, {'file_path': name(0), 'owner_uid': 'next'}),
        row(1000),
        row(1100, {'owner_uid': 'next'}),
      ], sqlite);
      var phone = await launch();
      await phone.purgeAccountWals('owner');
      expect(files(await WalFileManager.loadIndexedWals()), {name(0), name(1100)});
      expect(await audio(1000).exists(), isFalse);
      expect(waitingNames(), {name(0)});

      online = true;
      SharedPreferencesUtil().uid = 'next';
      phone = await launch(phone);
      expect(files(await phone.getAllWals()), {name(1100)});
      await phone.syncParkedBurst(burstBudget: const Duration(seconds: 5));
      await syncAll(phone);
      expect(sent, [name(1100)]);
      await phone.purgeAccountWals('next');
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      expect(await audio(0).exists(), isTrue);

      // Every copy of the index that named the file is gone now.
      SharedPreferencesUtil().uid = 'third';
      for (var i = 0; i < 4; i++) {
        await WalFileManager.saveWals([
          Wal.fromJson(row(2000 + i, {'owner_uid': 'third'}))
        ]);
      }
      if (sqlite) {
        for (final json in dir.listSync().where((file) => file.path.split('/').last.startsWith('wals'))) {
          json.deleteSync(); // The index before SQLite, which stays as a copy.
        }
      }
      await audio(4000).writeAsBytes(frames);
      phone = await launch(phone);
      recovery = true;
      await phone.recoverOrphanAudio();
      expect(files(phone.testForeignWals), {name(4000)}, reason: 'took only the other file: $passes');
      await audio(5000).writeAsBytes(frames);
      recovery = false;
      later = true;
      expect(await exported(phone), {name(5000)}, reason: 'Save All offers only the file nothing is known about');
      await phone.reclaimOrphanAudio();
      expect(await audio(0).exists(), isTrue);
      expect(await audio(5000).exists(), isFalse, reason: 'the clean-up ran');
    });

    for (final (policy, set) in [
      ('recent', () => SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent),
      (
        'recent, old rule',
        () {
          SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
          retentionV2Off = true;
        }
      ),
      ('auto-remove', () => SharedPreferencesUtil().autoRemoveSyncedCopies = true),
      ('existing', () => existingRetention = true),
    ]) {
      for (final worker in [true, false]) {
        test('$store: retention ($policy, worker $worker) leaves the file alone', () async {
          // Older than the dates whose recordings always stay.
          start = DateTime.utc(2026, 6).millisecondsSinceEpoch ~/ 1000;
          final synced = {
            'status': 'synced',
            'synced_at': start + 9000,
            'conversation_id': 'conversation',
            'audio_evidence': WalAudioEvidence.serverAudio.wireName,
            'custody_sha256': confirmedDigest(frames),
          };
          await seed([
            row(0, {'recovered_orphan': true, ...synced}),
            row(500, {'file_path': name(0), ...synced}),
            row(1000, synced),
            row(2000, synced),
          ], sqlite);
          SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
          workerOff = !worker;
          final phone = await launch();
          await WaitingAudioFile.append([name(2000)]);
          SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
          set();
          later = true;
          await phone.applySyncedCopyRetention();
          expect(await audio(1000).exists(), isFalse, reason: 'the clean-up ran');
          expect(await audio(0).exists(), isTrue);
          expect(await audio(2000).exists(), isTrue, reason: 'only the disk knows this mark');
        });
      }
    }

    test('$store: a row stays while the phone cannot keep its mark', () async {
      await seed([
        row(0, {'recovered_orphan': true}),
        row(1000),
      ], sqlite);
      var phone = await launch();
      await marks().delete(recursive: true);
      phone.waitingAudioForTesting.clear();
      LiveWalReceipt.syncDirectoryForTesting = (_) async => throw const FileSystemException('flush');
      await phone.purgeAccountWals('owner');
      expect(files(await WalFileManager.loadIndexedWals()), {name(0)});
      expect(await audio(0).exists(), isTrue);
      expect(await audio(1000).exists(), isFalse);

      LiveWalReceipt.syncDirectoryForTesting = (_) async {};
      LiveWalReceipt.resetDirectorySyncCircuitForTesting();
      await saveDeletedAccountUids(['owner']);
      SharedPreferencesUtil().uid = 'next';
      phone = await launch(phone);
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      expect(waitingNames(), {name(0)});
      expect(await audio(0).exists(), isTrue);
    });

    test('$store: a finished account deletion, index and settings cleared, still hides and keeps the file', () async {
      await seed([
        row(0, {'recovered_orphan': true, 'status': 'uploaded', 'uploaded_at': start + 99, 'job_id': 'job'}),
        row(500, {'recovered_orphan': true, 'owner_uid': 'next'}),
      ], sqlite);
      var phone = await launch();
      // As clearFinishedDeletion does it, with the purge of the audio cut short.
      await saveDeletedAccountUids(['owner']);
      await phone.stop();
      await WalFileManager.clearAll();
      await SharedPreferencesUtil().clear();
      await saveDeletedAccountUids(['owner']);
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      expect(waitingNames(), {name(0), name(500)});

      SharedPreferencesUtil().uid = 'next';
      phone = await launch(phone);
      later = true;
      expect(await exported(phone), isEmpty);
      final view = LocalRecordingsProvider(ledger: phone, initialize: false);
      await view.refreshExportAvailability();
      expect(view.hasOwnerUnknownAudio, isFalse);
      view.dispose();
      await phone.reclaimOrphanAudio();
      expect(await audio(0).exists() && await audio(500).exists(), isTrue);
    });

    test('$store: nothing but the stored word true is a proof, also for the background worker', () async {
      await seed([
        for (final (i, proof) in <Object?>['true', 1, null].indexed)
          row(i, {'recovered_orphan': true, 'owner_proven': proof}),
        row(5, {'file_path': name(0), 'owner_uid': null}),
        row(6),
      ], sqlite);
      final phone = LocalWalSyncImpl(CustodyListener());
      addTearDown(() async {
        await phone.stop();
        (await phone.indexWorkerForTesting)?.close();
      });
      await phone.loadForOnDeviceWorker();
      expect(files(await phone.getAllWals()), {name(6)});
    });

    test('$store: a list that cannot be read stops everything until it can', () async {
      await seed([
        row(0, {'file_path': name(0)}),
        row(1000),
        row(2000, {'owner_uid': 'next'}),
      ], sqlite);
      final open = await wall();
      await audio(5000).writeAsBytes(frames);
      online = true;
      var phone = await launch(null, false);
      expect(await phone.getAllWals(), isEmpty);
      await phone.syncAll();
      later = true;
      await phone.applySyncedCopyRetention();
      await phone.reclaimOrphanAudio();
      expect(await exported(phone), isEmpty);
      await phone.purgeAccountWals('owner');
      expect(phone.audioWaits(name(5000)), isTrue, reason: 'it could have a mark');
      expect(sent, isEmpty);
      for (final second in [0, 1000, 2000, 5000]) {
        expect(await audio(second).exists(), isTrue);
      }
      expect(files(await WalFileManager.loadIndexedWals()), {name(0), name(1000), name(2000)});

      later = false;
      await open();
      await WaitingAudioFile.append([name(0)]);
      await saveDeletedAccountUids(['owner']);
      SharedPreferencesUtil().uid = 'next';
      phone = await launch(phone);
      await syncAll(phone);
      expect(sent, [name(2000)]);
      expect(await audio(0).exists(), isTrue);
      expect(await audio(1000).exists(), isFalse, reason: 'the deletion is finished now');
    });

    for (final trigger in ['refresh', 'resume', 'save', 'upload', 'export']) {
      test('$store: a list that fails once after the start hides and stops nothing for good ($trigger)', () async {
        await seed([
          row(0, {'hold_for_user': true}),
          row(1000),
          recoveredBy621(2000, held: true),
          recoveredBy621(3000),
        ], sqlite);
        final phone = await launch();
        final view = LocalRecordingsProvider(ledger: phone, initialize: false);
        addTearDown(view.dispose);
        Set<String> shown() => {for (final recording in view.recordings) recording.fileName};
        await view.refresh();
        expect([
          shown(),
          view.unavailable
        ], [
          {name(0)},
          false
        ], reason: 'an ordinary held recording is listed');

        final open = await wall();
        await view.refreshExportAvailability();
        expect(view.unavailable, isTrue);
        online = true;
        await phone.syncAll();
        await phone.rehydrateForCurrentUser(); // As every scan for new recordings does.
        await view.refresh();
        expect([shown(), view.unavailable, view.isLoading], [<String>{}, true, false]);
        expect(sent, isEmpty);

        await open();
        switch (trigger) {
          case 'refresh':
            await view.refresh();
          case 'resume':
            phone.didChangeAppLifecycleState(AppLifecycleState.paused);
            phone.didChangeAppLifecycleState(AppLifecycleState.resumed);
          case 'save':
            await phone.persistRetryMetadata(phone.testForeignWals.firstWhere((wal) => wal.fileBasename == name(1000)));
          case 'upload':
            await phone.syncAll();
          case 'export':
            await view.refreshExportAvailability();
        }
        for (var tries = 0; trigger == 'resume' && phone.waitingAudioUnreadable && tries < 100; tries++) {
          await Future<void>.delayed(const Duration(milliseconds: 20));
        }
        expect(phone.waitingAudioUnreadable, isFalse, reason: 'before anything else can read it');
        await phone.syncAll();
        await view.refresh();
        expect([
          shown(),
          view.unavailable
        ], [
          {name(0)},
          false
        ]);
        expect(sent, [name(1000)]);
        for (final second in [0, 1000, 2000, 3000]) {
          expect(await audio(second).exists(), isTrue);
        }
      });
    }

    for (final sorted in [true, false]) {
      test('$store: the first good read shows and wakes by itself (rows sorted away: $sorted)', () async {
        await seed([
          row(0, {'hold_for_user': true}),
          row(1000),
          recoveredBy621(2000),
        ], sqlite);
        final phone = await launch();
        final view = LocalRecordingsProvider(ledger: phone);
        addTearDown(view.dispose);
        await view.refresh();
        final open = await wall();
        await view.refreshExportAvailability();
        if (sorted) await phone.rehydrateForCurrentUser();
        await view.refresh();
        expect([view.recordings.length, view.unavailable], [0, true]);
        await open();

        final uploads = <Set<String>>[];
        RecordingTransferCoordinator.instance.configure(
          reconcile: () async {},
          discover: () async {},
          refreshPending: () async {},
          drain: () async {
            uploads.add(files(await phone.getMissingWals()));
            return const RecordingTransferDrainResult.skipped();
          },
          autoUploadEnabled: () => true,
          connectivityChanges: const Stream.empty(),
          initiallyConnected: true,
        );
        await phone.persistRetryMetadata(
            [...phone.testWals, ...phone.testForeignWals].firstWhere((wal) => wal.fileBasename == name(1000)));
        // A wake queued before the good read may run a pass of its own first.
        for (var tries = 0; (view.unavailable || uploads.isEmpty || uploads.last.isEmpty) && tries < 100; tries++) {
          await Future<void>.delayed(const Duration(milliseconds: 20));
        }
        expect(view.unavailable, isFalse);
        expect(view.recordings.map((recording) => recording.fileName), [name(0)]);
        expect(uploads.last, {name(0), name(1000)});
      });
    }

    test('$store: the first good read ends the notice also when no row changes', () async {
      await seed([recoveredBy621(0)], sqlite);
      final phone = await launch();
      final view = LocalRecordingsProvider(ledger: phone);
      addTearDown(view.dispose);
      await view.refresh();
      final open = await wall();
      await expectLater(phone.loadWaitingAudio(), throwsA(isA<FileSystemException>()));
      await view.refresh();
      expect(view.unavailable, isTrue);
      await open();
      await phone.loadWaitingAudio();
      await pumpEventQueue(times: 100);
      expect([view.unavailable, view.recordings.length], [false, 0]);
    });

    test('$store: after a failed read at the start each pull tries again and ends', () async {
      await seed([
        row(0, {'hold_for_user': true}),
        row(1000),
        recoveredBy621(2000, held: true),
      ], sqlite);
      await withoutMarks();
      final open = await wall();
      final phone = await launch(null, false);
      final view = LocalRecordingsProvider(ledger: phone, initialize: false);
      addTearDown(view.dispose);
      for (var pull = 0; pull < 2; pull++) {
        await view.refresh().timeout(const Duration(seconds: 5));
        expect([view.recordings.length, view.unavailable, view.isLoading], [0, true, false]);
      }
      await open();
      await view.refresh().timeout(const Duration(seconds: 5));
      expect((view.unavailable, view.isLoading), (false, false));
      expect(view.recordings.map((recording) => recording.fileName), [name(0)]);
      online = true;
      await syncAll(phone);
      expect(sent, [name(1000)]);
      expect(waitingNames(), {name(2000)});
    });

    /// Changes the stored text of a row, so that no reader can decode it.
    Future<void> inStore(int second, String Function(String payload) change) async {
      if (sqlite) {
        final db = sqlite3.open('${dir.path}/wal_index.sqlite');
        for (final stored
            in db.select('SELECT row_key, payload_json FROM wals WHERE timer_start = ?', [start + second])) {
          db.execute('UPDATE wals SET payload_json = ? WHERE row_key = ?',
              [change(stored['payload_json'] as String), stored['row_key']]);
        }
        db.dispose();
      } else {
        final index = File('${dir.path}/wals.json'), text = index.readAsStringSync();
        final from = text.indexOf('{"timer_start":${start + second},'), to = text.indexOf('}', from) + 1;
        index.writeAsStringSync(text.replaceRange(from, to, change(text.substring(from, to))));
      }
    }

    String without(String text, String part) {
      expect(text, contains(part));
      return text.replaceFirst(part, '');
    }

    final damages = <String, String Function(String)>{
      'a word where a number belongs': (row) => without(row, '"retry_count":0')
          .replaceFirst('"last_retry_at"', '"retry_count":"x","last_retry_at"')
          .replaceFirst(',,', ','),
      'no start time': (row) => without(row, '"timer_start":$start,'),
      'a missing quote': (row) => without(row, '"codec'),
      'its own end missing': (row) => row.substring(0, row.length - 1),
      // These still read as JSON, and the last three as a row.
      'neither the mark nor the codec': (row) =>
          without(without(row, '"recovered_orphan":true,'), '"codec":"opus_fs320",'),
      'no mark and a word where a number belongs': (row) =>
          without(row, '"recovered_orphan":true,').replaceFirst('"seconds":1', '"seconds":"x"'),
      'a wrong letter in the mark': (row) => row.replaceFirst('recovered_orphan', 'recovered_orphxn'),
      'a wrong letter in its file name': (row) => row.replaceFirst('audio_pendant', 'audio_pendanx'),
      'the time of another recording in its file name': (row) => row.replaceFirst(name(0), name(1000)),
    };
    for (final MapEntry(key: damage, value: change) in damages.entries) {
      for (final second in ['no', 'own', 'next']) {
        test('$store: a recovered row with $damage waits, $second other row for its file', () async {
          await seed([
            recoveredBy621(0),
            if (second != 'no') row(5, {'file_path': name(0), 'owner_uid': second == 'own' ? 'owner' : 'next'}),
            row(1000),
          ], sqlite);
          await File('${dir.path}/wals_backup.json').writeAsString(jsonEncode({
            'wals': [
              if (second != 'no') row(5, {'file_path': name(0), 'owner_uid': second == 'own' ? 'owner' : 'next'}),
              row(1000),
            ]
          }));
          await inStore(0, change);
          // A row SQLite took in after the import is in no other copy.
          if (sqlite) await File('${dir.path}/wals_backup.json').copy('${dir.path}/wals.json');
          await restoredBefore();
          await withoutMarks();
          SharedPreferencesUtil().uid = second == 'next' ? 'next' : 'owner';
          online = true;
          later = true;
          // SQLite gives out no row at all while the text of one is broken. JSON goes back to its copy.
          final loads = !sqlite || !damage.contains('missing'), other = damage.contains('another recording');
          LocalWalSyncImpl? phone;
          for (var i = 0; i < 2; i++) {
            phone = await launch(phone, loads);
            // The name in the row waits as well, also when it leads nowhere.
            expect(waitingNames().where((mark) => File('${dir.path}/$mark').existsSync()),
                {name(0), if (other) name(1000)});
            expect(files(await phone.getAllWals()), isNot(contains(name(0))));
            expect(await exported(phone), isNot(contains(name(0))));
            await syncAll(phone);
            await phone.applySyncedCopyRetention();
            await phone.reclaimOrphanAudio();
          }
          expect(sent, second == 'next' || !loads || other ? isEmpty : [name(1000)]);
          expect(await audio(0).exists(), isTrue);

          if (loads) {
            await phone!.stop();
            await WalFileManager.clearAll();
            phone = await launch(phone);
            expect(await exported(phone), isNot(contains(name(0))));
            expect(phone.audioWaits(name(0)), isTrue);
          }
        });
      }
    }

    String journal(List<Map<String, Object?>> rows) => latin1.decode([
          ...walJournalFrame(walJournalHeaderBody('1:2:3', null)),
          ...walJournalFrame(
              walJournalRecordBody(1, {for (final (i, row) in rows.indexed) i: jsonEncode(row)}, const [])),
        ]);
    for (final (copy, whole) in [
      ('wals.json', true), // SQLite: the index from before it, which stays as a copy.
      ('wals_backup.json', true),
      ('wals_backup.json', false),
      ('wals.json.tmp', false),
      ('wals_backup.json.tmp', false),
      ('wals.journal', true),
      ('wals.journal', false),
      ('wals.journal.tmp', false),
      ('wals.json.corrupt-1', true),
      ('wals.json.corrupt-1', false),
      ('wals_backup.json.corrupt-1', false),
    ]) {
      if (copy == 'wals.json' && !sqlite) continue;
      test('$store: a mark that only $copy still has counts (${whole ? 'whole' : 'cut off'})', () async {
        await seed([
          row(5, {'file_path': name(0)}),
          row(1000)
        ], sqlite);
        final rows = [row(9000), recoveredBy621(0)];
        final text = copy.startsWith('wals.journal') ? journal(rows) : jsonEncode({'wals': rows});
        await File('${dir.path}/$copy').writeAsBytes(
            latin1.encode(whole ? text : text.substring(0, text.indexOf('"seconds"', text.length - 700))));
        await withoutMarks();
        online = true;
        final phone = await launch();
        expect(waitingNames(), {name(0)});
        expect(files(await phone.getAllWals()), {name(1000)});
        await syncAll(phone);
        expect(sent, [name(1000)]);
      });
    }

    test('$store: while a copy of the index cannot be read nothing loads, then the start is repeated', () async {
      await seed([
        row(5, {'file_path': name(0)}),
        row(1000, {'hold_for_user': true})
      ], sqlite);
      final copy = File('${dir.path}/wals.json.corrupt-1');
      await copy.writeAsString(jsonEncode({
        'wals': [recoveredBy621(0)]
      }));
      await withoutMarks();
      await Process.run('chmod', ['000', copy.path]);
      if (copy.openable) return markTestSkipped('this user may read every file');
      final phone = await launch(null, false);
      final view = LocalRecordingsProvider(ledger: phone, initialize: false);
      addTearDown(view.dispose);
      await view.refresh();
      expect([view.recordings.length, view.unavailable], [0, true]);
      await expectLater(WalFileManager.clearAll(), throwsA(isA<FileSystemException>()));
      await Process.run('chmod', ['600', copy.path]);
      await view.refresh();
      expect([for (final recording in view.recordings) recording.fileName], [name(1000)]);
      expect(waitingNames(), {name(0)});
    });

    test('$store: a recording made while no index loads is listed after a restart, held like every one from a receipt',
        () async {
      await seed([row(1000)], sqlite);
      await withoutMarks();
      final copy = File('${dir.path}/wals_backup.json.corrupt-1');
      await copy.writeAsString('{}');
      await Process.run('chmod', ['000', copy.path]);
      if (copy.openable) return markTestSkipped('this user can read every file');
      var phone = await launch(null, false);
      final live = Wal(
          timerStart: start + 5000,
          codec: BleAudioCodec.opusFS320,
          seconds: 1,
          device: 'pendant',
          ownerUid: 'owner',
          data: List.generate(50, (_) => [1, 0, 0, 0, 7]),
          totalFrames: 50,
          status: WalStatus.miss);
      phone.testWals.add(live);
      await syncAll(phone);
      expect(File((await Wal.getFilePath(live.filePath))!).existsSync(), isTrue);
      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
      await closed();
      await Process.run('chmod', ['600', copy.path]);
      online = true;
      phone = await launch();
      final made = (await phone.getAllWals()).singleWhere((wal) => wal.fileBasename == live.fileBasename);
      expect(made.holdForUser, isTrue);
      await syncAll(phone);
      expect(sent, [name(1000)]);
    });

    test('$store: no repair, import back or full rewrite drops a damaged row before its file is marked', () async {
      await seed([
        recoveredBy621(0),
        row(5, {'file_path': name(0), 'owner_uid': null}),
        row(1000)
      ], sqlite);
      await inStore(0, damages.values.first);
      await withoutMarks();
      final open = await wall();
      bool stored() => sqlite
          ? (sqlite3.open('${dir.path}/wal_index.sqlite')..execute('PRAGMA busy_timeout=5000'))
              .select("SELECT 1 FROM wals WHERE instr(payload_json, '\"retry_count\":\"x\"') > 0")
              .isNotEmpty
          : File('${dir.path}/wals.json').readAsStringSync().contains('"retry_count":"x"');
      online = true;
      var phone = await launch(null, false);
      await syncAll(phone);
      expect(sent, isEmpty);
      for (final rewrite in [
        WalFileManager.clearAll,
        () => WalFileManager.saveWals([Wal.fromJson(row(1000))]),
        WalFileManager.loadIndexedWals,
        WalFileManager.loadCustodyIndex,
      ]) {
        await expectLater(rewrite(), throwsA(isA<FileSystemException>()));
        expect(stored(), isTrue);
      }
      walSqliteStoreOverride = false; // Back to the JSON files, which are written anew.
      await expectLater(WalFileManager.init(), throwsA(isA<FileSystemException>()));
      expect(stored(), isTrue);
      await open();
      phone = await launch(phone);
      expect(WalFileManager.sqliteIndexActive, isFalse);
      expect(waitingNames(), {name(0)});
      await syncAll(phone);
      expect(sent, isNot(contains(name(0))));
      expect(files(await phone.getAllWals()), isNot(contains(name(0))));
    });

    test('$store: a save that failed at the marks does not fail the next one', () async {
      await seed([row(1000)], sqlite);
      await withoutMarks();
      final open = await wall();
      final rows = [Wal.fromJson(row(1000)), Wal.fromJson(row(2000))];
      await expectLater(WalFileManager.saveWals(rows), throwsA(isA<FileSystemException>()));
      await open();
      expect(await WalFileManager.saveWals(rows), isTrue);
      expect(files(await WalFileManager.loadIndexedWals()), {name(1000), name(2000)});
    });

    for (final (reader, read) in <(String, Future<Object?> Function())>[
      ('rows', WalFileManager.loadIndexedWals),
      ('custody', WalFileManager.loadCustodyIndex),
      ('purge', WalFileManager.captureLiveWalPurgeSnapshot),
      ('receipts', WalFileManager.retireCommittedLiveWalReceipts),
      ('save', () => WalFileManager.saveWals([Wal.fromJson(row(1000))])),
      ('clear', WalFileManager.clearAll),
    ]) {
      test('$store: a reader that comes before the start keeps the name too ($reader)', () async {
        await seed([
          recoveredBy621(0),
          row(5, {'file_path': name(0)}),
          row(1000)
        ], sqlite);
        await inStore(0, damages.values.first);
        await withoutMarks();
        await read();
        expect(waitingNames(), {name(0)});
      });
    }

    test('$store: a full disk stops the start only while a mark is missing', () async {
      Future<T> onFullDisk<T>(Future<T> Function() run) => IOOverrides.runZoned(run, createFile: (path) {
            final file = Zone.root.run(() => File(path));
            return path.startsWith('${marks().path}/') ? _FullDisk(file) : file;
          });
      await seed([row(1000)], sqlite);
      await withoutMarks();
      var phone = await onFullDisk(launch);
      expect(files(await phone.getAllWals()), {name(1000)});

      await phone.stop();
      (await phone.indexWorkerForTesting)?.close();
      await seed([recoveredBy621(0), row(1000)], sqlite);
      await withoutMarks();
      online = true;
      phone = await onFullDisk(() async {
        final phone = await launch(null, false);
        await syncAll(phone);
        expect(await phone.getAllWals(), isEmpty);
        return phone;
      });
      expect(sent, isEmpty);
      phone = await launch(phone);
      expect(waitingNames(), {name(0)});
      await syncAll(phone);
      expect(sent, [name(1000)]);
    });

    test('$store: the copies are searched again only after a version without marks may have restored', () async {
      await seed([recoveredBy621(0), row(1000), row(2000)], sqlite);
      await restoredBefore();
      await withoutMarks();
      var phone = await launch();
      expect(waitingNames(), {name(0)});
      await File('${dir.path}/wals.json.corrupt-1').writeAsString(jsonEncode({
        'wals': [recoveredBy621(1000)]
      }));
      phone = await launch(phone);
      expect(waitingNames(), {name(0)});
      await restoredBefore('{"*":[]}');
      phone = await launch(phone);
      expect(waitingNames(), {name(0), name(1000)});
      expect(files(await phone.getAllWals()), {name(2000)});
    });

    for (final (damage, change) in [
      ('one bad row', (String text) => text.replaceFirst('"retry_count":0', '"retry_count":"x"')),
      ('a missing quote', (String text) => text.replaceFirst('"codec', 'codec')),
      ('its end missing', (String text) => text.substring(0, text.length - 60)),
    ]) {
      test('$store: the first start with an old index with $damage', () async {
        final rows = [
          recoveredBy621(0),
          row(5, {'file_path': name(0)}),
          row(1000)
        ];
        for (final row in rows) {
          await File('${dir.path}/${row['file_path']}').writeAsBytes(frames);
        }
        await File('${dir.path}/wals.json').writeAsString(change(jsonEncode({'wals': rows})));
        await File('${dir.path}/wals_backup.json').writeAsString(jsonEncode({'wals': rows.skip(1).toList()}));
        walSqliteStoreOverride = sqlite;
        await closed();
        online = true;
        later = true;
        LocalWalSyncImpl? phone;
        for (var i = 0; i < 2; i++) {
          phone = await launch(phone);
          expect(WalFileManager.sqliteIndexActive, sqlite);
          expect(waitingNames(), {name(0)});
          expect(files(await phone.getAllWals()), {name(1000)});
          expect(await exported(phone), isEmpty);
          await syncAll(phone);
        }
        expect(sent, [name(1000)]);
      });
    }

    test('$store: an index that breaks after the start costs no name and no file', () async {
      await seed([
        recoveredBy621(0),
        row(1000, {'status': 'synced', 'synced_at': start + 1060}),
        row(2000)
      ], sqlite);
      var phone = await launch();
      await inStore(0, (text) => without(text, '"codec'));
      if (!sqlite) await advanceWalWriterVersion('${dir.path}/wals.json'); // As another engine leaves it.
      later = true;
      for (final step in <Future<void> Function()>[
        () => phone.persistRetryMetadata(phone.testWals.first),
        () => phone.purgeAccountWals('owner'),
        phone.reclaimOrphanAudio,
        phone.applySyncedCopyRetention,
        WalFileManager.loadCustodyIndex,
      ]) {
        try {
          await step();
        } catch (_) {
          // Whatever cannot read the index may refuse.
        }
        expect(await audio(0).exists(), isTrue);
        expect(waitingNames(), {name(0)});
      }
      // A save that would change the broken row is refused, also the last one of a closing app.
      if (sqlite) await inStore(0, (text) => text.replaceFirst(',":"opus', ',"codec":"opus'));
      phone = await launch(phone);
      expect(phone.audioWaits(name(0)), isTrue);
      expect(await exported(phone), isEmpty);
    });

    test('$store: a check for the export alone repeats a start that failed', () async {
      await seed([
        row(0, {'hold_for_user': true}),
        row(1000),
        recoveredBy621(2000)
      ], sqlite);
      await withoutMarks();
      final open = await wall();
      final phone = await launch(null, false);
      final view = LocalRecordingsProvider(ledger: phone);
      addTearDown(view.dispose);
      await view.refresh();
      expect(view.unavailable, isTrue);
      await open();
      await view.refreshExportAvailability();
      expect(phone.fleetInventoryReady, isTrue);
      for (var tries = 0; view.recordings.isEmpty && tries < 100; tries++) {
        await Future<void>.delayed(const Duration(milliseconds: 20));
      }
      expect([view.unavailable, for (final recording in view.recordings) recording.fileName], [false, name(0)]);
    });

    test('$store: a list still on screen when the read fails can no longer be used', () async {
      await seed([
        row(0, {'hold_for_user': true}),
        row(1000),
        recoveredBy621(2000)
      ], sqlite);
      final phone = await launch();
      final view = LocalRecordingsProvider(ledger: phone, initialize: false); // It is not told that rows went.
      addTearDown(view.dispose);
      await view.refresh();
      final shown = view.recordings.single;
      expect(view.canPlay(shown), isTrue);
      final open = await wall();
      online = true;
      await view.refreshExportAvailability();
      expect(await phone.getAllWals(), isEmpty);
      expect([view.canPlay(shown), await view.getWaveform(shown), await view.upload(shown)],
          [false, null, LocalUploadOutcome.busy]);
      await view.delete(shown);
      await expectLater(view.saveAudio([shown]), throwsStateError);
      expect(sent, isEmpty);
      expect(await audio(0).exists(), isTrue);
      await open();
      await view.refresh();
      expect(view.canPlay(view.recordings.single), isTrue);
    });

    test('$store: sound that is only in memory goes on being recorded while the list cannot be read', () async {
      await seed([row(1000)], sqlite);
      final phone = await launch();
      final live = Wal(
          timerStart: start + 5000,
          codec: BleAudioCodec.opusFS320,
          seconds: 1,
          device: 'pendant',
          ownerUid: 'owner',
          data: List.generate(50, (_) => [1, 0, 0, 0, 7]));
      phone.testWals.add(live);
      await wall();
      await expectLater(phone.loadWaitingAudio(), throwsA(isA<FileSystemException>()));
      await phone.rehydrateForCurrentUser();
      expect(phone.testWals, [live]);
      expect(files(phone.testForeignWals), {name(1000)});
    });

    test('$store: a restore marks its file before the index names it, and marks nothing it cannot keep', () async {
      await seed([row(1000)], sqlite);
      await audio(0).writeAsBytes(frames);
      final phone = await launch();
      expect(waitingNames(), isEmpty);
      recovery = true;
      LiveWalReceipt.syncDirectoryForTesting = (_) async => throw const FileSystemException('flush');
      await phone.recoverOrphanAudio();
      expect(passes.last, 'failed');
      expect(phone.testForeignWals, isEmpty);
      expect(files(await WalFileManager.loadIndexedWals()), {name(1000)});

      LiveWalReceipt.resetDirectorySyncCircuitForTesting();
      phone.waitingAudioForTesting.clear();
      Set<String>? indexed;
      LiveWalReceipt.syncDirectoryForTesting = (_) async => indexed ??= files(await WalFileManager.loadIndexedWals());
      await phone.recoverOrphanAudio();
      expect(indexed, {name(1000)});
      expect(files(await WalFileManager.loadIndexedWals()), {name(0), name(1000)});
      expect(files(phone.testForeignWals), {name(0)});
      expect(waitingNames(), {name(0)});
    });

    for (final (killed, marked, indexed) in [('between mark and row', true, false), ('without a mark', false, true)]) {
      test('$store: a restore that was killed $killed gives nobody the file', () async {
        await seed([if (indexed) recoveredBy621(0), row(1000)], sqlite);
        await audio(0).writeAsBytes(frames);
        await restoredBefore();
        await WaitingAudioFile.setSearched(utf8.encode('{}'));
        if (marked) await WaitingAudioFile.append([name(0)]);
        if (!marked && File('${marks().path}/${name(0)}').existsSync()) {
          await File('${marks().path}/${name(0)}').delete();
        }
        online = later = recovery = true;
        LocalWalSyncImpl? phone;
        for (var i = 0; i < 2; i++) {
          phone = await launch(phone);
          expect(waitingNames(), {name(0)});
          expect(files(await phone.getAllWals()), {name(1000)});
          expect(await exported(phone), isEmpty);
          await syncAll(phone);
          await phone.recoverOrphanAudio();
          await phone.reclaimOrphanAudio();
        }
        expect(sent, [name(1000)]);
        expect(await audio(0).exists(), isTrue);
      });
    }

    for (final (sign, worker) in [('mark', true), ('mark', false), ('wall', true), ('wall', false)]) {
      test('$store: the disk is asked last, whatever is known in memory ($sign, worker $worker)', () async {
        workerOff = !worker;
        await seed([
          row(0, {'hold_for_user': true}),
          row(1000),
          row(1500),
          row(2000, {'status': 'synced', 'synced_at': start + 2060}),
        ], sqlite);
        await audio(3000).writeAsBytes(frames);
        final phone = await launch();
        final view = LocalRecordingsProvider(ledger: phone, initialize: false);
        addTearDown(view.dispose);
        await view.refresh();
        final shown = view.recordings.single;
        if (sign == 'mark') {
          await WaitingAudioFile.append([
            for (final second in [0, 1000, 1500, 2000, 3000]) name(second)
          ]);
        } else {
          await wall();
        }
        expect([phone.waitingAudioForTesting, phone.waitingAudioUnreadable], [isEmpty, false]);
        expect(await view.getWaveform(shown), isEmpty);
        await expectLater(view.saveAudio([shown]), throwsException);
        online = true;
        final single = (await phone.getAllWals()).singleWhere((wal) => wal.fileBasename == name(1500));
        await phone.syncWal(wal: single).then((_) {}, onError: (_) {});
        await phone.syncAll();
        expect(sent, isEmpty);
        later = true;
        await phone.applySyncedCopyRetention();
        await phone.reclaimOrphanAudio();
        await phone.purgeAccountWals('owner');
        for (final second in [0, 1000, 1500, 2000, 3000]) {
          expect(await audio(second).exists(), isTrue, reason: '$second');
        }
      });
    }

    test('$store: a mark that is new on disk takes its row out of the lists', () async {
      await seed([row(0), row(1000)], sqlite);
      final phone = await launch();
      await WaitingAudioFile.append([name(0)]);
      expect(files(await phone.getAllWals()), {name(0), name(1000)});
      await phone.loadWaitingAudio();
      expect(files(await phone.getAllWals()), {name(1000)});
    });

    test('$store: a row that calls a stored file a playback copy gives nobody the file', () async {
      await seed([
        row(5, {'playback_copy': true, 'file_path': name(0)}),
        row(1000)
      ], sqlite);
      await File('${dir.path}/wals_backup.json').writeAsString(jsonEncode({
        'wals': [recoveredBy621(0)]
      }));
      await withoutMarks();
      online = later = true;
      final phone = await launch();
      expect(files(await phone.getAllWals()), {name(1000)});
      await syncAll(phone);
      expect(sent, [name(1000)]);
      await phone.applySyncedCopyRetention();
      await phone.purgeAccountWals('owner');
      expect(await audio(0).exists(), isTrue);
    });

    for (final cut in ['', '"timer_start"', '"recovered_orphan"', '"file_path"', '","seconds"']) {
      test('$store: a copy that was cut off at ${cut.isEmpty ? 'the start of the row' : cut} still counts', () async {
        await seed([
          row(5, {'file_path': name(0)}),
          row(1000)
        ], sqlite);
        final text = jsonEncode({
          'wals': [row(1000), recoveredBy621(0)]
        });
        final from = text.indexOf('{"timer_start"');
        await File('${dir.path}/wals_backup.json').writeAsString(text.substring(0, text.indexOf(cut, from) + 1));
        await restoredBefore();
        await withoutMarks();
        online = true;
        final phone = await launch();
        await syncAll(phone);
        expect(waitingNames(), {name(0)});
        expect(sent, [name(1000)]);
      });
    }

    test('$store: deleting the account keeps the sound of recordings without a proven owner', () async {
      final rows = [
        recoveredBy621(0),
        row(1000, {'recovered_orphan': true, 'status': 'uploaded', 'uploaded_at': start + 99, 'job_id': 'job'}),
        row(2000, {'recovered_orphan': true, 'uploaded_at': start + 99}),
        row(3000),
        row(4000, {'recovered_orphan': true, 'owner_proven': true}),
        row(5000, {'recovered_orphan': true, 'status': 'synced', 'synced_at': start + 5099}),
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
        name(2000),
        name(5000),
      ]);
      // Names only: nothing says whose the recordings were.
      expect(waitingNames(), {name(0), name(1000), name(2000), name(5000)});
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

  test('a row of SQLite that was cut off before its mark still counts', () async {
    await seed([recoveredBy621(0), row(1000)], true);
    await restoredBefore();
    final db = sqlite3.open('${dir.path}/wal_index.sqlite');
    db.execute('UPDATE wals SET payload_json = substr(payload_json, 1, 40) WHERE timer_start = ?', [start]);
    db.dispose();
    await File('${dir.path}/wals.json').delete(); // The import leaves it, and it still has the whole row.
    await withoutMarks();
    await WalFileManager.init();
    expect(waitingNames(), {name(0)});
  });

  test('a second import of the JSON index keeps the only mark, which SQLite had', () async {
    await seed([recoveredBy621(0), row(1000)], true);
    await closed();
    walSqliteStoreOverride = false; // SQLite keeps its rows and is the index no longer.
    await WalFileManager.init();
    for (final copy in ['wals.json', 'wals_backup.json']) {
      await File('${dir.path}/$copy').writeAsString(jsonEncode({
        'wals': [
          row(5, {'file_path': name(0)}),
          row(1000)
        ]
      }));
    }
    await withoutMarks();
    walSqliteStoreOverride = online = true;
    final phone = await launch();
    expect(files(await phone.getAllWals()), {name(1000)});
    await syncAll(phone);
    expect(sent, [name(1000)]);
    await phone.purgeAccountWals('owner');
    expect(await audio(0).exists(), isTrue);
  });

  test('a start that fails for another reason ends the wait at once', () async {
    final phone = LocalWalSyncImpl(CustodyListener(), loadWals: () async => throw const FileSystemException('index'));
    addTearDown(phone.stop);
    phone.start();
    expect(
        await phone.recordingsReadable(limit: const Duration(minutes: 1)).timeout(const Duration(seconds: 5)), isFalse);
  });

  test('a start that ends after the pull stopped waiting still ends the notice', () async {
    await seed([], false);
    final rows = Completer<List<Wal>>();
    final phone = LocalWalSyncImpl(CustodyListener(), loadWals: () => rows.future);
    addTearDown(phone.stop);
    phone.start();
    final view = LocalRecordingsProvider(ledger: phone, initialize: false); // Nothing else tells it.
    addTearDown(view.dispose);
    await view.refresh();
    expect(view.unavailable, isTrue);
    await audio(0).writeAsBytes(frames);
    rows.complete([
      Wal.fromJson(row(0, {'hold_for_user': true}))
    ]);
    await phone.walReady;
    for (var tries = 0; view.unavailable && tries < 100; tries++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect([view.unavailable, view.recordings.length], [false, 1]);
  });

  test('a recording that plays when the read fails is stopped', () async {
    await seed([
      row(0, {'hold_for_user': true}),
    ], false);
    final phone = await launch();
    final view = LocalRecordingsProvider(ledger: phone);
    addTearDown(view.dispose);
    await view.refresh();
    // The player never answers, so the recording stays the one that plays.
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('xyz.canardoux.flutter_sound_player'), (_) => Completer<Object?>().future);
    unawaited(view.togglePlayback(view.recordings.single));
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(view.currentPlayingId, isNotNull);
    await wall();
    await view.refreshExportAvailability();
    for (var tries = 0; view.currentPlayingId != null && tries < 100; tries++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
    expect(view.currentPlayingId, isNull);
  });

  test('the conversation player plays nothing more of a recording that waits, also not what it decoded before',
      () async {
    await audio(0).writeAsBytes([4, 0, 0, 0, 17, 18, 19, 20]);
    final wal = Wal.fromJson(row(0, {'codec': 'pcm16'}));
    final cache = LocalWalWavCache(tempDirectory: () async => dir.path);
    addTearDown(cache.dispose);
    final source = LocalWalAudioSource(wal, cache);
    Future<List<int>> played() async => [for (final part in await (await source.request(44)).stream.toList()) ...part];
    expect(await played(), [17, 18, 19, 20]);
    expect(await played(), [17, 18, 19, 20]);
    await WaitingAudioFile.append([name(0)]);
    await expectLater(played(), throwsStateError);
    expect(await cache.wavFor(wal), isNull);

    // The mark comes while the file is being decoded.
    await marks().delete(recursive: true);
    final decoding = Completer<File?>(), slow = LocalWalWavCache(decoder: (_, __) => decoding.future);
    final wav = slow.wavFor(wal);
    await Future<void>.delayed(const Duration(milliseconds: 50));
    await WaitingAudioFile.append([name(0)]);
    decoding.complete(audio(0));
    expect(await wav, isNull);
  });

  test('a start that never answers ends the wait too', () async {
    final phone = LocalWalSyncImpl(CustodyListener());
    expect(await phone.recordingsReadable(limit: const Duration(milliseconds: 50)), isFalse);
  });

  for (final worker in [true, false]) {
    test('damaged rows in the history of SQLite, also at a sign-out (worker $worker)', () async {
      workerOff = !worker;
      addTearDown(() => WalFileManager.warmTerminalRows = walWarmTerminalRows);
      WalFileManager.warmTerminalRows = 1;
      Map<String, Object?> synced(int second, [Map<String, Object?> more = const {}]) => row(
          second, {'status': 'synced', 'synced_at': start + second + 60, 'conversation_id': 'conversation', ...more});
      await seed([
        synced(0, {'recovered_orphan': true, 'owner_uid': null}),
        synced(5, {'file_path': name(0)}),
        synced(20),
        synced(400),
        synced(500),
      ], true);
      final db = sqlite3.open('${dir.path}/wal_index.sqlite');
      db.execute(
          "UPDATE wals SET resident = 0, payload_json = replace(payload_json, '\"seconds\":1', '\"seconds\":\"x\"') "
          "WHERE owner_uid IS NULL");
      expect(db.updatedRows, 1);
      db.dispose();
      await withoutMarks();
      var phone = await launch();
      expect(waitingNames(), {name(0)});
      expect(files((await phone.coldHistoryPage(limit: 100)).rows), {name(20), name(400)});
      await WalFileManager.stampOwnerlessCold('owner', everywhere: true);
      phone = await launch(phone);
      expect(waitingNames(), {name(0)});
      expect(files((await phone.coldHistoryPage(limit: 100)).rows), {name(20), name(400)});
      expect(await audio(0).exists(), isTrue);
    });

    test('history that stays in SQLite hides the file too (worker $worker)', () async {
      workerOff = !worker;
      addTearDown(() => WalFileManager.warmTerminalRows = walWarmTerminalRows);
      WalFileManager.warmTerminalRows = 1;
      Map<String, Object?> synced(int second, [Map<String, Object?> more = const {}]) => row(
          second, {'status': 'synced', 'synced_at': start + second + 60, 'conversation_id': 'conversation', ...more});
      await seed([
        synced(0, {'recovered_orphan': true}),
        synced(5, {'file_path': name(0)}),
        synced(20),
        synced(400),
        synced(500),
      ], true);
      // As 1.0.621 stored it: a finished recovered row is history like any other.
      final db = sqlite3.open('${dir.path}/wal_index.sqlite');
      db.execute('UPDATE wals SET resident = 0');
      db.dispose();
      await withoutMarks();
      var phone = await launch();
      expect(phone.testForeignWals, isEmpty, reason: 'its row is not in memory');
      expect(waitingNames(), {name(0)});
      expect(files((await phone.coldHistoryPage(limit: 100)).rows), {name(20), name(400)});
      expect((await phone.coldHistorySummary()).rows, 2);
      Future<Set<String>> playable() async => files(await phone.coldPlaybackCandidates('conversation', 'owner',
          startSeconds: start, endSeconds: start + 500, window: (start: start - 1.0, end: start + 501.0)));
      expect(await playable(), {name(20), name(400)});
      final open = await wall();
      await expectLater(phone.loadWaitingAudio(), throwsA(isA<FileSystemException>()));
      expect([(await phone.coldHistoryPage(limit: 100)).rows, await playable()], [isEmpty, isEmpty]);
      expect((await phone.coldHistorySummary()).rows, 0);
      await open();
      await phone.loadWaitingAudio();
      expect(await playable(), {name(20), name(400)});

      await phone.purgeAccountWals('owner');
      expect(await WalFileManager.loadIndexedWals(), isEmpty);
      expect(await audio(0).exists(), isTrue);
      expect(await audio(20).exists(), isFalse);
      phone = await launch(phone);
      expect(phone.waitingAudioForTesting, {name(0)});
    });
  }
}

class _FullDisk implements File {
  _FullDisk(this._file);

  final File _file;
  static const _full = FileSystemException('full', '', OSError('No space left on device', 28));

  @override
  String get path => _file.path;
  @override
  Directory get parent => _file.parent;
  @override
  RandomAccessFile openSync({FileMode mode = FileMode.read}) => _file.openSync(mode: mode);
  @override
  Future<Uint8List> readAsBytes() => _file.readAsBytes();
  @override
  Future<File> create({bool recursive = false, bool exclusive = false}) async => throw _full;
  @override
  Future<File> writeAsBytes(List<int> bytes, {FileMode mode = FileMode.write, bool flush = false}) async => throw _full;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

extension on File {
  bool get openable {
    try {
      openSync().closeSync();
      return true;
    } on FileSystemException {
      return false;
    }
  }
}
