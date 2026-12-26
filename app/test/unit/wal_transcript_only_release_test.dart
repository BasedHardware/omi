import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';
import '../support/refactor_flag_adapter.dart';
import 'l5_capture_committed_test.dart' show audioReceipt, root, writeWal;

/// A file released because the saved transcript seems to cover it, with no proof that the server has
/// the sound, may be the last copy of words the transcript missed. These tests run the real ledger,
/// journal and retention policy over real files; evidence is read back from the saved index.

const _mb = 1024 * 1024;
const _floor = 768 * _mb;
const _start = 1790000000;

class _EventLog extends RefactorFlagAdapter {
  _EventLog() : super({});
  final events = <(String, Map<String, Object>)>[];
  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      events.add((eventName, properties ?? const {}));
}

/// One second of a pendant session; [index] places it on the clock and in the source frames.
Wal _liveWal([int index = 0]) => Wal(
      timerStart: _start + index,
      codec: BleAudioCodec.pcm16,
      sampleRate: 16000,
      seconds: 1,
      totalFrames: 100,
      ownerUid: 'owner',
      captureRoot: root,
      sourceFrameStart: index * 100,
      sourceClockEpoch: 0,
      recordingSessionId: 'session',
      conversationId: 'conversation',
      storage: WalStorage.disk,
      status: WalStatus.miss,
      device: 'omi',
      filePath: 'audio_omi_pcm16_16000_1_${_start + index}.bin',
    );

/// A row as the index holds it after release; [evidence] null is a row an older app wrote.
Wal _releasedRow(double daysAgo, int now, {String? evidence, int bytes = 10 * _mb, int uploadedAt = 0}) {
  final end = now - (daysAgo * 86400).round();
  final json = Wal(
    timerStart: end - 60,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: WalStatus.synced,
    storage: WalStorage.disk,
    ownerUid: 'owner',
    conversationId: 'conversation',
    device: 'omi',
    filePath: 'audio_omi_opus_16000_1_${end - 60}.bin',
    uploadedAt: uploadedAt,
    syncedAt: end,
    storageTotalBytes: bytes,
  ).toJson();
  return Wal.fromJson({...json, if (evidence != null) 'audio_evidence': evidence});
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  late DateTime clock;
  var uploads = 0;
  int nowSeconds() => clock.millisecondsSinceEpoch ~/ 1000;
  void passDays(num days) =>
      clock = DateTime.fromMillisecondsSinceEpoch((_start + 100 + (days * 86400).round()) * 1000);
  File fileOf(Wal wal) => File('${directory.path}/${wal.filePath}');

  SyncUploadGate gate() => SyncUploadGate(
        limiter: SyncRateLimiter.instance,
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
          uploads++;
          return UploadFilesResult.done(
            SyncLocalFilesResponse(newConversationIds: const [], updatedConversationIds: const ['conversation']),
          );
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
      );

  /// Loads the saved index, so a second call is an app restart.
  Future<LocalWalSyncImpl> openLedger({
    int? freeBytes = 50 * 1024 * _mb,
    Future<void> Function(List<Wal>)? persist,
  }) async {
    final ledger = LocalWalSyncImpl(
      CustodyListener(),
      uploadGate: gate(),
      now: () => clock,
      freeDiskBytes: () async => freeBytes,
      retentionPayload: () async => null,
      retentionV2Off: () => false,
      persistWals: persist,
    );
    await ledger.loadForOnDeviceWorker();
    return ledger;
  }

  Future<void> releaseByTranscript(LocalWalSyncImpl ledger) =>
      ledger.confirmSessionTranscription(_start, 'conversation', transcriptSpans: [(_start - 5, _start + 10)]);

  Future<List<Wal>> savedRows() async => (await openLedger()).getAllWals();
  Future<Object?> savedEvidence(Wal wal) async =>
      (await savedRows()).firstWhere((row) => row.id == wal.id).toJson()['audio_evidence'];

  void newInstall() => SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
  void upgradedInstall() => SharedPreferencesUtil().autoRemoveSyncedCopies = true;

  setUp(() async {
    directory = await custodyDirectory();
    await setRefactorFlags({}); // The receipt release flag stays off, as in production.
    uploads = 0;
    passDays(0);
  });
  tearDown(() async {
    AnalyticsManager.resetForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    await directory.delete(recursive: true);
  });

  for (final (name, choosePolicy, normalAge) in [
    ('new installs', newInstall, 8),
    ('upgraded installs', upgradedInstall, 31),
  ]) {
    test('$name: only a copy with audio evidence can be released under pressure', () async {
      choosePolicy();
      final ledger = await openLedger(freeBytes: _floor - 1);
      final unproven = _liveWal(0), proven = _liveWal(1);
      for (final wal in [unproven, proven]) {
        await writeWal(directory, wal);
      }
      ledger.testWals = [unproven, proven];
      await ledger.recordCustodyReceipt(audioReceipt(100, 200), owner: 'owner');
      await releaseByTranscript(ledger);
      expect([unproven.status, proven.status], everyElement(WalStatus.synced));
      expect(await savedEvidence(unproven), 'transcript_only');
      expect(await savedEvidence(proven), 'server_audio');

      passDays(normalAge);
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 1);
      expect(fileOf(proven).existsSync(), isFalse);
      expect(fileOf(unproven).existsSync(), isTrue);

      passDays(59);
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      passDays(61);
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(fileOf(unproven).existsSync(), isTrue);
      expect(uploads, 0);
    });

    test('$name: uploaded files survive at or above 768 MiB and when free space is unknown', () async {
      choosePolicy();
      final upload = _releasedRow(90, nowSeconds(), evidence: 'server_audio');
      fileOf(upload).writeAsBytesSync([1, 2]);
      for (final free in [null, -1, _floor, _floor + 1]) {
        final ledger = await openLedger(freeBytes: free)
          ..testWals = [upload];
        expect(await ledger.applySyncedCopyRetention(), 0, reason: 'free=$free');
        expect(fileOf(upload).readAsBytesSync(), [1, 2]);
        expect(ledger.testWals, [upload]);
      }
    });

    test('$name: remove only the oldest uploads needed for the reserve using real lengths', () async {
      choosePolicy();
      final rows = [
        for (final days in [80.0, 90.0, 85.0]) _releasedRow(days, nowSeconds(), evidence: 'server_audio'),
      ];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1, 2]);
      }
      // The index estimates 10 MiB each. The two oldest files together restore the missing three bytes.
      final ledger = await openLedger(freeBytes: _floor - 3)
        ..testWals = [...rows];
      expect(await ledger.applySyncedCopyRetention(), 2);
      expect(ledger.testWals, [rows.first]);
      expect(fileOf(rows.first).readAsBytesSync(), [1, 2]);
      expect(fileOf(rows[1]).existsSync(), isFalse);
      expect(fileOf(rows[2]).existsSync(), isFalse);
    });

    test('$name: even at zero free bytes old local-only and unproven audio stays on disk', () async {
      choosePolicy();
      final now = nowSeconds();
      final rows = [
        _releasedRow(91, now, evidence: 'server_audio')..onDeviceOnly = true,
        _releasedRow(92, now, evidence: 'server_audio')..capturedOnDeviceOnly = true,
        _releasedRow(93, now, evidence: 'transcript_only'),
        _releasedRow(94, now),
        _releasedRow(95, now, evidence: 'unknown_future_value', uploadedAt: now - 95 * 86400),
        _releasedRow(96, now, evidence: 'server_audio')..holdForUser = true,
      ];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1, 2]);
      }
      final ledger = await openLedger(freeBytes: 0)
        ..testWals = [...rows];
      expect(await ledger.applySyncedCopyRetention(), 0);
      expect(ledger.testWals, rows);
      for (final wal in rows) {
        expect(fileOf(wal).readAsBytesSync(), [1, 2], reason: wal.filePath);
      }
    });
  }

  test('a restart between release and clean-up keeps the file and uploads nothing', () async {
    newInstall();
    final before = await openLedger();
    final wal = _liveWal();
    await writeWal(directory, wal);
    before.testWals = [wal];
    await releaseByTranscript(before);

    passDays(8);
    final after = await openLedger();
    final restored = (await after.getAllWals()).single;
    expect(await after.enforceSyncedCopyRetentionForTesting(), 0);
    expect(fileOf(restored).existsSync(), isTrue);
    expect(restored.status, WalStatus.synced);
    expect(await after.syncAll(), isNull);
    expect(uploads, 0, reason: 'a covered file stays out of the repair queue');
  });

  test('a late receipt survives restart and allows removal only under pressure', () async {
    newInstall();
    final ledger = await openLedger();
    final wal = _liveWal();
    await writeWal(directory, wal);
    ledger.testWals = [wal];
    await releaseByTranscript(ledger);
    final releasedAt = wal.syncedAt;

    await ledger.recordCustodyReceipt(audioReceipt(0, 50), owner: 'owner');
    expect(wal.toJson()['audio_evidence'], 'transcript_only', reason: 'half a file is no proof');
    await ledger.recordCustodyReceipt(audioReceipt(50, 100), owner: 'owner');
    expect(wal.toJson()['audio_evidence'], 'server_audio');
    expect(wal.syncedAt, releasedAt);
    expect(await savedEvidence(wal), 'server_audio', reason: 'late proof persists without waiting for another write');

    passDays(8);
    final restarted = await openLedger();
    expect(await restarted.enforceSyncedCopyRetentionForTesting(), 0);
    expect(fileOf(wal).existsSync(), isTrue);
    final pressured = await openLedger(freeBytes: _floor - 1);
    expect(await pressured.enforceSyncedCopyRetentionForTesting(), 1);
    expect(fileOf(wal).existsSync(), isFalse);
    expect(uploads, 0);
  });

  test('a receipt for other bytes or another owner proves nothing', () async {
    final ledger = await openLedger();
    final wal = _liveWal();
    await writeWal(directory, wal);
    ledger.testWals = [wal];
    await releaseByTranscript(ledger);
    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'other');
    await ledger.recordCustodyReceipt(audioReceipt(0, 100, payload: 2), owner: 'owner');
    expect(wal.toJson()['audio_evidence'], 'transcript_only');
  });

  test('a release whose index save failed leaves the file waiting and unmarked', () async {
    final ledger = await openLedger(persist: (_) async => throw StateError('disk full'));
    final wal = _liveWal();
    await writeWal(directory, wal);
    ledger.testWals = [wal];
    await expectLater(releaseByTranscript(ledger), throwsStateError);
    expect(wal.status, WalStatus.miss);
    expect(wal.toJson().containsKey('audio_evidence'), isFalse);
  });

  for (final batch in [false, true]) {
    test('a completed upload records server_audio but age alone keeps the file (batch=$batch)', () async {
      newInstall();
      final ledger = await openLedger();
      final wal = _liveWal();
      await writeWal(directory, wal);
      ledger.testWals = [wal];
      await (batch ? ledger.syncAll() : ledger.syncWal(wal: wal));
      expect(uploads, 1);
      expect(wal.status, WalStatus.synced);
      expect(await savedEvidence(wal), 'server_audio');
      passDays(8);
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(fileOf(wal).existsSync(), isTrue);
      final pressured = await openLedger(freeBytes: _floor - 1);
      expect(await pressured.enforceSyncedCopyRetentionForTesting(), 1);
      expect(fileOf(wal).existsSync(), isFalse);
    });
  }

  test('a completed job records server_audio but age alone keeps the file', () async {
    newInstall();
    final ledger = LocalWalSyncImpl(
      CustodyListener(),
      now: () => clock,
      freeDiskBytes: () async => 50 * 1024 * _mb,
      retentionPayload: () async => null,
      retentionV2Off: () => false,
      jobStatusFetcher: (id) async => SyncJobFetch(
        SyncJobFetchOutcome.ok,
        SyncJobStatusResponse(
          jobId: id,
          status: 'completed',
          result: SyncLocalFilesResponse(newConversationIds: const [], updatedConversationIds: const ['conversation']),
        ),
      ),
    );
    await ledger.loadForOnDeviceWorker();
    final wal = _liveWal()
      ..status = WalStatus.uploaded
      ..jobId = 'job';
    await writeWal(directory, wal);
    ledger.testWals = [wal];
    await ledger.reconcileUploadedWals();
    expect(wal.status, WalStatus.synced);
    expect(await savedEvidence(wal), 'server_audio');
    passDays(8);
    expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
    expect(fileOf(wal).existsSync(), isTrue);
    final pressured = await openLedger(freeBytes: _floor - 1);
    expect(await pressured.enforceSyncedCopyRetentionForTesting(), 1);
    expect(fileOf(wal).existsSync(), isFalse);
  });

  group('an index written by an older app', () {
    test('keeps unknown evidence even with a legacy upload timestamp and never reuploads', () async {
      newInstall();
      passDays(30);
      final unproven = _releasedRow(20, nowSeconds());
      final uploaded = _releasedRow(21, nowSeconds(), uploadedAt: nowSeconds() - 21 * 86400);
      expect(unproven.toJson().containsKey('audio_evidence'), isFalse);
      for (final wal in [unproven, uploaded]) {
        fileOf(wal).writeAsBytesSync([1, 0, 0, 0, 1]);
      }
      final old = await openLedger();
      old.testWals = [unproven, uploaded];
      await old.persistRetryMetadata(unproven);

      final ledger = await openLedger(freeBytes: 0);
      expect((await ledger.getAllWals()).map((wal) => wal.status), everyElement(WalStatus.synced));
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(await ledger.syncAll(), isNull);
      expect(uploads, 0);
      expect(fileOf(unproven).existsSync(), isTrue);
      expect(fileOf(uploaded).existsSync(), isTrue);
    });

    test('an older app reads the new index: one added string key, and dropping it loses no protection', () {
      passDays(30);
      final wal = _releasedRow(20, nowSeconds(), evidence: 'transcript_only');
      final json = jsonDecode(jsonEncode(wal.toJson())) as Map<String, dynamic>;
      expect(json.remove('audio_evidence'), 'transcript_only');
      expect(json, jsonDecode(jsonEncode(_releasedRow(20, nowSeconds()).toJson())));
      // What the older app saves back, read again after the next update.
      expect(const LocalAudioRetention().expiresByAge(Wal.fromJson(json), nowSeconds()), isFalse);
    });

    test('a value from a newer app reads as unknown instead of failing the index', () {
      passDays(30);
      for (final value in ['something_new', 7, null]) {
        final wal = Wal.fromJson({..._releasedRow(20, nowSeconds()).toJson(), 'audio_evidence': value});
        expect(const LocalAudioRetention().expiresByAge(wal, nowSeconds()), isFalse, reason: '$value');
      }
    });
  });

  group('storage pressure', () {
    int size(Wal wal) => wal.storageTotalBytes;

    test('a protected candidate cannot be replaced with a fresh upload outside the original plan', () async {
      newInstall();
      final protected = _releasedRow(90, nowSeconds(), evidence: 'transcript_only', bytes: 3072 * _mb);
      final fresh = _releasedRow(2, nowSeconds(), evidence: 'server_audio');
      final rows = [protected, fresh];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      expect(
          const LocalAudioRetention().select(rows, nowSeconds: nowSeconds(), sizeOf: size, freeBytes: 0), [protected]);
      final ledger = await openLedger(freeBytes: 0)
        ..testWals = [...rows];
      expect(await ledger.applySyncedCopyRetention(), 0);
      expect(ledger.testWals, rows);
      expect(rows.every((wal) => fileOf(wal).existsSync()), isTrue);
    });

    test('the original selection plan ranks unproven files last, oldest first', () {
      passDays(30);
      final now = nowSeconds();
      final unprovenOld = _releasedRow(20, now, evidence: 'transcript_only');
      final unprovenNew = _releasedRow(3, now, evidence: 'transcript_only');
      final speech = _releasedRow(2, now, evidence: 'server_audio')..markSpeechDetectedNoText();
      final proven = _releasedRow(1, now, evidence: 'server_audio');
      final playback = Wal(
        timerStart: now - 3600,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        ownerUid: 'owner',
        device: 'omi',
        filePath: 'omi_playback/playback_omi_${now - 3600}.bin',
        syncedAt: 0,
        storageTotalBytes: 10 * _mb,
        playbackCopy: true,
      );
      final rows = [unprovenNew, speech, unprovenOld, proven, playback];
      final order = [playback, proven, speech, unprovenOld, unprovenNew];
      for (var fits = 0; fits <= 5; fits++) {
        expect(
          LocalAudioRetention(capBytes: fits * 10 * _mb).select(rows, nowSeconds: now, sizeOf: size),
          order.take(5 - fits),
        );
      }
      expect(const LocalAudioRetention().select(rows, nowSeconds: now, sizeOf: size, freeBytes: 0), order);
    });

    test('upgraded installs: the 2 GB cap never removes transcript-only files', () async {
      upgradedInstall();
      passDays(59);
      final rows = [
        for (final days in [50.0, 45.0, 40.0])
          _releasedRow(days, nowSeconds(), evidence: 'transcript_only', bytes: 900 * _mb),
      ];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      final ledger = await openLedger()
        ..testWals = [...rows];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(ledger.testWals, rows);
      expect(rows.every((wal) => fileOf(wal).existsSync()), isTrue);
    });

    test('upgraded installs: only expired uploads free space under pressure', () async {
      upgradedInstall();
      passDays(59);
      final provenExpired = _releasedRow(45, nowSeconds(), evidence: 'server_audio', bytes: 800 * _mb);
      final unproven = _releasedRow(40, nowSeconds(), evidence: 'transcript_only', bytes: 100 * _mb);
      for (final wal in [provenExpired, unproven]) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      final ledger = await openLedger(freeBytes: _floor - 100 * _mb)
        ..testWals = [provenExpired, unproven];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 1);
      expect(fileOf(provenExpired).existsSync(), isFalse);
      expect(fileOf(unproven).existsSync(), isTrue);
    });

    test('upgraded installs: low disk while recording keeps transcript-only copies in either mode', () async {
      final wal = _releasedRow(40, nowSeconds(), evidence: 'transcript_only');
      final upload = _releasedRow(41, nowSeconds(), evidence: 'server_audio');
      for (final always in [true, false]) {
        upgradedInstall();
        SharedPreferencesUtil().unlimitedLocalStorageEnabled = always;
        fileOf(wal).writeAsBytesSync([1]);
        fileOf(upload).writeAsBytesSync([2]);
        final saved = Completer<bool>();
        final ledger = await openLedger(
          freeBytes: _floor - 1,
          persist: (rows) async {
            final ok = await WalFileManager.saveWals(rows);
            if (!saved.isCompleted && rows.contains(wal) && !rows.contains(upload)) saved.complete(ok);
          },
        )
          ..testWals = [wal, upload];
        await ledger.ensureStorageAdmission(bytes: 1, admittedGeneration: ledger.sessionGeneration);
        // Admission starts the sweep asynchronously. Wait for its actual index
        // write before tearing down the directory, without starting a new sweep.
        if (!always) expect(await saved.future, isTrue);
        await pumpEventQueue();
        expect(ledger.testWals, always ? [wal, upload] : [wal]);
        expect(fileOf(wal).existsSync(), isTrue);
        expect(fileOf(upload).existsSync(), always);
      }
    });

    test('a single retention report counts no early transcript-only removals', () async {
      AnalyticsManager.resetForTesting();
      final log = _EventLog();
      AnalyticsManager.configure(log);
      await AnalyticsManager.init();
      AnalyticsManager().bindIdentity('synthetic-owner');
      await pumpEventQueue();
      newInstall();
      passDays(30);
      final rows = [
        for (final days in [20.0, 15.0]) _releasedRow(days, nowSeconds(), evidence: 'transcript_only'),
      ];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      rows.first.markSpeechDetectedNoText(); // Emit a report even when nothing was removed.
      final ledger = await openLedger(freeBytes: 0)
        ..testWals = [...rows];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(ledger.testWals, rows);
      await ledger.enforceSyncedCopyRetentionForTesting();
      await pumpEventQueue();
      final reports = log.events.where((event) => event.$1 == 'WAL Speech Retention Observed').toList();
      expect(reports, hasLength(1));
      expect(reports.single.$2['flagged_count'], 1);
      expect(reports.single.$2, isNot(contains('transcript_only_early_removals')));
    });

    test('upgraded installs: overlapping legacy sweeps report no phantom early removals', () async {
      AnalyticsManager.resetForTesting();
      final log = _EventLog();
      AnalyticsManager.configure(log);
      await AnalyticsManager.init();
      AnalyticsManager().bindIdentity('synthetic-owner');
      await pumpEventQueue();
      upgradedInstall();
      passDays(59);
      final rows = [
        for (final days in [45.0, 40.0]) _releasedRow(days, nowSeconds(), evidence: 'transcript_only'),
      ];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      final ledger = await openLedger(freeBytes: 0)
        ..testWals = [...rows];
      final counts = await Future.wait([
        ledger.enforceSyncedCopyRetentionForTesting(),
        ledger.enforceSyncedCopyRetentionForTesting(),
      ]);
      expect(counts, [0, 0]);
      expect(ledger.testWals, rows);
      expect(rows.every((wal) => fileOf(wal).existsSync()), isTrue);
      rows.first.markSpeechDetectedNoText();
      // Day 61 is past the 1-day telemetry throttle from day 59: an overlapping sweep must not leave phantom removals pending.
      passDays(61);
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      await pumpEventQueue();
      final reports = log.events.where((event) => event.$1 == 'WAL Speech Retention Observed').toList();
      expect(reports, hasLength(1));
      expect(reports.single.$2['flagged_count'], 1);
      expect(reports.single.$2, isNot(contains('transcript_only_early_removals')));
    });
  });

  group('Free up space vs Delete everything', () {
    test('manual deletion still removes a protected phone recording and keeps its sibling', () async {
      newInstall();
      final phone = _releasedRow(90, nowSeconds(), evidence: 'transcript_only')
        ..onDeviceOnly = true
        ..capturedOnDeviceOnly = true;
      final sibling = _releasedRow(91, nowSeconds(), evidence: 'transcript_only');
      fileOf(phone).writeAsBytesSync([1]);
      fileOf(sibling).writeAsBytesSync([2]);
      final ledger = await openLedger(freeBytes: 0)
        ..testWals = [phone, sibling];
      expect(await ledger.applySyncedCopyRetention(), 0);
      expect(fileOf(phone).readAsBytesSync(), [1]);
      await ledger.deleteWal(phone);
      expect(fileOf(phone).existsSync(), isFalse);
      expect(fileOf(sibling).readAsBytesSync(), [2]);
      expect(ledger.testWals, [sibling]);
      expect((await savedRows()).single.filePath, sibling.filePath);
    });

    test('Free up space keeps unconfirmed transcript_only and unproven live copies (<60d)', () async {
      final ledger = await openLedger();
      final now = nowSeconds();
      final transcriptOnlyRecent = _releasedRow(1, now, evidence: 'transcript_only');
      final legacyUnprovenRecent = _releasedRow(2, now); // null evidence, conversationId != null, uploadedAt == 0
      final transportOnlyLive = Wal(
        timerStart: now - 300,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        ownerUid: 'owner',
        device: 'omi',
        filePath: 'audio_omi_opus_16000_1_${now - 300}.bin',
      );
      final onDeviceResultPast60d = Wal(
        timerStart: now - 65 * 86400,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        ownerUid: 'owner',
        device: 'omi',
        filePath: 'audio_omi_opus_16000_1_${now - 65 * 86400}.bin',
        syncedAt: now - 65 * 86400,
        onDeviceOnly: true,
        onDeviceConversation: {'id': 'local-conv'},
      );
      final liveOnDeviceOnlyRecent = Wal(
        timerStart: now - 2 * 86400,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        ownerUid: 'owner',
        device: 'omi',
        filePath: 'audio_omi_opus_16000_1_${now - 2 * 86400}_ond.bin',
        conversationId: 'conv-live-ond',
        syncedAt: now - 2 * 86400,
        onDeviceOnly: true,
      );
      final unprovenNoConvRecent = Wal(
        timerStart: now - 2 * 86400,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        ownerUid: 'owner',
        device: 'omi',
        filePath: 'audio_omi_opus_16000_1_${now - 2 * 86400}_noupload.bin',
        syncedAt: now - 2 * 86400,
      );
      final unknownClockTranscriptOnly = _releasedRow(1, now, evidence: 'transcript_only')
        ..timerStart = 0
        ..filePath = 'audio_omi_opus_16000_1_0.bin';
      final negativeClockWal = _releasedRow(10, now, evidence: 'transcript_only')
        ..seconds = -60 * 86400
        ..filePath = 'audio_omi_opus_16000_1_neg.bin';
      final serverConfirmed = _releasedRow(1, now, evidence: 'server_audio')
        ..filePath = 'audio_omi_opus_16000_1_${now - 10}.bin';
      final legacyUploaded = _releasedRow(2, now, uploadedAt: now - 2 * 86400)
        ..filePath = 'audio_omi_opus_16000_1_${now - 20}.bin';
      final playback = Wal(
        timerStart: now - 120,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        ownerUid: 'owner',
        device: 'omi',
        filePath: 'omi_playback/playback_omi_${now - 120}.bin',
        playbackCopy: true,
      );
      final transcriptOnlyPast60d = _releasedRow(61, now, evidence: 'transcript_only')
        ..filePath = 'audio_omi_opus_16000_1_${now - 61 * 86400}.bin';

      final kept = [
        transcriptOnlyRecent,
        legacyUnprovenRecent,
        transportOnlyLive,
        onDeviceResultPast60d,
        liveOnDeviceOnlyRecent,
        unprovenNoConvRecent,
        unknownClockTranscriptOnly,
        negativeClockWal,
      ];
      final freed = [serverConfirmed, legacyUploaded, playback, transcriptOnlyPast60d];
      for (final wal in [...kept, ...freed]) {
        fileOf(wal).parent.createSync(recursive: true);
        fileOf(wal).writeAsBytesSync([1]);
      }
      ledger.testWals = [...kept, ...freed];

      final amounts = StorageAmounts.of(ledger.testWals, nowSeconds: now);
      expect(amounts.uploadedCount, freed.length);
      expect(amounts.uploadedSeconds, freed.fold<int>(0, (sum, w) => sum + w.seconds));
      expect(amounts.allCount, kept.length + freed.length);
      expect(amounts.unuploadedCount, 0);
      expect(storageClearTargets(ledger.testWals, StorageClearScope.uploaded, nowSeconds: now), freed);

      await ledger.deleteAllSyncedWals();
      for (final wal in kept) {
        expect(fileOf(wal).existsSync(), isTrue, reason: '${wal.filePath} must survive Free up space');
      }
      for (final wal in freed) {
        expect(fileOf(wal).existsSync(), isFalse, reason: '${wal.filePath} should be freed');
      }
      expect(ledger.testWals, kept);
    });

    test('Delete everything removes unconfirmed transcript_only copies too', () async {
      final ledger = await openLedger();
      final wal = _releasedRow(1, nowSeconds(), evidence: 'transcript_only');
      fileOf(wal).writeAsBytesSync([1]);
      ledger.testWals = [wal];
      await ledger.deleteAllSyncedWals(includeUnconfirmed: true);
      expect(fileOf(wal).existsSync(), isFalse);
      expect(ledger.testWals, isEmpty);
    });
  });
}
