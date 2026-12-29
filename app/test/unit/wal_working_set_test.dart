import '../support/wait_for_condition.dart';
import '../support/wal_audio_proof.dart';
// SCA-6336 PR 2: while wal_index.sqlite is the index, the phone ledger keeps
// only its working set in RAM; cold history stays in SQLite and every reader or
// writer of history reaches it there.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' show AppLifecycleState;

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/playback/local_playback.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/services/experiments/orphan_audio_reclaim.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';
import 'package:sqlite3/sqlite3.dart';

/// Include asynchronous audio deletes, which the sync-I/O budget omits.
final class _CleanupIO extends IOOverrides {
  int audioFiles = 0;
  @override
  File createFile(String path) {
    if (path.endsWith('.bin')) audioFiles++;
    return super.createFile(path);
  }

  @override
  Future<FileSystemEntityType> fseGetType(String path, bool followLinks) =>
      Zone.root.run(() => FileSystemEntity.type(path, followLinks: followLinks));
}

class _BoundaryStore extends InMemorySharedPreferencesStore {
  _BoundaryStore(super.data) : super.withData();

  int refused = 0;

  @override
  Future<bool> setValue(String type, String key, Object value) async {
    if (key == 'flutter.recordingsAtSignOut' && refused++ < 2) return false;
    return super.setValue(type, key, value);
  }
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _NoTimer implements Timer {
  @override
  void cancel() {}
  @override
  bool get isActive => true;
  @override
  int get tick => 0;
}

const _owner = 'owner-a';
const _t0 = 1700000000;

/// A fixed day: near [LocalAudioRetention.keepsUploadWindow]'s dates the sweeps keep more.
final _sweepDay = DateTime.utc(2027, 3);

Wal _row(
  int n, {
  String? owner = _owner,
  WalStatus status = WalStatus.synced,
  String? file,
  String? conversationId,
  int seconds = 60,
}) =>
    Wal(
      timerStart: _t0 + n * 60,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      totalFrames: seconds * 50,
      status: status,
      storage: WalStorage.disk,
      device: 'omi-1',
      ownerUid: owner,
      conversationId: conversationId,
      filePath: file ?? 'audio_omi1_opus_16000_1_fs160_${owner}_$n.bin',
      capturedOnDeviceOnly: false,
      custodyDigest: confirmedDigest(),
      audioEvidence: status == WalStatus.synced ? WalAudioEvidence.serverAudio : null,
      syncedAt: status == WalStatus.synced ? _t0 + n * 60 + 120 : 0,
    );

// Runs on the SQLite reader worker: a summary slow enough that a commit would visibly queue behind it.
int _slowColdSummary(List<Wal> rows) {
  final watch = Stopwatch()..start();
  while (watch.elapsedMilliseconds < 2000) {}
  return rows.length;
}

class _RetentionFlags extends PostHogAnalyticsAdapter {
  _RetentionFlags(Future<Map<String, OmiFlag>?> Function() fetch) : super(apiKey: 'test', omiFlags: fetch);

  bool _ready = false;

  @override
  bool get isInitialized => _ready;

  @override
  Future<void> init() async => _ready = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async {
    // The shipped account change, which drops the answers of the one before.
    if (identity != null) identify(userId: identity);
    return identity ?? 'anonymous';
  }

  @override
  void registerSuperProperties(Map<String, Object> properties) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  final ledgers = <LocalWalSyncImpl>[];

  T store<T>(T Function(WalSqliteStore store) use) => withWalSqliteStore(walSqlitePath(dir.path), use);

  /// A foreground launch with the store on, then [rows] as the stored index.
  Future<void> seed(List<Wal> rows, {bool files = false}) async {
    walSqliteStoreOverride = true;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    expect(WalFileManager.sqliteIndexActive, isTrue);
    store((s) => s.replaceAll([for (final wal in rows) wal.toJson()]));
    if (files) {
      for (final wal in rows) {
        File('${dir.path}/${wal.filePath}').writeAsBytesSync([1, 2, 3]);
      }
    }
  }

  Future<LocalWalSyncImpl> startLedger(
      {DateTime Function()? now,
      Future<bool?> Function()? existingRetentionOff,
      bool Function()? workerMutationsOff,
      int freeBytes = 64 << 30}) async {
    final sync = LocalWalSyncImpl(_Listener(),
        now: now,
        freeDiskBytes: () async => freeBytes,
        periodic: (_, __) => _NoTimer(),
        workerMutationsOff: workerMutationsOff,
        existingRetentionOff: existingRetentionOff);
    ledgers.add(sync);
    sync.start();
    await sync.walReady;
    // walReady does not join the startup owner stamp. An empty reference read
    // waits for it without issuing a SQLite query.
    await WalFileManager.coldFileReferences(const {});
    return sync;
  }

  bool stored(Wal wal) => store((s) => s.byFilePath(wal.filePath!).isNotEmpty);
  bool onDisk(Wal wal) => File('${dir.path}/${wal.filePath}').existsSync();

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('wal-working-set-');
    // "Always" keeps retention out of tests that are not about it.
    SharedPreferences.setMockInitialValues({'uid': _owner, 'unlimitedLocalStorageEnabled': true});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
  });

  tearDown(() async {
    for (final sync in ledgers) {
      await sync.stop();
    }
    ledgers.clear();
    walSqliteStoreOverride = false;
    walStorageFoldsCaseOverride = null;
    WalFileManager.warmTerminalRows = walWarmTerminalRows;
    WalFileManager.afterColdReferenceRead = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    await dir.delete(recursive: true);
  });

  for (final rollback in [false, true]) {
    for (final next in [_owner, 'second']) {
      test('fresh ledger after sign-out, rollback=$rollback returning=${next == _owner}', () async {
        var now = _sweepDay;
        final epoch = now.millisecondsSinceEpoch ~/ 1000;
        final copy = _row(1)
          ..timerStart = epoch - 600
          ..syncedAt = epoch - 300;
        await seed([copy], files: true);
        SharedPreferences.setMockInitialValues({});
        final disk = _BoundaryStore({
          'flutter.uid': _owner,
          'flutter.unlimitedLocalStorageEnabled': true,
          'flutter.localAudioRetention': 'recent',
          'flutter.onboardingCompleted': true,
          if (!rollback) 'flutter.recordingsAtSignOut': epoch - 86400,
        });
        if (rollback) disk.refused = 2;
        SharedPreferencesStorePlatform.instance = disk;
        await SharedPreferencesUtil.init();
        final first = await startLedger(now: () => now);
        await first.applySyncedCopyRetention();
        final raw = await SharedPreferences.getInstance();
        await raw.remove('unlimitedLocalStorageEnabled');
        if (rollback) now = now.subtract(const Duration(hours: 1));
        first.clearUserData();
        await clearPreferencesForSignOut();
        if (!rollback) expect(disk.refused, 2);
        await raw.setString('uid', next);
        await raw.setBool('onboardingCompleted', true);
        await first.rehydrateForCurrentUser();
        await first.stop();
        ledgers.remove(first);
        await WalFileManager.resetIndexStoreForTesting();
        await WalFileManager.init();
        // Discard optimistic preference values and the entire in-memory ledger.
        await raw.reload();
        SharedPreferences.setMockInitialValues({for (final key in raw.getKeys()) key: raw.get(key)!});
        await SharedPreferencesUtil.init();
        await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
        expect(SharedPreferencesUtil().localAudioRetention, 'recent');
        final fresh = await startLedger(now: () => now, freeBytes: 511 << 20);
        for (final day in [0, 2, 29, 31]) {
          if (day != 0) now = _sweepDay.add(Duration(days: day));
          await fresh.applySyncedCopyRetention();
          expect(onDisk(copy), isTrue, reason: 'day $day');
          expect(stored(copy), isTrue, reason: 'day $day');
        }
        // A later, successful sign-out is a reliable upper bound again.
        fresh.clearUserData();
        await clearPreferencesForSignOut();
        await (await SharedPreferences.getInstance()).reload();
        SharedPreferencesUtil().uid = next;
        await fresh.rehydrateForCurrentUser();
        await fresh.applySyncedCopyRetention();
        expect(onDisk(copy), isFalse);
      });
    }
  }

  test('sign-out during initial admission keeps unloaded recordings pending across restart', () async {
    final now = DateTime.now().subtract(const Duration(hours: 1));
    final epoch = now.millisecondsSinceEpoch ~/ 1000;
    final copy = _row(1)
      ..timerStart = epoch + 300
      ..syncedAt = epoch + 600;
    await seed([copy], files: true);
    final sync = LocalWalSyncImpl(_Listener(), now: () => now, periodic: (_, __) => _NoTimer());
    ledgers.add(sync);
    sync.start();
    expect(sync.fleetInventoryReady, isFalse);
    sync.clearUserData();
    await clearPreferencesForSignOut();
    await sync.walReady;
    await sync.stop();
    ledgers.remove(sync);
    final raw = await SharedPreferences.getInstance();
    await raw.reload();
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil()
      ..uid = _owner
      ..localAudioRetention = 'recent'
      ..unlimitedLocalStorageEnabled = false;
    expect(prefs.recordingBoundaryPending, isTrue);
    final fresh = await startLedger(now: () => now.add(const Duration(days: 40)), freeBytes: 511 << 20);
    await fresh.applySyncedCopyRetention();
    expect(onDisk(copy), isTrue);
    expect(stored(copy), isTrue);
  });

  for (final reason in ['skip retirement', 'pending ahead', 'row ahead', 'reversal during sign-out']) {
    test('only a complete retirement with a reliable clock releases the marker: $reason', () async {
      final now = DateTime.now();
      final epoch = now.millisecondsSinceEpoch ~/ 1000;
      final floor = reason == 'pending ahead' ? epoch + 3600 : epoch - 60;
      final raw = await SharedPreferences.getInstance();
      await raw.setInt('pendingRecordingBoundary', floor);
      await SharedPreferencesUtil.init();
      final prefs = SharedPreferencesUtil();
      var clock = now;
      final row = _row(1)..timerStart = reason == 'row ahead' ? epoch + 3600 : epoch - 60;
      await seed([row], files: true);
      final sync = await startLedger(now: () => clock);
      if (reason != 'skip retirement') sync.clearUserData();
      if (reason == 'reversal during sign-out') clock = now.subtract(const Duration(seconds: 1));
      await prefs.clear();
      await raw.reload();
      await SharedPreferencesUtil.init();
      expect(prefs.recordingBoundaryPending, isTrue);
      expect(prefs.recordingsAtSignOut, greaterThanOrEqualTo(floor));
      clock = now.add(const Duration(hours: 2));
      await sync.rehydrateForCurrentUser();
      sync.clearUserData();
      await prefs.clear();
      await raw.reload();
      expect(prefs.recordingBoundaryPending, isFalse);
      await prefs.clear();
      await raw.reload();
      expect(prefs.recordingBoundaryPending, isTrue, reason: 'a retirement is single use');
    });
  }

  test('an existing recording ahead of the launch clock stays in the sign-out window', () async {
    final epoch = _sweepDay.millisecondsSinceEpoch ~/ 1000;
    final copy = _row(1)
      ..timerStart = epoch - 300
      ..syncedAt = epoch;
    await seed([copy], files: true);
    var now = _sweepDay.subtract(const Duration(hours: 1));
    final sync = await startLedger(now: () => now);
    await sync.applySyncedCopyRetention();
    final prefs = SharedPreferencesUtil()
      ..localAudioRetention = 'recent'
      ..unlimitedLocalStorageEnabled = false;
    sync.clearUserData();
    await clearPreferencesForSignOut();
    prefs.uid = _owner;
    now = _sweepDay.add(const Duration(days: 8));
    await sync.rehydrateForCurrentUser();
    await sync.applySyncedCopyRetention();
    expect(onDisk(copy), isTrue);
    expect(stored(copy), isTrue);
  });

  for (final policy in ['recent', 'upgrade', 'legacy']) {
    test('recheck the ledger clock at worker dispatch, $policy', () async {
      final row = _row(3);
      final confirmed = DateTime.fromMillisecondsSinceEpoch(row.syncedAt * 1000);
      var clock = confirmed.add(Duration(days: policy == 'legacy' ? 31 : 8));
      await seed([row], files: true);
      final sync = await startLedger(now: () => clock, existingRetentionOff: () async => policy != 'upgrade');
      await sync.applySyncedCopyRetention();
      SharedPreferencesUtil()
        ..localAudioRetention = policy == 'recent' ? 'recent' : ''
        ..autoRemoveSyncedCopies = true
        ..unlimitedLocalStorageEnabled = false;
      var requests = 0;
      WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
        if ((request as List).first != WalSqliteOp.cleanupBatch.index) return;
        requests++;
        clock = confirmed.add(const Duration(days: 2));
      };
      addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
      await sync.applySyncedCopyRetention();
      expect(requests, 1);
      expect(onDisk(row), isTrue);
      expect(stored(row), isTrue);
    });
  }

  for (final mode in ['older', 'held older', 'young only', 'future', 'recovered', 'rolled back']) {
    test('early cleanup needs a blocked recording and a current clock: $mode', () async {
      var now = _sweepDay;
      final epoch = now.millisecondsSinceEpoch ~/ 1000;
      // The oldest recording was confirmed only five minutes ago.
      final recent = _row(1)
        ..timerStart = epoch - 5 * 86400
        ..syncedAt = epoch - 300;
      if (mode == 'future') recent.syncedAt = epoch + 60;
      final older = _row(2)
        ..timerStart = epoch - 3 * 86400
        ..syncedAt = epoch - 2 * 86400;
      final second = _row(3)
        ..timerStart = epoch - 2 * 86400
        ..syncedAt = epoch - 86400;
      final data = Uint8List(2048);
      final rows = [
        recent,
        if (mode == 'held older') older..holdForUser = true,
        if (mode == 'older') ...[older, second]
      ];
      for (final row in rows) {
        row.custodyDigest = confirmedDigest(data);
      }
      await seed(rows);
      for (final row in rows) {
        File('${dir.path}/${row.filePath}').writeAsBytesSync(data);
      }
      var arm = false, reads = 0;
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          periodic: (_, __) => _NoTimer(),
          freeDiskBytes: () async {
            if (arm && ++reads >= 3 && mode == 'recovered') return 4 << 30;
            return minFreeDiskReserveBytes - 1;
          });
      ledgers.add(sync);
      sync.start();
      await sync.walReady;
      await sync.applySyncedCopyRetention();
      SharedPreferencesUtil()
        ..localAudioRetention = 'recent'
        ..unlimitedLocalStorageEnabled = false;
      await sync.applySyncedCopyRetention();
      expect(await sync.ensureStorageAdmission(bytes: 1, admittedGeneration: sync.sessionGeneration), isFalse);
      await sync.retentionSweepInFlightForTesting;
      expect(rows.every(onDisk), isTrue, reason: 'no live recording');
      await sync.onAudioCodecChanged(BleAudioCodec.opus);
      sync.setDeviceInfo('omi-1', 'Omi');
      sync.onFrameCaptured(WalFrame(payload: [1, 2], syncKey: FrameSyncKey.fromIndex(1)));
      if (mode == 'rolled back') now = now.subtract(const Duration(seconds: 10));
      arm = true;
      await expectLater(sync.sealForRouteChange(), throwsStateError);
      await sync.retentionSweepInFlightForTesting;
      expect(onDisk(recent), mode != 'young only');
      if (mode == 'held older') expect(onDisk(older), isTrue);
      if (mode == 'older') {
        expect(onDisk(older), isFalse);
        expect(onDisk(second), isTrue, reason: 'stop once the shortfall is covered');
      }
    });
  }

  for (final (choice, age, upgrade, low) in [
    ('recent', 8, false, false),
    ('recent', 2, false, true),
    ('custom', 24, false, false),
    ('custom', 8, true, false),
  ]) {
    test('signed-out due copy keeps the longer window: $choice, $age days, upgrade=$upgrade', () async {
      var now = _sweepDay.subtract(const Duration(days: 2));
      final epoch = _sweepDay.millisecondsSinceEpoch ~/ 1000;
      final row = _row(1, conversationId: 'confirmed')
        ..timerStart = epoch - age * Duration.secondsPerDay - 120
        ..syncedAt = epoch - age * Duration.secondsPerDay
        ..audioEvidence = WalAudioEvidence.serverAudio;
      await seed([row], files: true);
      final sync = await startLedger(
          now: () => now, existingRetentionOff: () async => !upgrade, freeBytes: low ? 1 << 30 : 64 << 30);
      final prefs = SharedPreferencesUtil()
        ..localAudioRetention = choice == 'recent' ? 'recent' : ''
        ..autoRemoveSyncedCopies = true
        ..autoRemoveSyncedCopiesDays = 21
        ..unlimitedLocalStorageEnabled = false;
      sync.clearUserData();
      await clearPreferencesForSignOut();
      await (await SharedPreferences.getInstance()).reload();
      await SharedPreferencesUtil.init();
      prefs.uid = 'second';
      await sync.rehydrateForCurrentUser();
      now = _sweepDay;
      await sync.applySyncedCopyRetention();
      await sync.applySyncedCopyRetention();
      expect(onDisk(row), isTrue);
      expect(stored(row), isTrue);
      now = now.add(Duration(days: 31 - age));
      await sync.applySyncedCopyRetention();
      expect(onDisk(row), isFalse);
    });
  }

  for (final always in [true, false]) {
    for (final upgrade in [true, false]) {
      test('signed-out due copy stays with Always=$always, upgrade=$upgrade', () async {
        final row = _row(1);
        await seed([row], files: true);
        final sync = await startLedger(now: () => _sweepDay, existingRetentionOff: () async => !upgrade);
        final prefs = SharedPreferencesUtil();
        prefs.autoRemoveSyncedCopies = always;
        prefs.unlimitedLocalStorageEnabled = always;
        await clearPreferencesForSignOut();
        expect(await sync.applySyncedCopyRetention(), 0);
        expect(onDisk(row), isTrue);
        expect(stored(row), isTrue);
        prefs.uid = _owner;
        expect(await sync.applySyncedCopyRetention(), 0);
        expect(onDisk(row), isTrue);
      });
    }
  }

  group('battery-RC1 2/2', () {
    ServerConversation window(int minutes, {int startSeconds = _t0}) {
      final start = DateTime.fromMillisecondsSinceEpoch(startSeconds * 1000);
      return ServerConversation(
        id: 'target',
        createdAt: start,
        startedAt: start,
        finishedAt: start.add(Duration(minutes: minutes)),
        structured: Structured('t', ''),
        transcriptSegments: [],
      );
    }

    test('default playback drops the whole result on an account change between replies', () async {
      WalFileManager.warmTerminalRows = 1;
      await seed([for (var i = 0; i < 102; i++) _row(i, conversationId: 'target')]);
      final sync = await startLedger();
      var replies = 0;
      final result = await LocalPlayback.coldCandidates(sync, window(101), _owner, onPage: (page) {
        replies++;
        expect(page.rows.length, 100);
        SharedPreferencesUtil().uid = 'owner-b';
      });
      expect(replies, 1);
      expect(result, isEmpty);
    });

    for (final rollback in [false, true]) {
      test('empty store rollback=$rollback', () async {
        await seed([]);
        final sync = await startLedger(workerMutationsOff: () => rollback);
        final page = await sync.coldHistoryPage();
        expect(page.rows, isEmpty);
        expect(page.next, isNull);
        expect((await sync.coldHistorySummary()).rows, 0);
        expect(await LocalPlayback.coldCandidates(sync, window(1), _owner), isEmpty);
      });

      test('tied starts and deletion across the cursor rollback=$rollback', () async {
        WalFileManager.warmTerminalRows = 1;
        final tied = [for (var i = 0; i < 201; i++) _row(i)..timerStart = _t0];
        await seed([...tied, _row(300)], files: true);
        final sync = await startLedger(workerMutationsOff: () => rollback);
        final first = await sync.coldHistoryPage(limit: rollback ? 100 : 1000);
        expect(first.rows, hasLength(100));
        expect(() => first.rows.clear(), throwsUnsupportedError);
        final unseen = await sync.coldHistoryPage(after: first.next, limit: 1);
        await sync.deleteWal(first.rows.last);
        await sync.deleteWal(unseen.rows.single);
        final second = await sync.coldHistoryPage(after: first.next);
        expect(second.rows, hasLength(100));
        expect((await sync.coldHistoryPage(after: second.next)).next, isNull);
        expect({...first.rows.map((w) => w.filePath), ...second.rows.map((w) => w.filePath)},
            tied.map((w) => w.filePath).toSet()..remove(unseen.rows.single.filePath));
        expect((await sync.coldHistorySummary()).rows, 199);
      });

      test('groups span pages, separated by device, gaps and failure state rollback=$rollback', () async {
        WalFileManager.warmTerminalRows = 1;
        final rows = [
          for (var i = 0; i < 205; i++)
            _row(100000 + i, status: i.isEven ? WalStatus.synced : WalStatus.unsupportedAudio)
              ..syncedAt = _t0 + 9000000,
          _row(100003, file: 'separate.bin')..device = 'second',
          _row(101000),
        ];
        await seed([...rows, _row(101001, owner: 'owner-b'), _row(101002)]);
        final sync = await startLedger(workerMutationsOff: () => rollback);
        final summary = await sync.coldHistorySummary();
        final expected = summarizeColdHistory(rows);
        expect(summary.rows, rows.length);
        expect(summary.syncedRows, expected.syncedRows);
        expect(summary.syncedGroups, 3);
        expect(summary.failedGroups, 1);
        expect(summary.amounts.allSeconds, expected.amounts.allSeconds);
        expect(summary.amounts.uploadedCount, expected.amounts.uploadedCount);
        expect(summary.amounts.otherUnuploadedSeconds, expected.amounts.otherUnuploadedSeconds);
      });

      test('trusted overlap supplements a stamped file across the warm boundary rollback=$rollback', () async {
        WalFileManager.warmTerminalRows = 1;
        final rows = [
          _row(100000),
          _row(100000, file: 'estimated.bin')..clockRun = 'estimated',
          _row(100000, file: 'other.bin', conversationId: 'another'),
          _row(100001, conversationId: 'target'),
        ];
        await seed(rows);
        final sync = await startLedger(workerMutationsOff: () => rollback);
        final conversation = window(2, startSeconds: rows.first.timerStart);
        final cold = await LocalPlayback.coldCandidates(sync, conversation, _owner);
        expect(cold.single.filePath, rows.first.filePath);
        final warm = LocalConversationAudio.candidates(conversation, await sync.getAllWals(), ownerUid: _owner);
        final audio = LocalConversationAudio.matchCandidates(conversation, [...warm, ...cold]);
        expect(audio.coverage, LocalAudioCoverage.full);
        expect(audio.parts.map((p) => p.wal.filePath), [rows.first.filePath, rows.last.filePath]);
      });

      test('playback spans pages, filters other stamps and follows the account rollback=$rollback', () async {
        WalFileManager.warmTerminalRows = 1;
        final rows = [
          for (var i = 0; i < 201; i++) _row(i, conversationId: 'target'),
          _row(3, file: 'wrong.bin', conversationId: 'other'),
          _row(4, file: 'invalid.bin', status: WalStatus.unsupportedAudio, conversationId: 'target')..syncedAt = _t0,
          _row(0, owner: 'owner-b', conversationId: 'target'),
          _row(300),
        ];
        await seed(rows);
        final sync = await startLedger(workerMutationsOff: () => rollback);
        final conversation = window(201);
        final sizes = <int>[];
        final matches = await LocalPlayback.coldCandidates(sync, conversation, _owner, onPage: (page) {
          expect(() => page.rows.removeLast(), throwsUnsupportedError);
          sizes.add(page.rows.length);
        });
        if (!rollback) expect(sizes, [100, 100, 1]);
        final audio = LocalConversationAudio.matchCandidates(conversation, matches);
        final expected = LocalConversationAudio.match(conversation, rows, ownerUid: _owner);
        expect(audio.coverage, LocalAudioCoverage.full);
        expect(audio.parts.map((p) => (p.wal.filePath, p.wallOffset, p.seconds)),
            expected.parts.map((p) => (p.wal.filePath, p.wallOffset, p.seconds)));
        expect(await LocalPlayback.coldCandidates(sync, conversation, 'owner-b'), isEmpty);
        SharedPreferencesUtil().uid = 'owner-b';
        await sync.rehydrateForCurrentUser();
        expect(await LocalPlayback.coldCandidates(sync, conversation, _owner), isEmpty);
        final other = await LocalPlayback.coldCandidates(sync, conversation, 'owner-b');
        expect(other.single.ownerUid, 'owner-b');
        expect((await sync.coldHistorySummary()).rows, 1);
      });

      test('census reserves foreign files and fails closed on a malformed row rollback=$rollback', () async {
        final foreign = _row(1, owner: 'owner-b');
        await seed([foreign], files: true);
        Future<RecordingOrphanCensus> census() => captureRecordingCensus(
            documents: dir.path,
            memoryBuckets: {'active': []},
            phoneSeconds: _t0,
            currentOwner: _owner,
            dryRunObservation: (at: _sweepDay, reclaimOff: true),
            workerReads: !rollback);
        final before = await census();
        expect(before.complete, isTrue);
        expect(before.orphans, isEmpty);
        expect(before.dryRun!['offline_sync_coverage'], containsPair('sqlite_rows', 1));
        store((s) => s.replaceAll([foreign.toJson(), _row(2).toJson()..remove('codec')]));
        final after = await census();
        expect(after.complete, isFalse);
        expect(after.summary['invalid_minimum_schema_rows'], 1);
        expect(onDisk(foreign), isTrue);
      });

      for (final size in [10, 6800]) {
        test('read counters n=$size rollback=$rollback', () async {
          // Force cold reads even at 10. One long window overlaps other conversations.
          WalFileManager.warmTerminalRows = 2;
          final rows = [for (var i = 0; i < size; i++) _row(i, conversationId: i == 0 ? 'target' : 'other')];
          await seed(rows);
          final sync = await startLedger(workerMutationsOff: () => rollback);
          final warm = sync.testWals.length;
          final opens = WalSqliteStore.opensForTesting;
          walRowKeyEncodes = 0;
          var cleanup = 0;
          WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
            if ((request as List).first == WalSqliteOp.cleanupBatch.index) cleanup++;
          };
          addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
          final census = await captureRecordingCensus(
              documents: dir.path,
              memoryBuckets: sync.recordingInventorySnapshot,
              phoneSeconds: _t0 + size * 60,
              currentOwner: _owner,
              workerReads: !rollback);
          final inventory = ((census.summary['buckets'] as Map)['sqlite_index'] as Map)['rows'];
          final page = await sync.coldHistoryPage();
          final summary = await sync.coldHistorySummary();
          final conversation = window(size);
          var transferred = 0;
          final cold = await LocalPlayback.coldCandidates(sync, conversation, _owner,
              onPage: (page) => transferred += page.rows.length);
          final matches = LocalConversationAudio.candidates(conversation, cold, ownerUid: _owner);
          final sqlite = WalSqliteStore.opensForTesting - opens;
          final hydrated = sync.testWals.length - warm;
          // ignore: avoid_print
          print('RC1 reads n=$size rollback=$rollback census=$inventory page=${page.rows.length} '
              'summary=${summary.rows} groups=${summary.syncedGroups} playback_rows=$transferred '
              'matches=${matches.length} ui_keys=$walRowKeyEncodes ui_sqlite=$sqlite hydrated=$hydrated cleanup=$cleanup');
          expect(inventory, size);
          expect(page.rows.length, size < 100 ? size - 2 : 100);
          expect(summary.rows, size - 2);
          expect(summary.syncedGroups, size - 2); // Undated clocks never group.
          expect(summary.amounts.allSeconds, (size - 2) * 60);
          expect(matches.single.timerStart, _t0);
          expect(transferred, rollback ? size - 2 : 1);
          expect([sqlite, walRowKeyEncodes, hydrated, cleanup], [0, 0, 0, 0]);
        }, timeout: const Timeout(Duration(minutes: 2)));
      }
    }
  });

  group('battery-RC1 1/2', () {
    void autoRemove() {
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
    }

    group('retention refresh', () {
      const upgrade = ExistingSyncedAudioRetention.killSwitchFlag;
      const tuning = LocalAudioRetention.remoteFlag;
      final flags = <String, OmiFlag>{};
      void answer(String key, bool enabled, [String? payload]) =>
          flags[key] = (enabled: enabled, variant: null, payloadJson: payload);
      DateTime day(int n) => DateTime.fromMillisecondsSinceEpoch((_t0 + n * 86400 + 7000) * 1000, isUtc: true);

      setUp(() async {
        flags.clear();
        answer(upgrade, false);
        AnalyticsManager.resetForTesting();
        addTearDown(AnalyticsManager.resetForTesting);
        AnalyticsManager.configure(_RetentionFlags(() async => flags));
        await AnalyticsManager.init();
        AnalyticsManager().bindIdentity(_owner);
        await pumpEventQueue();
        expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
      });

      for (final change in ['unrelated', 'equivalent', 'days', 'cap', 'low disk off']) {
        test('511 MiB applies the current policy without waiting for the cooldown after $change', () async {
          final data = Uint8List(2 << 20);
          final proof = _row(1)..custodyDigest = confirmedDigest(data);
          final sole = _row(2)..audioEvidence = WalAudioEvidence.transcriptOnly;
          await seed([proof, sole], files: true);
          File('${dir.path}/${proof.filePath}').writeAsBytesSync(data);
          var clock = day(2), armed = false, reads = 0;
          final sync = LocalWalSyncImpl(_Listener(),
              now: () => clock,
              periodic: (_, __) => _NoTimer(),
              freeDiskBytes: () async {
                if (!armed) return 5 << 30;
                if (++reads == 2) {
                  answer('unrelated', true);
                  answer(upgrade, true); // The upgrade rule does not govern a recent install.
                  if (change == 'equivalent') answer(tuning, true, '{"low_disk":true,"days":7,"cap_mb":2048}');
                  if (change == 'days') answer(tuning, true, '{"days":30}');
                  if (change == 'low disk off') answer(tuning, true, '{"low_disk":false}');
                  if (change == 'cap') answer(tuning, true, '{"cap_mb":4096}');
                  expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
                }
                return (511 << 20) + (onDisk(proof) ? 0 : data.length);
              });
          ledgers.add(sync);
          sync.start();
          await sync.walReady;
          await sync.applySyncedCopyRetention();
          SharedPreferencesUtil().localAudioRetention = 'recent';
          autoRemove();
          await sync.onAudioCodecChanged(BleAudioCodec.opus);
          sync.setDeviceInfo('omi-1', 'Omi');
          sync.onFrameCaptured(WalFrame(payload: [1, 2], syncKey: FrameSyncKey.fromIndex(1)));
          armed = true;
          await expectLater(sync.sealForRouteChange(), throwsStateError);
          Future<bool> admit() => sync.ensureStorageAdmission(bytes: 1024, admittedGeneration: sync.sessionGeneration);
          await sync.retentionSweepInFlightForTesting;
          final keep = change == 'low disk off';
          // A blocked write may also remeasure after probing the affected files.
          expect(reads, greaterThanOrEqualTo(change == 'unrelated' || change == 'equivalent' ? 2 : 3));
          expect(onDisk(proof), keep);
          expect(stored(proof), keep);
          expect(onDisk(sole), isTrue);
          for (var minute = 1; minute < 10; minute++) {
            clock = day(2).add(Duration(minutes: minute));
            expect(await admit(), !keep, reason: 'minute $minute');
          }
        });
      }

      for (final mode in [
        'upgrade to 30',
        'upgrade to off',
        'longer recent period',
        'unchanged upgrade',
        'retire recent',
        'retire upgrade',
        'account switch'
      ]) {
        test('recheck the policy behind a SQLite writer on $mode', () async {
          final rows = [_row(1), _row(2)];
          await seed(rows, files: true);
          final sync = await startLedger(now: () => day(8));
          await sync.applySyncedCopyRetention();
          autoRemove();
          if (mode == 'longer recent period' || mode == 'retire recent') {
            SharedPreferencesUtil().localAudioRetention = 'recent';
          }
          late Future<void> released;
          var batches = 0;
          WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
            if ((request as List).first != WalSqliteOp.cleanupBatch.index || ++batches != 1) return;
            final db = sqlite3.open(walSqlitePath(dir.path));
            db.execute('BEGIN IMMEDIATE');
            released = () async {
              try {
                if (mode.startsWith('retire')) sync.clearUserData(ownerUid: _owner);
                if (mode.startsWith('retire') || mode == 'account switch') {
                  AnalyticsManager().bindIdentity('next');
                  await pumpEventQueue();
                  return;
                }
                if (mode == 'upgrade to off') SharedPreferencesUtil().autoRemoveSyncedCopies = false;
                if (mode.startsWith('upgrade to')) answer(upgrade, true);
                answer(tuning, true, '{"days":30}');
                expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
                expect(rows.every(onDisk), isTrue);
              } finally {
                db.execute('COMMIT');
                db.dispose();
              }
            }();
          };
          addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
          final removed = await sync.applySyncedCopyRetention();
          expect(batches, 1);
          await released;
          final keep = mode != 'unchanged upgrade';
          expect(removed, keep ? 0 : 2);
          for (final row in rows) {
            expect(onDisk(row), keep);
            expect(stored(row), keep);
          }
        });
      }
    });

    for (final disable in [true, false]) {
      test('legacy removal stops in the second queued batch when the policy changes disable=$disable', () async {
        final rows = [for (var i = 1; i <= 60; i++) _row(i)];
        await seed(rows, files: true);
        final sync = await startLedger(existingRetentionOff: () async => true);
        autoRemove();
        var batches = 0;
        WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
          if ((request as List).first != WalSqliteOp.cleanupBatch.index || ++batches != 2) return;
          if (disable) {
            SharedPreferencesUtil().autoRemoveSyncedCopies = false;
          } else {
            SharedPreferencesUtil().autoRemoveSyncedCopiesDays = 60;
          }
        };
        addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
        expect(await sync.applySyncedCopyRetention(), orphanReclaimBatchSize);
        expect(batches, 2);
        expect(rows.where(onDisk), hasLength(rows.length - orphanReclaimBatchSize));
      });
    }

    for (final existing in [false, true]) {
      test('Always cancels a submitted retention batch existing=$existing', () async {
        final rows = [_row(1), _row(2)];
        await seed(rows, files: true);
        final sync = await startLedger(existingRetentionOff: () async => !existing);
        autoRemove();
        var queued = false;
        WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
          if ((request as List).first == WalSqliteOp.cleanupBatch.index) {
            queued = true;
            SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
          }
        };
        addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
        expect(await sync.applySyncedCopyRetention(), 0);
        expect(queued, isTrue);
        expect(rows.every(onDisk), isTrue);
        WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null;
        autoRemove();
        expect(await sync.applySyncedCopyRetention(), 2);
      });
    }

    for (final rollback in [false, true]) {
      for (final (size, doomed) in [(10, 5), (6800, 500)]) {
        for (final purge in [false, true]) {
          test('${purge ? "purge" : "retention"} $size rows rollback=$rollback', () async {
            WalFileManager.warmTerminalRows = size;
            final rows = [
              for (var i = 0; i < size - doomed; i++) _row(i, owner: 'owner-b')..syncedAt = 2000000000,
              for (var i = size - doomed; i < size; i++) _row(i)..custodyDigest = confirmedDigest([1]),
            ];
            await seed(rows);
            for (final wal in rows.skip(size - doomed)) {
              File('${dir.path}/${wal.filePath}').writeAsBytesSync([1]);
            }
            final sync = await startLedger(existingRetentionOff: () async => true, workerMutationsOff: () => rollback);
            autoRemove();
            final io = _CleanupIO();
            final opens = WalSqliteStore.opensForTesting;
            var batches = 0;
            WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
              final args = request as List;
              if (args.first == WalSqliteOp.cleanupBatch.index) {
                batches++;
                expect((args[3] as List).length, lessThanOrEqualTo(25));
              }
            };
            addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
            walReferenceCheckVisitsForTesting = 0;
            final removed = await IOOverrides.runWithIOOverrides(
                () => purge ? sync.purgeAccountWals(_owner) : sync.applySyncedCopyRetention(), io);
            final visits = walReferenceCheckVisitsForTesting;
            final sqlite = WalSqliteStore.opensForTesting - opens;
            // ignore: avoid_print
            print('RC1 ${purge ? "purge" : "retention"} n=$size removed=$removed rollback=$rollback '
                'reference_visits=$visits ui_audio_files=${io.audioFiles} ui_sqlite_opens=$sqlite batches=$batches');
            expect(removed, doomed);
            expect(store((s) => s.rowCount), size - doomed);
            expect(rows.skip(size - doomed).any(onDisk), isFalse);
            expect(sqlite, 0);
            if (rollback) {
              expect(batches, 0);
              expect(io.audioFiles, doomed);
            } else {
              expect(visits, inInclusiveRange(size, 2 * size + doomed));
              expect(batches, (doomed / 25).ceil());
              expect(io.audioFiles, 0);
            }
          }, timeout: const Timeout(Duration(minutes: 2)));
        }
      }

      test('existing install respects playback leases and keeps metadata rollback=$rollback', () async {
        final held = _row(1), expired = _row(2);
        await seed([held, expired], files: true);
        final sync = await startLedger(existingRetentionOff: () async => false, workerMutationsOff: () => rollback);
        sync.leasePlayback([held.id]);
        SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
        expect(await sync.applySyncedCopyRetention(), 1);
        expect(onDisk(held), isTrue);
        expect(onDisk(expired), isFalse);
        sync.releasePlayback([held.id]);
        expect(await sync.applySyncedCopyRetention(), 1);
        expect(store((s) => s.allRows()).every((row) => row['audio_reclaimed'] == true && row['file_path'] == null),
            isTrue);
      });

      test('startup retries a deleted owner tombstone and keeps the other account rollback=$rollback', () async {
        final gone = _row(1, owner: 'owner-b'), kept = _row(2);
        await seed([gone, kept], files: true);
        await (await SharedPreferences.getInstance()).setStringList('deletedAccountUids', ['owner-b']);
        final sync = await startLedger(workerMutationsOff: () => rollback);
        await sync.deletedAccountReceiptPurgeForTesting;
        expect(stored(gone), isFalse);
        expect(onDisk(gone), isFalse);
        expect(stored(kept), isTrue);
        expect(onDisk(kept), isTrue);
      });

      test('shared cold alias, active writer and account boundary rollback=$rollback', () async {
        WalFileManager.warmTerminalRows = 1;
        final mine = _row(10, file: 'audio_shared.bin');
        final other = _row(1, owner: 'owner-b', file: '/old/audio_shared.bin')..syncedAt = 2000000000;
        final writing = _row(11);
        await seed([other, mine, writing]);
        for (final wal in [mine, writing]) {
          File('${dir.path}/${wal.filePath}').writeAsBytesSync([1]);
        }
        final sync = await startLedger(existingRetentionOff: () async => true, workerMutationsOff: () => rollback);
        sync.testWals.single.isSyncing = true;
        autoRemove();
        expect(await sync.applySyncedCopyRetention(), 1);
        expect(onDisk(mine), isTrue);
        expect(onDisk(writing), isTrue);
        expect(await sync.purgeAccountWals(_owner), 1);
        expect(stored(other), isTrue);
        expect(onDisk(mine), isTrue);
        expect(onDisk(writing), isFalse);
      });

      test('failed unlink and already missing audio recover on retry rollback=$rollback', () async {
        final a = _row(1), b = _row(2);
        await seed([a, b]);
        final blocked = Directory('${dir.path}/${b.filePath}')..createSync();
        final sync = await startLedger(existingRetentionOff: () async => true, workerMutationsOff: () => rollback);
        autoRemove();
        expect(await sync.applySyncedCopyRetention(), 1);
        expect(stored(a), isFalse);
        expect(stored(b), isTrue);
        blocked.deleteSync();
        expect(await sync.applySyncedCopyRetention(), 1);
        expect(await sync.applySyncedCopyRetention(), 0);
        expect(store((s) => s.rowCount), 0);
      });
    }

    test('an active writer joining during the count keeps its audio', () async {
      WalFileManager.warmTerminalRows = 1;
      final expired = _row(1), keeper = _row(2)..syncedAt = 2000000000;
      await seed([expired, keeper], files: true);
      final sync = await startLedger(existingRetentionOff: () async => true);
      final writer = _row(3, status: WalStatus.miss, file: '/previous/${expired.filePath}');
      WalFileManager.afterColdReferenceRead = () async {
        WalFileManager.afterColdReferenceRead = null;
        sync.testWals.add(writer);
      };
      autoRemove();
      expect(await sync.applySyncedCopyRetention(), 1);
      expect(onDisk(expired), isTrue);
      expect(stored(writer), isTrue);
    });

    test('a peer commit after counting fences the unlink, retry sees the new reference', () async {
      WalFileManager.warmTerminalRows = 1;
      final mine = _row(1), keeper = _row(2)..syncedAt = 2000000000;
      final peer = _row(3, owner: 'owner-b', file: mine.filePath)..syncedAt = 2000000000;
      await seed([mine, keeper], files: true);
      final sync = await startLedger(existingRetentionOff: () async => true);
      WalFileManager.afterColdReferenceRead = () async {
        WalFileManager.afterColdReferenceRead = null;
        store((s) => s.applyDelta(changed: [(row: peer.toJson(), original: null)]));
      };
      autoRemove();
      expect(await sync.applySyncedCopyRetention(), 0);
      expect(onDisk(mine), isTrue);
      expect(await sync.applySyncedCopyRetention(), 1);
      expect(onDisk(mine), isTrue);
      expect(store((s) => s.byFilePath(mine.filePath!).single['owner_uid']), 'owner-b');
    });
  });

  test('40,806 rows: boot loads only the working set, well under 85 ms, and the store keeps every row', () async {
    const synced = 39806, active = 1000;
    await seed([
      for (var i = 0; i < synced; i++) _row(i),
      for (var i = 0; i < active; i++) _row(synced + i, status: WalStatus.miss),
    ]);
    expect(store((s) => s.rowCount), synced + active);

    // Cold boot load, as the ledger runs it (isolate, SQLite read, decode), best of three launches.
    final loads = <int>[];
    var loaded = 0;
    for (var run = 0; run < 3; run++) {
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
      final watch = Stopwatch()..start();
      loaded = (await WalFileManager.loadWals()).length;
      loads.add(watch.elapsedMilliseconds);
    }
    // The pre-PR-2 load of every row, for the record.
    final full = Stopwatch()..start();
    final everything = (await WalFileManager.loadIndexedWals()).length;
    final fullMs = full.elapsedMilliseconds;
    loads.sort();
    // ignore: avoid_print
    print('SCA-6336 working-set boot: rows=$loaded of $everything, load ms=$loads, full-index load ms=$fullMs');
    expect(loaded, active + walWarmTerminalRows);
    expect(everything, synced + active);
    // 12-14 ms on an idle m5; under a contended full -j run the whole host slows, so the ratio carries the claim.
    expect(loads.first < 85 || loads.first * 5 < fullMs, isTrue,
        reason: 'cold boot resident load ${loads.first} ms (full index $fullMs ms)');

    final sync = await startLedger();
    expect(sync.testWals.length, active + walWarmTerminalRows, reason: 'never 40,806');
    expect(sync.testWals.where((w) => w.status == WalStatus.miss), hasLength(active));
    expect(sync.hasColdHistory, isTrue);
    expect(store((s) => s.rowCount), synced + active, reason: 'boot writes nothing and loses nothing');
  });

  for (final mode in ['JSON', 'worker off', 'length override']) {
    test('blocked write uses local file lengths with $mode', () async {
      final data = Uint8List(2048);
      final epoch = _sweepDay.millisecondsSinceEpoch ~/ 1000;
      final row = _row(1)
        ..timerStart = epoch - 3 * 86400
        ..syncedAt = epoch - 2 * 86400
        ..custodyDigest = confirmedDigest(data);
      if (mode == 'JSON') {
        walSqliteStoreOverride = false;
        await WalFileManager.resetIndexStoreForTesting();
        await WalFileManager.init();
        await WalFileManager.saveWals([row]);
        expect(WalFileManager.sqliteIndexActive, isFalse);
      } else {
        await seed([row]);
      }
      File('${dir.path}/${row.filePath}').writeAsBytesSync(data);
      var probes = 0;
      WalFileManager.sqliteWorkerForTesting.onRequestForTesting = (request) {
        if ((request as List).first == WalSqliteOp.cleanupLengths.index) probes++;
      };
      addTearDown(() => WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null);
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => _sweepDay,
          periodic: (_, __) => _NoTimer(),
          workerMutationsOff: () => mode == 'worker off',
          walFileLength: mode == 'length override' ? (_) async => data.length : null,
          freeDiskBytes: () async => minFreeDiskReserveBytes - 1);
      ledgers.add(sync);
      sync.start();
      await sync.walReady;
      await sync.applySyncedCopyRetention();
      SharedPreferencesUtil()
        ..localAudioRetention = 'recent'
        ..unlimitedLocalStorageEnabled = false;
      await sync.onAudioCodecChanged(BleAudioCodec.opus);
      sync.setDeviceInfo('omi-1', 'Omi');
      sync.onFrameCaptured(WalFrame(payload: [1, 2], syncKey: FrameSyncKey.fromIndex(1)));
      await expectLater(sync.sealForRouteChange(), throwsStateError);
      await sync.retentionSweepInFlightForTesting;
      expect(probes, 0);
      expect(onDisk(row), isFalse);
    });
  }

  group('history consumers reach cold rows', () {
    setUp(() => WalFileManager.warmTerminalRows = 10);

    test('a duplicate intake of a cold row is skipped, never re-admitted as new audio', () async {
      final rows = [for (var i = 0; i < 30; i++) _row(i)];
      await seed(rows, files: true);
      final sync = await startLedger();
      final cold = rows.first;
      expect(sync.testWals.any((w) => w.filePath == cold.filePath), isFalse, reason: 'cold at boot');

      final again = Wal.fromJson(cold.toJson()
        ..['status'] = 'miss'
        ..['synced_at'] = 0);
      await sync.addExternalWal(again, admittedGeneration: sync.sessionGeneration);
      final matches = store((s) => s.byFilePath(cold.filePath!));
      expect(matches, hasLength(1));
      expect(matches.single['status'], 'synced', reason: 'the synced row was not overwritten by a re-intake');
      expect(sync.testWals.where((w) => w.filePath == cold.filePath).single.status, WalStatus.synced);
    });

    for (final atBoot in [true, false]) {
      test('native intake never takes a file another account holds in cold history (F1), atBoot=$atBoot', () async {
        const name = 'audio_omibatchphone_opus_16000_1_fs320_$_t0.bin';
        const bytes = [1, 0, 0, 0, 5];
        final file = File('${dir.path}/$name');
        await seed([_row(0, file: name), for (var i = 1; i < 30; i++) _row(i)]);
        if (atBoot) file.writeAsBytesSync(bytes);
        SharedPreferencesUtil().uid = 'owner-b';
        // start() launches intake as soon as walReady completes. Check the cold row before that scan.
        expect((await WalFileManager.loadWals()).where((w) => w.filePath == name), isEmpty);
        final sync = await startLedger();
        if (!atBoot) {
          expect(sync.nativeWalForFileName(name), isNull);
          file.writeAsBytesSync(bytes);
        }
        await sync.nativeIntake.scan();
        expect(sync.nativeWalForFileName(name)?.ownerUid, _owner);
        expect(store((s) => s.byFilePath(name)).map((r) => r['owner_uid']), [_owner], reason: 'never a B row');
        expect(sync.testWals.where((w) => w.filePath == name), isEmpty, reason: 'nothing B could upload');
        expect(file.readAsBytesSync(), bytes);
      });
    }

    test('native intake never takes a file A\'s cold row names by an old container path (R12 #5)', () async {
      const name = 'audio_omibatchphoneauto_opus_fs320_16000_1_fs320_$_t0.bin';
      await seed([_row(0, file: '/old/Documents/$name'), for (var i = 1; i < 30; i++) _row(i)]);
      File('${dir.path}/$name').writeAsBytesSync([1, 0, 0, 0, 5]);
      SharedPreferencesUtil().uid = 'owner-b';
      final sync = await startLedger();
      await NativeRecordingIntake(sync).scan();
      expect(store((s) => s.byFilePath(name)), isEmpty, reason: 'never a B row');
      expect(sync.testWals.where((w) => w.fileBasename == name), isEmpty, reason: 'nothing B could upload');
      expect(File('${dir.path}/$name').existsSync(), isTrue);
    });

    test('an eviction while a park claim is held lets no file of A default to B (R2)', () async {
      const first = 'audio_omibatchphoneauto_opus_fs320_16000_1_fs320_$_t0.bin';
      const second = 'audio_omibatchphoneauto_opus_fs320_16000_1_fs320_${_t0 + 60}.bin';
      const parked = 'audio_omibatchpark42_opus_fs320_16000_1_fs320_${_t0 + 3600}.bin';
      await seed([_row(0, file: first), _row(1, file: second), for (var i = 2; i < 30; i++) _row(i)]);
      for (final name in [first, second, parked]) {
        File('${dir.path}/$name').writeAsBytesSync([1, 0, 0, 0, 5]);
      }
      File('${dir.path}/$parked.park.json')
          .writeAsStringSync(jsonEncode({'uid': 'owner-b', 'recordingSessionId': 'session'}));
      SharedPreferencesUtil().uid = 'owner-b';
      final sync = await startLedger();
      const channel = MethodChannel('com.omi/capture_policy');
      var claims = 0;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
        // A retention pass ends while the platform claim is held: both hydrated rows leave RAM.
        claims++;
        sync.evictColdHistory();
        return false;
      });
      addTearDown(() =>
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));

      await NativeRecordingIntake(sync).scan();
      expect(claims, greaterThanOrEqualTo(1));
      for (final name in [first, second]) {
        expect(store((s) => s.byFilePath(name)).map((r) => r['owner_uid']), [_owner], reason: 'never a B row: $name');
        expect(sync.testWals.where((w) => w.filePath == name), isEmpty, reason: 'nothing B could upload: $name');
      }
    });

    test('a scan lists the native folder on a worker, not per entry on the UI isolate (M8b)', () async {
      await seed([for (var i = 0; i < 30; i++) _row(i)]);
      for (var i = 0; i < 300; i++) {
        File('${dir.path}/unrelated_$i.json').writeAsBytesSync([0]);
      }
      final sync = await startLedger();
      final workers = offUiIsolateWorkerCompletions, fallbacks = offUiIsolateFallbacks;
      final intake = NativeRecordingIntake(sync);
      await intake.scan();
      await intake.scan();
      expect(intake.walksForTesting, 2);
      expect(offUiIsolateWorkerCompletions - workers, greaterThanOrEqualTo(2),
          reason: 'each walk lists the folder on a worker, off the UI isolate');
      expect(offUiIsolateFallbacks, fallbacks);
    });

    test('a native file already in cold history leaves no storage reservation behind (F6)', () async {
      const name = 'audio_omibatchphone_opus_16000_1_fs320_$_t0.bin';
      await seed([_row(0, file: name), for (var i = 1; i < 30; i++) _row(i)]);
      // The row's 60 s at 50 frames/s, so a re-intake is the same record.
      final bytes = [
        for (var f = 0; f < 3000; f++) ...[1, 0, 0, 0, 5]
      ];
      File('${dir.path}/$name').writeAsBytesSync(bytes);
      // Room for one file's bytes above the reserve; a phantom reservation of the same size blocks them.
      final sync = await startLedger(freeBytes: minFreeDiskReserveBytes + bytes.length);
      for (var scan = 0; scan < 2; scan++) {
        await NativeRecordingIntake(sync).scan();
        sync.evictColdHistory();
      }
      expect(
          await sync.ensureStorageAdmission(bytes: bytes.length, admittedGeneration: sync.sessionGeneration), isTrue);
      expect(store((s) => s.byFilePath(name)).single['status'], 'synced');
    });

    test('cold shadow keys equal the stored row keys over a mixed working set, rebuilt only on change (M7)', () async {
      String reference(Wal wal) => WalSqliteStore.rowKey({
            'owner_uid': wal.ownerUid,
            'file_path': wal.filePath,
            'device': wal.device,
            'timer_start': wal.timerStart,
            'codec': wal.codec.toString(),
            'file_num': wal.fileNum,
            'storage_offset': wal.storageOffset,
          });
      final phone = _row(0);
      final rows = [
        phone,
        // The SD-card copy of the same recording: same device and start, so the same id.
        Wal.fromJson(phone.toJson()
          ..['storage'] = 'sdcard'
          ..['file_path'] = null
          ..['status'] = 'miss'
          ..['synced_at'] = 0),
        _row(1, owner: null),
        Wal.fromJson(_row(2).toJson()..['recovered_orphan'] = true),
        _row(3, owner: 'owner-b'),
        Wal.fromJson(_row(4).toJson()
          ..['file_path'] = null
          ..['storage'] = 'sdcard'
          ..['file_num'] = 2
          ..['storage_offset'] = 512),
        for (var i = 5; i < 40; i++) _row(i, status: i.isEven ? WalStatus.synced : WalStatus.miss),
      ];
      await seed(rows);
      final sync = await startLedger();
      await sync.prepareStorageClear(StorageClearScope.uploaded); // reads cold rows in, mixed buckets
      Set<String> expected() {
        final before = WalFileManager.sqliteColdBefore!;
        return {
          for (final wal in [...sync.testRetiredWals, ...sync.testForeignWals, ...sync.testWals])
            if (wal.timerStart < before) reference(wal),
        };
      }

      expect(sync.coldShadowKeysForTesting(), expected());
      expect(sync.coldShadowKeysForTesting(), contains(predicate<String>((k) => k.startsWith('["d"'))));
      // An identity change (an owner stamp, a moved file) moves the key; the set follows.
      final moved = sync.testWals.firstWhere((w) => w.timerStart < WalFileManager.sqliteColdBefore!);
      moved.ownerUid = 'owner-c';
      expect(sync.coldShadowKeysForTesting(), expected());
      expect(sync.coldShadowKeysForTesting(), contains(reference(moved)));
    });

    test('history reads, summaries and playback encode only changed row keys, never every row (M7)', () async {
      final rows = [for (var i = 0; i < 60; i++) _row(i, conversationId: i < 3 ? 'conv-old' : null)];
      await seed(rows, files: true);
      final sync = await startLedger();
      await sync.prepareStorageClear(StorageClearScope.uploaded); // 50 cold rows read into RAM
      final shadowed = sync.coldShadowKeysForTesting().length;
      expect(shadowed, greaterThanOrEqualTo(50));
      walRowKeyEncodes = 0;
      final pager = SyncedHistoryPager(() {})..observe(sync);
      for (var read = 0; read < 5; read++) {
        await sync.coldHistoryPage(limit: 10);
        await sync.coldHistorySummary();
        await WalFileManager.readColdRows(const WalColdQuery(conversationId: 'conv-old'),
            exclude: sync.coldShadowKeysForTesting());
      }
      await pager.loadMore();
      // ignore: avoid_print
      print('M7 shadow keys: $shadowed rows shadowed, 15 reads + a page, UI-isolate encodes=$walRowKeyEncodes '
          '(per-read rebuild: ${15 * shadowed})');
      expect(walRowKeyEncodes, 0, reason: 'unchanged rows are never re-encoded');

      sync.testWals.firstWhere((w) => w.timerStart < WalFileManager.sqliteColdBefore!).ownerUid = 'owner-b';
      await sync.coldHistoryPage(limit: 10);
      await sync.coldHistoryPage(limit: 10);
      expect(walRowKeyEncodes, 1, reason: 'one changed row, one encode');
    });

    test('backgrounding reads no cold history: retention after an upload pass and history refreshes (M7)', () async {
      // "Always" until the app is in the background, so the launch sweep leaves every row.
      SharedPreferences.setMockInitialValues({
        'uid': _owner,
        'localAudioRetention': SharedPreferencesUtil.localAudioRecent,
        'unlimitedLocalStorageEnabled': true,
      });
      await SharedPreferencesUtil.init();
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final rows = [
        for (var i = 0; i < 40; i++)
          Wal.fromJson(_row(i).toJson()
            ..['timer_start'] = now - 86400 * 20 + i * 60
            ..['synced_at'] = now - 86400 * 19 + i),
      ];
      await seed(rows, files: true);
      final sync = await startLedger();
      final pager = SyncedHistoryPager(() {})..observe(sync);
      sync.didChangeAppLifecycleState(AppLifecycleState.paused);
      await sync.testWalIoQuiescent;
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
      final cold = rows.where((w) => w.timerStart < WalFileManager.sqliteColdBefore!).toList();
      expect(cold, isNotEmpty);
      final reads = WalFileManager.coldReadsForTesting;
      await sync.applySyncedCopyRetention(); // what every upload pass ends with
      sync.evictColdHistory();
      pager.observe(sync); // SyncProvider's 10 s refresh
      // ignore: avoid_print
      print('M7 background: cold reads ${WalFileManager.coldReadsForTesting - reads}');
      expect(WalFileManager.coldReadsForTesting - reads, 0);
      expect(cold.where(stored), hasLength(cold.length), reason: 'cold copies wait for the foreground');

      sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
      await sync.applySyncedCopyRetention();
      expect(cold.where(stored), isEmpty, reason: 'the foreground sweep reaches them');
      expect(pager.summary, isNull, reason: 'a summary pass starts when a screen reads totals');
      await waitForCondition(() => pager.summary != null, 'cold history summary');
      expect(pager.summary, isNotNull);
    });

    test('a capture root never reuses a source-frame ordinal after its rows leave RAM', () async {
      final root = _row(0)
        ..captureRoot = 'root-1'
        ..sourceFrameStart = 1000
        ..sourceClockEpoch = 2;
      await seed([root, for (var i = 1; i < 30; i++) _row(i)]);
      final sync = await startLedger();
      await sync.prepareStorageClear(StorageClearScope.uploaded);
      expect(sync.testWals.any((w) => w.captureRoot == 'root-1'), isTrue, reason: 'read in');
      expect(sync.evictColdHistory(), greaterThan(0));
      expect(sync.testWals.any((w) => w.captureRoot == 'root-1'), isFalse, reason: 'evicted again');

      final frame =
          sync.onFrameCaptured(WalFrame(payload: [1, 2], syncKey: FrameSyncKey.fromIndex(1)), captureRoot: 'root-1');
      expect(frame.sourceFramePosition, 1000 + root.totalFrames);
      expect(frame.sourceClockEpoch, 2);
    });

    test('Free up space and Delete everything remove cold rows and their files', () async {
      final rows = [
        for (var i = 0; i < 30; i++) _row(i),
        for (var i = 30; i < 35; i++) _row(i, status: WalStatus.outsideRecoveryWindow),
        for (var i = 35; i < 50; i++) _row(i),
      ];
      await seed(rows, files: true);
      final sync = await startLedger();
      final cold = rows.where((w) => !sync.testWals.any((r) => r.filePath == w.filePath)).toList();
      // 10 warm synced rows; the unconfirmed failed rows (synced_at 0) are always resident.
      expect(cold.length, rows.length - 15);

      await sync.deleteAllSyncedWals();
      for (final wal in rows.where((w) => w.status == WalStatus.synced)) {
        expect(stored(wal), isFalse, reason: wal.filePath);
        expect(onDisk(wal), isFalse, reason: wal.filePath);
      }
      expect(rows.where((w) => w.status == WalStatus.outsideRecoveryWindow).every(stored), isTrue);

      await sync.deleteAllCorruptedWals();
      expect(store((s) => s.rowCount), 0);
      expect(rows.any(onDisk), isFalse);
    });

    test('deleting a warm row keeps a file a cold row still names', () async {
      const shared = 'audio_shared.bin';
      // Another account's cold row names the same file (row identity is owner + file).
      final rows = [_row(0, file: shared, owner: 'owner-b'), for (var i = 1; i < 30; i++) _row(i)];
      final warm = _row(41, status: WalStatus.miss, file: shared);
      await seed([...rows, warm], files: true);
      final sync = await startLedger();
      final target = sync.testWals.singleWhere((w) => w.timerStart == warm.timerStart);
      await sync.deleteWal(target);
      expect(store((s) => s.byFilePath(shared)).map((r) => r['owner_uid']), ['owner-b'],
          reason: 'the warm row is gone; the cold row naming the file remains');
      expect(File('${dir.path}/$shared').existsSync(), isTrue, reason: 'still referenced by cold history');
    });

    test('account purge deletes the account\'s cold rows by owner_uid and keeps everyone else\'s', () async {
      final mine = [for (var i = 0; i < 30; i++) _row(i)];
      final theirs = [for (var i = 0; i < 30; i++) _row(i, owner: 'owner-b')];
      await seed([...mine, ...theirs], files: true);
      final sync = await startLedger();
      expect(await sync.purgeAccountWals(_owner), mine.length);
      expect(mine.any(stored), isFalse);
      expect(mine.any(onDisk), isFalse);
      expect(theirs.every(stored), isTrue);
      expect(theirs.every(onDisk), isTrue);
    });

    test('a returning account sees its cold history; another account never does', () async {
      final mine = [for (var i = 0; i < 25; i++) _row(i)];
      final theirs = [for (var i = 0; i < 25; i++) _row(100 + i, owner: 'owner-b')];
      await seed([...mine, ...theirs]);
      final sync = await startLedger();
      Future<List<Wal>> history() async {
        final rows = <Wal>[];
        WalColdCursor? after;
        do {
          final page = await sync.coldHistoryPage(after: after, limit: 7);
          rows.addAll(page.rows);
          after = page.next;
        } while (after != null);
        return rows;
      }

      final asA = await history();
      expect(asA.map((w) => w.ownerUid).toSet(), {_owner});
      expect(asA, hasLength(25), reason: 'every one of A\'s rows is cold: B holds the 10 newest');

      final before = sync.coldHistoryRevision;
      SharedPreferencesUtil().uid = 'owner-b';
      await sync.rehydrateForCurrentUser();
      expect(sync.coldHistoryRevision, isNot(before));
      final asB = await history();
      expect(asB.map((w) => w.ownerUid).toSet(), {'owner-b'});
      final warmB = sync.testWals.where((w) => w.ownerUid == 'owner-b').toList();
      expect(warmB, hasLength(10), reason: 'B\'s warm rows re-admitted from the parked bucket');
      expect(asB.length + warmB.length, theirs.length);
      expect(asB.map((w) => w.timerStart).toList(), [...asB.map((w) => w.timerStart)]..sort((a, b) => b - a));
    });

    test('retention deletes expired cold copies and leaves none of what it kept in RAM', () async {
      SharedPreferences.setMockInitialValues({'uid': _owner, 'autoRemoveSyncedCopies': true});
      await SharedPreferencesUtil.init();
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final rows = [
        for (var i = 0; i < 30; i++) _row(i), // confirmed in 2023: past 30 days
        for (var i = 0; i < 15; i++)
          Wal.fromJson(_row(1000 + i).toJson()
            ..['timer_start'] = now - 86400 * 40 + i * 60
            ..['synced_at'] = now - 86400 + i), // confirmed yesterday: kept
      ];
      await seed(rows, files: true);
      final sync = await startLedger();
      await sync.applySyncedCopyRetention();
      expect(rows.take(30).any(stored), isFalse);
      expect(rows.take(30).any(onDisk), isFalse);
      expect(rows.skip(30).every(stored), isTrue);
      expect(sync.testWals.where((w) => w.status == WalStatus.synced).length, lessThanOrEqualTo(10),
          reason: 'kept cold rows were evicted again');
    });

    test('local playback finds a conversation whose rows are only in SQLite', () async {
      final start = DateTime.fromMillisecondsSinceEpoch(_t0 * 1000);
      final conversation = ServerConversation(
        id: 'conv-old',
        createdAt: start,
        startedAt: start,
        finishedAt: start.add(const Duration(minutes: 3)),
        structured: Structured('t', ''),
        transcriptSegments: [
          TranscriptSegment(
              id: 's',
              translations: const [],
              text: 'hi',
              speaker: 'SPEAKER_00',
              isUser: false,
              personId: null,
              start: 1,
              end: 170),
        ],
      );
      final rows = [
        for (var i = 0; i < 3; i++) _row(i, conversationId: 'conv-old'),
        for (var i = 10; i < 40; i++) _row(i),
      ];
      await seed(rows, files: true);
      final sync = await startLedger();
      final warm = await sync.getAllWals();
      expect(LocalConversationAudio.match(conversation, warm, ownerUid: _owner).coverage, LocalAudioCoverage.none);
      final cold = await LocalPlayback.coldCandidates(sync, conversation, _owner);
      expect(cold.map((w) => w.conversationId).toSet(), {'conv-old'});
      final audio = LocalConversationAudio.match(conversation, [...warm, ...cold], ownerUid: _owner);
      expect(audio.coverage, LocalAudioCoverage.full);
      expect(audio.parts.map((p) => p.wal.timerStart), [_t0, _t0 + 60, _t0 + 120]);
    });

    test('Offline Sync history pages newest first with no overlap, and the summary counts every cold row', () async {
      final rows = [for (var i = 0; i < 260; i++) _row(i), _row(500, status: WalStatus.miss)];
      await seed(rows);
      final sync = await startLedger();
      final warmFiles = sync.testWals.map((w) => w.filePath).toSet();
      var notified = 0;
      final pager = SyncedHistoryPager(() => notified++)..observe(sync);
      await waitForCondition(() => pager.summary != null, 'cold history summary');
      expect(pager.summary?.rows, 250);
      expect(pager.summary?.syncedRows, 250);
      final sizes = <int>[];
      while (pager.hasMore) {
        final before = pager.older.length;
        await pager.loadMore();
        sizes.add(pager.older.length - before);
      }
      expect(sizes, [100, 100, 50]);
      expect(pager.older.map((w) => w.filePath).toSet().intersection(warmFiles), isEmpty);
      final starts = pager.older.map((w) => w.timerStart).toList();
      expect(starts, [...starts]..sort((a, b) => b - a));
      expect(
          starts.first,
          lessThan(sync.testWals
              .where((w) => w.status == WalStatus.synced)
              .map((w) => w.timerStart)
              .reduce((a, b) => a < b ? a : b)));
      expect(notified, greaterThan(0));

      final merged = pager.merge(
          sync.testWals.where(walListedSynced).toList()..sort((a, b) => b.timerStart.compareTo(a.timerStart)),
          walListedSynced);
      expect(merged, hasLength(260));
      expect(merged.map((w) => w.timerStart).toList(), [...merged.map((w) => w.timerStart)]..sort((a, b) => b - a));
    });

    test('a history row is deleted even when a warm row shares its id (F3 fix-check)', () async {
      final rows = [for (var i = 0; i < 30; i++) _row(i)];
      // The SD-card copy of row 0's recording: same device and start, so the same Wal.id; still resident.
      final sdCopy = Wal.fromJson(rows.first.toJson()
        ..['storage'] = 'sdcard'
        ..['file_path'] = null
        ..['status'] = 'miss'
        ..['synced_at'] = 0);
      await seed([...rows, sdCopy], files: true);
      final sync = await startLedger();
      expect(sync.testWals.where((w) => w.id == rows.first.id).map((w) => w.storage), [WalStorage.sdcard]);
      final cold = (await sync.coldHistoryPage(limit: 1000)).rows.singleWhere((w) => w.filePath == rows.first.filePath);
      await sync.deleteWal(cold);
      expect(stored(rows.first), isFalse);
      expect(onDisk(rows.first), isFalse);
      expect(sync.testWals.where((w) => w.id == rows.first.id).map((w) => w.storage), [WalStorage.sdcard],
          reason: 'the SD-card copy is untouched');
    });

    test('a recovered orphan in history is deleted by its stored row, though its id is not its wal_id (F11)', () async {
      final rows = [for (var i = 0; i < 30; i++) _row(i)];
      final orphan = Wal.fromJson(rows.first.toJson()..['recovered_orphan'] = true);
      expect(orphan.id, startsWith('orphan_'));
      await seed([orphan, ...rows.skip(1)], files: true);
      final sync = await startLedger();
      final cold = (await sync.coldHistoryPage(limit: 1000)).rows.singleWhere((w) => w.filePath == orphan.filePath);
      expect(cold.id, orphan.id);
      await sync.deleteWal(cold);
      expect(stored(orphan), isFalse);
      expect(onDisk(orphan), isFalse);
    });

    test('a sign-out stamp issued while a load holds the index never deadlocks it (independent review F5)', () async {
      await seed([for (var i = 0; i < 30; i++) _row(i, owner: null)]);
      await WalFileManager.loadWals(); // the cold boundary is set
      expect(WalFileManager.sqliteColdBefore, isNotNull);
      final load = WalFileManager.loadWals(); // takes the index slot first
      final stamp = WalFileManager.stampOwnerlessCold(_owner);
      await Future.wait([load, stamp]).timeout(const Duration(seconds: 10));
      final next = await WalFileManager.loadWals().timeout(const Duration(seconds: 10));
      expect(next, isNotEmpty);
      expect(store((s) => s.byFilePath(_row(0, owner: null).filePath!)).single['owner_uid'], _owner);
    });

    test('a delete keeps the file and the row while the cold reference count cannot be read (F5)', () async {
      const shared = 'audio_shared.bin';
      final rows = [_row(0, file: shared, owner: 'owner-b'), for (var i = 1; i < 30; i++) _row(i)];
      final warm = _row(41, status: WalStatus.miss, file: shared);
      await seed([...rows, warm], files: true);
      final sync = await startLedger();
      final target = sync.testWals.singleWhere((w) => w.timerStart == warm.timerStart);
      // Every read sees the cold set change underneath it (a hydrate, then an evict).
      var reads = 0;
      WalFileManager.afterColdReferenceRead = () async {
        reads++;
        await sync.prepareStorageClear(StorageClearScope.uploaded);
        sync.evictColdHistory();
      };
      await sync.deleteWal(target);
      expect(reads, greaterThan(1), reason: 'a read the cold set moved under is read again');
      expect(sync.testWals.any((w) => identical(w, target)), isTrue, reason: 'unknown is never read as zero');
      expect(File('${dir.path}/$shared').existsSync(), isTrue);

      WalFileManager.afterColdReferenceRead = null;
      await sync.deleteWal(target);
      expect(sync.testWals.any((w) => identical(w, target)), isFalse);
      expect(File('${dir.path}/$shared').existsSync(), isTrue, reason: 'the cold row still names it');
    });

    test('a user delete keeps a file whose other row is read in during its cold count (r3 #1)', () async {
      const shared = 'audio_shared_user_delete.bin';
      final rows = [_row(0, file: shared, owner: 'owner-b'), for (var i = 1; i < 30; i++) _row(i)];
      final warm = _row(41, status: WalStatus.miss, file: shared);
      await seed([...rows, warm], files: true);
      final sync = await startLedger();
      expect(sync.testWals.any((w) => w.ownerUid == 'owner-b'), isFalse, reason: 'B starts cold');
      final target = sync.testWals.singleWhere((w) => w.timerStart == warm.timerStart);
      var readIn = false;
      WalFileManager.afterColdReferenceRead = () async {
        if (readIn) return;
        readIn = true;
        await sync.readNativeFilesFromHistory([shared]);
      };
      await sync.deleteWal(target);
      WalFileManager.afterColdReferenceRead = null;
      expect(readIn, isTrue, reason: 'B was read in during the cold count');
      expect(sync.testWals.any((w) => identical(w, target)), isFalse, reason: 'A is deleted');
      expect(File('${dir.path}/$shared').existsSync(), isTrue, reason: 'B still names it');
    });

    test('account purge keeps a file another row names in different case on case-insensitive storage (r3 #2)',
        () async {
      // iOS stores both names as one file.
      walStorageFoldsCaseOverride = true;
      final mine = _row(41, status: WalStatus.miss, file: 'audio_case_r3.bin');
      final theirs = _row(42, status: WalStatus.miss, file: 'AUDIO_CASE_R3.bin', owner: 'owner-b');
      await seed([mine, theirs], files: true);
      final sync = await startLedger();
      expect(await sync.purgeAccountWals(_owner), 1);
      expect(stored(theirs), isTrue);
      expect(onDisk(mine), isTrue, reason: 'B names the one shared file');
    });

    test('account purge unlinks its file when another row names a different-case file on case-sensitive storage',
        () async {
      // Astra, convergence review of #28889: on Android the names are two files. Keeping A's file
      // without A's row would let B's next native scan adopt A's bytes and upload them as B's.
      walStorageFoldsCaseOverride = false;
      const name = 'audio_omibatchphoneauto_opus_fs320_16000_1_fs320_1720000000.bin';
      final mine = _row(41, status: WalStatus.miss, file: name);
      final theirs = _row(42, status: WalStatus.miss, file: name.toUpperCase(), owner: 'owner-b');
      await seed([mine, theirs], files: true);
      final sync = await startLedger();
      expect(await sync.purgeAccountWals(_owner), 1);
      expect(stored(mine), isFalse);
      expect(onDisk(mine), isFalse, reason: "A's bytes go with A's row: nothing is left for B to adopt");
      expect(store((s) => s.allRows()).map((r) => r['file_path']), [theirs.filePath],
          reason: 'B keeps only its own row');
    });

    // R3 (Astra, final review of #28889): a row moves from cold to warm between the two halves of the
    // retention reference count. B's row is kept and must keep its audio.
    for (final storageClear in [false, true]) {
      test(
          'a row read in during the cold reference count keeps its file '
          '(${storageClear ? 'Free up space' : 'native history read'}, R3)', () async {
        SharedPreferences.setMockInitialValues({'uid': 'owner-b', 'autoRemoveSyncedCopies': false});
        await SharedPreferencesUtil.init();
        const shared = 'audio_shared_r3.bin';
        final now = _sweepDay.millisecondsSinceEpoch ~/ 1000;
        Wal at(Wal wal, {required int start, required int synced}) => Wal.fromJson(wal.toJson()
          ..['timer_start'] = start
          ..['synced_at'] = synced);
        // Captured 35 days ago; A confirmed 34 days ago (expired), B yesterday (kept).
        final a = at(_row(0, owner: 'owner-a', file: shared), start: now - 86400 * 35, synced: now - 86400 * 34);
        final b = at(_row(1, owner: 'owner-b', file: shared), start: now - 86400 * 35 + 60, synced: now - 86400);
        final recent = [
          for (var i = 0; i < 12; i++)
            at(_row(10 + i, owner: 'owner-b'), start: now - 86400 + i * 60, synced: now - 600),
        ];
        await seed([a, b, ...recent], files: true);
        // Existing-install retention off: the legacy 30-day sweep runs.
        final sync = await startLedger(now: () => _sweepDay, existingRetentionOff: () async => true);
        expect(sync.testWals.any((w) => w.filePath == shared), isFalse, reason: 'A and B start cold');

        Future<void>? readIn;
        WalFileManager.afterColdReferenceRead = () async {
          if (readIn != null) return;
          readIn = storageClear
              ? sync.prepareStorageClear(StorageClearScope.uploaded)
              : sync.readNativeFilesFromHistory([shared]);
          // Free up space may wait for the sweep; it must not deadlock it.
          await Future.any([readIn!, Future<void>.delayed(const Duration(seconds: 1))]);
        };
        SharedPreferencesUtil().autoRemoveSyncedCopies = true; // the legacy 30-day sweep, from here on only
        await sync.applySyncedCopyRetention();
        expect(readIn, isNotNull, reason: 'the read-in ran during the count');
        await readIn;
        WalFileManager.afterColdReferenceRead = null;

        expect(store((s) => s.byFilePath(shared)).map((r) => r['owner_uid']), ['owner-b'],
            reason: 'A expired and went; B is kept');
        expect(File('${dir.path}/$shared').readAsBytesSync(), [1, 2, 3], reason: 'B keeps its audio');
      });
    }

    test('a recount that fails after a finished batch saves the rows that batch unlinked (R3 converge)', () async {
      SharedPreferences.setMockInitialValues({'uid': _owner, 'autoRemoveSyncedCopies': false});
      await SharedPreferencesUtil.init();
      final now = _sweepDay.millisecondsSinceEpoch ~/ 1000;
      Wal at(Wal wal, {required int start, required int synced}) => Wal.fromJson(wal.toJson()
        ..['timer_start'] = start
        ..['synced_at'] = synced);
      // 30 expired copies: one full batch of 25, then the rest.
      final expired = [
        for (var i = 0; i < 30; i++) at(_row(i), start: now - 86400 * 35 + i * 60, synced: now - 86400 * 34),
      ];
      final recent = [
        for (var i = 0; i < 12; i++) at(_row(50 + i), start: now - 86400 + i * 60, synced: now - 600),
      ];
      await seed([...expired, ...recent], files: true);
      final sync = await startLedger(now: () => _sweepDay, existingRetentionOff: () async => true);
      var reads = 0;
      WalFileManager.afterColdReferenceRead = () async {
        if (++reads > 1) throw const FileSystemException('cold read failed');
        // After the first batch's unlinks, a row joins the ledger: the next batch recounts.
        unawaited(() async {
          // Zero-delay polls run ahead of the sweep's own yield between batches.
          for (var i = 0; i < 1000000 && expired.where((w) => !onDisk(w)).length < 25; i++) {
            await Future<void>.delayed(Duration.zero);
          }
          sync.testWals.add(_row(100, status: WalStatus.miss));
        }());
      };
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
      try {
        await sync.applySyncedCopyRetention();
      } catch (_) {}
      WalFileManager.afterColdReferenceRead = null;
      expect(reads, 2, reason: 'the recount ran and failed');
      final unlinked = expired.where((w) => !onDisk(w)).toList();
      expect(unlinked, hasLength(greaterThanOrEqualTo(25)));
      for (final wal in unlinked) {
        expect(stored(wal), isFalse, reason: 'an unlinked file\'s row is saved as gone');
      }
    });

    test('an ownerless twin of an account\'s cold row goes to no other account, even after a restart (F2)', () async {
      // The same file under no owner and under A: stamping the first would collide with the second.
      final twin = _row(0, owner: null, file: 'audio_twin.bin');
      final mine = _row(1, file: 'audio_twin.bin');
      await seed(
          [twin, mine, for (var i = 2; i < 20; i++) _row(i, owner: null), for (var i = 30; i < 45; i++) _row(i)]);
      final sync = await startLedger();
      sync.clearUserData();
      SharedPreferencesUtil().uid = 'owner-b';
      await sync.rehydrateForCurrentUser();
      expect((await sync.coldHistoryPage(limit: 1000)).rows, isEmpty);
      expect(store((s) => s.byFilePath(twin.filePath!)).map((r) => r['owner_uid']), [_owner],
          reason: 'the twin row folds into the row that owns its file');

      SharedPreferencesUtil().uid = _owner;
      await sync.rehydrateForCurrentUser();
      final asA = (await sync.coldHistoryPage(limit: 1000)).rows;
      expect(asA.where((w) => w.filePath == twin.filePath).map((w) => w.ownerUid), [_owner]);
      expect(asA.any((w) => w.ownerUid == null), isFalse);

      // A fresh launch as B: its load stamp must not re-key the twin to B (F2).
      await sync.stop();
      ledgers.remove(sync);
      SharedPreferencesUtil().uid = 'owner-b';
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
      final asB = await startLedger();
      expect(store((s) => s.byFilePath(twin.filePath!)).map((r) => r['owner_uid']), isNot(contains('owner-b')));
      expect((await asB.coldHistoryPage(limit: 1000)).rows.where((w) => w.filePath == twin.filePath), isEmpty);
    });

    group('a sign-out stamp that never committed (full round F1)', () {
      final legacy = [for (var i = 0; i < 20; i++) _row(i, owner: null, conversationId: 'conv-a')];
      Future<void> seedAsB({String? pending = _owner}) async {
        await seed([...legacy, for (var i = 30; i < 45; i++) _row(i)], files: true);
        // A's sign-out recorded itself, then the process died before its stamp committed.
        if (pending != null) await SharedPreferencesUtil().saveString(WalFileManager.ownerStampPendingKey, pending);
        SharedPreferencesUtil().uid = 'owner-b';
      }

      Future<void> relaunch() async {
        for (final sync in ledgers) {
          await sync.stop();
        }
        ledgers.clear();
        await WalFileManager.resetIndexStoreForTesting();
        await WalFileManager.init();
      }

      Future<void> expectHiddenFromB(LocalWalSyncImpl asB) async {
        expect(asB.testWals.where((w) => w.conversationId == 'conv-a'), isEmpty);
        expect((await asB.coldHistoryPage(limit: 1000)).rows.where((w) => w.conversationId == 'conv-a'), isEmpty);
        final start = DateTime.fromMillisecondsSinceEpoch(_t0 * 1000);
        final conversation = ServerConversation(
            id: 'conv-a',
            createdAt: start,
            startedAt: start,
            finishedAt: start.add(const Duration(minutes: 20)),
            structured: Structured('t', ''),
            transcriptSegments: const []);
        expect(await LocalPlayback.coldCandidates(asB, conversation, 'owner-b'), isEmpty);
      }

      for (final onboarding in [false, true]) {
        test('failed SQLite stamp at ${onboarding ? "account switch" : "sign-out"} then restart hides A from B',
            () async {
          final newer = [for (var i = 30; i < 40; i++) _row(i)];
          final mine = _row(40, owner: 'owner-b');
          await seed([...legacy, ...newer, mine], files: true);
          // Abort the actual re-key transaction at A's load and again at sign-out.
          final db = sqlite3.open(walSqlitePath(dir.path));
          try {
            db.execute('''CREATE TRIGGER fail_stamp BEFORE DELETE ON wals WHEN OLD.owner_uid IS NULL
                          BEGIN SELECT RAISE(ABORT, 'stamp failed'); END''');
            final asA = await startLedger();
            expect(asA.testWals.where((w) => w.conversationId == 'conv-a'), isEmpty);
            asA.clearUserData();
            if (onboarding) {
              await SharedPreferencesUtil().clear(); // Use a Different Account
            } else {
              await clearPreferencesForSignOut();
            }
            await WalFileManager.readColdRows(const WalColdQuery(limit: 1)); // wait for the failed write
            expect(store((s) => s.byFilePath(legacy.last.filePath!).single['owner_uid']), isNull);
          } finally {
            db.dispose();
          }
          // Losing two newer rows moves the newest legacy row into the next load's warm window.
          store((s) => s.applyDelta(removedOriginals: newer.take(2).map((w) => w.toJson())));
          await (await SharedPreferences.getInstance()).reload();
          await SharedPreferencesUtil.init();
          await SharedPreferencesUtil().saveString('uid', 'owner-b');
          await SharedPreferencesUtil().saveBool('unlimitedLocalStorageEnabled', true);
          await relaunch();
          final asB = await startLedger();
          await expectHiddenFromB(asB);
          expect(asB.testWals.map((w) => w.filePath), contains(mine.filePath));
          await asB.prepareStorageClear(StorageClearScope.uploaded);
          await expectHiddenFromB(asB);
          expect(WalFileManager.pendingOwnerStamp, _owner);

          final recovered = sqlite3.open(walSqlitePath(dir.path));
          try {
            recovered.execute('DROP TRIGGER fail_stamp');
          } finally {
            recovered.dispose();
          }
          await relaunch();
          await expectHiddenFromB(await startLedger());
          expect(store((s) => s.allRows().where((r) => r['conversation_id'] == 'conv-a').map((r) => r['owner_uid'])),
              List.filled(legacy.length, _owner));
          expect(WalFileManager.pendingOwnerStamp, isEmpty);
        });
      }

      test('the next launch, as B, stamps A\'s ownerless cold rows with A, never B', () async {
        await seedAsB();
        final asB = await startLedger();
        await expectHiddenFromB(asB);
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {_owner});
        expect(WalFileManager.pendingOwnerStamp, isEmpty, reason: 'cleared once the stamp committed');
      });

      test('a marker stamp that fails again keeps A\'s rows from everyone until a later launch stamps them', () async {
        await seedAsB();
        WalFileManager.failOwnerStampForTesting = true;
        final asB = await startLedger();
        await expectHiddenFromB(asB);
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {null});
        expect(WalFileManager.pendingOwnerStamp, _owner, reason: 'kept for the next launch');

        // Another launch in a new process: the process flag is gone, the marker is not.
        await relaunch();
        WalFileManager.failOwnerStampForTesting = true;
        await expectHiddenFromB(await startLedger());
        await relaunch();
        await expectHiddenFromB(await startLedger());
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {_owner});
        expect(WalFileManager.pendingOwnerStamp, isEmpty);
      });

      test(
          'a failed sign-out stamp, then B in the same process: hidden from B, stamped with A at the next launch (full round F3)',
          () async {
        await seedAsB(pending: null);
        SharedPreferencesUtil().uid = _owner;
        WalFileManager.failOwnerStampForTesting = true;
        final sync = await startLedger();
        sync.clearUserData();
        await WalFileManager.readColdRows(const WalColdQuery(limit: 1));
        expect(WalFileManager.pendingOwnerStamp, _owner, reason: 'the stamp failed');
        WalFileManager.failOwnerStampForTesting = false;
        SharedPreferencesUtil().uid = 'owner-b';
        await sync.rehydrateForCurrentUser();
        await expectHiddenFromB(sync);
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {null},
            reason: 'never B\'s');
        await relaunch();
        await expectHiddenFromB(await startLedger());
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {_owner});
        expect(WalFileManager.pendingOwnerStamp, isEmpty);
      });

      test('a direct switch stamps cold history with A after preferences already identify B', () async {
        await seedAsB(pending: null);
        SharedPreferencesUtil().uid = _owner;
        WalFileManager.failOwnerStampForTesting = true;
        final sync = await startLedger();
        WalFileManager.failOwnerStampForTesting = false;
        SharedPreferencesUtil().uid = 'owner-b';
        sync.clearUserData(ownerUid: _owner);
        expect(WalFileManager.pendingOwnerStamp, _owner);
        await WalFileManager.coldFileReferences(const {'none.bin'});
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {_owner});
        await sync.rehydrateForCurrentUser();
        await expectHiddenFromB(sync);
      });

      test('sign-out records the outgoing uid before its stamp; the next load clears it once every row is stamped',
          () async {
        await seedAsB(pending: null);
        SharedPreferencesUtil().uid = _owner;
        WalFileManager.failOwnerStampForTesting = true; // A's own load stamp fails: the rows stay ownerless
        final sync = await startLedger();
        WalFileManager.failOwnerStampForTesting = false;
        sync.clearUserData();
        expect(WalFileManager.pendingOwnerStamp, _owner, reason: 'recorded before any await');
        await WalFileManager.coldFileReferences(const {'none.bin'}); // waits for the sign-out stamp
        expect(legacy.map((w) => store((s) => s.byFilePath(w.filePath!).single['owner_uid'])).toSet(), {_owner});
        expect(WalFileManager.pendingOwnerStamp, _owner,
            reason: 'a cold-only stamp leaves the warm rows A\'s in memory only (R1)');
        await WalFileManager.loadWals();
        expect(WalFileManager.pendingOwnerStamp, isEmpty);
      });

      test('B\'s account deletion never purges A\'s ownerless row while A\'s stamp is pending (R12 #6)', () async {
        // Nothing is cold: the ownerless row loads into B's foreign bucket, quarantined as A's.
        final rows = [for (var i = 0; i < 6; i++) _row(i, owner: i == 3 ? null : _owner)];
        await seed(rows, files: true);
        await SharedPreferencesUtil().saveString(WalFileManager.ownerStampPendingKey, _owner);
        SharedPreferencesUtil().uid = 'owner-b';
        WalFileManager.failOwnerStampForTesting = true; // the launch stamp fails: the row stays ownerless
        final asB = await startLedger();
        await asB.purgeAccountWals('owner-b');
        expect(File('${dir.path}/${rows[3].filePath}').existsSync(), isTrue, reason: 'A\'s audio, not B\'s');
        expect(stored(rows[3]), isTrue);
        WalFileManager.failOwnerStampForTesting = false;
      });

      // R1: the app dies after sign-out, before the ledger saves its warm rows' outgoing owner.
      for (final total in [20, 6]) {
        test('a warm ownerless row of A never reaches B after a death following sign-out ($total rows, R1)', () async {
          // One legacy ownerless row among the newest ten; with 6 rows nothing is cold.
          final rows = [
            for (var i = 0; i < total; i++) _row(i, owner: i == total - 3 ? null : _owner, conversationId: 'conv-a'),
          ];
          final warmLegacy = rows[total - 3];
          await seed(rows, files: true);
          final asA = await startLedger();
          expect((await asA.getAllWals()).where((w) => w.filePath == warmLegacy.filePath), hasLength(1));
          asA.clearUserData();
          await WalFileManager.coldFileReferences(const {'none.bin'}); // the sign-out stamp has run
          // The process dies here: no ledger save, no graceful stop. B signs in at the next launch.
          ledgers.remove(asA);
          SharedPreferencesUtil().uid = 'owner-b';
          await WalFileManager.resetIndexStoreForTesting();
          await WalFileManager.init();
          final asB = await startLedger();
          final names = {for (final w in rows) w.filePath};
          expect((await asB.getAllWals()).where((w) => names.contains(w.filePath)), isEmpty,
              reason: 'Offline Sync lists and plays only these rows');
          expect(asB.testWals.where((w) => names.contains(w.filePath)), isEmpty);
          await expectHiddenFromB(asB);
          expect(store((s) => s.byFilePath(warmLegacy.filePath!)).single['owner_uid'], _owner);
          expect(WalFileManager.pendingOwnerStamp, isEmpty, reason: 'cleared once every ownerless row is A\'s');
          // A's ledger died: never stopped (a stop's save would be a stale write).
        });
      }
    });

    test('sign-out stamps ownerless cold rows, so the next account never lists them (F4)', () async {
      final legacy = [for (var i = 0; i < 20; i++) _row(i, owner: null)];
      final batch = _row(20, owner: null, file: 'audio_omibatch_20.bin');
      await seed([...legacy, batch, for (var i = 30; i < 45; i++) _row(i)]);
      final sync = await startLedger();
      Future<List<Wal>> history() async => (await sync.coldHistoryPage(limit: 1000)).rows;
      // The signed-in load already claims them, so a sign-out killed before its own stamp leaks none.
      expect((await history()).where((w) => w.ownerUid == _owner).length, greaterThanOrEqualTo(legacy.length));
      expect(store((s) => s.byFilePath(legacy.first.filePath!)).single['owner_uid'], _owner, reason: 'stamped at load');

      sync.clearUserData();
      SharedPreferencesUtil().uid = 'owner-b';
      await sync.rehydrateForCurrentUser();
      expect(await history(), isEmpty, reason: 'B sees none of A\'s history');
      expect(store((s) => s.byFilePath(legacy.first.filePath!)).single['owner_uid'], _owner);
      expect(store((s) => s.byFilePath(batch.filePath!)).single['owner_uid'], isNull,
          reason: 'a native batch receipt without an owner is never admitted; native migration resolves it');
      expect(store((s) => s.rowCount), 36);

      SharedPreferencesUtil().uid = _owner;
      await sync.rehydrateForCurrentUser();
      expect((await history()).where((w) => w.ownerUid == _owner).length, greaterThanOrEqualTo(legacy.length));
    });

    test('a full snapshot of the working set keeps cold history', () async {
      final rows = [for (var i = 0; i < 30; i++) _row(i)];
      await seed(rows);
      final warm = await WalFileManager.loadWals();
      expect(warm, hasLength(10));
      await WalFileManager.saveWals(warm);
      expect(store((s) => s.rowCount), 30);
    });
  });

  // #28815's existing-install retention reclaims rows outside the working set straight in SQLite.
  group('confirmed-copy reclaim and cold rows', () {
    setUp(() async {
      WalFileManager.warmTerminalRows = 10;
      SharedPreferences.setMockInitialValues({'uid': _owner, 'unlimitedLocalStorageEnabled': true});
      await SharedPreferencesUtil.init();
    });

    test('a hydrate racing a reclaim never adopts or writes back a reclaimed file_path', () async {
      final rows = [for (var i = 0; i < 60; i++) _row(i)];
      await seed(rows, files: true);
      var enabled = false, reads = 0;
      late final LocalWalSyncImpl sync;
      Future<void>? hydrate;
      List<Wal>? adopted; // what the ledger holds the moment the hydrate returns (before any evict)
      sync = await startLedger(existingRetentionOff: () async {
        // The second unlink batch: the first batch's files are gone, their rows not yet committed.
        if (enabled && ++reads == 3) {
          hydrate = sync
              .prepareStorageClear(StorageClearScope.uploaded)
              .then((_) => adopted = [...sync.testWals, ...sync.testForeignWals, ...sync.testRetiredWals]);
        }
        return !enabled;
      });
      expect(sync.testWals, hasLength(10));
      await sync.applySyncedCopyRetention();
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
      enabled = true;
      final removed = await sync.applySyncedCopyRetention();
      expect(hydrate, isNotNull, reason: 'the hydrate started mid-pass');
      await hydrate;
      final unlinked = rows.where((w) => !onDisk(w)).toList();
      expect(unlinked, isNotEmpty);
      expect(removed, unlinked.length);

      final ledger = adopted!;
      expect(ledger.length, greaterThan(10), reason: 'cold rows were read in');
      for (final wal in unlinked) {
        expect(stored(wal), isFalse, reason: '${wal.filePath} committed as reclaimed');
        for (final held in ledger.where((w) => w.timerStart == wal.timerStart)) {
          expect((held.filePath, held.audioReclaimed), (null, true), reason: 'hydrated after the commit');
        }
      }
      // A working-set write-back of everything the ledger held resurrects nothing.
      await WalFileManager.saveWals(ledger);
      expect(unlinked.any(stored), isFalse);
      expect(store((s) => s.rowCount), rows.length);
    });

    test('a reclaimed cold row reads back reclaimed and counts as no reference', () async {
      final rows = [for (var i = 0; i < 30; i++) _row(i)];
      await seed(rows, files: true);
      var enabled = false;
      final sync = await startLedger(existingRetentionOff: () async => !enabled);
      await sync.applySyncedCopyRetention();
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = false;
      enabled = true;
      expect(await sync.applySyncedCopyRetention(), rows.length);
      final cold = (await WalFileManager.readColdRows(const WalColdQuery())).rows.map((r) => r.$2).toList();
      expect(cold, isNotEmpty);
      expect(cold.every((w) => w.audioReclaimed && w.filePath == null), isTrue);
      expect(await WalFileManager.coldFileReferences({for (final w in rows) w.filePath!.toLowerCase()}), isEmpty);
    });
  });

  group('cold history on the SQLite workers', () {
    test('a cold read sends its query and a 5,000-key exclude as plain data, filtered in SQL', () async {
      final rows = [for (var i = 0; i < 6000; i++) _row(i)];
      await seed(rows);
      await startLedger();
      final cold = (await WalFileManager.readColdRows(const WalColdQuery())).rows;
      expect(cold.length, greaterThan(5000));
      final exclude = {for (final (key, _) in cold.take(5000)) key};

      final sent = <Object?>[];
      final reader = WalFileManager.sqliteReaderForTesting;
      reader.onRequestForTesting = sent.add;
      addTearDown(() => reader.onRequestForTesting = null);
      final read = await WalFileManager.readColdRows(const WalColdQuery(owners: [_owner]), exclude: exclude);
      reader.onRequestForTesting = null;

      expect(read.rows.map((r) => r.$1).toSet().intersection(exclude), isEmpty);
      expect(read.rows, hasLength(cold.length - 5000));
      final message = sent.single as List<Object?>;
      void expectPlainData(Object? value) {
        if (value == null || value is String || value is num || value is bool) return;
        if (value is List) return value.forEach(expectPlainData);
        fail('not plain data: ${value.runtimeType}');
      }

      expectPlainData(message);
      final keyBytes = exclude.fold<int>(0, (sum, key) => sum + utf8.encode(jsonEncode(key)).length + 1);
      expect(utf8.encode(jsonEncode(message)).length, lessThan(keyBytes + 1024),
          reason: 'the exclude keys plus a fixed query: no rows, no ledger, no closure');
    });

    test('a sign-out stamp sends its 5,000-key exclude as plain data, not rows or a closure', () async {
      final rows = [for (var i = 0; i < 6000; i++) _row(i)];
      await seed(rows);
      await startLedger();
      final cold = (await WalFileManager.readColdRows(const WalColdQuery())).rows;
      expect(cold.length, greaterThan(5000));
      final exclude = {for (final (key, _) in cold.take(5000)) key};

      final sent = <Object?>[];
      final worker = WalFileManager.sqliteWorkerForTesting;
      worker.onRequestForTesting = sent.add;
      addTearDown(() => worker.onRequestForTesting = null);
      await WalFileManager.stampOwnerlessCold(_owner, exclude: exclude);
      worker.onRequestForTesting = null;

      final message = sent.whereType<List<Object?>>().singleWhere((m) => m.first == WalSqliteOp.ownerStamp.index);
      void expectPlainData(Object? value) {
        if (value == null || value is String || value is num || value is bool) return;
        if (value is List) return value.forEach(expectPlainData);
        fail('not plain data: ${value.runtimeType}');
      }

      expectPlainData(message);
      final keyBytes = exclude.fold<int>(0, (sum, key) => sum + utf8.encode(jsonEncode(key)).length + 1);
      expect(utf8.encode(jsonEncode(message)).length, lessThan(keyBytes + 1024),
          reason: 'the exclude keys plus the owner and boundary: no rows, no ledger, no closure');
    });

    test('a commit during a history summary over 20,000 cold rows does not wait for it', () async {
      final rows = [for (var i = 0; i < 20000; i++) _row(i)];
      await seed(rows);
      final sync = await startLedger();
      final warm = sync.testWals.firstWhere((w) => w.timerStart >= (WalFileManager.sqliteColdBefore ?? 0));
      expect(WalFileManager.sqliteColdBefore, isNotNull);

      var summaryDone = false;
      final summary = WalFileManager.summarizeColdRows(const WalColdQuery(), _slowColdSummary)
          .whenComplete(() => summaryDone = true);
      await Future<void>.delayed(const Duration(milliseconds: 200)); // the summary is running on the reader
      warm.retryCount = 4;
      final commitWatch = Stopwatch()..start();
      await sync.persistRetryMetadata(warm);
      commitWatch.stop();
      expect(summaryDone, isFalse, reason: 'the commit finished while the summary still ran');
      expect(commitWatch.elapsedMilliseconds, lessThan(1500));
      expect(store((s) => s.byFilePath(warm.filePath!).single['retry_count']), 4);
      expect(await summary, greaterThan(19000));
    });

    test('the reader opens read-only: a first cold read answers while another engine holds a write', () async {
      final rows = [for (var i = 0; i < 400; i++) _row(i)];
      await seed(rows);
      await startLedger();
      await WalFileManager.sqliteReaderForTesting.dispose(); // the next read opens a fresh reader connection
      final peer = sqlite3.open(walSqlitePath(dir.path));
      addTearDown(peer.dispose);
      peer.execute('PRAGMA busy_timeout=5000');
      peer.execute('BEGIN IMMEDIATE'); // a long write by another engine
      try {
        final watch = Stopwatch()..start();
        final read = await WalFileManager.readColdRows(const WalColdQuery());
        expect(read.rows, isNotEmpty);
        expect(watch.elapsedMilliseconds, lessThan(2000), reason: 'no schema setup or metadata write to wait for');
      } finally {
        peer.execute('ROLLBACK');
      }
      await expectLater(
          WalFileManager.sqliteReaderForTesting.request<Object?>([WalSqliteOp.commit.index, walSqlitePath(dir.path)]),
          throwsStateError,
          reason: 'the reader refuses write ops');
    });
  });
}
