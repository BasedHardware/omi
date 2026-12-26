@Timeout(Duration(minutes: 3))
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';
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
  File waitingList() => File('${dir.path}/waiting_audio.txt');
  Set<String> waitingNames() => waitingList().readAsLinesSync().where((line) => line.isNotEmpty).toSet();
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
          ], sqlite);
          SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
          workerOff = !worker;
          final phone = await launch();
          SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
          set();
          later = true;
          await phone.applySyncedCopyRetention();
          expect(await audio(1000).exists(), isFalse, reason: 'the clean-up ran');
          expect(await audio(0).exists(), isTrue);
        });
      }
    }

    test('$store: a row stays while the phone cannot keep its name', () async {
      await seed([
        row(0, {'recovered_orphan': true}),
        row(1000),
      ], sqlite);
      final broken = await Link(waitingList().path).create('${dir.path}/missing/list');
      var phone = await launch();
      await phone.purgeAccountWals('owner');
      expect(files(await WalFileManager.loadIndexedWals()), {name(0)});
      expect(await audio(0).exists(), isTrue);
      expect(await audio(1000).exists(), isFalse);

      await broken.delete();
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
      final broken = await Link('${waitingList().path}.broken').create('${dir.path}/missing/list');
      final list = await waitingList().rename('${waitingList().path}.kept');
      await broken.rename(waitingList().path);
      await expectLater(WalFileManager.clearAll(), throwsA(isA<FileSystemException>()));
      expect(files(await WalFileManager.loadIndexedWals()), {name(0), name(500)},
          reason: 'no name kept, no row cleared');
      await Link(waitingList().path).delete();
      await list.delete();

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
      final wall = await Directory(waitingList().path).create();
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
      expect(phone.audioWaits(name(5000)), isTrue, reason: 'it could be on the list');
      expect(sent, isEmpty);
      for (final second in [0, 1000, 2000, 5000]) {
        expect(await audio(second).exists(), isTrue);
      }
      expect(files(await WalFileManager.loadIndexedWals()), {name(0), name(1000), name(2000)});

      later = false;
      await wall.delete();
      await waitingList().writeAsString('\n${name(0)}\n');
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

        // The list is there and cannot be opened.
        final list = await waitingList().rename('${dir.path}/aside');
        final wall = await Directory(waitingList().path).create();
        await view.refreshExportAvailability();
        expect(view.unavailable, isTrue);
        online = true;
        await phone.syncAll();
        await phone.rehydrateForCurrentUser(); // As every scan for new recordings does.
        await view.refresh();
        expect([shown(), view.unavailable, view.isLoading], [<String>{}, true, false]);
        expect(sent, isEmpty);

        await wall.delete();
        await list.rename(waitingList().path);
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
        final list = await waitingList().rename('${dir.path}/aside');
        final wall = await Directory(waitingList().path).create();
        await view.refreshExportAvailability();
        if (sorted) await phone.rehydrateForCurrentUser();
        await view.refresh();
        expect([view.recordings.length, view.unavailable], [sorted ? 0 : 1, true]);
        await wall.delete();
        await list.rename(waitingList().path);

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

    test('$store: after a failed read at the start each pull tries again and ends', () async {
      await seed([
        row(0, {'hold_for_user': true}),
        row(1000),
        recoveredBy621(2000, held: true),
      ], sqlite);
      final wall = await Directory(waitingList().path).create();
      final phone = await launch(null, false);
      final view = LocalRecordingsProvider(ledger: phone, initialize: false);
      addTearDown(view.dispose);
      for (var pull = 0; pull < 2; pull++) {
        await view.refresh().timeout(const Duration(seconds: 5));
        expect([view.recordings.length, view.unavailable, view.isLoading], [0, true, false]);
      }
      await wall.delete();
      await view.refresh().timeout(const Duration(seconds: 5));
      expect((view.unavailable, view.isLoading), (false, false));
      expect(view.recordings.map((recording) => recording.fileName), [name(0)]);
      online = true;
      await syncAll(phone);
      expect(sent, [name(1000)]);
      expect(waitingNames(), {name(2000)});
    });

    test('$store: a cut-off or damaged line spoils no other name', () async {
      await seed([
        row(0),
        row(1000, {'recovered_orphan': true}),
        row(2000),
      ], sqlite);
      await waitingList().writeAsBytes([0xff, 0xfe, 10, ...utf8.encode('${name(0)}\n${name(2000).substring(0, 20)}')]);
      online = true;
      var phone = await launch();
      await syncAll(phone);
      await phone.purgeAccountWals('owner');
      expect(sent, [name(2000)]);
      phone = await launch(phone);
      expect(phone.waitingAudioForTesting, containsAll([name(0), name(1000)]));
      expect(await audio(0).exists() && await audio(1000).exists(), isTrue);
    });

    test('$store: what this version recovers is on the list at once', () async {
      await seed([row(1000)], sqlite);
      await audio(0).writeAsBytes(frames);
      final phone = await launch();
      expect(waitingList().existsSync(), isFalse);
      recovery = true;
      await phone.recoverOrphanAudio();
      expect(files(phone.testForeignWals), {name(0)});
      expect(waitingNames(), {name(0)});
    });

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
      // Names only: nothing in the list says whose the recordings were.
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

  test('a start that fails for another reason ends the wait at once', () async {
    final phone = LocalWalSyncImpl(CustodyListener(), loadWals: () async => throw const FileSystemException('index'));
    addTearDown(phone.stop);
    phone.start();
    expect(
        await phone.recordingsReadable(limit: const Duration(minutes: 1)).timeout(const Duration(seconds: 5)), isFalse);
  });

  test('a start that never answers ends the wait too', () async {
    final phone = LocalWalSyncImpl(CustodyListener());
    expect(await phone.recordingsReadable(limit: const Duration(milliseconds: 50)), isFalse);
  });

  test('history that stays in SQLite hides the file too', () async {
    addTearDown(() => WalFileManager.warmTerminalRows = walWarmTerminalRows);
    WalFileManager.warmTerminalRows = 1;
    Map<String, Object?> synced(int second, [Map<String, Object?> more = const {}]) =>
        row(second, {'status': 'synced', 'synced_at': start + second + 60, 'conversation_id': 'conversation', ...more});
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
    WalFileManager.unprovenReadsForTesting = 0;
    var phone = await launch();
    expect(WalFileManager.unprovenReadsForTesting, 1, reason: 'history is read through once');
    expect(phone.testForeignWals, isEmpty, reason: 'its row is not in memory');
    expect(waitingNames(), {name(0)});
    expect(files((await phone.coldHistoryPage(limit: 100)).rows), {name(20), name(400)});
    expect(await phone.coldHistorySummary((rows) => rows.length), 2);
    expect(
        files(
            await phone.coldPlaybackCandidates('conversation', 'owner', startSeconds: start, endSeconds: start + 500)),
        {name(20), name(400)});

    await phone.purgeAccountWals('owner');
    expect(await WalFileManager.loadIndexedWals(), isEmpty);
    expect(await audio(0).exists(), isTrue);
    expect(await audio(20).exists(), isFalse);
    phone = await launch(phone);
    expect(phone.waitingAudioForTesting, {name(0)});
  });
}
