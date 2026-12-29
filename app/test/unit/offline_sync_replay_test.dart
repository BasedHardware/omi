import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/providers/synced_history_pager.dart' show walDisplaySynced;
import 'package:omi/services/wals/wal_history_summary.dart' show countColdHistory;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart' show serverSyncLookbackSeconds;
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/capture/virtual_capture_time.dart';
import '../support/custody_test_helpers.dart';
import '../support/refactor_flag_adapter.dart';
import 'l5_capture_committed_test.dart' show audioReceipt, receipt, wal, writeWal;

// From app/ on a bootstrapped checkout:
// flutter test --no-pub --dart-define=REPLAY_SEED=28165 test/unit/offline_sync_replay_test.dart
const _seed = int.fromEnvironment('REPLAY_SEED', defaultValue: 28165);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late VirtualClock clock;
  late LocalWalSyncImpl ledger;
  late File file;
  late List<int> bytes;
  late List<List<int>> posts;
  final saveError = StateError('interrupted index save');
  Object? refusal;
  final polls = <String>[];

  void trace(String event) => printOnFailure('seed=$_seed ${clock.now()} $event posts=${posts.length} polls=$polls');

  Future<void> restart({bool failSave = false}) async {
    trace('open ledger failSave=$failSave');
    ledger = await custodyLedger(
      now: clock.now,
      persist: failSave ? (_) async => throw saveError : null,
      gate: SyncUploadGate(
        clock: clock.now,
        limiter: SyncRateLimiter.instance,
        recordingWaits: RecordingWaitDeferrals(clock.now, persist: true),
        fairUseStatusLoader: () async => null,
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          posts.add(await files.single.readAsBytes());
          trace('post $recordingSessionId -> ${refusal ?? "queued"}');
          if (refusal != null) throw refusal!;
          return UploadFilesResult.queued('job');
        },
      ),
      fetch: (id) async {
        polls.add(id);
        trace('completed $id');
        return SyncJobFetch(SyncJobFetchOutcome.ok, SyncJobStatusResponse(jobId: id, status: 'completed'));
      },
    );
  }

  setUp(() async {
    dir = await custodyDirectory();
    await setRefactorFlags({'custody_durable_audio_release': true});
    clock = VirtualClock(DateTime.utc(2026, 12, 6, 12));
    posts = [];
    polls.clear();
    refusal = null;
    await restart();
  });

  tearDown(() async {
    SyncRateLimiter.instance.clear();
    AnalyticsManager.resetForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    await dir.delete(recursive: true);
  });

  Future<void> seed(Wal copy) async {
    file = await writeWal(dir, copy);
    bytes = await file.readAsBytes();
    ledger.testWals = [copy];
    await ledger.persistRetryMetadata(copy);
  }

  Future<void> check(WalStatus expected, int attempts) async {
    final row = (await ledger.getAllWals()).single;
    final pending = ledger.pendingWalsForRecording('session', through: clock.now());
    trace('${row.status} pending=$pending job=${row.jobId} syncedAt=${row.syncedAt}');
    expect(row.status, expected);
    if (expected != WalStatus.uploaded) expect(row.jobId, isNull);
    expect(row.isSyncing, isFalse);
    expect(posts, List.filled(attempts, bytes));
    expect(await ledger.getMissingWals(), hasLength(expected == WalStatus.miss ? 1 : 0));
    // Admission settles the capture-end count, but only proof starts retention.
    expect(pending, expected == WalStatus.uploaded || expected == WalStatus.synced ? 0 : 1);
    expect(row.syncedAt, expected == WalStatus.synced ? greaterThan(0) : equals(0));
    expect(await file.readAsBytes(), bytes);
  }

  Future<void> seedUpload() => seed(Wal(
        timerStart: clock.now().millisecondsSinceEpoch ~/ 1000 - 100,
        codec: BleAudioCodec.opus,
        seconds: 1,
        totalFrames: 1,
        storage: WalStorage.disk,
        status: WalStatus.miss,
        ownerUid: 'owner',
        recordingSessionId: 'session',
        device: 'omi',
        filePath: 'copy.bin',
      ));

  test('interrupted upload retries identical bytes, then respects escalating waits across restart', () async {
    await seedUpload();
    refusal = const SocketException('lost response');
    expect((await ledger.syncAll())?.localUploadFailures, 1);
    await check(WalStatus.miss, 1);
    await restart();
    await check(WalStatus.miss, 1);

    refusal =
        const SyncUploadHttpException(503, 'pending', reasonCode: 'record_capture_pending', recordingWaitSeconds: 1800);
    for (var answer = 1; answer <= 4; answer++) {
      await ledger.syncAll();
      await check(WalStatus.miss, answer + 1);
      final row = ledger.testWals.single;
      expect(row.recordWaitLongAnswers, answer);
      expect(row.retryCount, 0);
      final due = clock.now().add(answer == 4 ? const Duration(hours: 6) : Duration(minutes: 30 << (answer - 1)));
      if (answer == 1 || answer == 4) await restart();
      clock.advanceTo(due.subtract(const Duration(seconds: 1)));
      await ledger.syncAll();
      await check(WalStatus.miss, answer + 1);
      clock.advanceTo(due);
    }
    refusal = null;
    await ledger.syncAll();
    await check(WalStatus.uploaded, 6);
    await restart();
    await check(WalStatus.uploaded, 6);
    expect(ledger.testWals.single.jobId, 'job');
    await ledger.reconcileUploadedWals();
    await ledger.reconcileUploadedWals();
    expect(polls, ['job']);
    await restart();
    await check(WalStatus.synced, 6);
  });

  test('lookback rejection stops automatic retries but cannot settle capture end', () async {
    await seedUpload();
    refusal = const SyncRecoveryWindowExceededException();
    await ledger.syncAll();
    await check(WalStatus.outsideRecoveryWindow, 1);
    await restart();
    clock.advanceTo(clock.now().add(const Duration(days: 1)));
    await ledger.syncAll();
    await check(WalStatus.outsideRecoveryWindow, 1);
  });

  group('one too-old answer (VP-04)', () {
    final sent = <String>[];
    setUp(sent.clear);

    // classify_sync_lane: a 0 anywhere refuses the request as invalid_capture_time. Any other time
    // before 2024 reads as "now" (unless the server switches that off), then the oldest file decides
    // for the whole request.
    Future<Map<String, Wal>> drain(Map<String, int> starts, {bool clampsEarly = true, String? tapped}) async {
      final now = clock.now().millisecondsSinceEpoch ~/ 1000;
      final rows = {
        for (final MapEntry(key: name, value: start) in starts.entries)
          name: Wal(
            timerStart: start,
            codec: BleAudioCodec.opus,
            seconds: 1,
            totalFrames: 1,
            storage: WalStorage.disk,
            status: WalStatus.miss,
            ownerUid: 'owner',
            device: 'omi',
            filePath: '$name.bin',
          ),
      };
      ledger = await custodyLedger(
        now: clock.now,
        gate: SyncUploadGate(
          clock: clock.now,
          limiter: SyncRateLimiter.instance,
          fairUseStatusLoader: () async => null,
          uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async {
            posts.add(const []);
            for (final upload in files) {
              sent.add(upload.path.split('/').last.split('.').first);
            }
            if (files.any((upload) => starts[upload.path.split('/').last.split('.').first] == 0)) {
              throw const SyncInvalidCaptureTimeException(serverReason: 'invalid_capture_time');
            }
            for (final upload in files) {
              final start = starts[upload.path.split('/').last.split('.').first]!;
              final early = start < DateTime.utc(2024).millisecondsSinceEpoch ~/ 1000;
              if (!(early && clampsEarly) && now - start > serverSyncLookbackSeconds) {
                throw const SyncRecoveryWindowExceededException();
              }
            }
            return UploadFilesResult.queued('job');
          },
        ),
      );
      for (final row in rows.values) {
        await writeWal(dir, row);
      }
      ledger.testWals = rows.values.toList();
      tapped == null ? await ledger.syncAll() : await ledger.syncWal(wal: rows[tapped]!);
      return rows;
    }

    int daysAgo(int days) => clock.now().subtract(Duration(days: days)).millisecondsSinceEpoch ~/ 1000;
    final phoneIn2001 = DateTime.utc(2001).millisecondsSinceEpoch ~/ 1000;

    test('in a drain retires the old file, never one whose time is unknown or before 2024', () async {
      final rows = await drain({'old': daysAgo(90), 'unknown': 0, 'early': phoneIn2001});
      expect(rows['old']!.status, WalStatus.outsideRecoveryWindow);
      expect(rows['unknown']!.status, WalStatus.uploadRejected,
          reason: 'the server refuses 0, and it is retried daily');
      expect(rows['unknown']!.uploadRejectionReason, WalUploadRejection.invalidCaptureTime);
      expect(rows['early']!.status, WalStatus.uploaded, reason: 'the server reads it as now');
    });

    test('on a tapped recording leaves files of unknown time waiting', () async {
      final rows =
          await drain({'old': daysAgo(90), 'older': daysAgo(91), 'unknown': 0, 'early': phoneIn2001}, tapped: 'old');
      expect(posts, hasLength(1));
      expect(rows['old']!.status, WalStatus.outsideRecoveryWindow);
      expect(rows['older']!.status, WalStatus.outsideRecoveryWindow);
      expect(rows['unknown']!.status, WalStatus.miss);
      expect(rows['early']!.status, WalStatus.miss);
    });

    test('about files of unknown time puts them on the daily retry, behind new audio', () async {
      final starts = {'recent': daysAgo(3), 'unknown': 0, 'early': phoneIn2001};
      final rows = await drain(starts, clampsEarly: false);
      expect(rows['recent']!.status, WalStatus.uploaded);
      for (final name in ['unknown', 'early']) {
        expect(rows[name]!.status, WalStatus.uploadRejected);
        expect(File('${dir.path}/$name.bin').existsSync(), isTrue);
      }
      expect(posts.length, lessThanOrEqualTo(4));

      // Nothing is asked again within the day, however often a drain runs.
      sent.clear();
      for (var hour = 1; hour < 24; hour++) {
        clock.advanceTo(clock.now().add(const Duration(hours: 1)));
        await ledger.syncAll();
      }
      expect(sent, isEmpty);

      // Due again: newer and older dated audio goes first.
      clock.advanceTo(clock.now().add(const Duration(hours: 1)));
      final fresh = {'new': daysAgo(0) - 60, 'backlog': daysAgo(20)};
      starts.addAll(fresh);
      for (final MapEntry(key: name, value: start) in fresh.entries) {
        final row = Wal(
          timerStart: start,
          codec: BleAudioCodec.opus,
          seconds: 1,
          totalFrames: 1,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          ownerUid: 'owner',
          device: 'omi',
          filePath: '$name.bin',
        );
        await writeWal(dir, row);
        ledger.testWals = [...ledger.testWals, row];
      }
      await ledger.syncAll();
      expect(sent.take(2), ['new', 'backlog']);
      expect(sent.skip(2), unorderedEquals(['unknown', 'early']));

      // Daily for the first week, then weekly: never a hot loop.
      sent.clear();
      for (var day = 0; day < 28; day++) {
        clock.advanceTo(clock.now().add(const Duration(days: 1)));
        await ledger.syncAll();
        await ledger.syncAll();
      }
      expect(sent.where((name) => name == 'unknown').length, inInclusiveRange(7, 10));
      expect(sent.where((name) => name == 'early').length, inInclusiveRange(7, 10));
      expect(rows['unknown']!.status, WalStatus.uploadRejected);
    });

    test('on a tapped recording of unknown time is a daily retry too', () async {
      final rows = await drain({'unknown': 0, 'recent': daysAgo(3)}, clampsEarly: false, tapped: 'unknown');
      expect(rows['unknown']!.status, WalStatus.uploadRejected);
      expect(rows['recent']!.status, WalStatus.miss);
    });
  });

  for (final raw in [false, true]) {
    test('ring receipt stays out of conversation repair and retries across restart (raw=$raw)', () async {
      final start = clock.now().millisecondsSinceEpoch ~/ 1000 - 120;
      await seedUpload();
      final marker = await ledger.persistEmptyRingRecords(
          source: Wal(timerStart: start, codec: BleAudioCodec.opusFS320, seconds: 1, device: 'omi'),
          ringId: 7,
          start: 5,
          end: 6,
          admittedGeneration: ledger.sessionGeneration,
          raw: {
            if (raw) 5: Uint8List.fromList([1, 2, 3])
          });
      final stored = File('${dir.path}/${marker.filePath}');
      final original = await stored.readAsBytes();
      final cut = await ledger.finalizeAndSnapshotSession(sessionStartSeconds: start, recordingSessionId: 'session');
      await ledger.stampConversationSnapshot(cut!, 'conversation');
      expect(marker.conversationId, isNull);
      await ledger.stampConversationId(start, 'conversation');
      expect(marker.conversationId, isNull);

      // A previous version may already have stamped the marker before the close.
      marker.conversationId = 'conversation';
      final outcome = await ledger.confirmSessionTranscription(start, 'conversation');
      expect(outcome.kept, 1, reason: 'only the actual audio needs repair');
      expect(marker.status, WalStatus.synced);
      expect(marker.keptForTranscriptRecovery, isFalse);

      // Replay the old broken state, both as a live row and through the persisted index.
      marker
        ..status = WalStatus.miss
        ..keptForTranscriptRecovery = true;
      expect(ledger.getSessionWals(start), hasLength(1));
      expect(ledger.getSessionUnsyncedWals(start), hasLength(1));
      expect(isAutoUploadEligible(marker), isFalse);
      expect(await ledger.syncWal(wal: marker), isNull);
      expect(posts, isEmpty);
      await ledger.persistRetryMetadata(marker);
      await restart();
      final restored = ledger.testWals.singleWhere((w) => w.filePath == marker.filePath);
      expect(restored.status, WalStatus.synced);
      expect(restored.syncedAt, 0);
      expect(restored.conversationId, isNull);
      expect(restored.keptForTranscriptRecovery, isFalse);
      expect(restored.fileSha256, marker.fileSha256);
      expect(restored.needsAudioProofForCleanup, isTrue);
      expect(await ledger.getMissingWals(), hasLength(1));
      await ledger.syncAll();
      expect(posts, [bytes]);
      expect(await ledger.hasDurableWal(restored, admittedGeneration: ledger.sessionGeneration), isTrue);
      expect(await stored.readAsBytes(), original);
    });
  }

  test('only Delete everything clears a raw receipt that an old close marked missing', () async {
    final marker = await ledger.persistEmptyRingRecords(
        source: Wal(timerStart: 1000, codec: BleAudioCodec.opusFS320, seconds: 1, device: 'omi'),
        ringId: 7,
        start: 5,
        end: 6,
        admittedGeneration: ledger.sessionGeneration,
        raw: {
          5: Uint8List.fromList([1, 2, 3])
        });
    final stored = File('${dir.path}/${marker.filePath}');
    final history = countColdHistory([marker]);
    expect(history.syncedRows, 0);
    expect(history.amounts.unconfirmedCount, 1);
    expect(walDisplaySynced(marker), isFalse);
    await ledger.deleteWal(marker);
    expect(stored.existsSync(), isTrue);
    marker.status = WalStatus.miss;
    await ledger.deleteAllPendingWals();
    await ledger.deleteAllSyncedWals();
    expect(ledger.testWals, [marker]);
    expect(stored.existsSync(), isTrue);
    await ledger.deleteAllSyncedWals(includeUnconfirmed: true);
    expect(ledger.testWals, isEmpty);
    expect(stored.existsSync(), isFalse);
  });

  test('a raw pendant record outlives every cleanup and sign-out, and goes with the account', () async {
    final source = Wal(timerStart: 1000, codec: BleAudioCodec.opusFS320, seconds: 1, device: 'omi');
    final marker = await ledger.persistEmptyRingRecords(
        source: source,
        ringId: 7,
        start: 5,
        end: 6,
        admittedGeneration: ledger.sessionGeneration,
        raw: {5: Uint8List.fromList(List.filled(444, 9))});
    final stored = File('${dir.path}/${marker.filePath}');
    expect(marker.ownerUid, 'owner');
    clock.advanceTo(clock.now().add(const Duration(days: 400)));
    await restart();
    expect(await ledger.applySyncedCopyRetention(), 0);
    expect(storageClearTargets(ledger.testWals, StorageClearScope.uploaded), isEmpty);
    expect(stored.existsSync(), isTrue);
    await ledger.syncAll();
    expect(posts, isEmpty, reason: 'never uploaded');

    SharedPreferencesUtil().uid = 'someone-else';
    await restart();
    expect(ledger.testWals, isEmpty, reason: 'another account never sees it');
    expect(stored.existsSync(), isTrue);
    expect(await ledger.purgeAccountWals('owner'), 1);
    expect(stored.existsSync(), isFalse);
  });

  group('a raw pendant record written but not indexed before a crash', () {
    Iterable<File> markers() => dir.listSync().whereType<File>().where((file) => file.path.endsWith('.ring-empty'));

    Future<File> crash(String owner) async {
      final before = {for (final file in markers()) file.path};
      SharedPreferencesUtil().uid = owner;
      await restart(failSave: true);
      await expectLater(
          ledger.persistEmptyRingRecords(
              source: Wal(timerStart: 1000, codec: BleAudioCodec.opusFS320, seconds: 1, device: 'omi'),
              ringId: 7,
              start: 5,
              end: 6,
              admittedGeneration: ledger.sessionGeneration,
              raw: {5: Uint8List.fromList(List.filled(444, 9))}),
          throwsA(anything));
      return markers().singleWhere((file) => !before.contains(file.path));
    }

    late File doomed, torn, foreign, junk;
    setUp(() async {
      doomed = await crash('owner');
      final whole = await doomed.readAsBytes();
      torn = File('${dir.path}/custody_empty_torn.ring-empty');
      await torn.writeAsBytes(whole.sublist(0, whole.length - 200));
      foreign = await crash('someone-else');
      junk = File('${dir.path}/custody_empty_junk.ring-empty');
      await junk.writeAsBytes([0xff, 0xfe, 0, 1]);
      await restart();
      expect(ledger.testWals, isEmpty, reason: 'nothing leads to the files');
    });

    void checkFiles() {
      expect(doomed.existsSync(), isFalse);
      expect(torn.existsSync(), isFalse, reason: 'cut short, it still names its owner');
      expect(foreign.existsSync(), isTrue, reason: 'another account');
      expect(junk.existsSync(), isTrue, reason: 'names nobody');
    }

    test('goes with its account, and no other account loses one', () async {
      expect(await ledger.purgeAccountWals('owner'), 2);
      checkFiles();
      expect(await ledger.purgeAccountWals('owner'), 0);
    });

    test('goes at the next start when the deletion was interrupted', () async {
      await saveDeletedAccountUids(['owner']);
      // The app's own start: the ledger the other tests open is the background worker's.
      final started = LocalWalSyncImpl(CustodyListener(), now: clock.now, freeDiskBytes: () async => 4 << 30);
      addTearDown(started.stop);
      started.start();
      await started.walReady;
      await started.deletedAccountReceiptPurgeForTesting;
      checkFiles();
    });
  });

  test('duplicate suffix and transcript leave a one-frame hole until durable replay', () async {
    final copy = wal();
    await seed(copy);
    final gap = 1 + Random(_seed).nextInt(copy.totalFrames - 2);
    trace('gap=[$gap, ${gap + 1})');
    final suffix = audioReceipt(gap + 1, copy.totalFrames);
    for (final event in [suffix, suffix, receipt(0, copy.totalFrames), audioReceipt(0, gap)]) {
      await ledger.recordCustodyReceipt(event, owner: 'owner');
      await check(WalStatus.miss, 0);
    }

    await restart(failSave: true);
    await check(WalStatus.miss, 0);
    // The manifest commits, but the index cannot yet record the release.
    await expectLater(
      ledger.recordCustodyReceipt(audioReceipt(gap, gap + 1), owner: 'owner'),
      throwsA(same(saveError)),
    );
    await check(WalStatus.miss, 0);
    await restart();
    await check(WalStatus.miss, 0);
    await ledger.syncWal(wal: ledger.testWals.single);
    await check(WalStatus.synced, 0);
    await restart();
    await check(WalStatus.synced, 0);
  });
}
