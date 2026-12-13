import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/wal_delete_confirmation.dart';
import 'package:omi/pages/settings/device/device_catching_up_card.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// An upload whose only unfinished units the server holds for good is answered `processing` with
/// reason `batch_unit_held`, forever (backend `utils/batch_pipeline/intake.py`). The phone keeps
/// its copy and keeps asking, slowly, but the recording is no longer shown as waiting.
class _Listener implements IWalSyncListener {
  int acknowledgements = 0;
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) => acknowledgements++;
}

/// The answer the server gives today (`backend/tests/fixtures/held_partial_status.json`).
Map<String, dynamic> _heldJson(String jobId) => {
      'job_id': jobId,
      'status': 'processing',
      'reason_code': 'batch_unit_held',
      'lane': 'backfill',
      'total_files': 1,
      'total_segments': 2,
      'processed_segments': 1,
      'successful_segments': 1,
      'failed_segments': 1,
      'errors': [],
      'result': {
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 1,
        'held_segments': 1,
        'total_segments': 2,
        'errors': [],
        'outcome': 'partial',
      },
      'poll_after_ms': 300000,
    };

SyncJobFetch _ok(Map<String, dynamic> json) =>
    SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse.fromJson(json));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late DateTime now;
  int seconds() => now.millisecondsSinceEpoch ~/ 1000;

  setUp(() async {
    now = DateTime.utc(2026, 12, 6, 9);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    dir = await Directory.systemTemp.createTemp('server_held_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => dir.path,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    SyncRateLimiter.instance.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  Wal uploaded(String name, {int length = 60}) => Wal(
        timerStart: seconds() - 3600,
        codec: BleAudioCodec.opus,
        seconds: length,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'phone',
        filePath: name,
        uploadedAt: seconds() - 600,
      )..jobId = 'job-$name';

  group('wire', () {
    test('the held answer is read from reason_code, and only on a processing answer', () {
      final held = SyncJobStatusResponse.fromJson(_heldJson('job-1'));
      expect(held.reasonCode, 'batch_unit_held');
      expect(held.serverHeld, isTrue);
      expect(held.isSettled, isFalse);
      expect(held.pollAfterMs, 300000);

      expect(SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'processing'}).serverHeld, isFalse);
      expect(
          SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'processing', 'reason_code': 'allowance_held'})
              .serverHeld,
          isFalse);
      expect(
          SyncJobStatusResponse.fromJson({'job_id': 'j', 'status': 'completed', 'reason_code': 'batch_unit_held'})
              .serverHeld,
          isFalse);
    });
  });

  group('reconciliation', () {
    test('a held answer marks the recording, keeps its file and handle, and never requeues it', () async {
      final listener = _Listener();
      var saves = 0;
      final sync = LocalWalSyncImpl(listener,
          now: () => now, persistWals: (_) async => saves++, jobStatusFetcher: (id) async => _ok(_heldJson(id)));
      final file = await File('${dir.path}/held.bin').writeAsBytes([1, 2, 3]);
      final wal = uploaded('held.bin');
      sync.testWals = [wal];

      await sync.reconcileUploadedWals();

      expect(wal.serverHeld, isTrue);
      expect(wal.status, WalStatus.uploaded);
      expect(wal.jobId, 'job-held.bin');
      expect(wal.retryCount, 0);
      expect(listener.acknowledgements, 0);
      expect(saves, greaterThan(0), reason: 'the mark is persisted');
      expect(await file.readAsBytes(), [1, 2, 3]);
      expect(walDeletionAllowed(wal), isFalse);
      await sync.stop();
    });

    test('a later completed answer settles a held recording through the normal path', () async {
      final listener = _Listener();
      var answer = _heldJson('job-done.bin');
      final sync = LocalWalSyncImpl(listener,
          now: () => now, persistWals: (_) async {}, jobStatusFetcher: (id) async => _ok(answer));
      await File('${dir.path}/done.bin').writeAsBytes([1]);
      final wal = uploaded('done.bin');
      sync.testWals = [wal];
      await sync.reconcileUploadedWals();
      expect(wal.serverHeld, isTrue);

      answer = {
        'job_id': 'job-done.bin',
        'status': 'completed',
        'total_segments': 2,
        'processed_segments': 2,
        'successful_segments': 2,
        'result': {'new_memories': <String>[], 'updated_memories': <String>[]},
      };
      now = now.add(SyncJobPoller.heldPollInterval);
      await sync.reconcileUploadedWals();

      expect(wal.status, WalStatus.synced);
      expect(wal.serverHeld, isFalse);
      expect(wal.jobId, isNull);
      expect(listener.acknowledgements, 1);
      await sync.stop();
    });

    test('a later plain processing answer clears the mark', () async {
      var answer = _heldJson('job-back.bin');
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now, persistWals: (_) async {}, jobStatusFetcher: (id) async => _ok(answer));
      await File('${dir.path}/back.bin').writeAsBytes([1]);
      final wal = uploaded('back.bin');
      sync.testWals = [wal];
      await sync.reconcileUploadedWals();
      expect(wal.serverHeld, isTrue);

      answer = {'job_id': 'job-back.bin', 'status': 'processing', 'poll_after_ms': 20000};
      now = now.add(SyncJobPoller.heldPollInterval);
      await sync.reconcileUploadedWals();

      expect(wal.serverHeld, isFalse);
      expect(wal.status, WalStatus.uploaded);
      expect(wal.jobId, 'job-back.bin');
      await sync.stop();
    });

    test('a failed answer after a hold still requeues, without the mark', () async {
      var answer = _heldJson('job-fail.bin');
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now, persistWals: (_) async {}, jobStatusFetcher: (id) async => _ok(answer));
      await File('${dir.path}/fail.bin').writeAsBytes([1]);
      final wal = uploaded('fail.bin');
      sync.testWals = [wal];
      await sync.reconcileUploadedWals();
      expect(wal.serverHeld, isTrue);

      answer = {'job_id': 'job-fail.bin', 'status': 'failed', 'total_segments': 1, 'failed_segments': 1};
      now = now.add(SyncJobPoller.heldPollInterval);
      await sync.reconcileUploadedWals();

      expect(wal.status, isNot(WalStatus.uploaded));
      expect(wal.serverHeld, isFalse);
      await sync.stop();
    });
  });

  group('polling', () {
    test('a held job is asked again after six hours, not every five minutes', () async {
      final poller = SyncJobPoller(clock: () => now);
      await poller.fetch('held', (id) async => _ok(_heldJson(id)));
      await poller.fetch('plain', (id) async => _ok({'job_id': id, 'status': 'processing', 'poll_after_ms': 300000}));

      now = now.add(const Duration(minutes: 6));
      expect(poller.dueForPass(['held', 'plain']), ['plain']);
      now = now.add(SyncJobPoller.heldPollInterval - const Duration(minutes: 7));
      expect(poller.dueForPass(['held']), isEmpty);
      now = now.add(const Duration(minutes: 1));
      expect(poller.dueForPass(['held']), ['held']);
    });

    test('a longer server hint still wins', () async {
      final poller = SyncJobPoller(clock: () => now);
      const day = Duration(hours: 24);
      await poller.fetch('held', (id) async => _ok({..._heldJson(id), 'poll_after_ms': day.inMilliseconds}));
      now = now.add(SyncJobPoller.heldPollInterval);
      expect(poller.dueForPass(['held']), isEmpty);
      now = now.add(day - SyncJobPoller.heldPollInterval);
      expect(poller.dueForPass(['held']), ['held']);
    });

    // A held job never leaves a receipt note, so a wait on it would only reopen every 20 s.
    test('a held job leaves the receipt long-poll, and a plain processing answer brings it back', () async {
      ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final waits = <List<String>>[];
      final ends = <Completer<void>>[];
      var held = true;
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          receiptWaitFetcher: (ids, abort) {
            waits.add([...ids]..sort());
            final end = Completer<void>();
            ends.add(end);
            // The server's wait ends without a note, as it does for a held job.
            return Future.any([abort, end.future]).then((_) => const SyncReceiptBatch({}, {}));
          },
          jobStatusFetcher: (id) async => _ok(held && id == 'job-held.bin'
              ? _heldJson(id)
              : {'job_id': id, 'status': 'processing', 'poll_after_ms': 20000}));
      await File('${dir.path}/held.bin').writeAsBytes([1]);
      await File('${dir.path}/active.bin').writeAsBytes([1]);
      final heldWal = uploaded('held.bin');
      sync.testWals = [heldWal, uploaded('active.bin')];
      sync.startReceiptWait((_) async {});
      await pumpEventQueue();
      expect(waits, [
        ['job-active.bin', 'job-held.bin']
      ]);

      await sync.reconcileUploadedWals();
      expect(heldWal.serverHeld, isTrue);
      ends.last.complete();
      await pumpEventQueue();
      expect(waits.last, ['job-active.bin'], reason: 'the next wait leaves the held job out');

      held = false;
      now = now.add(SyncJobPoller.heldPollInterval);
      await sync.reconcileUploadedWals();
      await pumpEventQueue();
      expect(heldWal.serverHeld, isFalse);
      expect(waits.last, ['job-active.bin', 'job-held.bin'], reason: 'clearing the mark reopens the wait with it');

      sync.stopReceiptWait();
      await pumpEventQueue();
      await sync.stop();
    });

    test('with only held jobs no receipt wait stays open', () async {
      ReliabilityExperiments.overrideForTesting({'receipt_long_poll'});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      var waits = 0;
      final ends = <Completer<void>>[];
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          receiptWaitFetcher: (ids, abort) {
            waits++;
            final end = Completer<void>();
            ends.add(end);
            return Future.any([abort, end.future]).then((_) => const SyncReceiptBatch({}, {}));
          },
          jobStatusFetcher: (id) async => _ok(_heldJson(id)));
      await File('${dir.path}/held.bin').writeAsBytes([1]);
      sync.testWals = [uploaded('held.bin')];
      sync.startReceiptWait((_) async {});
      await pumpEventQueue();
      await sync.reconcileUploadedWals();
      ends.last.complete();
      await pumpEventQueue();
      expect(waits, 1);

      // A restart with the saved mark opens none at all.
      final restarted = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          receiptWaitFetcher: (ids, abort) {
            waits++;
            return abort.then((_) => const SyncReceiptBatch({}, {}));
          },
          jobStatusFetcher: (id) async => _ok(_heldJson(id)));
      restarted.testWals = [uploaded('held.bin')..serverHeld = true];
      restarted.startReceiptWait((_) async {});
      await pumpEventQueue();
      expect(waits, 1);

      sync.stopReceiptWait();
      restarted.stopReceiptWait();
      await pumpEventQueue();
      await sync.stop();
      await restarted.stop();
    });
  });

  group('the recording', () {
    test('the mark survives a restart and is written only when set', () {
      final wal = uploaded('a.bin')..serverHeld = true;
      expect(wal.toJson()['server_held'], isTrue);
      expect(Wal.fromJson(wal.toJson()).serverHeld, isTrue);
      expect(uploaded('b.bin').toJson().containsKey('server_held'), isFalse);
    });

    test('setting or clearing the mark is a change the index save sees', () {
      final wal = uploaded('a.bin');
      final before = wal.persistentFingerprint;
      var dirty = 0;
      wal.addChangeListener((_) => dirty++);
      wal.serverHeld = true;
      expect(dirty, 1);
      expect(wal.persistentFingerprint, isNot(before));
      wal.serverHeld = false;
      expect(wal.persistentFingerprint, before);
    });

    test('the mark belongs to the uploaded handle: leaving uploaded clears it', () {
      final wal = uploaded('a.bin')..serverHeld = true;
      wal.status = WalStatus.miss;
      expect(wal.serverHeld, isFalse);
      wal.status = WalStatus.uploaded;
      expect(wal.serverHeld, isFalse);
      final stale = Wal.fromJson({...uploaded('c.bin').toJson(), 'status': 'miss', 'server_held': true});
      expect(stale.serverHeld, isFalse);
    });

    // The record wait belongs to a recording waiting on the phone and the held mark to an uploaded
    // one, so a saved row that names both keeps only the fields of its own status.
    test('record-wait fields and the held mark are saved and loaded without mixing', () {
      final at = seconds();
      const waitKeys = ['record_wait_copy', 'record_wait_long_answers', 'record_wait_until'];
      final both = {
        'record_wait_copy': true,
        'record_wait_long_answers': 4,
        'record_wait_until': at + 3600,
        'server_held': true,
      };

      final held = Wal.fromJson({...uploaded('a.bin').toJson(), ...both});
      expect(held.serverHeld, isTrue);
      expect(held.recordWaitCopy, isFalse);
      expect(held.recordWaitLongAnswers, 0);
      expect(held.recordWaitUntil, 0);
      expect(held.toJson()['server_held'], isTrue);
      for (final key in waitKeys) {
        expect(held.toJson().containsKey(key), isFalse, reason: key);
      }
      expect(Wal.fromJson(held.toJson()).persistentFingerprint, held.persistentFingerprint);

      final copy = Wal.fromJson({...uploaded('b.bin').toJson(), 'status': 'miss', ...both});
      expect(copy.serverHeld, isFalse);
      expect(copy.recordWaitCopy, isTrue);
      expect(copy.recordWaitLongAnswers, 4);
      expect(copy.recordWaitUntil, at + 3600);
      expect(copy.recordWaitHolds(at), isTrue);
      expect(walIsConversationCopy(copy), isTrue);
      expect(copy.toJson().containsKey('server_held'), isFalse);
      expect(Wal.fromJson(copy.toJson()).persistentFingerprint, copy.persistentFingerprint);

      // One recording through both: refused copy, accepted and then held, requeued and refused again.
      final wal = Wal.fromJson(copy.toJson())..status = WalStatus.uploaded;
      wal.serverHeld = true;
      final afterHold = Wal.fromJson(wal.toJson());
      expect(afterHold.serverHeld, isTrue);
      expect(afterHold.recordWaitCopy, isFalse);
      expect(afterHold.recordWaitLongAnswers, 0);
      expect(afterHold.recordWaitUntil, 0);
      afterHold.status = WalStatus.miss;
      afterHold.noteRecordWait(nowSeconds: at, longestServerHint: true);
      final afterRefusal = Wal.fromJson(afterHold.toJson());
      expect(afterRefusal.serverHeld, isFalse);
      expect(afterRefusal.recordWaitCopy, isTrue);
      expect(afterRefusal.recordWaitLongAnswers, 1);
      expect(afterRefusal.recordWaitUntil, 0);
      expect(afterRefusal.persistentFingerprint, afterHold.persistentFingerprint);
    });
  });

  group('display', () {
    test('a held recording is not waiting: no Transcribing seconds, no awaiting count, no stalled row', () {
      final held = uploaded('held.bin', length: 120)..serverHeld = true;
      final active = uploaded('active.bin', length: 30);
      final rows = [held, active];
      final views = WalDerivedViews(rows, clock: () => now);
      addTearDown(views.dispose);

      expect(views.pendingWorkAt(nowSeconds: seconds()), [active]);
      expect(views.stalledUploadsAt(nowSeconds: seconds()), isEmpty);
      expect(views.pendingSecondsByDayAt(nowSeconds: seconds()).values.fold(0, (a, b) => a + b), 30);
      expect(SyncPipelineAmounts.of(rows, nowSeconds: seconds()).processingSeconds, 30);
      expect(SyncPipelineAmounts.fromPending(views.pendingWorkAt(nowSeconds: seconds())).processingSeconds, 30);
      expect(uploadsAwaitingResults(views.uploaded), 1);
      expect(deviceCatchUpLocal(rows, now: now).pendingSeconds, 30);
      // Reconciliation still sees it, and it is still the phone's copy.
      expect(views.uploaded, containsAll([held, active]));
      expect(held.status, WalStatus.uploaded);
    });

    test('a held upload needs attention without retrying or losing audio custody', () {
      final held = uploaded('held.bin', length: 120)..serverHeld = true;
      final active = uploaded('active.bin', length: 30);
      expect(isAttentionSyncState(held.syncDisplayState), isTrue);
      expect(walRetryCanHelp(held), isFalse);
      expect(walDeletionAllowed(held), isFalse);
      expect(active.syncDisplayState, WalSyncDisplayState.uploaded);
      expect(RecordingBlock([held]).state, WalSyncDisplayState.transcriptionUnavailable);

      // The single-file sync page's Pending and Synced lists and their counts.
      final views = WalDerivedViews([held, active], clock: () => now);
      addTearDown(views.dispose);
      expect(views.legacyPending, [active]);
      expect(views.legacyPendingCount, 1);
      expect(views.synced, [held]);
      expect(views.syncedCount, 1);
      expect(views.attention, [held]);
      expect(views.displayCounts[WalSyncDisplayState.transcriptionUnavailable], 1);
      expect(views.displayCounts[WalSyncDisplayState.uploaded], 1);

      // A plain processing answer puts it back with the pending recordings.
      held.serverHeld = false;
      views.refresh();
      expect(held.syncDisplayState, WalSyncDisplayState.uploaded);
      expect(views.legacyPending, containsAll([held, active]));
      expect(views.synced, isEmpty);
      expect(views.syncedCount, 0);
      expect(views.attention, isEmpty);
    });

    test('a recording with a held file is not reported healthier than that file', () {
      final held = uploaded('held.bin')..serverHeld = true;
      final done = uploaded('done.bin')..status = WalStatus.synced;
      final active = uploaded('active.bin');
      expect(RecordingBlock([done, held]).representative, held);
      expect(RecordingBlock([held, done]).representative, held);
      expect(RecordingBlock([done, held]).state, WalSyncDisplayState.transcriptionUnavailable);
      expect(RecordingBlock([held, active]).representative, active, reason: 'a file still on its way outranks it');
      expect(RecordingBlock([done, done]).representative.serverHeld, isFalse);
    });

    test('deleting a synced recording that has a held file also names the server copy', () {
      final en = lookupAppLocalizations(const Locale('en'));
      final held = uploaded('held.bin')..serverHeld = true;
      final done = uploaded('done.bin')..status = WalStatus.synced;
      final keeps = en.deleteRecordingKeepsConversation;

      for (final block in [
        [held, done],
        [done, held],
      ]) {
        final copy = walDeleteConfirmation(en, block, notUploadedMessage: 'fallback', serverCancelPaused: false);
        expect(copy.title, en.deleteFromServerTitle);
        expect(copy.message, '${en.deleteFromServerMessage}\n\n$keeps');
      }
      // The server's cancel switch is off, or the held file has no job handle: no erasure promise.
      final paused = walDeleteConfirmation(en, [held, done], notUploadedMessage: 'fallback', serverCancelPaused: true);
      expect(paused.title, en.deleteWhileProcessingTitle);
      expect(paused.message, '${en.deleteWhileProcessingMessage}\n\n$keeps');
      final jobless = uploaded('jobless.bin')
        ..serverHeld = true
        ..jobId = null;
      final noHandle =
          walDeleteConfirmation(en, [jobless, done], notUploadedMessage: 'fallback', serverCancelPaused: false);
      expect(noHandle.message, '${en.deleteWhileProcessingMessage}\n\n$keeps');

      // Unchanged: a synced recording alone, and a selection with a file only on this phone.
      final plain = walDeleteConfirmation(en, [done], notUploadedMessage: 'fallback', serverCancelPaused: false);
      expect(plain.title, en.deleteRecording);
      expect(plain.message, keeps);
      final onlyHere = uploaded('here.bin')..status = WalStatus.miss;
      final loss =
          walDeleteConfirmation(en, [onlyHere, held, done], notUploadedMessage: 'fallback', serverCancelPaused: false);
      expect(loss.title, en.deleteRecording);
      expect(loss.message, 'fallback\n\n$keeps');
    });

    test('deleting a held recording is still confirmed as deleting an upload', () {
      final en = lookupAppLocalizations(const Locale('en'));
      final held = uploaded('held.bin')..serverHeld = true;
      final plain = uploaded('plain.bin');
      final heldCopy = walDeleteConfirmation(en, [held], notUploadedMessage: 'fallback', serverCancelPaused: false);
      final plainCopy = walDeleteConfirmation(en, [plain], notUploadedMessage: 'fallback', serverCancelPaused: false);
      expect(heldCopy.title, en.deleteFromServerTitle);
      expect(heldCopy.title, plainCopy.title);
      expect(heldCopy.message, plainCopy.message);
      expect(heldCopy.message, isNot(en.deleteRecordingKeepsConversation));
    });

    test('a held recording older than a day is not listed as stalled either', () {
      final held = uploaded('old.bin')
        ..uploadedAt = seconds() - 3 * 86400
        ..serverHeld = true;
      final views = WalDerivedViews([held], clock: () => now);
      addTearDown(views.dispose);
      expect(views.pendingWorkAt(nowSeconds: seconds()), isEmpty);
      expect(views.stalledUploadsAt(nowSeconds: seconds()), isEmpty);
      expect(uploadsAwaitingResults(views.uploaded), 0);
    });

    test('clearing the mark returns the recording to the waiting views', () {
      final wal = uploaded('back.bin')..serverHeld = true;
      final views = WalDerivedViews([wal], clock: () => now);
      addTearDown(views.dispose);
      expect(views.pendingWorkAt(nowSeconds: seconds()), isEmpty);
      wal.serverHeld = false;
      views.refresh();
      expect(views.pendingWorkAt(nowSeconds: seconds()), [wal]);
      expect(uploadsAwaitingResults(views.uploaded), 1);
    });
  });
}
