// Owns the index-journal integration harness: the real ledger (LocalWalSyncImpl with its inventory), the real
// save path, the real index worker isolate and the real loader, on a real temporary directory. Nothing in the
// file layer is replaced. The server is two small stand-ins (an upload that answers with a job id, a job status
// that answers completed) and time is a variable. A restart drops every object and builds them again from disk.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// The ledger's periodic timers never fire by themselves: a test decides every save.
class _StillTimer implements Timer {
  @override
  bool isActive = true;
  @override
  int tick = 0;
  @override
  void cancel() => isActive = false;
}

String canonicalRow(Object? row) => jsonEncode(Wal.fromJson(Map<String, dynamic>.from(row as Map)).toJson());
String rowName(Object? row) => (jsonDecode(row as String) as Map)['file_path'] as String;

/// A row of about 1.4 KB, the size of a pendant file's row on a phone in use. Recorded and confirmed within the
/// hours before the harness clock, so the app's retention rules leave it alone.
Map<String, dynamic> bigRow(int n) => (Wal(
        timerStart: 1796089200 + n,
        codec: BleAudioCodec.opus,
        seconds: 15,
        totalFrames: 750,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: '0AF24383-0000-0000-0000-${n.toRadixString(16).padLeft(12, '0')}',
        deviceModel: 'Omi DevKit 2',
        conversationId: 'conversation-${'c' * 180}',
        recordingSessionId: 'session-${'s' * 180}',
        filePath: 'audio_scale_${'x' * 150}_$n.bin')
      ..fileSha256 = 'f' * 64
      ..captureRoot = 'root-${'r' * 160}'
      ..syncedAt = 1796089200 + n)
    .toJson();

class IndexWorld {
  IndexWorld._(this.dir);

  final Directory dir;
  DateTime clock = DateTime.utc(2026, 12, 1, 10);
  LocalWalSyncImpl? _ledger;
  LocalWalSyncImpl get ledger => _ledger!;
  bool get running => _ledger != null;

  /// The existing kill switch `mobile-wal-delta-index-off`, read once per process: true saves through the
  /// full-snapshot writer on the main isolate and never starts a worker.
  bool killSwitch = false;

  /// One entry per index write, in order: kind, rows, bytes.
  final writes = <Map<String, Object?>>[];

  /// Canonical rows, in index order, as of the last acknowledged save.
  List<String> acked = [];

  /// File names of rows removed on purpose. None may ever come back.
  final removed = <String>{};

  bool workerDied = false;
  // How many writes had happened when this process started or the experiment last changed.
  int _writesAtChange = 0;
  final _closed = Set<WalIndexWorker>.identity();
  int _jobs = 0, _frames = 0, _files = 0;
  bool _journal = false;

  bool get journal => _journal;
  set journal(bool on) {
    if (on != _journal) _writesAtChange = writes.length;
    _journal = on;
    ReliabilityExperiments.overrideForTesting(on ? {'wal_index_journal'} : <String>{});
  }

  File get snapshot => File('${dir.path}/wals.json');
  File get backup => File('${dir.path}/wals_backup.json');
  File get journalFile => File('${dir.path}/wals.journal');

  static Future<IndexWorld> create({bool journal = false}) async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    final world = IndexWorld._(await Directory.systemTemp.createTemp('wal_index_world_'));
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => world.dir.path);
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    WalIndexSaveMeter.sinkForTesting = (type, fields) {
      if (type == 'wal_index_save') world.writes.add(fields);
    };
    WalIndexWorker.deathHookForTesting = (worker) {
      // A worker the test closed itself is not a crash.
      if (world._closed.contains(worker)) return;
      // A killed process writes nothing more. Any worker the dying ledger starts next ends at its first request,
      // before it touches a file.
      world.workerDied = true;
      WalFileManager.indexWorkerFaultForTesting = 'crash:request';
    };
    SyncRateLimiter.instance.clear();
    world.journal = journal;
    await WalFileManager.init();
    return world;
  }

  Future<void> dispose() async {
    if (running) {
      // Acknowledging a journal save can leave a native backup copy in flight.
      // Drain this live test world before deleting its directory.
      await ledger.testWalIoQuiescent;
      final worker = await ledger.indexWorkerForTesting;
      if (worker != null && !worker.isDead) {
        try {
          await worker.project();
        } on FileSystemException {
          // A fault-injected worker may exit as this barrier reaches it.
        }
      }
      await abandon();
    }
    WalIndexSaveMeter.sinkForTesting = null;
    WalIndexWorker.deathHookForTesting = null;
    WalFileManager.indexWorkerFaultForTesting = null;
    WalFileManager.journalMaxRecordsForTesting = null;
    WalFileManager.journalMaxBytesForTesting = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    ReliabilityExperiments.overrideForTesting(null);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    if (dir.existsSync()) await dir.delete(recursive: true);
  }

  LocalWalSyncImpl _make() => LocalWalSyncImpl(_Listener(),
      now: () => clock,
      sleep: (d) async => clock = clock.add(d),
      periodic: (_, __) => _StillTimer(),
      freeDiskBytes: () async => 64 << 30,
      deltaIndexAllowed: () async => !killSwitch,
      // Adoption and reclaim of audio that has no row are the app's separate safety nets. They stay out so a
      // test sees exactly what the index itself held.
      orphanRecoveryOff: () async => true,
      orphanReclaimOff: () async => true,
      jobPoller: SyncJobPoller(clock: () => clock),
      jobStatusFetcher: (id) async => SyncJobFetch(
          SyncJobFetchOutcome.ok,
          SyncJobStatusResponse(
              jobId: id,
              status: 'completed',
              result: SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []))),
      uploadGate: SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          uploader: (files,
                  {onUploadProgress,
                  conversationId,
                  captureEvidence,
                  recordingSessionId,
                  audioStartSeconds,
                  audioEndSeconds,
                  claimLiveCapture = false,
                  geolocation}) async =>
              UploadFilesResult.queued('job-${_jobs++}'),
          fairUseStatusLoader: () async => {'stage': 'none'},
          clock: () => clock));

  // ---- process life -------------------------------------------------------------------------------------

  /// What the loader hands a new process, before any ledger exists: canonical rows and their tokens.
  Future<({List<String> rows, Map<String, int> tokens})> load() async {
    await WalFileManager.init();
    final loaded = await WalFileManager.loadIndexedWals();
    return (
      rows: [for (final wal in loaded) canonicalRow(wal.toJson())],
      tokens: {for (final wal in loaded) wal.filePath!: wal.loadedIndexToken ?? -1},
    );
  }

  /// A new process: load from disk, start the ledger, and check everything a restart must keep.
  /// [expected] defaults to the rows of the last acknowledged save.
  Future<void> boot({List<String>? expected, bool check = true, bool files = true, String? reason}) async {
    expect(running, isFalse);
    workerDied = false;
    _writesAtChange = writes.length;
    final image = await load();
    if (check) {
      expect(image.rows, expected ?? acked, reason: reason ?? 'rows loaded after a restart, field for field');
      final names = image.rows.map(rowName).toList();
      expect(names.toSet(), hasLength(names.length), reason: 'no row duplicated');
      expect(names.where(removed.contains), isEmpty, reason: 'no removed row came back');
    }
    final ledger = _make();
    ledger.start();
    await ledger.walReady;
    _ledger = ledger;
    if (check) {
      // Loader and inventory give every row the same token.
      for (final wal in allRows) {
        expect(ledger.indexTokenForTesting(wal), image.tokens[wal.filePath], reason: 'token of a loaded row');
      }
      expect(memoryRows(), image.rows, reason: 'the ledger holds what the loader read');
      checkLedger(files: files);
    }
    acked = memoryRows();
  }

  /// A clean stop: the app's own shutdown, which may save.
  Future<void> shutdown() async {
    final ledger = this.ledger;
    await ledger.stop();
    await ledger.testWalIoQuiescent;
    if (!workerDied) acked = memoryRows();
    await _closeWorker(ledger);
    _ledger = null;
  }

  Future<void> _closeWorker(LocalWalSyncImpl ledger) async {
    try {
      final worker = await ledger.indexWorkerForTesting;
      if (worker == null) return;
      closeWorker(worker);
    } catch (_) {
      // The worker never started.
    }
  }

  void closeWorker(WalIndexWorker worker) {
    _closed.add(worker);
    worker.close();
  }

  /// The process dies here: no shutdown code runs and nothing more is written.
  Future<void> abandon() async {
    final ledger = _ledger;
    _ledger = null;
    if (ledger == null) return;
    WalFileManager.indexWorkerFaultForTesting = 'crash:request';
    await _closeWorker(ledger);
    WalFileManager.indexWorkerFaultForTesting = null;
  }

  Future<void> restart({bool files = true}) async {
    await shutdown();
    await boot(files: files);
  }

  // ---- what the app does ---------------------------------------------------------------------------------

  /// Captured audio through the real capture path: frames, seal, flush, index save. Leaves a file and a row.
  Future<Wal> record() async {
    final before = ledger.testWals.toSet();
    ledger.onFrameCaptured(WalFrame(payload: [1, 2, 3, _frames % 200], syncKey: FrameSyncKey.fromIndex(_frames++)));
    await ledger.finalizeCurrentSession();
    await ledger.testWalIoQuiescent;
    clock = clock.add(const Duration(seconds: 15));
    return _done(ledger.testWals.firstWhere((wal) => !before.contains(wal)));
  }

  /// A finished audio file handed to the ledger, as a download from the pendant's storage is.
  Future<Wal> addFile({String? session}) async {
    final name = 'audio_file_${_files++}_${clock.millisecondsSinceEpoch ~/ 1000}.bin';
    await File('${dir.path}/$name').writeAsBytes([1, 2, 3]);
    final wal = Wal(
        timerStart: clock.millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.opus,
        seconds: 15,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: name)
      ..recordingSessionId = session;
    clock = clock.add(const Duration(seconds: 15));
    await ledger.addExternalWal(wal, admittedGeneration: ledger.sessionGeneration);
    return _done(wal);
  }

  /// One row changes, one save.
  Future<void> touch(Wal wal) async {
    wal.retryCount++;
    await ledger.persistRetryMetadata(wal);
    _done(wal);
  }

  Future<void> markSynced(Wal wal) async {
    await ledger.markWalSyncedAndPersist(wal);
    _done(wal);
  }

  /// Not-yet-sent rows of the last hour get their conversation.
  Future<void> stampConversation(String id, {String? session}) async {
    ledger.prepareConversationStamp(session);
    await ledger.stampConversationId(clock.millisecondsSinceEpoch ~/ 1000 - 3600, id);
    await ledger.testWalIoQuiescent;
    _done(null);
  }

  /// The user ends the conversation: the open audio is sealed and its rows are tied to the conversation.
  Future<void> end(String conversationId) async {
    final snapshot =
        await ledger.finalizeAndSnapshotSession(sessionStartSeconds: clock.millisecondsSinceEpoch ~/ 1000 - 3600);
    if (snapshot != null) await ledger.stampConversationSnapshot(snapshot, conversationId);
    await ledger.testWalIoQuiescent;
    _done(null);
  }

  /// One upload pass: rows not yet sent become `uploaded` and carry a job id.
  Future<void> uploadPass() async {
    clock = clock.add(const Duration(minutes: 5));
    await ledger.syncAll();
    await ledger.testWalIoQuiescent;
    _done(null);
  }

  /// One status pass: every job is reported completed, so `uploaded` rows become `synced`.
  Future<void> confirmPass() async {
    clock = clock.add(const Duration(minutes: 5));
    await ledger.reconcileUploadedWals();
    await ledger.testWalIoQuiescent;
    _done(null);
  }

  /// Retention: every synced row is deleted together with its file.
  Future<int> retention() async {
    final doomed = [
      for (final wal in ledger.testWals)
        if (wal.status == WalStatus.synced) wal.filePath!
    ];
    await ledger.deleteAllSyncedWals(includeUnconfirmed: true);
    await ledger.testWalIoQuiescent;
    if (!workerDied) removed.addAll(doomed);
    _done(null);
    return doomed.length;
  }

  /// False while a test runs many saves on a large index and takes [acked] itself at the end: copying every row
  /// after every save would dominate such a run.
  bool trackAcked = true;

  T _done<T>(T value) {
    if (!workerDied && trackAcked) acked = memoryRows();
    return value;
  }

  // ---- what a test looks at -------------------------------------------------------------------------------

  List<Wal> get allRows => [...ledger.testRetiredWals, ...ledger.testForeignWals, ...ledger.testWals]
      .where((wal) => wal.storage != WalStorage.mem)
      .toList()
    ..sort((a, b) => ledger.indexTokenForTesting(a)!.compareTo(ledger.indexTokenForTesting(b)!));

  /// The ledger's rows in index order.
  List<String> memoryRows() => [for (final wal in allRows) canonicalRow(wal.toJson())];

  /// The index as the files alone give it, read without the ledger.
  Future<WalIndexImage> diskImage() async {
    final journal = readWalJournalSync(journalFile.path);
    // Nothing was ever saved: an empty index.
    if (!snapshot.existsSync()) return WalIndexImage(const [], null, '-', journal, false);
    final bytes = await snapshot.readAsBytes();
    return overlayWalJournal(jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>, bytes.length, journal,
        fingerprint: walSnapshotFingerprint(bytes));
  }

  Future<List<String>> diskRows() async => [for (final entry in (await diskImage()).entries) canonicalRow(entry)];

  Set<String> audioFiles() => {
        for (final entry in dir.listSync())
          if (entry is File && entry.path.split('/').last.startsWith('audio_')) entry.path.split('/').last
      };

  /// Invariants of a live ledger: the uploaded set, one file per row and one row per file.
  void checkLedger({bool files = true}) {
    final rows = allRows;
    expect(
        ledger.indexUploadedForTesting,
        {
          for (final wal in rows)
            if (wal.status == WalStatus.uploaded) wal
        },
        reason: 'the inventory counts exactly the rows in status uploaded');
    if (files) {
      final names = [for (final wal in rows) wal.filePath!];
      expect(names.toSet(), hasLength(names.length), reason: 'one row per file');
      expect(audioFiles(), names.toSet(), reason: 'every audio file has a row and every row has its file');
    }
  }

  /// After a save: the files hold the ledger's rows, the worker used the ledger's tokens, and with the
  /// experiment off no journal is left.
  Future<void> checkDisk() async {
    final image = await diskImage();
    expect([for (final entry in image.entries) canonicalRow(entry)], memoryRows(),
        reason: 'the files hold every acknowledged row, field for field');
    if (image.journalApplies) {
      final byName = {for (final wal in allRows) wal.filePath!: ledger.indexTokenForTesting(wal)};
      for (var i = 0; i < image.entries.length; i++) {
        expect(image.tokens == null ? i : image.tokens![i], byName[(image.entries[i] as Map)['file_path']],
            reason: 'worker, loader and inventory agree on the token of every row');
      }
    }
    // A whole-file save since then, not the late report of a checkpoint the journal ran before the change.
    final savedWhole = writes.skip(_writesAtChange).any((w) => w['kind'] == 'snapshot' || w['kind'] == 'full');
    if ((!journal || killSwitch) && savedWhole) {
      expect(journalFile.existsSync(), isFalse, reason: 'experiment off: no journal after the first save');
    }
  }

  /// Arms the next index worker this process starts. See the points in wal_index_worker.dart.
  void arm(String? fault) => WalFileManager.indexWorkerFaultForTesting = fault;

  /// After a kill in the middle of [operation]: every row on disk is the row as it was before the operation or
  /// as the operation left it in memory. Rows the operation added or removed may be on either side. Nothing
  /// else: no row of an earlier save is missing, and none carries a third value.
  Future<void> expectBeforeOrAfter(List<String> before, List<String> after, {String? reason}) async {
    final disk = (await load()).rows;
    final old = {for (final row in before) rowName(row): row};
    final now = {for (final row in after) rowName(row): row};
    final seen = <String>{};
    for (final row in disk) {
      final name = rowName(row);
      expect(seen.add(name), isTrue, reason: '${reason ?? ''} a row is on disk twice');
      expect(row, anyOf(equals(old[name]), equals(now[name])),
          reason: '${reason ?? ''} a row on disk is neither its earlier nor its later value');
    }
    for (final name in old.keys) {
      if (now.containsKey(name)) expect(seen, contains(name), reason: '${reason ?? ''} an untouched row is missing');
    }
    expect(disk.map(rowName).where(removed.contains), isEmpty, reason: '${reason ?? ''} a removed row came back');
  }
}
