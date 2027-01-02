import '../support/wal_audio_proof.dart';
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

import '../support/custody_test_helpers.dart';
import '../support/refactor_flag_adapter.dart';
import 'l5_capture_committed_test.dart' show audioReceipt, root, writeWal;

/// A file released because the saved transcript seems to cover it, with no proof that the server has
/// the sound, may be the last copy of words the transcript missed. These tests run the real ledger,
/// journal and retention policy over real files; evidence is read back from the saved index.

const _mb = 1024 * 1024;
const _start = 1790000000;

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
  return Wal.fromJson({
    ...json,
    if (evidence != null) 'audio_evidence': evidence,
    if (evidence == 'server_audio') 'custody_sha256': confirmedDigest([1])
  });
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  late DateTime clock;
  var uploads = 0;
  String? immediateReceipt;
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
          if (immediateReceipt != null) {
            await files.single.openRead().drain<void>();
            return UploadFilesResult.done(decodeCompletedSyncUpload(jsonEncode({
              'new_memories': [],
              'updated_memories': [],
              if (immediateReceipt == 'conversation_deleted')
                'reason_code': immediateReceipt
              else
                'audio_disposition': immediateReceipt,
            })));
          }
          return UploadFilesResult.done(
            SyncLocalFilesResponse(newConversationIds: const [], updatedConversationIds: const ['conversation']),
          );
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
      );

  /// Loads the saved index, so a second call is an app restart.
  Future<LocalWalSyncImpl> openLedger({
    int freeBytes = 50 * 1024 * _mb,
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
    immediateReceipt = null;
    passDays(0);
  });
  tearDown(() async {
    AnalyticsManager.resetForTesting();
    await directory.delete(recursive: true);
  });

  for (final (name, choosePolicy, normalAge) in [
    ('new installs', newInstall, 8),
    ('upgraded installs', upgradedInstall, 31),
  ]) {
    test('$name: age removes a proven file but not one only its transcript released, even past 60 days', () async {
      choosePolicy();
      final ledger = await openLedger();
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
      final restarted = await openLedger(freeBytes: 0);
      expect(await restarted.enforceSyncedCopyRetentionForTesting(), 0);
      expect(fileOf(unproven).existsSync(), isTrue);
      expect(uploads, 0);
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

  test('proof that arrives after the release gives the file its normal age back', () async {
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
    expect(await restarted.enforceSyncedCopyRetentionForTesting(), 1);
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
    for (final receipt in ['conversation_deleted', 'silence_proved', 'covered', 'unproved']) {
      test('immediate $receipt stops retries (batch=$batch)', () async {
        newInstall();
        immediateReceipt = receipt;
        final ledger = await openLedger();
        final wal = _liveWal();
        await writeWal(directory, wal);
        ledger.testWals = [wal];
        await (batch ? ledger.syncAll() : ledger.syncWal(wal: wal));
        expect(wal.status, WalStatus.synced);
        expect(fileOf(wal).existsSync(), isTrue);
        expect(wal.audioEvidence, receipt == 'covered' ? WalAudioEvidence.transcriptOnly : null);
        await ledger.syncAll();
        expect(uploads, 1);
      });
    }

    test('synchronous transcript output stops retries without audio proof (batch=$batch)', () async {
      newInstall();
      final ledger = await openLedger();
      final wal = _liveWal();
      await writeWal(directory, wal);
      ledger.testWals = [wal];
      await (batch ? ledger.syncAll() : ledger.syncWal(wal: wal));
      expect(uploads, 1);
      expect(wal.status, WalStatus.synced);
      expect(await savedEvidence(wal), isNull);
      passDays(8);
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
    });
  }

  for (final receipt in ['conversation_deleted', 'unproved', 'missing', 'future']) {
    test('empty completed job resolves local file for $receipt', () async {
      newInstall();
      final ledger = LocalWalSyncImpl(CustodyListener(),
          now: () => clock,
          jobStatusFetcher: (id) async => SyncJobFetch(
              SyncJobFetchOutcome.ok,
              SyncJobStatusResponse.fromJson({
                'job_id': id,
                'status': 'completed',
                'total_files': 1,
                if (receipt == 'conversation_deleted') 'reason_code': receipt,
                if (receipt == 'unproved' || receipt == 'future') 'audio_disposition': receipt,
                'result': {'new_memories': [], 'updated_memories': []},
              })));
      await ledger.loadForOnDeviceWorker();
      final wal = _liveWal()
        ..status = WalStatus.uploaded
        ..jobId = 'job';
      await writeWal(directory, wal);
      ledger.testWals = [wal];
      await ledger.reconcileUploadedWals();
      expect(fileOf(wal).existsSync(), isTrue);
      // An unknown value is no receipt: the file also stays queued for a fresh upload.
      expect(wal.status, receipt == 'future' ? WalStatus.miss : WalStatus.synced);
      expect(wal.audioEvidence, isNull);
    });
  }

  test('a completed job with transcript output alone keeps its original', () async {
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
    expect(await savedEvidence(wal), isNull);
    passDays(8);
    expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
  });

  for (final replace in [true, false]) {
    test('a verified original receipt only clears the dispatched bytes (replace=$replace)', () async {
      newInstall();
      final ledger = LocalWalSyncImpl(CustodyListener(),
          now: () => clock,
          freeDiskBytes: () async => 50 * 1024 * _mb,
          retentionPayload: () async => null,
          retentionV2Off: () => false,
          jobStatusFetcher: (id) async => SyncJobFetch(
              SyncJobFetchOutcome.ok,
              SyncJobStatusResponse(
                  jobId: id,
                  status: 'completed',
                  reasonCode: 'original_stored',
                  audioDisposition: 'stored',
                  totalFiles: 1,
                  result: SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []))));
      await ledger.loadForOnDeviceWorker();
      final wal = _liveWal()
        ..status = WalStatus.uploaded
        ..jobId = 'bp_wh_${'1' * 64}'
        ..custodyDigest = confirmedDigest();
      fileOf(wal).writeAsBytesSync([1, 2, 3]);
      ledger.testWals = [wal];
      await ledger.reconcileUploadedWals();
      expect(await savedEvidence(wal), 'server_audio');
      if (replace) fileOf(wal).writeAsBytesSync([4, 5, 6]);
      passDays(8);
      final restart = await openLedger();
      expect(await restart.enforceSyncedCopyRetentionForTesting(), replace ? 0 : 1);
      if (replace) {
        await restart.deleteAllSyncedWals();
        expect(fileOf(wal).readAsBytesSync(), [4, 5, 6]);
        expect((await restart.getAllWals()).single.status, WalStatus.synced);
      }
    });
  }

  for (final total in [0, 1, 2, 3]) {
    test('receipt count must match the entire two-file upload (reported $total)', () async {
      final ledger = LocalWalSyncImpl(CustodyListener(),
          now: () => clock,
          jobStatusFetcher: (id) async => SyncJobFetch(
              SyncJobFetchOutcome.ok,
              SyncJobStatusResponse.fromJson({
                'job_id': id,
                'status': 'completed',
                'reason_code': 'original_stored',
                'audio_disposition': 'stored',
                if (total > 0) 'total_files': total,
                'result': {'new_memories': [], 'updated_memories': []},
              })));
      await ledger.loadForOnDeviceWorker();
      final files = [
        for (final i in [0, 1])
          _liveWal(i)
            ..status = WalStatus.uploaded
            ..jobId = 'bp_wh_${'2' * 64}'
            ..custodyDigest = confirmedDigest([i])
      ];
      for (final (i, wal) in files.indexed) {
        fileOf(wal).writeAsBytesSync([i]);
      }
      ledger.testWals = files;
      await ledger.reconcileUploadedWals();
      expect(files.map((w) => w.needsAudioProofForCleanup), everyElement(total != 2));
      final restored = await openLedger();
      await restored.deleteAllSyncedWals();
      expect((await restored.getAllWals()).length, total == 2 ? 0 : 2);
    });
  }

  test('an upload binds the actual stream even if the path changes before the receipt', () async {
    final wal = _liveWal();
    await writeWal(directory, wal);
    final expected = confirmedDigest(fileOf(wal).readAsBytesSync());
    final upload = SyncUploadGate(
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
          await files.single.openRead().drain<void>();
          fileOf(wal).writeAsBytesSync([6, 5, 4]);
          return UploadFilesResult.queued('bp_wh_${'3' * 64}');
        });
    final ledger = LocalWalSyncImpl(CustodyListener(), uploadGate: upload, now: () => clock);
    await ledger.loadForOnDeviceWorker();
    ledger.testWals = [wal];
    await ledger.syncWal(wal: wal);
    expect(wal.status, WalStatus.uploaded);
    expect((await savedRows()).single.custodyDigest, expected);
    expect(fileOf(wal).readAsBytesSync(), [6, 5, 4]);
  });

  test('historical server_audio without a digest stays in synced history after restart', () async {
    final wal = _releasedRow(91, nowSeconds(), evidence: 'server_audio')..custodyDigest = null;
    fileOf(wal).writeAsBytesSync([1]);
    final first = await openLedger();
    first.testWals = [wal];
    await first.persistRetryMetadata(wal);
    final restored = await openLedger(freeBytes: 800 * _mb);
    await restored.deleteAllSyncedWals();
    expect((await restored.getAllWals()).single.status, WalStatus.synced);
    expect(fileOf(wal).readAsBytesSync(), [1]);
  });

  group('an index written by an older app', () {
    test('timestamps alone cannot prove an old upload', () async {
      newInstall();
      passDays(30);
      final unproven = _releasedRow(80, nowSeconds());
      final uploaded = _releasedRow(21, nowSeconds(), uploadedAt: nowSeconds() - 21 * 86400);
      expect(unproven.toJson().containsKey('audio_evidence'), isFalse);
      for (final wal in [unproven, uploaded]) {
        fileOf(wal).writeAsBytesSync([1, 0, 0, 0, 1]);
      }
      final old = await openLedger();
      old.testWals = [unproven, uploaded];
      await old.persistRetryMetadata(unproven);

      final ledger = await openLedger();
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

    test('two timestamps, a missing conversation or an unknown evidence value cannot authorize cleanup', () async {
      passDays(100);
      final rows = [
        for (var i = 0; i < 3; i++)
          Wal.fromJson({
            ..._releasedRow(80.0 + i, nowSeconds(), uploadedAt: _start).toJson(),
            'conversation_id': null,
            'audio_evidence': [null, 'unknown_kind', 42][i],
          }),
        _releasedRow(90, nowSeconds())..onDeviceOnly = true,
      ];
      for (final wal in rows) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      newInstall();
      final ledger = await openLedger(freeBytes: 0)
        ..testWals = [...rows];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      await ledger.deleteAllSyncedWals();
      expect(ledger.testWals, rows);
      for (final wal in rows) {
        expect(fileOf(wal).readAsBytesSync(), [1]);
      }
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

    test('the cap and low disk skip unproven files', () {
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
      final order = [playback, proven, speech];
      for (var fits = 0; fits <= 5; fits++) {
        expect(
          LocalAudioRetention(capBytes: fits * 10 * _mb).select(rows, nowSeconds: now, sizeOf: size),
          order.take((order.length - fits).clamp(0, order.length)),
        );
      }
      expect(const LocalAudioRetention().select(rows, nowSeconds: now, sizeOf: size, freeBytes: 0), order);
    });

    test('upgraded installs: the cap cannot evict transcript-only originals', () async {
      upgradedInstall();
      passDays(59);
      final rows = [
        for (final days in [50.0, 45.0, 40.0])
          _releasedRow(days, nowSeconds(), evidence: 'transcript_only', bytes: 900 * _mb),
      ];
      final ledger = await openLedger()
        ..testWals = [...rows];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(ledger.testWals, rows);
    });

    test('upgraded installs: only expired proven files free space', () async {
      upgradedInstall();
      passDays(59);
      final provenExpired = _releasedRow(45, nowSeconds(), evidence: 'server_audio', bytes: 800 * _mb);
      final unproven = _releasedRow(40, nowSeconds(), evidence: 'transcript_only', bytes: 100 * _mb);
      for (final wal in [provenExpired, unproven]) {
        fileOf(wal).writeAsBytesSync([1]);
      }
      final ledger = await openLedger(freeBytes: LocalAudioRetention.lowDiskFloorBytes - 100 * _mb)
        ..testWals = [provenExpired, unproven];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 1);
      expect(fileOf(provenExpired).existsSync(), isFalse);
      expect(fileOf(unproven).existsSync(), isTrue);
    });

    test('upgraded installs: low disk while recording keeps them with either preference', () async {
      final wal = _releasedRow(40, nowSeconds(), evidence: 'transcript_only');
      for (final always in [true, false]) {
        upgradedInstall();
        SharedPreferencesUtil().unlimitedLocalStorageEnabled = always;
        fileOf(wal).writeAsBytesSync([1]);
        final ledger = await openLedger(freeBytes: LocalAudioRetention.lowDiskFloorBytes - 1)
          ..testWals = [wal];
        await ledger.ensureStorageAdmission(bytes: 1, admittedGeneration: ledger.sessionGeneration);
        // Admission starts retention without waiting for the index write. Don't trigger a sweep here.
        await ledger.retentionSweepInFlightForTesting;
        expect(ledger.testWals, [wal]);
        expect(fileOf(wal).existsSync(), isTrue);
      }
    });

    for (final (name, choosePolicy) in [('new', newInstall), ('upgraded', upgradedInstall)]) {
      test('$name: overlapping low-disk sweeps keep explicit and legacy originals intact past 60 days', () async {
        choosePolicy();
        passDays(100);
        final rows = [
          _releasedRow(90, nowSeconds(), evidence: 'transcript_only'),
          _releasedRow(80, nowSeconds()),
        ];
        for (final wal in rows) {
          fileOf(wal).writeAsBytesSync([1, 0, 0, 0, 1]);
        }
        final ledger = await openLedger(freeBytes: 0)
          ..testWals = [...rows];
        final counts = await Future.wait([
          ledger.enforceSyncedCopyRetentionForTesting(),
          ledger.enforceSyncedCopyRetentionForTesting(),
        ]);
        expect(counts, [0, 0]);
        expect(ledger.testWals, rows);
        for (final wal in rows) {
          expect(fileOf(wal).readAsBytesSync(), [1, 0, 0, 0, 1]);
        }
        expect(uploads, 0);
      });
    }
  });

  for (final automatic in [true, false]) {
    test('${automatic ? 'Age cleanup' : 'Free up space'} forgets a missing row without unlinking its replacement',
        () async {
      newInstall();
      final ledger = await openLedger();
      final wal = _releasedRow(31, nowSeconds(), evidence: 'server_audio')..filePath = 'audio_omibatch_race.bin';
      ledger.testWals = [wal];
      final file = fileOf(wal)..writeAsBytesSync([1]);
      final io = ReappearingWal(file, probe: automatic ? 1 : 2);
      await IOOverrides.runWithIOOverrides(() async {
        if (automatic) {
          expect(await ledger.enforceSyncedCopyRetentionForTesting(), 1);
        } else {
          await ledger.deleteAllSyncedWals();
        }
      }, io);
      expect(io.replaced, isTrue);
      expect(file.readAsBytesSync(), [9]);
      expect(io.sidecar.readAsBytesSync(), [8]);
      expect(ledger.testWals, isEmpty);
    });
  }

  group('Free up space vs Delete everything', () {
    test('Free up space keeps unconfirmed transcript_only and unproven live copies at any age', () async {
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
        transcriptOnlyPast60d,
        legacyUploaded,
        _releasedRow(75, now),
        legacyUnprovenRecent,
        transportOnlyLive,
        onDeviceResultPast60d,
        liveOnDeviceOnlyRecent,
        unprovenNoConvRecent,
        unknownClockTranscriptOnly,
        negativeClockWal,
      ];
      final freed = [serverConfirmed, playback];
      for (final wal in [...kept, ...freed]) {
        fileOf(wal).parent.createSync(recursive: true);
        fileOf(wal).writeAsBytesSync([1]);
      }
      ledger.testWals = [...kept, ...freed];

      final amounts = StorageAmounts.of(ledger.testWals);
      expect(amounts.uploadedCount, freed.length);
      expect(amounts.uploadedSeconds, freed.fold<int>(0, (sum, w) => sum + w.seconds));
      expect(amounts.allCount, kept.length + freed.length);
      expect(amounts.unuploadedCount, 0);
      expect(storageClearTargets(ledger.testWals, StorageClearScope.uploaded), freed);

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
