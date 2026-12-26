// Production-scale invariants for every foreground hot path over the WAL ledger and transcripts.
//
// Unit tests usually run at N=5, where an O(N)-per-tick or O(N^2)-per-drain regression costs
// microseconds; a real phone holds ~6,800 WALs and 1,000+ transcript segments, where the same
// regression drops 120 Hz frames on iOS. Each case here runs the hot path at N_small=20 and
// N_large=6,800 (or 1,000 segments) and asserts deterministic operation counts only (no wall
// clock), so it never flakes on a busy runner. Extend this file when you fix a new hot path.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';
import 'package:shared_preferences_platform_interface/types.dart';

import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/settings/device/device_catching_up_card.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_active_slices.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/widgets/transcript.dart';

const nSmall = 20;
const nLarge = 6800;
const sizes = [nSmall, nLarge];

/// A missing phone WAL that counts reads of its sort key and identity comparisons.
class _Row extends Wal {
  _Row(int i, {int? start, super.seconds = 10, super.status = WalStatus.miss})
      : super(
            timerStart: start ?? 1735689600 + i * 10,
            codec: BleAudioCodec.opus,
            storage: WalStorage.disk,
            device: 'phone',
            filePath: 'audio_row_$i.bin');

  static int startReads = 0;
  @override
  int get timerStart {
    startReads++;
    return super.timerStart;
  }

  static int equalityChecks = 0;
  @override
  bool operator ==(Object other) {
    equalityChecks++;
    return identical(this, other);
  }

  static int hashReads = 0;
  @override
  int get hashCode {
    hashReads++;
    return identityHashCode(this);
  }
}

class _Service extends Fake implements IWalService {
  final rows = <Wal>[];
  @override
  dynamic getSyncs() => this;
  Future<List<Wal>> getAllWals() async => List.of(rows);
  @override
  void subscribe(IWalServiceListener subscription, Object context) {}
  @override
  void unsubscribe(Object context) {}
}

class _Monitor extends CaptureWedgeMonitor {
  _Monitor()
      : super(
            featureGate: () async => true,
            track: (_, __) {},
            bleRetry: (_) async {},
            appBuild: () => '1',
            platform: () => 'ios');
  @override
  Future<void> observeCaptureStall(CaptureStallSnapshot snapshot) async {}
  int backlogCount = 0;
  @override
  void observeWalBacklog({required int pendingCount, required DateTime? oldestPendingAt, int pendingSeconds = 0}) {
    backlogCount = pendingCount;
    super.observeWalBacklog(
        pendingCount: pendingCount, oldestPendingAt: oldestPendingAt, pendingSeconds: pendingSeconds);
  }
}

class _NoopListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// Counts writes of the recording waits, each of which encodes every wait.
class _WaitWrites extends SharedPreferencesStorePlatform {
  _WaitWrites(this.inner);
  final SharedPreferencesStorePlatform inner;
  int count = 0;

  @override
  Future<bool> setValue(String valueType, String key, Object value) {
    if (key.contains(recordingWaitsKey)) count++;
    return inner.setValue(valueType, key, value);
  }

  @override
  Future<bool> remove(String key) => inner.remove(key);
  @override
  Future<bool> clear() => inner.clear();
  @override
  Future<Map<String, Object>> getAll() => inner.getAll();
  @override
  Future<bool> clearWithParameters(ClearParameters parameters) => inner.clearWithParameters(parameters);
  @override
  Future<Map<String, Object>> getAllWithParameters(GetAllParameters parameters) =>
      inner.getAllWithParameters(parameters);
}

class _Cold implements WalColdHistory {
  _Cold(this.rows);
  final List<Wal> rows;
  @override
  bool get hasColdHistory => true;
  @override
  int get coldHistoryRevision => 1;
  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) async {
    final start = after == null ? 0 : rows.indexWhere((w) => w.filePath == after.rowKey) + 1;
    final page = rows.skip(start).take(limit).toList();
    final more = start + page.length < rows.length;
    return WalColdPage(page, next: more ? (timerStart: page.last.timerStart, rowKey: page.last.filePath!) : null);
  }

  @override
  Future<T> coldHistorySummary<T>(T Function(List<Wal> rows) summarize) async => summarize(rows);
}

class _HeldTimer implements Timer {
  _HeldTimer(List<void Function()> held, void Function() callback) {
    held.add(() {
      if (isActive) callback();
    });
  }
  @override
  bool isActive = true;
  @override
  int get tick => 0;
  @override
  void cancel() => isActive = false;
}

/// Iterable that counts how many elements its consumers pull.
class _CountingTexts extends Iterable<String> {
  _CountingTexts(this._texts);
  final List<String> _texts;
  int reads = 0;
  @override
  Iterator<String> get iterator => _texts.map((t) {
        reads++;
        return t;
      }).iterator;
}

Future<SyncProvider> _provider(_Service service, [_Monitor? observer]) async {
  final monitor = observer ?? _Monitor();
  final provider = SyncProvider(walService: service, startBackgroundSync: false, captureWedgeMonitor: monitor);
  addTearDown(monitor.dispose);
  addTearDown(provider.dispose);
  await provider.initialized;
  await provider.refreshWals();
  return provider;
}

int _missingSecondsFold(List<Wal> rows) =>
    rows.fold(0, (sum, w) => w.status != WalStatus.miss || walIsConversationCopy(w) ? sum : sum + w.seconds);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  // PR #28961: Settings read `missingWalsInSeconds` on every rebuild, which sorted the whole missing list.
  group('1. Settings totals (missingWalsInSeconds, WalDerivedViews)', () {
    for (final n in sizes) {
      test('$n missing WALs: 100 reads and 20 removals never materialize the sorted missing list', () async {
        final service = _Service()..rows.addAll(List.generate(n, _Row.new));
        final provider = await _provider(service);
        _Row.startReads = 0;
        for (var i = 0; i < 100; i++) {
          expect(provider.missingWalsInSeconds, n * 10);
        }
        expect(_Row.startReads, 0, reason: 'repeated reads never sort by start');
        for (var i = 0; i < 20 && service.rows.isNotEmpty; i++) {
          service.rows.removeAt((i * 7919) % service.rows.length);
          await provider.refreshWals();
          expect(provider.missingWalsInSeconds, _missingSecondsFold(service.rows), reason: 'parity after removal $i');
        }
        expect(provider.derivedWals.missingMaterializedForTesting, isFalse);
      });
    }
  });

  // PR #28961/#29006: every 1 s upload tick rescanned the backlog, blocks and stall snapshot.
  group('2. Background drain ticks (_refreshWals, _BacklogBlocks, CaptureStallSnapshotBuilder)', () {
    Future<int> measureDrainTickVisits(int n) async {
      final service = _Service()..rows.addAll(List.generate(n, _Row.new));
      final monitor = _Monitor();
      final provider = await _provider(service, monitor);
      final before = provider.refreshRowsVisitedForTesting;
      for (var i = 0; i < 20; i++) {
        service.rows.removeAt(i.isEven ? 0 : (i * 211) % service.rows.length);
        await provider.refreshWals();
        expect(provider.backlogChangesForTesting, lessThan(3));
        expect(provider.stallBuilderForTesting.entriesCopiedForTesting, lessThan(200));
      }
      final visited = provider.refreshRowsVisitedForTesting - before;
      expect(visited, greaterThan(0));
      expect(visited, lessThan(200), reason: 'a rescan per tick would visit 20 x $n rows');
      final newest = service.rows.toList()..sort((a, b) => b.timerStart.compareTo(a.timerStart));
      expect(monitor.backlogCount, groupRecordingBlocks(newest).length, reason: 'delta matches a full rescan');
      return visited;
    }

    for (final n in sizes) {
      test('$n WALs: 20 single-WAL removals visit O(changes) rows, independent of N', () async {
        await measureDrainTickVisits(n);
      });
    }
    test('tick work at N=$nLarge equals tick work at N=$nSmall', () async {
      final smallVisited = await measureDrainTickVisits(nSmall);
      final largeVisited = await measureDrainTickVisits(nLarge);
      expect(largeVisited, smallVisited);
    });
  });

  // PR #29006: Device Catching Up dated and sorted all history to show one day's span.
  group('3. Device Catching Up (deviceCatchUpLocal)', () {
    final first = DateTime(2026, 10, 1, 8).millisecondsSinceEpoch ~/ 1000;
    List<Wal> history(int n) => [
          for (var i = 0; i < n; i++)
            _Row(i,
                start: first + ((i * 7919) % 60) * 86400 + (i % 113) * 450 + (i % 4) * 60, seconds: 60 + (i % 9) * 30),
        ];

    for (final n in sizes) {
      test('$n WALs over 60 days: span equals the full-sort reference with O(1) key reads per row', () {
        final rows = history(n);
        final now = DateTime.fromMillisecondsSinceEpoch((first + 61 * 86400) * 1000);
        final expected = pendingCatchUpSpan([
          for (final w in rows)
            (
              DateTime.fromMillisecondsSinceEpoch(w.timerStart * 1000),
              DateTime.fromMillisecondsSinceEpoch((w.timerStart + w.seconds) * 1000)
            )
        ]);
        _Row.startReads = 0;
        final local = deviceCatchUpLocal(rows, now: now, alreadyCollapsed: true);
        expect((local.start, local.end), expected);
        expect(local.pendingSeconds, rows.fold(0, (sum, w) => sum + w.seconds));
        // Sorting the WALs themselves would read the key 2 x N log N times.
        expect(_Row.startReads, lessThanOrEqualTo(4 * n));
        _Row.startReads = 0;
        deviceCatchUpLocal(rows, now: now, alreadyCollapsed: true);
        expect(_Row.startReads, 0, reason: 'a progress tick with the same list reuses the memo');
      });
    }
  });

  // PR #29006: every 1 s batch re-ran admits() over the whole admitted backlog (55-81 ms per batch on iOS).
  group('4. Upload drain over an admitted backlog (LocalWalSyncImpl._syncAll)', () {
    late Directory tempDir;
    setUp(() async {
      tempDir = await Directory.systemTemp.createTemp('scale_invariants_drain_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      await WalFileManager.init();
      SyncRateLimiter.instance.clear();
    });
    tearDown(() async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
      SyncRateLimiter.instance.clear();
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    });

    /// [n] WALs of [n] ~/ 20 recordings, each upload answered by [answer].
    Future<LocalWalSyncImpl> backlog(int n, RecordingWaitDeferrals deferrals, DateTime Function() now,
        FutureOr<void> Function(int upload) answer) async {
      final bytes = List<int>.filled(32, 1);
      var uploads = 0;
      final gate = SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          await answer(++uploads);
          return UploadFilesResult.queued('job-$uploads');
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
        clock: now,
        recordingWaits: deferrals,
      );
      final sync = LocalWalSyncImpl(_NoopListener(), uploadGate: gate, now: now);
      sync.testWals = [
        for (var i = 0; i < n; i++)
          Wal(
            timerStart: 1791000000 + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            totalFrames: 6000,
            sampleRate: 16000,
            channel: 1,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: 'omi-1',
            filePath: 'audio_held_$i.bin',
            conversationId: 'c-${i ~/ 20}',
            recordingSessionId: 's-${i ~/ 20}',
          ),
      ];
      for (var i = 0; i < n; i++) {
        File('${tempDir.path}/audio_held_$i.bin').writeAsBytesSync(bytes);
      }
      return sync;
    }

    // iPhone checkup 2026-12-22: a refused backlog cost 11% of locked CPU. Every pass that ran out of work read
    // the whole ledger once more, hashed two wait keys per WAL each time, and wrote every wait on each answer.
    for (final n in sizes) {
      test('$n WALs the server keeps asking to wait: one scan a pass, one wait write per window', () async {
        SharedPreferences.setMockInitialValues({'uid': 'held-owner'});
        await SharedPreferencesUtil.init();
        final writes = _WaitWrites(SharedPreferencesStorePlatform.instance);
        SharedPreferencesStorePlatform.instance = writes;
        var now = DateTime.utc(2026, 12, 22, 3);
        final waits = RecordingWaitDeferrals(() => now, persist: true);
        final recordings = n ~/ 20;
        final sync = await backlog(n, waits, () => now, (_) {
          now = now.add(const Duration(milliseconds: 20));
          throw const SyncUploadHttpException(503, 'wait',
              reasonCode: recordCapturePending, recordingWaitSeconds: RecordingWaitDeferrals.maxServerWaitSeconds);
        });
        LocalWalSyncImpl.drainPendingChecksForTesting = 0;
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        // Real timers follow the wall clock: hold the write window's timer and fire it by hand.
        final windows = <void Function()>[];
        await runZoned(sync.syncAll,
            zoneSpecification: ZoneSpecification(
                createTimer: (self, parent, zone, duration, callback) =>
                    duration > const Duration(seconds: 1) && duration <= RecordingWaitDeferrals.saveWindow
                        ? _HeldTimer(windows, callback)
                        : parent.createTimer(zone, duration, callback)));

        expect(waits.hasActiveWaits, isTrue);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1,
            reason: '$recordings refusals: no wait has ended, so nothing is worth a second look');
        expect(LocalWalSyncImpl.drainPendingChecksForTesting, lessThan(5 * n + 20));
        expect(writes.count, 1, reason: 'the first wait at once (was $recordings)');
        expect(windows, hasLength(recordings > 1 ? 1 : 0), reason: 'the rest share one window');
        for (final close in windows) {
          close();
        }
        await pumpEventQueue();
        expect(writes.count, recordings > 1 ? 2 : 1);
        final restarted = RecordingWaitDeferrals(() => now, persist: true);
        for (final wal in sync.testWals) {
          final group = RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(wal));
          expect(restarted.isWaiting(group), isTrue, reason: 'every wait is durable once the window closes');
        }

        // Every later pass while they all wait: one scan, no hashing, no write, no request.
        final hashes = RecordingWaitDeferrals.keyHashesForTesting;
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;
        for (var pass = 0; pass < 3; pass++) {
          now = now.add(const Duration(seconds: 1));
          await sync.syncAll();
        }
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 3);
        expect(RecordingWaitDeferrals.keyHashesForTesting - hashes, 0, reason: 'was 2 x $n per scan');
        expect(writes.count, recordings > 1 ? 2 : 1);
      }, timeout: const Timeout(Duration(minutes: 3)));
    }

    for (final n in sizes) {
      test('$n admitted WALs: 10 batches with per-batch wait mutations scan the backlog at most once', () async {
        final now = DateTime.utc(2026, 12, 6, 12);
        final deferrals = RecordingWaitDeferrals(() => now);
        final uploaded = <String>[];
        late LocalWalSyncImpl sync;
        final gate = SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async {
            final name = files.first.uri.pathSegments.last;
            uploaded.add(name);
            // A recording wait recorded on every completed batch, as on a busy backlog.
            await deferrals.defer({RecordingWaitDeferrals.key(filePath: name)!}, 600);
            if (uploaded.length == 10) sync.cancelSync();
            return UploadFilesResult.queued('job-${uploaded.length}');
          },
          fairUseStatusLoader: () async => {'stage': 'none'},
          clock: () => now,
          recordingWaits: deferrals,
        );
        sync = LocalWalSyncImpl(_NoopListener(), uploadGate: gate, now: () => now);
        final bytes = List<int>.filled(32, 1);
        sync.testWals = [
          for (var i = 0; i < n; i++)
            Wal(
              timerStart: 1791000000 + i * 60,
              codec: BleAudioCodec.opus,
              seconds: 60,
              totalFrames: 6000,
              sampleRate: 16000,
              channel: 1,
              status: WalStatus.miss,
              storage: WalStorage.disk,
              device: 'omi-1',
              filePath: 'audio_backlog_$i.bin',
              conversationId: 'c-$i',
              recordingSessionId: 's-$i',
            ),
        ];
        for (var i = 0; i < n; i++) {
          File('${tempDir.path}/audio_backlog_$i.bin').writeAsBytesSync(bytes);
        }
        LocalWalSyncImpl.drainPendingChecksForTesting = 0;
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, [for (var i = 0; i < 10; i++) 'audio_backlog_$i.bin'], reason: 'oldest-first order');
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1);
        expect(LocalWalSyncImpl.drainPendingChecksForTesting, lessThan(2 * n + 20),
            reason: 'O(N) once, not 10 x N (${10 * n})');
      });
    }
  });

  // PR #28961: each coverage save JSON-encoded the whole index on the UI isolate.
  group('5. Coverage wait durability (WalCoverageFileStore)', () {
    late Directory dir;
    late DateTime now;
    setUp(() async {
      dir = await Directory.systemTemp.createTemp('scale_invariants_coverage_');
      now = DateTime.fromMillisecondsSinceEpoch(1790000000000);
    });
    tearDown(() => dir.delete(recursive: true));

    WalCoverageWaits waitsOn(WalCoverageFileStore files) =>
        WalCoverageWaits(() => now, files.read, files.write, ready: files.ready, append: files.append);
    WalCoverageFileStore store() => WalCoverageFileStore(
          () async => dir.path,
          legacyRead: (_) => '',
          legacyWrite: (_, __) async => true,
          legacyRemove: (_) async => true,
        );

    for (final n in [nSmall, 5000]) {
      test('reserveRecovery on $n tracked files appends one small row and never saves the index', () async {
        const owner = 'account-a';
        final claims = [
          for (var i = 0; i < n; i++) {'name': 'audio_omi_$i.bin', 'sha256': i.toRadixString(16).padLeft(64, '0')},
        ];
        await waitsOn(store()).remember(owner, claims, 'bundle', null, 30);
        final loaded = waitsOn(store());
        await loaded.ready(owner);
        now = now.add(const Duration(hours: 24));
        final folder = Directory('${dir.path}/${WalCoverageFileStore.folder}');
        final fullSaves = WalCoverageWaits.fullSavesForTesting;

        expect(await loaded.reserveRecovery(owner, claims[n ~/ 2]), isTrue);

        expect(WalCoverageWaits.fullSavesForTesting - fullSaves, 0, reason: 'no whole-index encode');
        final log = folder.listSync().whereType<File>().singleWhere((f) => f.path.endsWith('.jsonl'));
        final line = log.readAsLinesSync().single;
        expect(jsonDecode(line) as List, hasLength(1));
        expect(utf8.encode(line).length, lessThan(400));
      });
    }
  });

  // PR #28961: search re-counted earlier segments per row; history rows used List.contains per row.
  group('6. Transcript search offsets and SyncedHistoryPager.holds', () {
    for (final n in [nSmall, 1000]) {
      test('$n segments: cumulative match offsets equal a full rescan and read each segment once', () {
        final list = [for (var i = 0; i < n; i++) 'Line $i: ${'ab ' * (i % 7)}AB done ${i.isEven ? 'aB' : ''}'];
        final texts = _CountingTexts(list);
        final offsets = transcriptMatchOffsets(texts, 'Ab');
        expect(texts.reads, n, reason: 'one pass, not a rescan per row');
        final pattern = RegExp('ab', caseSensitive: false);
        var total = 0;
        expect(offsets, hasLength(n + 1));
        for (var i = 0; i < n; i++) {
          expect(offsets[i], total, reason: 'segment $i');
          total += pattern.allMatches(list[i]).length;
        }
        expect(offsets.last, total);
      });
    }

    for (final n in [nSmall, 500]) {
      test('$n history rows: holds is identity membership with no equality or hash calls', () async {
        final rows = [for (var i = 0; i < n; i++) _Row(i, start: 1800000000 - i * 60, status: WalStatus.synced)];
        final pager = SyncedHistoryPager(() {})..observe(_Cold(rows));
        while (pager.hasMore) {
          await pager.loadMore();
        }
        final copy = _Row(0, start: 1800000000, status: WalStatus.synced);
        _Row.equalityChecks = _Row.hashReads = 0;
        expect(rows.every(pager.holds), isTrue);
        expect(pager.holds(copy), isFalse, reason: 'an equal copy is not the loaded row');
        expect(_Row.equalityChecks, 0, reason: 'List.contains would compare O(N) rows per lookup');
        expect(_Row.hashReads, 0);
      });
    }
  });

  // iPhone checkup 2026-12-22: _walSlices rebuilt after every flush, upload and tail seal (4% of locked CPU), and
  // the batch buffer's budget read walked every unacknowledged row (3%).
  group('7. Ledger slices (WalActiveSlices) and the batch budget', () {
    for (final n in sizes) {
      test('$n WALs: 500 ledger edits, each followed by every hot read, visit only the edited rows', () {
        final now = DateTime.utc(2026, 12, 22, 3);
        final sync = LocalWalSyncImpl(_NoopListener(), now: () => now)..setDeviceInfo('omi-1', 'Omi');
        Wal row(int i, {WalStorage storage = WalStorage.disk}) => Wal(
              timerStart: 1780000000 + i * 60,
              codec: BleAudioCodec.opus,
              seconds: 60,
              totalFrames: 6000,
              status: WalStatus.miss,
              storage: storage,
              storageTotalBytes: 1000,
              device: 'omi-1',
              filePath: 'audio_omimobilebatch_$i.bin',
            );
        sync.testWals = [for (var i = 0; i < n; i++) row(i)];
        expect(sync.unacknowledgedBatchUsage, (files: n, bytes: n * 1000));
        final builds = walSliceBuildsForTesting, updates = walSliceRowUpdatesForTesting;
        var files = n, inMemory = 0;
        for (var edit = 0; edit < 500; edit++) {
          final wals = sync.testWals;
          switch (edit % 4) {
            case 0: // a flushed tail
              wals.add(row(n + edit, storage: WalStorage.mem));
              inMemory++;
            case 1: // written to disk
              wals.last.storage = WalStorage.disk;
              inMemory--;
              files++;
            case 2: // accepted
              wals.last.status = WalStatus.uploaded;
              files--;
            case 3: // retired
              wals.removeAt(wals.length - 1);
          }
          expect(sync.unacknowledgedBatchUsage, (files: files, bytes: files * 1000));
          expect(sync.testPendantBufferedFrames, inMemory * 6000);
        }
        expect(walSliceBuildsForTesting - builds, 0, reason: 'was one full pass per edit');
        expect(walSliceRowUpdatesForTesting - updates, lessThanOrEqualTo(1000));
      });
    }
  });
}
