import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';
import '../support/refactor_flag_adapter.dart';
import 'l5_capture_committed_test.dart' show audioReceipt, root, writeWal;

const start = 1790000000;

Wal copy(int offset) => Wal(
      timerStart: start + offset,
      codec: BleAudioCodec.opus,
      sampleRate: 16000,
      seconds: 10,
      totalFrames: 1000,
      ownerUid: 'owner',
      captureRoot: root,
      sourceFrameStart: offset * 100,
      sourceClockEpoch: 0,
      recordingSessionId: 'session',
      conversationId: 'conversation',
      storage: WalStorage.disk,
      status: WalStatus.miss,
      device: 'omi',
      filePath: 'audio_omi_opus_16000_1_${start + offset}.bin',
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  late DateTime now;
  final dispatched = <List<String>>[];
  final bounds = <Object>[];
  var reason = 'record_capture_pending';
  var queued = false;

  Future<LocalWalSyncImpl> open({Future<void> Function(List<Wal>)? persist, Future<void> Function(Duration)? sleep}) =>
      custodyLedger(
        persist: persist,
        sleep: sleep,
        now: () => now,
        gate: SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          recordingWaits: RecordingWaitDeferrals(() => now, persist: true),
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
            dispatched.add(files.map((file) => file.uri.pathSegments.last).toList());
            bounds.add((conversationId, recordingSessionId, audioStartSeconds, audioEndSeconds));
            if (dispatched.length == 1) {
              if (reason.isEmpty) throw SyncUploadHttpException.server(http.Response('', 503));
              throw SyncUploadHttpException.server(http.Response(
                  jsonEncode({'code': reason, 'retry_after_seconds': 1800}), 503,
                  headers: {'retry-after': '30', 'x-omi-record-retry': 'missing-jobs-v1'}));
            }
            if (queued) return UploadFilesResult.queued('accepted');
            return UploadFilesResult.done(
                SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: ['conversation']));
          },
        ),
      );

  Future<LocalWalSyncImpl> refused(List<Wal> rows, {bool manual = false}) async {
    final ledger = await open();
    for (final row in rows) {
      await writeWal(directory, row);
    }
    ledger.testWals = rows;
    if (manual) {
      await expectLater(ledger.syncWal(wal: rows.single), throwsA(isA<SyncUploadHttpException>()));
    } else {
      await ledger.syncAll();
    }
    expect(dispatched, hasLength(1));
    expect(rows.every((w) => w.status == WalStatus.miss && !w.isSyncing), isTrue);
    return ledger;
  }

  Future<void> confirm(LocalWalSyncImpl ledger) =>
      ledger.confirmSessionTranscription(start, 'conversation', transcriptSpans: [(start, start + 12)]);

  void expireWait() {
    now = now.add(const Duration(hours: 1));
    SyncRateLimiter.instance.clear();
  }

  setUp(() async {
    directory = await custodyDirectory();
    await setRefactorFlags({});
    SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
    now = DateTime.fromMillisecondsSinceEpoch((start + 100) * 1000);
    dispatched.clear();
    bounds.clear();
    reason = 'record_capture_pending';
    queued = false;
  });

  tearDown(() async {
    AnalyticsManager.resetForTesting();
    await directory.delete(recursive: true);
  });

  for (final code in ['record_capture_pending', 'coverage_check_failed', 'sync_batch_unavailable']) {
    test('503 $code survives restart and partial text, retries once through the same gate', () async {
      reason = code;
      final row = copy(10);
      await refused([row]);
      final ledger = await open();
      await confirm(ledger);
      await confirm(ledger);
      expect((await ledger.getAllWals()).single.status, WalStatus.miss);
      await ledger.syncAll();
      expect(dispatched, hasLength(1));
      expireWait();
      final after = await open();
      await after.syncAll();
      expect(dispatched, [
        [row.filePath],
        [row.filePath]
      ]);
      expect(bounds,
          [('conversation', 'session', start + 10, start + 20), ('conversation', 'session', start + 10, start + 20)]);
      await confirm(after);
      await after.syncAll();
      expect(dispatched, hasLength(2));
      expect((await after.getAllWals()).single.status, WalStatus.synced);
      expect((await after.getAllWals()).single.needsAudioProofForCleanup, isTrue);
    });
  }

  test('only the unproven file returns, even one missing frame is not proof', () async {
    final a = copy(0), b = copy(10);
    final ledger = await refused([a, b]);
    await ledger.recordCustodyReceipt(audioReceipt(0, 1999), owner: 'owner');
    await confirm(ledger);
    expect(a.status, WalStatus.synced);
    expect(b.status, WalStatus.miss);
    expireWait();
    await ledger.syncAll();
    expect(dispatched.last, [b.filePath]);
    expect(bounds.last, ('conversation', 'session', start + 10, start + 20));
  });

  test('late exact audio proof settles a refused manual upload after text', () async {
    final row = copy(10);
    final ledger = await refused([row], manual: true);
    await confirm(ledger);
    await ledger.recordCustodyReceipt(audioReceipt(1000, 2000), owner: 'other');
    expect(row.status, WalStatus.miss);
    await ledger.recordCustodyReceipt(audioReceipt(1000, 2000), owner: 'owner');
    expect(row.status, WalStatus.synced);
    expect(row.audioEvidence, WalAudioEvidence.serverAudio);
    expireWait();
    await ledger.syncAll();
    expect(dispatched, hasLength(1));
  });

  test('an accepted 202 owns the next step without another upload', () async {
    queued = true;
    final row = copy(10);
    final ledger = await refused([row]);
    await confirm(ledger);
    expireWait();
    await ledger.syncAll();
    await confirm(ledger);
    await ledger.syncAll();
    expect(row.status, WalStatus.uploaded);
    expect(row.jobId, 'accepted');
    expect(row.toJson(), isNot(contains('transcript_after_503')));
    expect(dispatched, hasLength(2));
  });

  for (final receiptFirst in [false, true]) {
    test('failed index save restores 503 protection and wait, receipt first: $receiptFirst', () async {
      final row = copy(10);
      final file = await writeWal(directory, row);
      var fail = false;
      final ledger = await open(persist: (rows) async {
        if (fail) throw const FileSystemException('index write failed');
        await WalFileManager.saveWals(rows);
      });
      ledger.testWals = [row];
      for (var i = 0; i < walRecordWaitLongAfterAnswers; i++) {
        row.noteRecordWait(nowSeconds: start, longestServerHint: true);
      }
      await ledger.syncAll();
      final deadline = row.recordWaitUntil;
      expect(deadline, greaterThan(start));
      Future<void> receipt() => ledger.recordCustodyReceipt(audioReceipt(1000, 2000), owner: 'owner');
      if (receiptFirst) {
        await receipt();
      } else {
        await confirm(ledger);
      }
      expect(row.status, WalStatus.miss);
      fail = true;
      await expectLater(receiptFirst ? confirm(ledger) : receipt(), throwsA(isA<FileSystemException>()));
      fail = false;
      expect(row.transcriptMatchedAfter503, !receiptFirst);
      final bytes = await file.readAsBytes();
      bytes.last = 2;
      await file.writeAsBytes(bytes);
      await confirm(ledger);
      expect(row.status, WalStatus.miss);
      expect(row.transcriptMatchedAfter503, isTrue);
      expect(row.recordWaitCopy, isTrue);
      expect(row.recordWaitLongAnswers, walRecordWaitLongAfterAnswers + 1);
      expect(row.recordWaitUntil, deadline);
      expireWait();
      await ledger.syncAll();
      expect(dispatched, hasLength(1));
    });
  }

  test('a platform 503 is durable before the unpaced drain sleeps', () async {
    reason = '';
    final row = copy(10);
    await writeWal(directory, row);
    Wal? duringPause;
    final ledger = await open(sleep: (_) async {
      if (dispatched.isEmpty || duringPause != null) return;
      final restarted = await open();
      await confirm(restarted);
      duringPause = (await restarted.getAllWals()).single;
    });
    ledger.testWals = [row];
    await ledger.syncAll();
    expect(dispatched, hasLength(1));
    expect(duringPause?.status, WalStatus.miss);
    expect(duringPause?.transcriptMatchedAfter503, isTrue);
  });

  for (final owner in [null, 'legacy']) {
    test('old index protects admitted owner $owner without claiming foreign rows', () async {
      final row = copy(10)..ownerUid = owner;
      final foreign = copy(20)..ownerUid = 'other';
      await writeWal(directory, row);
      await writeWal(directory, foreign);
      final old = row.toJson();
      if (owner == null) old.remove('owner_uid');
      await File('${directory.path}/wals.json').writeAsString(jsonEncode({
        'wals': [old, foreign.toJson()]
      }));
      final ledger = await open();
      await ledger.syncAll();
      expect(dispatched, [
        [row.filePath]
      ]);
      final after = await open();
      await confirm(after);
      final pending = (await after.getAllWals()).single;
      expect(pending.ownerUid, owner);
      expect(pending.status, WalStatus.miss);
      expect(pending.transcriptMatchedAfter503, isTrue);
      final other = (await WalFileManager.loadIndexedWals()).singleWhere((w) => w.ownerUid == 'other');
      expect(other.transcriptMatchedAfter503, isNull);
      expect(other.recordWaitCopy, isFalse);
    });
  }

  test('proof for bytes since replaced cannot stop recovery', () async {
    final row = copy(10);
    final ledger = await refused([row]);
    final file = File('${directory.path}/${row.filePath}');
    await ledger.recordCustodyReceipt(audioReceipt(1000, 2000), owner: 'owner');
    expect(row.audioEvidence, WalAudioEvidence.serverAudio);
    final bytes = await file.readAsBytes();
    bytes.last = 2;
    await file.writeAsBytes(bytes);
    await confirm(ledger);
    expect(row.status, WalStatus.miss);
    expireWait();
    await ledger.syncAll();
    expect(dispatched, hasLength(2));
  });

  test('audio with another payload cannot release a refused WAL', () async {
    final row = copy(10);
    final ledger = await refused([row]);
    await confirm(ledger);
    await ledger.recordCustodyReceipt(audioReceipt(1000, 2000, payload: 2), owner: 'owner');
    expect(row.status, WalStatus.miss);
    expect(row.needsAudioProofForCleanup, isTrue);
  });

  for (final stop in ['discard', 'account', 'switch']) {
    test('$stop blocks a refused upload before retry', () async {
      final row = copy(10);
      final ledger = await refused([row]);
      await confirm(ledger);
      expect(row.status, WalStatus.miss);
      if (stop == 'discard') await ledger.discardRecording('session');
      if (stop == 'account') await ledger.purgeAccountWals('owner');
      if (stop == 'switch') SharedPreferencesUtil().uid = 'other';
      expireWait();
      final after = await open();
      await after.syncAll();
      expect(dispatched, hasLength(1));
      if (stop != 'switch') expect(File('${directory.path}/${row.filePath}').existsSync(), isFalse);
    });
  }
}
