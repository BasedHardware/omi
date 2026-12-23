import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// SCA-6157 C, contract §2: an over-allowance upload from a phone-first client is answered
/// `kept_on_device`. The phone keeps the recording, never re-uploads it on its own, and hands it to
/// the on-device runner; only "Use this month's minutes" returns it to the cloud path.
class _Listener implements IWalSyncListener {
  int acknowledgements = 0;
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) => acknowledgements++;
}

SyncJobStatusResponse _kept(String jobId) => SyncJobStatusResponse.fromJson({
      'job_id': jobId,
      'status': 'kept_on_device',
      'reason_code': 'keep_on_device',
      'poll_after_ms': 0,
      'retry_after': 86400,
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  final now = DateTime.utc(2026, 12, 2, 9);
  final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PhoneFirst.debugReset();
    SyncRateLimiter.instance.clear();
    SyncJobPoller.instance.resetForTesting(clock: () => now);
    dir = await Directory.systemTemp.createTemp('phone_first_kept_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => dir.path,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    SyncRateLimiter.instance.clear();
    SyncJobPoller.instance.resetForTesting();
    PhoneFirst.debugReset();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  Wal uploaded(String name, {int seconds = 60, bool hold = false}) => Wal(
        timerStart: nowSeconds - 3600,
        codec: BleAudioCodec.opus,
        seconds: seconds,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'phone',
        filePath: name,
        holdForUser: hold,
      )..jobId = 'job-$name';

  group('wire', () {
    test('a job status says kept_on_device by status or by reason code', () {
      expect(_kept('j').keptOnDevice, isTrue);
      expect(
          SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'queued', 'reason_code': 'keep_on_device'})
              .keptOnDevice,
          isTrue);
      expect(
          SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'processing', 'reason_code': 'allowance_held'})
              .keptOnDevice,
          isFalse);
    });

    test('a synchronous upload answer can carry kept_on_device', () {
      expect(PhoneFirst.isKeptOnDeviceBody('{"status":"kept_on_device","reason_code":"keep_on_device"}'), isTrue);
      expect(PhoneFirst.isKeptOnDeviceBody('{"job_id":"j","status":"queued","reason_code":"keep_on_device"}'), isTrue);
      expect(PhoneFirst.isKeptOnDeviceBody('{"job_id":"j","status":"queued","poll_after_ms":3000}'), isFalse);
      expect(PhoneFirst.isKeptOnDeviceBody('not json'), isFalse);
    });

    test('the header is advertised only when the phone can honour the answer', () {
      expect(PhoneFirst.headers(), isEmpty);
      expect(PhoneFirst.subscriptionHeaders(), isEmpty);
      PhoneFirst.update(active: true, capable: true);
      expect(PhoneFirst.headers(), {'X-Omi-Phone-First': '1'});
      expect(PhoneFirst.subscriptionHeaders(), {'X-Omi-Phone-First': '1'});
      // A phone that cannot transcribe still reads cloud_held_audio (contract §3).
      PhoneFirst.update(active: true, capable: false);
      expect(PhoneFirst.headers(), isEmpty);
      expect(PhoneFirst.subscriptionHeaders(), {'X-Omi-Phone-First': '1'});
      // The kill drops both.
      PhoneFirst.update(active: false, capable: true);
      expect(PhoneFirst.headers(), isEmpty);
      expect(PhoneFirst.subscriptionHeaders(), isEmpty);
    });

    test('a receipt wait may answer kept_on_device', () {
      expect(_kept('j').isSettled, isTrue);
      expect(SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'completed'}).isSettled, isTrue);
      expect(SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'processing'}).isSettled, isFalse);
    });

    test('the kept flag survives the WAL index', () {
      final wal = uploaded('a.bin')..keptForAllowance = true;
      expect(Wal.fromJson(wal.toJson()).keptForAllowance, isTrue);
      expect(Wal.fromJson(uploaded('b.bin').toJson()).keptForAllowance, isFalse);
      expect(uploaded('c.bin').toJson().containsKey('kept_for_allowance'), isFalse);
    });
  });

  group('reconciliation', () {
    test('kept_on_device keeps the recording on the phone for on-device transcription', () async {
      final listener = _Listener();
      final sync = LocalWalSyncImpl(listener,
          now: () => now,
          persistWals: (_) async {},
          jobStatusFetcher: (id) async => SyncJobFetch(SyncJobFetchOutcome.ok, _kept(id)));
      final file = await File('${dir.path}/kept.bin').writeAsBytes([1, 2, 3]);
      final wal = uploaded('kept.bin', hold: true)..allowanceHeldUntil = nowSeconds + 3600;
      sync.testWals = [wal];

      await sync.reconcileUploadedWals();

      expect(listener.acknowledgements, 0);
      expect(wal.status, WalStatus.miss);
      expect(wal.jobId, isNull);
      expect(wal.onDeviceOnly, isTrue);
      expect(wal.keptForAllowance, isTrue);
      expect(wal.capturedOnDeviceOnly, isFalse);
      expect(wal.holdForUser, isFalse);
      expect(wal.allowanceHeldUntil, 0);
      // Never re-uploaded on its own; the bytes stay for the runner.
      expect(isAutoUploadEligible(wal, nowSeconds: nowSeconds), isFalse);
      expect(isPhoneKeptWaiting(wal), isTrue);
      expect(phoneKeptSeconds([wal]), 60);
      expect(sync.keptForAllowanceWals, [wal]);
      expect(await file.readAsBytes(), [1, 2, 3]);
      await sync.stop();
    });

    test('an allowance_held answer is unchanged: it stays uploaded and shows it waits', () async {
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          jobStatusFetcher: (id) async => SyncJobFetch(
              SyncJobFetchOutcome.ok,
              SyncJobStatusResponse.fromJson({
                'job_id': id,
                'status': 'processing',
                'reason_code': 'allowance_held',
                'retry_after': 86400,
                'poll_after_ms': 300000,
              })));
      await File('${dir.path}/held.bin').writeAsBytes([1]);
      final wal = uploaded('held.bin');
      sync.testWals = [wal];
      await sync.reconcileUploadedWals();
      expect(wal.status, WalStatus.uploaded);
      expect(wal.keptForAllowance, isFalse);
      expect(wal.onDeviceOnly, isFalse);
      expect(wal.allowanceHeldUntil, greaterThan(nowSeconds));
      await sync.stop();
    });

    test('Use this month\'s minutes returns kept recordings to the cloud path, once', () async {
      final sync = LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {});
      final kept = uploaded('k1.bin');
      final transcribed = uploaded('k2.bin');
      sync.testWals = [kept, transcribed];
      await sync.keepOnPhoneForAllowance([kept, transcribed], sync.sessionGeneration);
      transcribed.onDeviceConversation = {'id': 'ondevice-k2'};
      kept.retryCount = 3;

      expect(await sync.releaseKeptAudioForUpload(), 1);
      expect(kept.onDeviceOnly, isFalse);
      expect(kept.keptForAllowance, isFalse);
      expect(kept.retryCount, 0);
      expect(isAutoUploadEligible(kept, nowSeconds: nowSeconds), isTrue);
      // Already transcribed on the phone: nothing to send.
      expect(transcribed.keptForAllowance, isTrue);
      expect(await sync.releaseKeptAudioForUpload(), 0);
      await sync.stop();
    });

    test('a failed release leaves allowance custody and retry evidence intact', () async {
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (rows) async {
            expect(isAutoUploadEligible(rows.single, nowSeconds: nowSeconds), isFalse);
            throw const FileSystemException('full');
          });
      final kept = uploaded('kept.bin')
        ..status = WalStatus.miss
        ..onDeviceOnly = true
        ..keptForAllowance = true
        ..retryCount = 3;
      sync.testWals = [kept];
      await expectLater(sync.releaseKeptAudioForUpload(), throwsA(isA<FileSystemException>()));
      expect(kept.processing, WalProcessing.phoneAllowance);
      expect(kept.retryCount, 3);
      expect(kept.onDeviceOnly, isTrue);
    });

    test('a reloaded file is protected until its original runner claim ends', () async {
      final sync = LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {});
      final kept = uploaded('same.bin');
      sync.testWals = [kept];
      await sync.keepOnPhoneForAllowance([kept], sync.sessionGeneration);
      sync.claimForOnDevice([kept]);
      sync.testWals = [Wal.fromJson(kept.toJson())];
      expect(await sync.releaseKeptAudioForUpload(), 0);
      sync.unclaimForOnDevice([kept]);
      expect(await sync.releaseKeptAudioForUpload(), 1);
      await sync.stop();
    });

    group('a record wait while the account is out of minutes', () {
      Wal waiting(String name) => uploaded(name)
        ..status = WalStatus.miss
        ..jobId = null
        ..noteRecordWait(nowSeconds: nowSeconds, longestServerHint: false);
      Wal stuck(String name) => waiting(name)
        ..onDeviceOnly = true
        ..capturedOnDeviceOnly = false
        ..keptForAllowance = true;

      Future<int> drain(Wal wal, UploadFilesResult Function() answer) async {
        SharedPreferencesUtil().uid = 'owner-a';
        PhoneFirst.update(active: true, capable: true);
        await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: now);
        var uploads = 0;
        final gate = SyncUploadGate(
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
              uploads++;
              return answer();
            });
        final sync = LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {}, uploadGate: gate);
        await File('${dir.path}/${wal.filePath}').writeAsBytes([1, 2, 3]);
        sync.testWals = [wal];
        await sync.syncAll();
        await sync.stop();
        return uploads;
      }

      test('the server is asked, and its kept_on_device answer lets the phone transcribe it', () async {
        final wal = waiting('kept.bin');
        expect(await drain(wal, UploadFilesResult.kept), 1);
        expect(wal.recordWaitCopy, isFalse);
        expect(wal.processing, WalProcessing.phoneAllowance);
      });

      test('a server that still holds the record keeps it waiting, never transcribed twice', () async {
        final wal = waiting('held.bin');
        final uploads = await drain(
            wal,
            () => throw const SyncUploadHttpException(503, 'pending',
                reasonCode: 'record_capture_pending', recordingWaitSeconds: 1800));
        expect(uploads, 1);
        expect(wal.recordWaitCopy, isTrue);
        expect(wal.processing, WalProcessing.cloud);
        expect(wal.processing.canRunLocally(overflowEnabled: true), isFalse);
      });

      test('a row an older build left stuck returns to the upload path on load', () async {
        final row = stuck('stuck.bin')..retryCount = walMaxAutoRetries;
        expect(row.processing, WalProcessing.phoneBackup);
        final loaded = Wal.fromJson(row.toJson());
        expect(loaded.recordWaitCopy, isTrue);
        expect(isAutoUploadEligible(loaded, nowSeconds: nowSeconds), isTrue);
        expect(await drain(loaded, UploadFilesResult.kept), 1);
        expect(loaded.processing, WalProcessing.phoneAllowance);
        expect(Wal.fromJson(loaded.toJson()).processing, WalProcessing.phoneAllowance);
      });

      test('other rows load unchanged', () {
        final plain = Wal.fromJson(waiting('plain.bin').toJson());
        expect((plain.recordWaitCopy, plain.processing), (true, WalProcessing.cloud));
        for (final change in <void Function(Wal)>[
          (wal) => wal.conversationId = 'conversation',
          (wal) => wal.keptForTranscriptRecovery = true,
          (wal) => wal.capturedOnDeviceOnly = true,
        ]) {
          final row = stuck('other.bin');
          change(row);
          final loaded = Wal.fromJson(row.toJson());
          expect(loaded.onDeviceOnly, isTrue);
          expect(loaded.processing, WalProcessing.phoneBackup);
        }
      });
    });

    group('known out of minutes (David 2026-12-01)', () {
      Future<(LocalWalSyncImpl, Wal, List<int>)> drain({required bool outOfMinutes}) async {
        SharedPreferencesUtil().uid = 'owner-a';
        PhoneFirst.update(active: true, capable: true);
        await PhoneFirst.recordAllowance(
            owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: outOfMinutes, at: now);
        final uploads = <int>[];
        final gate = SyncUploadGate(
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
              uploads.add(files.length);
              return UploadFilesResult.queued('job-1');
            });
        final sync = LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {}, uploadGate: gate);
        await File('${dir.path}/fresh.bin').writeAsBytes([1, 2, 3]);
        final wal = uploaded('fresh.bin')
          ..status = WalStatus.miss
          ..jobId = null;
        sync.testWals = [wal];
        await sync.syncAll();
        return (sync, wal, uploads);
      }

      test('a different account never inherits the previous zero balance', () async {
        PhoneFirst.update(active: true, capable: true);
        SharedPreferencesUtil().uid = 'first';
        await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: now);
        expect(PhoneFirst.knownOutOfMinutes(now), isTrue);
        SharedPreferencesUtil().uid = 'second';
        expect(PhoneFirst.knownOutOfMinutes(now), isFalse);
      });

      test('a free account known to be out keeps new audio on the phone without uploading it', () async {
        final (sync, wal, uploads) = await drain(outOfMinutes: true);
        expect(uploads, isEmpty);
        expect(wal.keptForAllowance, isTrue);
        expect(wal.onDeviceOnly, isTrue);
        expect(wal.status, WalStatus.miss);
        expect(isPhoneKeptWaiting(wal), isTrue);
        expect(await File('${dir.path}/fresh.bin').readAsBytes(), [1, 2, 3]);
        await sync.stop();
      });

      test('otherwise it uploads and the server decides', () async {
        final (sync, wal, uploads) = await drain(outOfMinutes: false);
        expect(uploads, [1]);
        expect(wal.keptForAllowance, isFalse);
        await sync.stop();
      });
    });

    test('a recording the runner is transcribing is not released', () async {
      final sync = LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {});
      final wal = uploaded('busy.bin');
      sync.testWals = [wal];
      await sync.keepOnPhoneForAllowance([wal], sync.sessionGeneration);
      sync.claimForOnDevice([wal]);
      expect(await sync.releaseKeptAudioForUpload(), 0);
      expect(wal.onDeviceOnly, isTrue);
      sync.unclaimForOnDevice([wal]);
      expect(await sync.releaseKeptAudioForUpload(), 1);
      await sync.stop();
    });
  });
}
