import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/services/wals/capture_committed_journal.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/custody_test_helpers.dart';
import '../support/refactor_flag_adapter.dart';

// RC2 of the iOS foreground-lag trace: every 10 s flush judged the whole
// pending backlog against the capture-commit journal, validating each WAL's
// claim three times, even when it flushed one chunk.
const _root = '01234567-89ab-cdef-0123-456789abcdef';
const _backlog = 6800;

AudioCustodyEvent _receipt(int start, int end) {
  const archive = '0123456789abcdef0123456789abcdef';
  final hash = sha256.convert([1]).toString();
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
          'source': <String, dynamic>{'capture_root': _root, 'clock_epoch': 0, 'source_frame': ordinal}
        },
    ],
  })!;
}

String _otherRoot(int i) => '${i.toRadixString(16).padLeft(8, '0')}-89ab-cdef-0123-456789abcdef';

Wal _wal({required String root, required int start, required int timerStart}) => Wal(
    timerStart: timerStart,
    codec: BleAudioCodec.pcm16,
    sampleRate: 16000,
    seconds: 1,
    totalFrames: 100,
    ownerUid: 'owner',
    captureRoot: root,
    sourceFrameStart: start,
    sourceClockEpoch: 0,
    recordingSessionId: 'session',
    storage: WalStorage.disk,
    status: WalStatus.miss,
    device: 'phone',
    filePath: 'audio_phone_pcm16_16000_1_$timerStart.bin');

Future<void> _writeFrames(Directory directory, Wal wal) => File('${directory.path}/${wal.filePath}').writeAsBytes([
      for (int i = 0; i < wal.totalFrames; i++) ...[1, 0, 0, 0, 1]
    ]);

void main() {
  late Directory directory;
  setUp(() async {
    directory = await custodyDirectory();
    await setRefactorFlags({'custody_durable_audio_release': true});
  });
  tearDown(() async {
    AnalyticsManager.resetForTesting();
    await directory.delete(recursive: true);
  });

  // Half the backlog shares the journal's live stream (worst case: the same
  // recording), half sits in streams the journal has never seen.
  List<Wal> backlog() => [
        for (var i = 0; i < _backlog; i++)
          i.isEven
              ? _wal(root: _root, start: 1000 + i * 100, timerStart: 1000 + i)
              : _wal(root: _otherRoot(i), start: 0, timerStart: 1000 + i),
      ];

  test('a flush of one WAL over 6,800 pending disk WALs evaluates only that WAL', () async {
    final ledger = await custodyLedger();
    final rows = backlog();
    ledger.testWals = rows;
    await ledger.captureCommits.record('owner', _receipt(0, 100));
    // A new ledger runs one full pass on its first flush (startup would too).
    await ledger.syncLiveCaptureOnly(maxCaptureAge: Duration.zero);

    // The live chunk flushes: on disk, its RAM copy waiting on the index save.
    final chunk = _wal(root: _root, start: 0, timerStart: 900)
      ..data = [
        [1]
      ];
    await _writeFrames(directory, chunk);
    ledger.testWals = [...rows, chunk];

    final evaluated = CaptureCommittedJournal.evaluatedWalsForTesting;
    final checks = captureEvidenceClaimChecksForTesting;
    await ledger.syncLiveCaptureOnly(maxCaptureAge: Duration.zero);
    expect(CaptureCommittedJournal.evaluatedWalsForTesting - evaluated, 1, reason: 'only the flushed WAL');
    // One validation to judge it; the rest are the post-await rechecks before release.
    expect(captureEvidenceClaimChecksForTesting - checks, lessThanOrEqualTo(6), reason: 'no backlog claim scan');
    expect(chunk.status, WalStatus.synced, reason: 'the flushed chunk the receipt proved is released');
    expect(rows.every((wal) => wal.status == WalStatus.miss), isTrue);

    // A flush with nothing newly durable judges nothing.
    final idle = CaptureCommittedJournal.evaluatedWalsForTesting;
    await ledger.syncLiveCaptureOnly(maxCaptureAge: Duration.zero);
    expect(CaptureCommittedJournal.evaluatedWalsForTesting, idle);
  });

  test('an unscoped pass skips streams the journal has no proof for before any claim validation', () async {
    final ledger = await custodyLedger();
    final unrelated = [
      for (var i = 0; i < _backlog; i++) _wal(root: _otherRoot(i + 1), start: 0, timerStart: 1000 + i),
    ];
    final target = _wal(root: _root, start: 0, timerStart: 900);
    await _writeFrames(directory, target);
    ledger.testWals = [...unrelated, target];
    await ledger.captureCommits.record('owner', _receipt(0, 100));

    final evaluated = CaptureCommittedJournal.evaluatedWalsForTesting;
    final checks = captureEvidenceClaimChecksForTesting;
    // Session confirmation runs the same unscoped pass as startup.
    await ledger.confirmSessionTranscription(100, 'none');
    expect(CaptureCommittedJournal.evaluatedWalsForTesting - evaluated, 1);
    expect(captureEvidenceClaimChecksForTesting - checks, lessThanOrEqualTo(6));
    expect(target.status, WalStatus.synced);
    expect(unrelated.every((wal) => wal.status == WalStatus.miss), isTrue);
  });

  test('a row a receipt found uploading is judged by the first flush after its upload ends', () async {
    final ledger = await custodyLedger();
    final uploading = _wal(root: _root, start: 0, timerStart: 900)..isSyncing = true;
    await _writeFrames(directory, uploading);
    ledger.testWals = [...backlog(), uploading];
    await ledger.syncLiveCaptureOnly(maxCaptureAge: Duration.zero); // first full pass: no proof yet

    await ledger.recordCustodyReceipt(_receipt(0, 100), owner: 'owner');
    expect(uploading.status, WalStatus.miss, reason: 'an upload holds the row');

    uploading.isSyncing = false;
    final evaluated = CaptureCommittedJournal.evaluatedWalsForTesting;
    await ledger.syncLiveCaptureOnly(maxCaptureAge: Duration.zero);
    expect(CaptureCommittedJournal.evaluatedWalsForTesting - evaluated, 1);
    expect(uploading.status, WalStatus.synced);
  });
}
