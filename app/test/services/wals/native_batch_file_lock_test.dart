import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/native_batch_file_lock.dart';
import 'package:omi/services/wals/wal.dart';

import '../../support/android_batch_journal_fixtures.dart';

void main() {
  for (final match in [true, false]) {
    test('journal verifies current bytes before folding native job (match=$match)', () async {
      final fixture = loadAndroidHandoverFixtures()['opus_fs160_persisted_job']!;
      final directory = await Directory.systemTemp.createTemp('native-journal-fold-');
      addTearDown(() => directory.delete(recursive: true));
      final digest = sha256.convert(match ? fixture.expectedCompleteAudioBytes : [42]).toString();
      await fixture.writeTo(directory, journalOverrides: {
        'custody': {
          'schema_version': 1,
          'state': 'waitingServer',
          'reason': 'contentInProgress',
          'job_id': 'native-poll',
          'next_attempt_at_ms': 2001,
          'sha256': digest
        },
      });
      final row = (await MobileBatchBuffer.recover(directory, [])).single;
      expect(row.jobId, match ? 'native-poll' : null);
      expect(row.status, match ? WalStatus.uploaded : WalStatus.miss);
      expect(custodyOfWal(row).reason, match ? CustodyReason.contentInProgress : null);
      expect(row.audioEvidence, isNull);
    });
  }

  test('native completion survives journal recovery without a new upload', () async {
    final fixture = loadAndroidHandoverFixtures()['opus_fs160_persisted_job']!;
    final directory = await Directory.systemTemp.createTemp('native-batch-completed-');
    addTearDown(() => directory.delete(recursive: true));
    final files = await fixture.writeTo(directory, journalOverrides: {
      'job_id': null,
      'syncJobId': null,
      'status': 'synced',
      'synced_at': 123,
      'audio_evidence': 'transcript_only',
    });
    final wal = (await MobileBatchBuffer.recover(directory, [])).single;
    expect(wal.status, WalStatus.synced);
    expect(wal.jobId, isNull);
    expect(wal.audioEvidence, WalAudioEvidence.transcriptOnly);
    expect(await files.audio.exists(), isTrue);
  });

  test(
      'writer-backed Android fixtures recover both Opus formats, torn tails, and persisted jobs without inferring receipts',
      () async {
    final fixtures = loadAndroidHandoverFixtures();
    final directory = await Directory.systemTemp.createTemp('native-batch-recover-');
    addTearDown(() => directory.delete(recursive: true));

    final fs160Torn = fixtures['opus_fs160_checkpoint_tail_torn']!;
    final fs320Torn = fixtures['opus_fs320_checkpoint_tail_torn']!;
    final fs160Job = fixtures['opus_fs160_persisted_job']!;
    final fs320Job = fixtures['opus_fs320_persisted_job']!;

    for (final fixture in [fs160Torn, fs320Torn, fs160Job, fs320Job]) {
      await fixture.writeTo(directory);
    }

    final recovered = await MobileBatchBuffer.recover(directory, []);
    expect(recovered, hasLength(4));
    final byFile = {for (final wal in recovered) wal.filePath!: wal};

    // Checkpoint + complete tail + torn final frame (both opus fs160 and opus_fs320 fs320).
    for (final tornCase in [
      (fixture: fs160Torn, codec: BleAudioCodec.opus, frameSize: 160, expectedSeconds: 2),
      (fixture: fs320Torn, codec: BleAudioCodec.opusFS320, frameSize: 320, expectedSeconds: 2),
    ]) {
      final f = tornCase.fixture;
      final wal = byFile[f.audioFilename]!;
      expect(wal.codec, tornCase.codec);
      expect(wal.frameSize, tornCase.frameSize);
      expect(wal.ownerUid, f.ownerUid);
      expect(wal.recordingSessionId, f.recordingSessionId);
      expect(wal.status, WalStatus.miss);
      expect(wal.jobId, isNull);
      expect(wal.audioEvidence, isNull, reason: 'K-112: unpolled recovery must never infer a receipt');
      expect(wal.syncedAt, 0);
      expect(wal.totalFrames, f.expectedCompleteFrames);
      expect(wal.seconds, tornCase.expectedSeconds);
      expect(wal.storageTotalBytes, f.expectedCompleteBytes);
      expect(wal.fileSha256, sha256.convert(f.expectedCompleteAudioBytes).toString());
      expect(wal.recoveredBatchJournal, isTrue);

      final repairedAudio = File('${directory.path}/${f.audioFilename}');
      expect(await repairedAudio.readAsBytes(), f.expectedCompleteAudioBytes);
      final tornBackup = File('${repairedAudio.path}.torn');
      expect(await tornBackup.exists(), isTrue);
      expect(await tornBackup.readAsBytes(), f.rawAudioBytes);
    }

    // Persisted job before polling (both opus fs160 and opus_fs320 fs320).
    for (final jobCase in [
      (fixture: fs160Job, codec: BleAudioCodec.opus, frameSize: 160),
      (fixture: fs320Job, codec: BleAudioCodec.opusFS320, frameSize: 320),
    ]) {
      final f = jobCase.fixture;
      final wal = byFile[f.audioFilename]!;
      expect(wal.codec, jobCase.codec);
      expect(wal.frameSize, jobCase.frameSize);
      expect(wal.ownerUid, f.ownerUid);
      expect(wal.recordingSessionId, f.recordingSessionId);
      expect(wal.status, WalStatus.uploaded);
      expect(wal.jobId, f.jobId);
      expect(wal.uploadedAt, f.uploadedAt);
      expect(wal.audioEvidence, isNull, reason: 'K-112: persisted 202 job before polling is not a completion receipt');
      expect(wal.syncedAt, 0);
      expect(wal.totalFrames, f.expectedCompleteFrames);
      expect(wal.storageTotalBytes, f.expectedCompleteBytes);
      expect(await File('${directory.path}/${f.audioFilename}').readAsBytes(), f.expectedCompleteAudioBytes);
      expect(await File('${directory.path}/${f.audioFilename}.torn').exists(), isFalse);
    }
  });

  test('MobileBatchBuffer.recover never demotes terminal or rejected warm rows or clears transcriptOnly evidence',
      () async {
    final fixtures = loadAndroidHandoverFixtures();
    final fs160Job = fixtures['opus_fs160_persisted_job']!;
    final directory = await Directory.systemTemp.createTemp('native-batch-terminal-');
    addTearDown(() => directory.delete(recursive: true));
    await fs160Job.writeTo(directory);

    for (final terminalStatus in [
      WalStatus.synced,
      WalStatus.corrupted,
      WalStatus.outsideRecoveryWindow,
      WalStatus.unsupportedAudio,
      WalStatus.uploadRejected,
    ]) {
      final existing = Wal.fromJson(fs160Job.journalJson)
        ..status = terminalStatus
        ..jobId = fs160Job.jobId
        ..uploadedAt = fs160Job.uploadedAt + 10;
      if (terminalStatus == WalStatus.synced) {
        existing.syncedAt = fs160Job.uploadedAt + 20;
        existing.audioEvidence = WalAudioEvidence.transcriptOnly;
      }

      final recovered = await MobileBatchBuffer.recover(directory, [existing]);
      expect(recovered, hasLength(1));
      expect(recovered.single.status, terminalStatus, reason: 'stale sidecar must not demote $terminalStatus');
      expect(recovered.single.jobId, fs160Job.jobId);
      expect(recovered.single.uploadedAt, fs160Job.uploadedAt + 10);
      if (terminalStatus == WalStatus.synced) {
        expect(
          recovered.single.audioEvidence,
          WalAudioEvidence.transcriptOnly,
          reason: 'stale sidecar replay must not trigger wal.dart:278 transcriptOnly evidence clearing',
        );
      }
    }

    // Same-owner miss row still adopts the persisted native job cleanly.
    final missRow = Wal.fromJson(fs160Job.journalJson)
      ..status = WalStatus.miss
      ..jobId = null
      ..uploadedAt = 0;
    final folded = await MobileBatchBuffer.recover(directory, [missRow]);
    expect(folded, hasLength(1));
    expect(folded.single.status, WalStatus.uploaded);
    expect(folded.single.jobId, fs160Job.jobId);
    expect(folded.single.uploadedAt, fs160Job.uploadedAt);

    // Cross-owner miss row must never adopt another account's native job.
    final otherOwnerRow = Wal.fromJson(fs160Job.journalJson)
      ..ownerUid = 'owner-b'
      ..status = WalStatus.miss
      ..jobId = null
      ..uploadedAt = 0;
    final isolated = await MobileBatchBuffer.recover(directory, [otherOwnerRow]);
    expect(isolated, hasLength(1));
    expect(isolated.single.ownerUid, 'owner-b');
    expect(isolated.single.status, WalStatus.miss);
    expect(isolated.single.jobId, isNull);
  });

  test('same-process flock serializes two handles inside the same Dart process', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-same-proc-lock-',
    );
    addTearDown(() => directory.delete(recursive: true));
    final audio = File(
      '${directory.path}/audio_omimobilebatch0123456789abcdef0123456789abcdef_opus_16000_1_fs160_1700000000.bin',
    );
    final first = await acquireNativeBatchFileLock(audio);
    var secondEntered = false;
    final contender = withNativeBatchFileLocks([audio], () async {
      secondEntered = true;
    });
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(
      secondEntered,
      isFalse,
      reason: 'open-file-description flock(2) must serialize handles in the same process',
    );
    await first.release();
    await contender;
    expect(secondEntered, isTrue);

    // Budget lock also serializes against a held flock on .budget.lock.
    final budgetLockPath = '${directory.path}/.budget.lock';
    final heldBudget = NativeBatchFileLock.tryAcquireSync(budgetLockPath);
    expect(heldBudget, isNotNull);
    expect(NativeBatchFileLock.tryAcquireSync(budgetLockPath), isNull);
    heldBudget!.releaseSync();
    var budgetRan = false;
    withNativeBatchBudgetLockSync(directory, () {
      budgetRan = true;
      expect(NativeBatchFileLock.tryAcquireSync(budgetLockPath), isNull);
    }, forceForTesting: true);
    expect(budgetRan, isTrue);
    final reacquired = NativeBatchFileLock.tryAcquireSync(budgetLockPath);
    expect(reacquired, isNotNull);
    reacquired!.releaseSync();
  });

  test('MobileBatchBuffer.append holds .budget.lock across both writer open and subsequent frame writes', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-append-budget-lock-',
    );
    addTearDown(() => directory.delete(recursive: true));
    final budgetLockPath = '${directory.path}/.budget.lock';
    final observedLockedDuringWrite = <bool>[];
    var openCount = 0;

    forceNativeBatchBudgetLockForTesting = true;
    addTearDown(() => forceNativeBatchBudgetLockForTesting = false);

    final buffer = MobileBatchBuffer(
      directory: directory,
      publish: (_) async {},
      openWriter: (file) {
        openCount++;
        // .budget.lock must already be held when creating/opening the writer.
        expect(NativeBatchFileLock.tryAcquireSync(budgetLockPath), isNull);
        return _InspectingRandomAccessFile(
          file.openSync(mode: FileMode.append),
          onWrite: () {
            observedLockedDuringWrite.add(
              NativeBatchFileLock.tryAcquireSync(budgetLockPath) == null,
            );
          },
        );
      },
    );

    final now = DateTime.utc(2026, 12, 27, 20, 0, 0);
    // Frame 1 opens a new writer and writes under .budget.lock.
    expect(
      buffer.append(
        [1, 2, 3, 4],
        uid: 'owner-a',
        codec: BleAudioCodec.opus,
        now: now,
        recordingSessionId: 'rec-1',
      ),
      isTrue,
    );
    // Frame 2 reuses the existing writer and must STILL hold .budget.lock across writeFromSync.
    expect(
      buffer.append(
        [5, 6, 7, 8],
        uid: 'owner-a',
        codec: BleAudioCodec.opus,
        now: now.add(const Duration(milliseconds: 20)),
        recordingSessionId: 'rec-1',
      ),
      isTrue,
    );
    expect(openCount, 1);
    expect(observedLockedDuringWrite, [true, true]);
    // Lock must be released once append() returns.
    final afterAppend = NativeBatchFileLock.tryAcquireSync(budgetLockPath);
    expect(afterAppend, isNotNull);
    afterAppend!.releaseSync();
    buffer.seal();
  });

  test('Dart recovery/upload flock serializes contenders across processes on the shared lock file', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-lock-',
    );
    addTearDown(() => directory.delete(recursive: true));
    final audio = File(
      '${directory.path}/audio_omimobilebatch0123456789abcdef0123456789abcdef_opus_16000_1_fs320_1700000000.bin',
    );
    final lockFile = File('${audio.path}.lock');
    final readyFile = File('${directory.path}/locked');
    final helper = File('${directory.path}/holder.dart')..writeAsStringSync('''
import 'dart:async';
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';

Pointer<Uint8> toCString(Pointer<Void> Function(int) malloc, String s) {
  final bytes = utf8.encode(s);
  final ptr = malloc(bytes.length + 1).cast<Uint8>();
  for (var i = 0; i < bytes.length; i++) {
    ptr[i] = bytes[i];
  }
  ptr[bytes.length] = 0;
  return ptr;
}

Future<void> main(List<String> args) async {
  final lib = DynamicLibrary.process();
  final malloc = lib.lookupFunction<Pointer<Void> Function(IntPtr), Pointer<Void> Function(int)>('malloc');
  final free = lib.lookupFunction<Void Function(Pointer<Void>), void Function(Pointer<Void>)>('free');
  final fopen = lib.lookupFunction<Pointer<Void> Function(Pointer<Uint8>, Pointer<Uint8>),
      Pointer<Void> Function(Pointer<Uint8>, Pointer<Uint8>)>('fopen');
  final fileno = lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fileno');
  final flock = lib.lookupFunction<Int32 Function(Int32, Int32), int Function(int, int)>('flock');
  final fclose = lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fclose');

  final pathPtr = toCString(malloc, args[0]);
  final modePtr = toCString(malloc, 'a+');
  final stream = fopen(pathPtr, modePtr);
  free(pathPtr.cast());
  free(modePtr.cast());
  if (stream == nullptr) exit(2);
  final fd = fileno(stream);
  if (flock(fd, 2) != 0) exit(3);
  await File(args[1]).create();
  await Future<void>.delayed(const Duration(milliseconds: 250));
  flock(fd, 8);
  fclose(stream);
}
''');
    var flutterRoot = File(Platform.resolvedExecutable).parent;
    while (flutterRoot.path != flutterRoot.parent.path &&
        !File('${flutterRoot.path}/bin/cache/dart-sdk/bin/dart').existsSync()) {
      flutterRoot = flutterRoot.parent;
    }
    final dart = File('${flutterRoot.path}/bin/cache/dart-sdk/bin/dart');
    final holder = await Process.start(dart.path, [
      helper.path,
      lockFile.path,
      readyFile.path,
    ]);
    addTearDown(() async => await holder.exitCode);
    while (!readyFile.existsSync()) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    var entered = false;
    final contender = withNativeBatchFileLocks([audio], () async {
      entered = true;
    });
    await Future<void>.delayed(const Duration(milliseconds: 30));
    expect(entered, isFalse);
    await contender;
    expect(await holder.exitCode, 0);
    expect(entered, isTrue);
    expect(File('${audio.path}.lock').existsSync(), isTrue);
  });
}

class _InspectingRandomAccessFile implements RandomAccessFile {
  _InspectingRandomAccessFile(this._delegate, {required this.onWrite});

  final RandomAccessFile _delegate;
  final void Function() onWrite;

  @override
  void writeFromSync(List<int> buffer, [int start = 0, int? end]) {
    onWrite();
    _delegate.writeFromSync(buffer, start, end);
  }

  @override
  void flushSync() => _delegate.flushSync();

  @override
  void closeSync() => _delegate.closeSync();

  @override
  String get path => _delegate.path;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
