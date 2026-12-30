import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/phone_first/phone_return.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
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

    group('the way back to the cloud', () {
      late DateTime clock;
      late LocalWalSyncImpl sync;
      late Wal kept;
      Map<String, String> header() => PhoneReturn.headers([File('${dir.path}/kept.bin')]);

      setUp(() async {
        clock = now;
        PhoneFirst.update(active: true, capable: true);
        sync = LocalWalSyncImpl(_Listener(), now: () => clock, persistWals: (_) async {});
        kept = uploaded('kept.bin');
        sync.testWals = [kept];
        await sync.keepOnPhoneForAllowance([kept], sync.sessionGeneration);
      });
      tearDown(() => sync.stop());

      test('a recording the phone has not transcribed in 48 hours goes back once', () async {
        expect(header(), {'X-Omi-Phone-Return': 'ready'});
        clock = now.add(const Duration(hours: 47, minutes: 59));
        expect(await sync.giveBackUntranscribed(phoneCannot: false), 0);
        clock = now.add(const Duration(hours: 48));
        expect(await sync.giveBackUntranscribed(phoneCannot: false), 1);
        expect(isAutoUploadEligible(kept, nowSeconds: nowSeconds), isTrue);
        expect(header(), {'X-Omi-Phone-Return': 'used-late'});

        // The server keeps it again: no loop, whatever the phone can do.
        await sync.keepOnPhoneForAllowance([kept], sync.sessionGeneration);
        clock = now.add(const Duration(days: 30));
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 0);
        expect(kept.keptForAllowance, isTrue);
      });

      test('a phone that cannot transcribe gives it back at once', () async {
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 1);
        expect(kept.onDeviceOnly, isFalse);
        expect(header(), {'X-Omi-Phone-Return': 'used-cannot'});
      });

      test('giving it back starts the upload, without a tap or a new launch', () async {
        final coordinator = RecordingTransferCoordinator.instance;
        var drains = 0;
        coordinator.configure(
          reconcile: () async {},
          discover: () async {},
          refreshPending: () async {},
          drain: () async {
            drains++;
            return const RecordingTransferDrainResult.skipped();
          },
          autoUploadEnabled: () => true,
          connectivityChanges: const Stream<bool>.empty(),
          initiallyConnected: true,
        );
        addTearDown(coordinator.dispose);

        // A wake another test left before the coordinator was configured runs first.
        await pumpEventQueue();
        drains = 0;

        expect(await sync.giveBackUntranscribed(phoneCannot: false), 0);
        await pumpEventQueue();
        expect(drains, 0);
        expect(await sync.giveBackUntranscribed(phoneCannot: true, only: [kept]), 1);
        await pumpEventQueue();
        expect(drains, 1);
      });

      test('a recording the engine failed on says so', () async {
        expect(await sync.giveBackUntranscribed(phoneCannot: true, only: [kept]), 1);
        expect(header(), {'X-Omi-Phone-Return': 'used-failed'});
      });

      test('not while the runner has it, nor once it has text', () async {
        sync.claimForOnDevice([kept]);
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 0);
        expect(header(), {'X-Omi-Phone-Return': 'ready'});
        sync.unclaimForOnDevice([kept]);
        kept.onDeviceTranscript = {'session': 'ondevice-kept'};
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 0);
        kept.onDeviceTranscript = null;
        kept.onDeviceConversation = {'id': 'ondevice-kept'};
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 0);
      });

      test('a file kept while the clock was ahead does not wait for that date', () async {
        clock = now.subtract(const Duration(days: 30));
        expect(await sync.giveBackUntranscribed(phoneCannot: false), 1);
      });

      test('not while this month is known to be out of minutes', () async {
        SharedPreferencesUtil().uid = 'owner-a';
        await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: now);
        expect(await sync.giveBackUntranscribed(phoneCannot: false), 0);
        clock = now.add(const Duration(minutes: 1));
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 0);
      });

      test('a recording an older build kept goes back only when the phone cannot transcribe', () async {
        final old = uploaded('old.bin')
          ..status = WalStatus.miss
          ..onDeviceOnly = true
          ..keptForAllowance = true;
        sync.testWals = [old];
        expect(await sync.giveBackUntranscribed(phoneCannot: false), 0);
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 1);
      });

      test('the reader\'s own release counts as the one return', () async {
        expect(await sync.releaseKeptAudioForUpload(), 1);
        expect(header(), {'X-Omi-Phone-Return': 'used'});
      });

      test('a failed release is tried again', () async {
        final broken = LocalWalSyncImpl(
          _Listener(),
          now: () => clock,
          persistWals: (_) async => throw const FileSystemException('full'),
        )..testWals = [kept];
        await expectLater(broken.giveBackUntranscribed(phoneCannot: true), throwsA(isA<FileSystemException>()));
        expect(kept.keptForAllowance, isTrue);
        expect(header(), {'X-Omi-Phone-Return': 'ready'});
        expect(await sync.giveBackUntranscribed(phoneCannot: true), 1);
      });

      test('the mark goes with the file, and a phone that cannot transcribe says only what came back', () async {
        final file = await File('${dir.path}/kept.bin').writeAsBytes([1]);
        PhoneFirst.update(active: true, capable: false);
        expect(header(), isEmpty);
        await sync.giveBackUntranscribed(phoneCannot: true);
        await PhoneReturn.prune(dir);
        expect(header(), {'X-Omi-Phone-Return': 'used-cannot'});
        PhoneFirst.update(active: true, capable: true);
        await file.delete();
        await PhoneReturn.prune(dir);
        expect(header(), {'X-Omi-Phone-Return': 'ready'});
      });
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

    group('a linked recording the monthly allowance kept', () {
      var clock = now;
      final gates = <SyncUploadGate>[];
      setUp(() {
        clock = now;
        SyncJobPoller.instance.resetForTesting(clock: () => clock);
      });

      Wal linked(String name, {int age = 3600, int seconds = 60}) => Wal(
            timerStart: nowSeconds - age,
            codec: BleAudioCodec.opus,
            seconds: seconds,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: 'phone',
            filePath: name,
            conversationId: 'conversation-$name',
          );
      Wal kept(String name, {int age = 3600, int seconds = 60}) => linked(name, age: age, seconds: seconds)
        ..onDeviceOnly = true
        ..capturedOnDeviceOnly = false
        ..keptForAllowance = true
        ..retryCount = walMaxAutoRetries;
      Wal reload(Wal wal) => Wal.fromJson(wal.toJson());

      Future<void> read({required bool out}) async {
        SharedPreferencesUtil().uid = 'owner-a';
        PhoneFirst.update(active: true, capable: true);
        await PhoneFirst.recordAllowance(owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: out, at: clock);
      }

      /// A ledger over [wals] and the files of each request it sends; the app is suspended after
      /// [maxRequests].
      Future<(LocalWalSyncImpl, List<List<String>>)> ledger(List<Wal> wals,
          {UploadFilesResult Function()? answer, SyncJobFetch Function(String)? status, int maxRequests = 100}) async {
        final requests = <List<String>>[];
        late final LocalWalSyncImpl sync;
        final gate = SyncUploadGate(
            limiter: SyncRateLimiter.instance,
            clock: () => clock,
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
              requests.add([for (final file in files) file.uri.pathSegments.last]);
              if (requests.length >= maxRequests) sync.cancelSync();
              return (answer ?? () => UploadFilesResult.queued('job-${requests.length}'))();
            });
        gates.add(gate);
        sync = LocalWalSyncImpl(_Listener(),
            now: () => clock,
            persistWals: (_) async {},
            uploadGate: gate,
            jobStatusFetcher: status == null ? null : (id) async => status(id));
        for (final wal in wals) {
          await File('${dir.path}/${wal.filePath}').writeAsBytes([1, 2, 3]);
        }
        sync.testWals = wals;
        addTearDown(sync.stop);
        return (sync, requests);
      }

      test('stays while the account is out, through a restart and a new month', () async {
        await read(out: true);
        final fresh = linked('fresh.bin');
        final (sync, requests) = await ledger([fresh]);
        await sync.syncAll();
        final loaded = reload(fresh);
        expect(loaded.isLinkedAudioKept, isTrue);
        expect(loaded.processing.canRunLocally(overflowEnabled: true), isFalse);

        clock = DateTime.utc(2027, 1, 1, 9);
        await read(out: false);
        final (next, more) = await ledger([loaded]);
        await next.syncAll();
        expect([...requests, ...more], isEmpty);
        expect(loaded.isLinkedAudioKept, isTrue);
      });

      test('an upgrade sends it, but not one the server holds or one meant for this phone only', () async {
        await read(out: false);
        final stuck = kept('stuck.bin');
        final repair = kept('repair.bin', age: 7200)..keptForTranscriptRecovery = true;
        final proved = kept('proved.bin')..audioEvidence = WalAudioEvidence.serverAudio;
        final private = kept('private.bin')
          ..capturedOnDeviceOnly = true
          ..keptForAllowance = false;
        final chosen = kept('chosen.bin')..capturedOnDeviceOnly = true;
        final (sync, requests) = await ledger([stuck, repair, proved, private, chosen]);
        expect(await sync.releaseLinkedAudioForUpgrade(), 2);
        await sync.syncAll();
        expect(requests.expand((files) => files), unorderedEquals(['stuck.bin', 'repair.bin']));
        expect([proved, private, chosen].map((wal) => wal.onDeviceOnly), everyElement(isTrue));
      });

      test('an upgrade respects a choice to keep audio on this phone', () async {
        await read(out: false);
        final wal = kept('stuck.bin');
        final (sync, _) = await ledger([wal]);
        await SharedPreferencesUtil.rawPreferences!.setBool('onDeviceTranscription.keepEverythingOnDevice', true);
        expect(await sync.releaseLinkedAudioForUpgrade(), 0);
        expect(wal.isLinkedAudioKept, isTrue);
      });

      test('a limited plan sends only the newest that fit', () async {
        await read(out: false);
        final wals = [for (var i = 5; i > 0; i--) kept('r$i.bin', age: i * 86400)];
        final (sync, requests) = await ledger(wals);
        expect(await sync.releaseLinkedAudioForUpgrade(maxSeconds: 150), 2);
        await sync.syncAll();
        expect(requests.expand((files) => files), unorderedEquals(['r1.bin', 'r2.bin']));
        expect(wals.where((wal) => wal.isLinkedAudioKept).map((wal) => wal.filePath), ['r5.bin', 'r4.bin', 'r3.bin']);
      });

      test('a recording longer than what is left stays, and older ones that fit go', () async {
        final (sync, _) = await ledger([
          kept('long.bin', seconds: 3600),
          kept('older.bin', age: 9000, seconds: 300),
          kept('oldest.bin', age: 90000, seconds: 301),
        ]);
        expect(await sync.releaseLinkedAudioForUpgrade(maxSeconds: 600), 1);
        expect(sync.testWals.where((wal) => wal.onDeviceOnly).map((wal) => wal.filePath), ['long.bin', 'oldest.bin']);
        expect(await sync.releaseLinkedAudioForUpgrade(maxSeconds: 200), 0);
      });

      test('a resend the server completes at once settles a failed hold', () async {
        await read(out: false);
        final wal = linked('held.bin');
        final (sync, requests) = await ledger([wal],
            answer: () => UploadFilesResult.done(
                SyncLocalFilesResponse(newConversationIds: ['conversation'], updatedConversationIds: [])));
        await gates.last.deferFailedHold('held.bin');
        clock = clock.add(const Duration(days: 1, minutes: 1));
        await sync.syncAll();
        expect(requests, hasLength(1));
        expect(wal.status, WalStatus.synced);
        expect(gates.last.failedHold('held.bin'), isFalse);
      });

      test('this month\'s minutes take every unlinked recording and leave linked ones', () async {
        final unlinked = [
          for (final name in ['a.bin', 'b.bin']) kept(name, seconds: 7200)..conversationId = null
        ];
        final (sync, _) = await ledger([...unlinked, kept('linked.bin')]);
        expect(await sync.releaseKeptAudioForUpload(), 2);
        expect(sync.testWals.where((wal) => wal.onDeviceOnly).map((wal) => wal.filePath), ['linked.bin']);
      });

      test('a phone that can no longer transcribe sends everything it kept on an upgrade', () async {
        await read(out: false);
        final unlinked = kept('unlinked.bin')..conversationId = null;
        final (sync, _) = await ledger([unlinked, kept('linked.bin')]);
        expect(await sync.releaseLinkedAudioForUpgrade(includeUnlinked: true), 2);
        expect(sync.testWals.where((wal) => wal.onDeviceOnly), isEmpty);
      });

      test('a server that keeps it again is not asked on every plan read', () async {
        await read(out: false);
        final wal = kept('kept.bin');
        final (sync, requests) = await ledger([wal], answer: UploadFilesResult.kept);
        for (var i = 0; i < 3; i++) {
          await sync.releaseLinkedAudioForUpgrade();
          await sync.syncAll();
        }
        expect(requests, hasLength(1));
        expect(wal.isLinkedAudioKept, isTrue);
      });

      test('one the server already holds is sent once', () async {
        await read(out: false);
        final wal = kept('held.bin');
        final (sync, requests) = await ledger([wal],
            status: (id) => SyncJobFetch(
                SyncJobFetchOutcome.ok, SyncJobStatusResponse.fromJson({'job_id': id, 'status': 'completed'})));
        for (var i = 0; i < 3; i++) {
          await sync.releaseLinkedAudioForUpgrade();
          await sync.syncAll();
          clock = clock.add(const Duration(minutes: 5));
          await sync.reconcileUploadedWals();
        }
        expect(requests, hasLength(1));
        expect(wal.status, WalStatus.synced);
      });

      test('a restart midway sends only what was not sent', () async {
        await read(out: false);
        var wals = [kept('one.bin'), kept('two.bin', age: 90000)];
        final (first, before) = await ledger(wals, maxRequests: 1);
        expect(await first.releaseLinkedAudioForUpgrade(), 2);
        await first.syncAll();
        wals = wals.map(reload).toList();
        final (second, after) = await ledger(wals);
        await second.syncAll();
        expect([before, after], everyElement(hasLength(1)));
        expect([...before, ...after].expand((files) => files), unorderedEquals(['one.bin', 'two.bin']));
      });

      test('thousands released at once do not go ahead of a new recording', () async {
        await read(out: false);
        final backlog = [for (var i = 0; i < 3000; i++) kept('old$i.bin', age: 10 * 86400 + i * 60)];
        final (sync, requests) = await ledger([...backlog, linked('fresh.bin', age: 120)], maxRequests: 1);
        expect(await sync.releaseLinkedAudioForUpgrade(), 3000);
        await sync.syncAll();
        expect(requests, [
          ['fresh.bin']
        ]);
      });

      test('a held recording whose job fails stays here, retries daily and settles once accepted', () async {
        await read(out: false);
        var accepted = false;
        final wal = linked('held.bin');
        final expires = now.add(const Duration(minutes: 30));
        // The server answers a resend with the same job.
        final (sync, requests) = await ledger([wal],
            answer: () => UploadFilesResult.queued('job-1'),
            status: (id) {
              final held = clock.isBefore(expires);
              return SyncJobFetch(
                  SyncJobFetchOutcome.ok,
                  SyncJobStatusResponse.fromJson({
                    'job_id': id,
                    'status': accepted ? 'completed' : (held ? 'queued' : 'failed'),
                    if (held) 'reason_code': 'allowance_held',
                    'total_segments': 1,
                  }));
            });
        Future<void> pass() async {
          await sync.reconcileUploadedWals();
          await sync.resetExhaustedAutoRetries();
          await sync.syncAll();
        }

        await pass(); // Sent.
        clock = clock.add(const Duration(minutes: 10));
        await pass(); // Held by the server.
        expect(wal.allowanceHeld, isTrue);
        const days = 5;
        for (var hour = 0; hour < days * 24; hour++) {
          clock = clock.add(const Duration(hours: 1));
          await pass();
          expect(await File('${dir.path}/held.bin').exists(), isTrue);
          expect(wal.status, anyOf(WalStatus.miss, WalStatus.uploaded));
        }
        expect(requests.length, inInclusiveRange(days - 1, days + 1));
        accepted = true;
        for (var hour = 0; hour < 26; hour++) {
          clock = clock.add(const Duration(hours: 1));
          await pass();
        }
        expect(wal.status, WalStatus.synced);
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
