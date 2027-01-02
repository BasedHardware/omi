import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:crypto/crypto.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/capture_committed_event.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/telemetry/custody_audit_fleet.dart';
import 'package:omi/services/wals/capture_committed_journal.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import '../support/custody_test_helpers.dart';
import '../support/refactor_flag_adapter.dart';

const root = '01234567-89ab-cdef-0123-456789abcdef';
CaptureCommittedEvent receipt(int start, int end,
        {String epoch = '0', String channel = 'mono', String session = 'session'}) =>
    CaptureCommittedEvent(
        conversationId: 'conversation',
        captureRoot: root,
        channel: channel,
        clockEpoch: epoch,
        recordingSessionId: session,
        sourceStart: start,
        sourceEnd: end);
// Same envelope the authenticated mono Listen socket sends after both objects commit.
AudioCustodyEvent audioReceipt(int start, int end, {int payload = 1}) {
  const archive = '0123456789abcdef0123456789abcdef';
  final hash = sha256.convert([payload]).toString();
  final suffix = 'owner/conversation/2026112311/0/$archive/$start/$hash.bin';
  return AudioCustodyEvent.parse({
    'type': 'audio_custody',
    'channel': '0',
    'capture_root': archive,
    'recording_session_id': 'session',
    'receipt': <String, dynamic>{
      'bucket': 'archive',
      'path': 'raw-live/$suffix',
      'generation': '7',
      'sha256': hash,
      'manifest_path': 'audio-outbox/$suffix',
      'manifest_generation': '8',
      'manifest_sha256': hash,
      'conversation_id': 'conversation',
      'start': 100,
      'samples': end - start,
      'sample_rate': 16000,
    },
    'frames': [
      for (int ordinal = start; ordinal < end; ordinal++)
        <String, dynamic>{
          'sequence': ordinal,
          'byte_offset': ordinal - start,
          'bytes': 1,
          'samples': 1,
          'start': 100.0,
          'gap_before': false,
          'sha256': hash,
          'source': <String, dynamic>{'capture_root': root, 'clock_epoch': 0, 'source_frame': ordinal}
        },
    ],
  })!;
}

Future<File> writeWal(Directory directory, Wal copy) async {
  final file = File('${directory.path}/${copy.filePath}');
  await file.writeAsBytes([
    for (int i = 0; i < copy.totalFrames; i++) ...[1, 0, 0, 0, 1]
  ]);
  return file;
}

Wal wal() => Wal(
    timerStart: 100,
    codec: BleAudioCodec.pcm16,
    sampleRate: 16000,
    seconds: 1,
    totalFrames: 100,
    ownerUid: 'owner',
    captureRoot: root,
    sourceFrameStart: 0,
    sourceClockEpoch: 0,
    recordingSessionId: 'session',
    conversationId: 'conversation',
    storage: WalStorage.disk,
    status: WalStatus.miss,
    device: 'phone',
    filePath: 'audio_phone_pcm16_16000_1_100.bin');
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  setUp(() async {
    directory = await custodyDirectory();
  });
  tearDown(() async {
    AnalyticsManager.resetForTesting();
    await directory.delete(recursive: true);
  });
  test('a custody opt-in fails closed after an identity change', () async {
    const flag = 'custody_durable_audio_release';
    await setRefactorFlags({flag: true});
    expect(await AnalyticsManager().isBooleanFeatureEnabled(flag), isTrue);
    AnalyticsManager().bindIdentity('successor');
    expect(await AnalyticsManager().isBooleanFeatureEnabled(flag), isFalse);
  });
  test('socket parser validates ranges and preserves source identity', () {
    final event = MessageEvent.fromJson(receipt(0, 100).toJson());
    expect(event, isA<CaptureCommittedEvent>());
    expect((event as CaptureCommittedEvent).sourceEnd, 100);
    expect(MessageEvent.fromJson({...receipt(0, 100).toJson(), 'source_end': 0}), isA<UnknownEvent>());
  });
  test('journal unions exact ranges durably, rejecting gaps and foreign identities', () async {
    final journal = CaptureCommittedJournal(() async => directory);
    final copy = wal();
    await writeWal(directory, copy);
    await journal.record('owner', receipt(0, 100));
    expect(await journal.covers('owner', copy), isFalse, reason: 'transcript-only rows carry no audio proof');
    await journal.record('owner', audioReceipt(0, 50));
    await journal.record('owner', audioReceipt(51, 100));
    expect(await journal.covers('owner', copy), isFalse);
    await journal.record('owner', audioReceipt(40, 60));
    await journal.record('owner', audioReceipt(40, 60));
    expect(await CaptureCommittedJournal(() async => directory).covers('owner', copy), isTrue);
    expect(await journal.covers('other', copy), isFalse);
    copy.sourceClockEpoch = 1;
    expect(await journal.covers('owner', copy), isFalse);
    copy.sourceClockEpoch = 0;
    copy.recordingSessionId = 'other';
    expect(await journal.covers('owner', copy), isFalse);
  });
  test('proof that arrives after the allowance kept a linked copy here keeps it from uploading', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final copy = wal()
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = false
      ..keptForAllowance = true;
    await writeWal(directory, copy);
    ledger.testWals = [copy];
    expect(copy.isLinkedAudioKept, isTrue);
    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner', recordingSessionId: 'session');
    expect(copy.audioEvidence, WalAudioEvidence.serverAudio);
    expect(copy.isLinkedAudioKept, isFalse);
    expect(copy.onDeviceOnly, isTrue);
    expect(await ledger.releaseLinkedAudioForUpgrade(), 0);
  });
  for (final enabled in [false, true]) {
    test('ledger receipt release is explicit opt-in ($enabled), and never deletes the file', () async {
      await setRefactorFlags({'custody_durable_audio_release': enabled});
      final ledger = await custodyLedger();
      final copy = wal();
      final file = await writeWal(directory, copy);
      ledger.testWals = [copy];
      await ledger.persistRetryMetadata(copy); // Normal intake already persisted this pending WAL.
      await ledger.recordCustodyReceipt(audioReceipt(0, 50), owner: 'owner');
      expect(copy.status, WalStatus.miss);
      await ledger.recordCustodyReceipt(audioReceipt(50, 100), owner: 'owner');
      expect(copy.status, enabled ? WalStatus.synced : WalStatus.miss);
      expect(copy.syncedAt > 0, enabled);
      expect(copy.audioEvidence, WalAudioEvidence.serverAudio);
      expect(await file.exists(), isTrue);
      final restored = await custodyLedger();
      final saved = (await restored.getAllWals()).single;
      expect(saved.syncedAt > 0, enabled);
    });
  }
  group('audit counts', () {
    final bodies = <Map<String, Object>>[];
    Map<Object?, Object?> sent() => {
          for (final body in bodies)
            for (final counter in body['counters'] as List) (counter as Map)['outcome']: counter['count'],
        };
    setUp(() {
      bodies.clear();
      PlatformManager.initializeForLocalHarness();
      CustodyAuditFleet.resetForTests();
      CustodyAuditFleet.send = (body) async {
        bodies.add(body);
        return const ApiSuccess<void>(null);
      };
    });
    tearDown(CustodyAuditFleet.resetForTests);

    for (final (name, payload, enabled, want) in [
      ('a whole-WAL release', 1, true, {'agree': 1, 'released': 1}),
      ('intervals that cover bytes the digests refuse', 2, true, {'disagree': 1}),
      ('nothing outside the release cohort', 1, false, <String, int>{}),
    ]) {
      test('count $name', () async {
        await setRefactorFlags({'custody_durable_audio_release': enabled});
        final ledger = await custodyLedger();
        final copy = wal();
        await writeWal(directory, copy);
        ledger.testWals = [copy];
        await ledger.recordCustodyReceipt(audioReceipt(0, 100, payload: payload), owner: 'owner');
        await pumpEventQueue();
        expect(sent(), want);
      });
    }

    for (final journal in ['absent', 'unrelated', 'unreadable']) {
      test('a pending WAL with an $journal receipt stream counts unknown once', () async {
        await setRefactorFlags({'custody_durable_audio_release': true});
        final ledger = await custodyLedger();
        final copy = wal();
        await writeWal(directory, copy);
        ledger.testWals = [copy];
        if (journal == 'unrelated') {
          await ledger.captureCommits.record('owner', audioReceipt(0, 100));
          copy.sourceClockEpoch = 1;
        } else if (journal == 'unreadable') {
          final ownerHash = sha256.convert(utf8.encode('owner'));
          await File('${directory.path}/capture_committed_$ownerHash.jsonl').writeAsString('broken');
          expect(await ledger.captureCommits.activeStreams('owner'), isNull);
        }
        for (var i = 0; i < 2; i++) {
          await ledger.confirmSessionTranscription(100, 'unrelated-conversation');
        }
        await CustodyAuditFleet.flush(now: DateTime.now().add(const Duration(minutes: 20)));
        expect(bodies, hasLength(1));
        expect(sent(), {'unknown': 1});
        expect(copy.status, WalStatus.miss);
      });
    }

    test('a release the index could not save is not counted as released', () async {
      await setRefactorFlags({'custody_durable_audio_release': true});
      final ledger = await custodyLedger(persist: (_) async => throw StateError('synthetic save failure'));
      final copy = wal();
      await writeWal(directory, copy);
      ledger.testWals = [copy];
      await expectLater(ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner'), throwsStateError);
      await CustodyAuditFleet.flush();
      expect(sent(), {'agree': 1});
    });

    test('a sender that throws leaves the release alone', () async {
      CustodyAuditFleet.send = (_) async => throw StateError('offline');
      await setRefactorFlags({'custody_durable_audio_release': true});
      final ledger = await custodyLedger();
      final copy = wal();
      await writeWal(directory, copy);
      ledger.testWals = [copy];
      await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner');
      await pumpEventQueue();
      expect(copy.status, WalStatus.synced);
    });
  });
  test('durable proof arriving before the WAL suppresses both single and batch upload after restart', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final copy = wal();
    await writeWal(directory, copy);
    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner');
    ledger.testWals = [copy];
    await ledger.persistRetryMetadata(copy);
    final restarted = await custodyLedger();
    final pending = (await restarted.getAllWals()).single;
    expect(await restarted.syncWal(wal: pending), isNull);
    expect(pending.status, WalStatus.synced);
    expect(await restarted.syncAll(), isNull);
    expect((await (await custodyLedger()).getAllWals()).single.syncedAt, greaterThan(0));
  });
  test('receipt referencing different bytes or received for another owner preserves upload eligibility', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final copy = wal();
    final file = await writeWal(directory, copy);
    ledger.testWals = [copy];
    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'other');
    await ledger.recordCustodyReceipt(audioReceipt(0, 100, payload: 2), owner: 'owner');
    expect(copy.status, WalStatus.miss);
    expect(copy.syncedAt, 0);
    expect(await file.exists(), isTrue);
  });
  test('serving commitment overrides heuristic coverage only with complete proof', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final copy = wal();
    ledger.testWals = [copy];
    await ledger.confirmSessionTranscription(100, 'conversation', transcriptSpans: [(0, 1000)]);
    expect(copy.status, WalStatus.miss);
    expect(copy.keptForTranscriptRecovery, isTrue);
  });
  test('live custom STT releases covered phone backups without server frame receipts and keeps uncovered ones',
      () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final covered = wal();
    final uncovered = wal()
      ..timerStart = 500
      ..filePath = 'audio_phone_pcm16_16000_1_500.bin';
    ledger.testWals = [covered, uncovered];
    await ledger.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      allowTranscriptCoverageFallback: true,
    );
    expect(covered.status, WalStatus.synced);
    expect(covered.syncedAt, greaterThan(0));
    expect(covered.needsAudioProofForCleanup, isTrue);
    expect(covered.keptForTranscriptRecovery, isFalse);
    expect(uncovered.status, WalStatus.miss);
    expect(uncovered.keptForTranscriptRecovery, isTrue);
  });
  test('Custom STT coverage cannot release held, on-device, foreign, unlinked or interrupted audio', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final copies = [
      wal()..holdForUser = true,
      wal()..onDeviceOnly = true,
      wal()..ownerUid = 'other',
      wal()..conversationId = null
    ];
    ledger.testWals = copies;
    await ledger.confirmSessionTranscription(100, 'conversation',
        transcriptSpans: [(95, 105)], allowTranscriptCoverageFallback: true);
    expect(copies.every((w) => w.status == WalStatus.miss), isTrue);
    final interrupted = wal();
    ledger.testWals = [interrupted];
    await ledger.confirmSessionTranscription(100, 'conversation',
        transcriptSpans: [(95, 105)], failClosedReason: 'needs_repair', allowTranscriptCoverageFallback: true);
    expect(interrupted.status, WalStatus.miss);
  });
  test('Custom STT coverage persistence failure retains the only audio copy', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    var fail = false;
    final ledger = await custodyLedger(persist: (_) async {
      if (fail) throw StateError('disk full');
    });
    final copy = wal();
    final file = File('${directory.path}/${copy.filePath}');
    await file.writeAsBytes([1, 0, 0, 0, 1]);
    ledger.testWals = [copy];
    fail = true;
    await expectLater(
        ledger.confirmSessionTranscription(100, 'conversation',
            transcriptSpans: [(95, 105)], allowTranscriptCoverageFallback: true),
        throwsStateError);
    expect(copy.status, WalStatus.miss);
    expect(copy.syncedAt, 0);
    await ledger.enforceRetentionPolicyForTesting();
    expect(await file.exists(), isTrue);
  });
  test('delayed normal-STT confirmation ignores current custom STT preference and flag-off ignores receipts', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    await SharedPreferencesUtil().saveCustomSttConfig(
      const CustomSttConfig(provider: SttProvider.geminiLive, apiKey: 'gemini-key'),
    );
    addTearDown(() => SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.omi)));
    final ledger = await custodyLedger();
    final normalSessionWal = wal();
    ledger.testWals = [normalSessionWal];
    await ledger.confirmSessionTranscription(100, 'conversation', transcriptSpans: [(95, 105)]);
    expect(normalSessionWal.status, WalStatus.miss);
    expect(normalSessionWal.keptForTranscriptRecovery, isTrue);

    await setRefactorFlags({'custody_durable_audio_release': false});
    final receiptOnlyWal = wal();
    ledger.testWals = [receiptOnlyWal];
    await ledger.captureCommits.record('owner', audioReceipt(0, 100));
    await ledger.confirmSessionTranscription(100, 'conversation', transcriptSpans: [(500, 600)]);
    expect(receiptOnlyWal.status, WalStatus.miss);
    expect(receiptOnlyWal.keptForTranscriptRecovery, isTrue);
  });
  for (final flush in [false, true]) {
    test('index save failure reverts committed release before retention (flush=$flush)', () async {
      await setRefactorFlags({'custody_durable_audio_release': true});
      var fail = false;
      final ledger = await custodyLedger(persist: (_) async {
        if (fail) throw StateError('synthetic save failure');
      });
      final copy = wal();
      final file = await writeWal(directory, copy);
      ledger.testWals = [copy];
      fail = true;
      if (flush) {
        await ledger.captureCommits.record('owner', audioReceipt(0, 100));
        await expectLater(ledger.syncAll(), throwsStateError);
      } else {
        await expectLater(ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner'), throwsStateError);
      }
      expect(copy.status, WalStatus.miss);
      expect(copy.syncedAt, 0);
      expect(copy.keptForTranscriptRecovery, isTrue);
      expect(await file.exists(), isTrue);
      await ledger.enforceRetentionPolicyForTesting();
      expect(await file.exists(), isTrue);
    });
  }
  test('held, local-only, unstamped and in-flight WALs cannot release', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    await writeWal(directory, wal());
    final copies = [
      wal()..holdForUser = true,
      wal()..onDeviceOnly = true,
      wal()..sourceFrameStart = null,
      wal()..isSyncing = true,
      wal()..ownerUid = 'other',
      wal()..channel = 2
    ];
    ledger.testWals = copies;
    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner');
    expect(copies.every((copy) => copy.status == WalStatus.miss), isTrue);
  });
  test('safety-WAL uploads already carry S1 ordinals, never invented from time', () {
    final copy = wal();
    final file = File('${directory.path}/${copy.filePath}');
    final header = captureEvidenceUploadHeader([copy], [file]);
    expect(header, isNotNull);
    final claim = (jsonDecode(header!) as Map)['files'][0] as Map;
    expect(claim['source_frame_start'], 0);
    expect(claim['frame_count'], 100);
    expect(claim['clock_epoch'], 0);
    copy.sourceFrameStart = null;
    expect(captureEvidenceUploadHeader([copy], [file]), isNull);
  });
  test('batch custody commit releases covered WALs across a large backlog while keeping uncovered rows pending',
      () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final coveredA = wal()
      ..sourceFrameStart = 0
      ..totalFrames = 50
      ..filePath = 'audio_phone_pcm16_16000_1_100.bin';
    final coveredB = wal()
      ..timerStart = 200
      ..sourceFrameStart = 50
      ..totalFrames = 50
      ..filePath = 'audio_phone_pcm16_16000_1_200.bin';
    await writeWal(directory, coveredA);
    await writeWal(directory, coveredB);
    final backlog = List<Wal>.generate(
      120,
      (i) => wal()
        ..timerStart = 300 + i
        ..captureRoot = 'aaaaaaaa-bbbb-4ccc-8ddd-${i.toString().padLeft(12, '0')}'
        ..sourceFrameStart = 0
        ..totalFrames = 10
        ..filePath = 'audio_phone_pcm16_16000_1_${300 + i}.bin',
    );
    ledger.testWals = [coveredA, ...backlog, coveredB];
    await ledger.recordCustodyReceipt(audioReceipt(0, 100), owner: 'owner');
    expect(coveredA.status, WalStatus.synced);
    expect(coveredA.syncedAt, greaterThan(0));
    expect(coveredB.status, WalStatus.synced);
    expect(coveredB.syncedAt, greaterThan(0));
    expect(backlog.every((w) => w.status == WalStatus.miss && w.syncedAt == 0), isTrue);
  });

  test('live on-device STT releases covered live onDeviceOnly WALs while protecting non-live, uncovered and local-only',
      () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();
    final coveredLive = wal()
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;
    final uncoveredLive = wal()
      ..timerStart = 500
      ..filePath = 'audio_phone_pcm16_16000_1_500.bin'
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;
    final drainedSd = wal()
      ..timerStart = 100
      ..filePath = 'audio_sd_100.bin'
      ..originalStorage = WalStorage.sdcard
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;
    final keptAllowance = wal()
      ..timerStart = 100
      ..filePath = 'audio_allow_100.bin'
      ..onDeviceOnly = true
      ..keptForAllowance = true;
    final heldUser = wal()
      ..timerStart = 100
      ..filePath = 'audio_held_100.bin'
      ..onDeviceOnly = true
      ..holdForUser = true;
    final foreignOwner = wal()
      ..timerStart = 100
      ..filePath = 'audio_foreign_100.bin'
      ..ownerUid = 'other'
      ..onDeviceOnly = true;

    ledger.testWals = [coveredLive, uncoveredLive, drainedSd, keptAllowance, heldUser, foreignOwner];
    final outcome = await ledger.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      exactTranscriptSpans: [(95.0, 105.0)],
      conversationStartSeconds: 95,
      allowTranscriptCoverageFallback: true,
      allowOnDeviceLiveCoverage: true,
      hasValidatedPhoneAnchor: true,
    );
    expect(outcome.kept, 0);
    expect(coveredLive.status, WalStatus.synced);
    expect(coveredLive.syncedAt, greaterThan(0));
    expect(coveredLive.needsAudioProofForCleanup, isTrue);
    expect(coveredLive.keptForTranscriptRecovery, isFalse);
    // Uncovered stays miss + onDeviceOnly without waking cloud repair.
    expect(uncoveredLive.status, WalStatus.miss);
    expect(uncoveredLive.onDeviceOnly, isTrue);
    expect(uncoveredLive.keptForTranscriptRecovery, isFalse);
    // Protected cohorts stay untouched.
    expect(drainedSd.status, WalStatus.miss);
    expect(keptAllowance.status, WalStatus.miss);
    expect(heldUser.status, WalStatus.miss);
    expect(foreignOwner.status, WalStatus.miss);
  });

  test('live on-device STT requires all gates, phone anchor, and strict zero-gap coverage', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    final ledger = await custodyLedger();

    // F5: Missing allowTranscriptCoverageFallback, allowOnDeviceLiveCoverage, or hasValidatedPhoneAnchor
    // must never release a covered onDeviceOnly WAL.
    final gated = wal()
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;
    ledger.testWals = [gated];
    await ledger.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      exactTranscriptSpans: [(95.0, 105.0)],
      conversationStartSeconds: 95,
      allowTranscriptCoverageFallback: false,
      allowOnDeviceLiveCoverage: true,
      hasValidatedPhoneAnchor: true,
    );
    expect(gated.status, WalStatus.miss);
    expect(gated.syncedAt, 0);

    await ledger.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      exactTranscriptSpans: [(95.0, 105.0)],
      conversationStartSeconds: 95,
      allowTranscriptCoverageFallback: true,
      allowOnDeviceLiveCoverage: false,
      hasValidatedPhoneAnchor: true,
    );
    expect(gated.status, WalStatus.miss);
    expect(gated.syncedAt, 0);

    await ledger.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      exactTranscriptSpans: [(95.0, 105.0)],
      conversationStartSeconds: 95,
      allowTranscriptCoverageFallback: true,
      allowOnDeviceLiveCoverage: true,
      hasValidatedPhoneAnchor: false,
    );
    expect(gated.status, WalStatus.miss);
    expect(gated.syncedAt, 0);

    // F1: Edge gap, interior hole, or sub-second rounding gap ([0.1, 0.2] + [1.9, 2.0]
    // covering a 2s WAL [0, 2] with a 1.7s hole) must NOT release a sole-copy WAL.
    final edgeGapped = wal()
      ..timerStart = 100
      ..seconds = 20
      ..totalFrames = 2000
      ..filePath = 'audio_edge_gap.bin'
      ..onDeviceOnly = true;
    final interiorHole = wal()
      ..timerStart = 200
      ..seconds = 20
      ..totalFrames = 2000
      ..filePath = 'audio_interior_hole.bin'
      ..onDeviceOnly = true;
    final roundingGap = wal()
      ..timerStart = 250
      ..seconds = 2
      ..totalFrames = 200
      ..filePath = 'audio_rounding_gap.bin'
      ..onDeviceOnly = true;
    final strictlyCovered = wal()
      ..timerStart = 300
      ..seconds = 20
      ..totalFrames = 2000
      ..filePath = 'audio_strict.bin'
      ..onDeviceOnly = true;
    ledger.testWals = [edgeGapped, interiorHole, roundingGap, strictlyCovered];
    await ledger.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(105, 120), (200, 207), (212, 220), (250, 251), (251, 252), (300, 320)],
      exactTranscriptSpans: [
        (105.0, 120.0),
        (200.0, 207.0),
        (212.0, 220.0),
        (250.1, 250.2),
        (251.9, 252.0),
        (300.0, 320.0),
      ],
      conversationStartSeconds: 100,
      allowTranscriptCoverageFallback: true,
      allowOnDeviceLiveCoverage: true,
      hasValidatedPhoneAnchor: true,
    );
    expect(edgeGapped.status, WalStatus.miss);
    expect(edgeGapped.syncedAt, 0);
    expect(interiorHole.status, WalStatus.miss);
    expect(interiorHole.syncedAt, 0);
    expect(roundingGap.status, WalStatus.miss);
    expect(roundingGap.syncedAt, 0);
    expect(strictlyCovered.status, WalStatus.synced);
    expect(strictlyCovered.syncedAt, greaterThan(0));
  });

  test('live on-device STT respects keepEverythingOnDevice and fails closed on persistence error', () async {
    await setRefactorFlags({'custody_durable_audio_release': true});
    await SharedPreferencesUtil.rawPreferences!.setBool('onDeviceTranscription.keepEverythingOnDevice', true);
    addTearDown(() => SharedPreferencesUtil.rawPreferences!.remove('onDeviceTranscription.keepEverythingOnDevice'));

    final ledgerKeep = await custodyLedger();
    final localOnly = wal()..onDeviceOnly = true;
    ledgerKeep.testWals = [localOnly];
    await ledgerKeep.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      exactTranscriptSpans: [(95.0, 105.0)],
      conversationStartSeconds: 95,
      allowTranscriptCoverageFallback: true,
      allowOnDeviceLiveCoverage: true,
      hasValidatedPhoneAnchor: true,
    );
    expect(localOnly.status, WalStatus.miss);

    // Corrupt/quarantined non-bool preference value must also fail closed without throwing.
    await SharedPreferencesUtil.rawPreferences!.setInt('onDeviceTranscription.keepEverythingOnDevice', 1);
    await ledgerKeep.confirmSessionTranscription(
      100,
      'conversation',
      transcriptSpans: [(95, 105)],
      exactTranscriptSpans: [(95.0, 105.0)],
      conversationStartSeconds: 95,
      allowTranscriptCoverageFallback: true,
      allowOnDeviceLiveCoverage: true,
      hasValidatedPhoneAnchor: true,
    );
    expect(localOnly.status, WalStatus.miss);

    await SharedPreferencesUtil.rawPreferences!.setBool('onDeviceTranscription.keepEverythingOnDevice', false);
    var fail = true;
    final ledgerFail = await custodyLedger(persist: (_) async {
      if (fail) throw StateError('disk full');
    });
    final copy = wal()..onDeviceOnly = true;
    ledgerFail.testWals = [copy];
    await expectLater(
      ledgerFail.confirmSessionTranscription(
        100,
        'conversation',
        transcriptSpans: [(95, 105)],
        exactTranscriptSpans: [(95.0, 105.0)],
        conversationStartSeconds: 95,
        allowTranscriptCoverageFallback: true,
        allowOnDeviceLiveCoverage: true,
        hasValidatedPhoneAnchor: true,
      ),
      throwsStateError,
    );
    expect(copy.status, WalStatus.miss);
    expect(copy.syncedAt, 0);
    expect(copy.onDeviceOnly, isTrue);
    expect(copy.keptForTranscriptRecovery, isFalse);
  });

  test('startup reconciliation requires a validated phone-clock anchor and handles clock skew safely', () async {
    final ledger = await custodyLedger();
    // F2 trigger: server startedAt = S (1000), phone clock is +60s ahead (anchor = 1060).
    // Segment covers [60.0, 120.0] from conversation start -> phone time [1120, 1180], NOT [1060, 1120].
    final uncoveredFirstMinute = wal()
      ..timerStart = 1060
      ..seconds = 60
      ..totalFrames = 6000
      ..filePath = 'audio_first_min.bin'
      ..conversationId = 'conv-done'
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;
    final coveredSecondMinute = wal()
      ..timerStart = 1120
      ..seconds = 60
      ..totalFrames = 6000
      ..filePath = 'audio_second_min.bin'
      ..conversationId = 'conv-done'
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;
    final drainedSd = wal()
      ..timerStart = 1120
      ..seconds = 60
      ..totalFrames = 6000
      ..filePath = 'audio_sd_1120.bin'
      ..conversationId = 'conv-done'
      ..originalStorage = WalStorage.sdcard
      ..onDeviceOnly = true;
    final incompleteConvWal = wal()
      ..timerStart = 1120
      ..seconds = 60
      ..totalFrames = 6000
      ..filePath = 'audio_inc_1120.bin'
      ..conversationId = 'conv-in-progress'
      ..onDeviceOnly = true;

    final roundingGapWal = wal()
      ..timerStart = 1180
      ..seconds = 2
      ..totalFrames = 200
      ..filePath = 'audio_rounding_gap_startup.bin'
      ..conversationId = 'conv-done'
      ..onDeviceOnly = true
      ..capturedOnDeviceOnly = true;

    ledger.testWals = [uncoveredFirstMinute, coveredSecondMinute, roundingGapWal, drainedSd, incompleteConvWal];

    final completedConv = ServerConversation(
      id: 'conv-done',
      createdAt: DateTime.fromMillisecondsSinceEpoch(1000 * 1000, isUtc: true),
      startedAt: DateTime.fromMillisecondsSinceEpoch(1000 * 1000, isUtc: true),
      structured: Structured('', ''),
      status: ConversationStatus.completed,
      transcriptSegments: [
        TranscriptSegment(
          id: 'seg-1',
          text: 'second minute only',
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          start: 60.0,
          end: 120.0,
          translations: const [],
        ),
        TranscriptSegment(
          id: 'seg-gap-a',
          text: 'edge a',
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          start: 120.1,
          end: 120.2,
          translations: const [],
        ),
        TranscriptSegment(
          id: 'seg-gap-b',
          text: 'edge b',
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          start: 121.9,
          end: 122.0,
          translations: const [],
        ),
      ],
    );
    final inProgressConv = ServerConversation(
      id: 'conv-in-progress',
      createdAt: DateTime.fromMillisecondsSinceEpoch(1000 * 1000, isUtc: true),
      startedAt: DateTime.fromMillisecondsSinceEpoch(1000 * 1000, isUtc: true),
      structured: Structured('', ''),
      status: ConversationStatus.in_progress,
      transcriptSegments: [
        TranscriptSegment(
          id: 'seg-2',
          text: 'still going',
          speaker: 'SPEAKER_00',
          isUser: true,
          personId: null,
          start: 60.0,
          end: 120.0,
          translations: const [],
        ),
      ],
    );

    // Without a persisted phone-clock anchor, startup reconciliation MUST fail closed
    // (never compare phone WAL times against server startedAt).
    expect(
      await ledger.reconcileConfirmedLiveOnDeviceWals(cachedConversations: [completedConv, inProgressConv]),
      0,
    );
    expect(uncoveredFirstMinute.status, WalStatus.miss);
    expect(coveredSecondMinute.status, WalStatus.miss);

    // With the validated phone-clock anchor (1060), only the strictly covered second minute
    // is released; the uncovered first minute stays miss despite server startedAt=1000.
    final reconciled = await ledger.reconcileConfirmedLiveOnDeviceWals(
      cachedConversations: [completedConv, inProgressConv],
      phoneAnchors: {'conv-done': 1060, 'conv-in-progress': 1060},
    );
    expect(reconciled, 1);
    expect(uncoveredFirstMinute.status, WalStatus.miss);
    expect(uncoveredFirstMinute.syncedAt, 0);
    expect(coveredSecondMinute.status, WalStatus.synced);
    expect(coveredSecondMinute.syncedAt, greaterThan(0));
    expect(coveredSecondMinute.needsAudioProofForCleanup, isTrue);
    expect(roundingGapWal.status, WalStatus.miss);
    expect(roundingGapWal.syncedAt, 0);
    expect(drainedSd.status, WalStatus.miss);
    expect(incompleteConvWal.status, WalStatus.miss);
  });
}
