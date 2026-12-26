import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// The server answers four to six hours for an upload that waits behind its closed backlog release
/// (backend/utils/batch_pipeline/intake.py). Released apps must obey that without losing the phone's
/// copy, holding back a new recording, or missing the result.
class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  const oldUploads = 200;
  late Directory dir;
  late DateTime now;
  late Map<String, List<DateTime>> asked;
  late Set<String> completed;
  late List<String> uploaded;
  late LocalWalSyncImpl sync;

  int hintMs(String job) => (4 * 3600 + Random(job.hashCode).nextInt(2 * 3600)) * 1000;

  Wal old(int i) => Wal(
        timerStart: 1700000000 + i * 60,
        codec: BleAudioCodec.opus,
        seconds: 31,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: 'old_$i.bin',
      )
        ..jobId = 'old-$i'
        ..uploadedAt = now.subtract(const Duration(days: 30)).millisecondsSinceEpoch ~/ 1000;

  Future<SyncJobFetch> answer(String job) async {
    (asked[job] ??= []).add(now);
    // The exact fields of the server's answer, through the app's own parser.
    return SyncJobFetch(
      SyncJobFetchOutcome.ok,
      SyncJobStatusResponse.fromJson({
        'job_id': job,
        'status': completed.contains(job) ? 'completed' : 'processing',
        'lane': 'backfill',
        'total_files': 1,
        'total_segments': 2,
        'processed_segments': completed.contains(job) ? 2 : 1,
        'successful_segments': completed.contains(job) ? 2 : 0,
        'failed_segments': 0,
        'errors': <String>[],
        if (completed.contains(job))
          'result': {
            'new_memories': ['conversation-$job'],
            'updated_memories': <String>[],
            'failed_segments': 0,
            'total_segments': 2,
            'errors': <String>[],
          },
        'poll_after_ms': completed.contains(job) ? 0 : (job.startsWith('old') ? hintMs(job) : 3000),
      }),
    );
  }

  /// One reconcile pass every [step], the fastest cadence the app's own timer settles on.
  Future<void> passes(Duration total, {Duration step = const Duration(minutes: 1)}) async {
    final end = now.add(total);
    while (now.isBefore(end)) {
      now = now.add(step);
      await sync.reconcileUploadedWals();
    }
  }

  /// A new app process: status deadlines live in memory, so they start empty.
  LocalWalSyncImpl process() => LocalWalSyncImpl(
        _Listener(),
        now: () => now,
        persistWals: (_) async {},
        jobStatusFetcher: answer,
        uploadGate: SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          fairUseStatusLoader: () async => {'stage': 'none'},
          uploader: (
            files, {
            onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation,
          }) async {
            uploaded.addAll(files.map((f) => f.path.split('/').last));
            return UploadFilesResult.queued('new-job', pollAfterMs: 3000);
          },
        ),
      );

  int requests() => asked.values.fold(0, (sum, times) => sum + times.length);
  File file(Wal wal) => File('${dir.path}/${wal.filePath}');

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    now = DateTime(2026, 12, 25);
    asked = {};
    completed = {};
    uploaded = [];
    SyncRateLimiter.instance
      ..clear()
      ..clockForTesting = () => now;
    dir = await Directory.systemTemp.createTemp('held_backlog_poll_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
    await WalFileManager.init();
    sync = process();
    final wals = List.generate(oldUploads, old);
    for (final wal in wals) {
      await file(wal).writeAsBytes([1, 2, 3]);
    }
    sync.testWals = wals;
  });

  tearDown(() async {
    SyncRateLimiter.instance
      ..clear()
      ..clockForTesting = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  test('every old upload is asked about once, then not again for hours, also after a restart', () async {
    await passes(const Duration(minutes: 20));
    expect(requests(), oldUploads);
    await passes(const Duration(hours: 3, minutes: 30));
    expect(requests(), oldUploads, reason: 'the long hint holds; no 3 s or 20 s cadence');

    // A new process forgets the deadlines: one more round, then quiet again.
    sync = process()..testWals = sync.testWals;
    await passes(const Duration(minutes: 20));
    expect(requests(), 2 * oldUploads);
    await passes(const Duration(hours: 3, minutes: 30));
    expect(requests(), 2 * oldUploads);
  });

  test('the next round is spread and every upload keeps its file and its place', () async {
    await passes(const Duration(hours: 7));
    final second = [for (final times in asked.values) times[1]];
    expect(second, hasLength(oldUploads));
    for (final MapEntry(key: job, value: times) in asked.entries) {
      expect(times[1].difference(times[0]).inMilliseconds, greaterThanOrEqualTo(hintMs(job)));
    }
    final perMinute = <DateTime, int>{};
    for (final at in second) {
      perMinute[at] = (perMinute[at] ?? 0) + 1;
    }
    expect(perMinute.values.reduce(max), lessThan(SyncJobPoller.maxRequestsPerMinute));
    expect(perMinute.length, greaterThan(60));
    for (final wal in sync.testWals) {
      expect(wal.status, WalStatus.uploaded);
      expect(wal.retryCount, 0);
      expect(file(wal).existsSync(), isTrue);
    }
    expect(uploaded, isEmpty, reason: 'a long wait never uploads the same recording again');
  });

  test('a recording made during the wait uploads at once and its result is read on the short interval', () async {
    await passes(const Duration(minutes: 30));
    final before = requests();
    final fresh = Wal(
      timerStart: now.millisecondsSinceEpoch ~/ 1000 - 60,
      codec: BleAudioCodec.opus,
      seconds: 31,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'fresh.bin',
    );
    await file(fresh).writeAsBytes([4, 5, 6]);
    sync.testWals = [...sync.testWals, fresh];

    await sync.syncAll();
    expect(uploaded, ['fresh.bin']);
    expect(fresh.status, WalStatus.uploaded);
    expect(fresh.jobId, 'new-job');
    completed.add('new-job');
    await passes(SyncJobPoller.minimumInterval, step: SyncJobPoller.minimumInterval);
    expect(fresh.status, WalStatus.synced);
    expect(requests(), before + 1, reason: 'only the new upload was asked about');
  });

  test('a released upload is confirmed the same day and its file is kept until then', () async {
    SharedPreferencesUtil().autoRemoveSyncedCopies = true;
    SharedPreferencesUtil().autoRemoveSyncedCopiesDays = 1;
    await passes(const Duration(minutes: 30));
    // Two days of clean-up while nothing is confirmed.
    for (var day = 0; day < 2; day++) {
      await passes(const Duration(hours: 24), step: const Duration(minutes: 5));
      await sync.enforceSyncedCopyRetentionForTesting();
    }
    final wals = sync.testWals.toList();
    expect(wals, hasLength(oldUploads));
    expect(wals.every((wal) => wal.status == WalStatus.uploaded && wal.syncedAt == 0), isTrue);
    expect(wals.every((wal) => file(wal).existsSync()), isTrue);

    completed.addAll(asked.keys);
    final released = now;
    await passes(const Duration(hours: 6, minutes: 15));
    expect(wals.every((wal) => wal.status == WalStatus.synced), isTrue);
    expect(wals.every((wal) => file(wal).existsSync()), isTrue, reason: 'confirmation alone removes nothing');
    final latest = wals.map((wal) => wal.syncedAt).reduce(max);
    expect(
      latest - released.millisecondsSinceEpoch ~/ 1000,
      lessThanOrEqualTo(const Duration(hours: 6, minutes: 15).inSeconds),
    );
  });
}
