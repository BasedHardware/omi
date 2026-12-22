import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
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
