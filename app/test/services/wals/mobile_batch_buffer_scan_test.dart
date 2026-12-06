import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/off_ui_isolate.dart';

class _NoopVad implements MobileBatchVad {
  @override
  Future<double> probability(List<int> opus) async => 0;

  @override
  Future<void> close() async {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;
  late DateTime clock;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('mobile_batch_buffer_scan_');
    clock = DateTime.utc(2026, 12, 6, 6, 0, 0);
    ListenClientState.instance.resetForTest();
  });

  tearDown(() async {
    if (await directory.exists()) {
      await directory.delete(recursive: true);
    }
  });

  test('below-budget initialize calls skip redundant worker rescans', () async {
    // Seed Documents with non-batch WALs plus a small number of retained batch files
    // well below the 50% watermark.
    for (var i = 0; i < 20; i++) {
      File('${directory.path}/audio_omi_opus_16000_1_fs160_$i.bin').writeAsBytesSync(List.filled(64, i));
    }
    File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin').writeAsBytesSync(List.filled(10, 1));

    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 10,
      maxBytes: 1024,
      now: () => clock,
      publish: (_) async {},
    );
    addTearDown(buffer.close);

    final workersBefore = offUiIsolateWorkerCompletions;
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore, reason: 'cold start scans inline');

    // Repeated re-initializations well below 50% of maxFiles/maxBytes must not
    // spawn background workers.
    for (var i = 0; i < 5; i++) {
      clock = clock.add(const Duration(minutes: 5));
      await buffer.initialize();
    }
    expect(offUiIsolateWorkerCompletions, workersBefore,
        reason: 'incremental upper-bound accounting avoids full directory rescans below watermark');

    // Writes increment usage and stay well below budget; still no worker rescans.
    expect(buffer.append([1, 2, 3], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    await buffer.pending;
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore);
  });

  test('MobileStandardBatch reauthorization retries below budget do not trigger worker rescans', () async {
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 10,
      maxBytes: 1024,
      now: () => clock,
      publish: (_) async {},
    );
    final lane = MobileStandardBatch(
      buffer: buffer,
      loadVad: () async => _NoopVad(),
      freeDiskBytes: () async => 0, // Keeps _ready=false so every authorize() retries _initialize().
      visibility: ListenClientState.instance,
      ownerUid: () => 'u',
      now: () => clock,
    );
    addTearDown(lane.close);

    final workersBefore = offUiIsolateWorkerCompletions;
    lane.authorize(true);
    await lane.pendingInitialization;
    expect(offUiIsolateWorkerCompletions, workersBefore);

    for (var i = 0; i < 4; i++) {
      clock = clock.add(const Duration(minutes: 1));
      lane.authorize(true);
      await lane.pendingInitialization;
    }
    expect(offUiIsolateWorkerCompletions, workersBefore,
        reason: 'repeated reauthorization retries below budget must not enumerate Documents');
  });

  test('near-budget rescans are throttled by rescanMinInterval and resume once elapsed', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin')
      ..writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 1,
      maxBytes: 100,
      rescanMinInterval: const Duration(minutes: 2),
      now: () => clock,
      publish: (_) async {},
    );
    addTearDown(buffer.close);

    final workersBefore = offUiIsolateWorkerCompletions;
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore);

    // First rescan at capacity runs immediately on a worker.
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore + 1);

    // Subsequent calls within rescanMinInterval are throttled (no new worker scan).
    clock = clock.add(const Duration(seconds: 30));
    await buffer.initialize();
    clock = clock.add(const Duration(seconds: 89));
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore + 1,
        reason: 'repeated near-budget initialize calls inside rescanMinInterval skip rescanning');

    // Once the interval elapses, a fresh worker rescan picks up external deletions.
    retained.deleteSync();
    clock = clock.add(const Duration(seconds: 1));
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore + 2);
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
  });

  test('backwards clock jump never leaves rescan throttle stuck', () async {
    File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin').writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 1,
      rescanMinInterval: const Duration(minutes: 5),
      now: () => clock,
      publish: (_) async {},
    );
    addTearDown(buffer.close);

    final workersBefore = offUiIsolateWorkerCompletions;
    await buffer.initialize();
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore + 1);

    // Clock jumps backwards by an hour: elapsed is negative, so throttle does not lock out rescans.
    clock = clock.subtract(const Duration(hours: 1));
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore + 2);
  });

  test('burst of concurrent near-budget initialize calls coalesces to at most two worker runs', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin')
      ..writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 1,
      now: () => clock,
      publish: (_) async {},
    );
    addTearDown(buffer.close);
    await buffer.initialize();

    final workersBefore = offUiIsolateWorkerCompletions;
    final calls = <Future<void>>[buffer.initialize()];
    retained.deleteSync();
    for (var i = 0; i < 6; i++) {
      calls.add(buffer.initialize());
    }
    await Future.wait(calls);

    expect(offUiIsolateWorkerCompletions - workersBefore, lessThanOrEqualTo(2),
        reason: 'overlapping burst coalesces instead of spawning one worker per call');
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: 'coalesced trailing scan observes the deletion');
  });

  test('recordDeleted decrements files and bytes incrementally, clamps at zero, and ignores non-batch files', () async {
    final published = <Wal>[];
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 1,
      maxBytes: 10,
      now: () => clock,
      publish: (wal) async => published.add(wal),
    );
    addTearDown(buffer.close);
    await buffer.initialize();

    // Write one 5-byte frame (4-byte length header + 1-byte payload) -> fills maxFiles=1.
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    await buffer.pending;
    final wal = published.single;
    expect(buffer.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: 'file still on disk fills the 1-file budget');

    // Non-batch files and journals must not alter batch usage accounting.
    buffer.recordDeleted(filePath: '${directory.path}/audio_omi_opus_16000_1_fs160_100.bin', bytes: 100);
    buffer.recordDeleted(filePath: '${directory.path}/${wal.filePath}.batch-journal', bytes: 100);
    expect(buffer.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);

    // Deleting the actual batch file and calling recordDeleted frees capacity without any rescan.
    File('${directory.path}/${wal.filePath}').deleteSync();
    final workersBefore = offUiIsolateWorkerCompletions;
    buffer.recordDeleted(filePath: '${directory.path}/${wal.filePath}', bytes: wal.storageTotalBytes);
    // Extra deletion clamps cleanly at zero.
    buffer.recordDeleted(filePath: 'audio_omimobilebatch_extra.bin.torn', bytes: 999);
    expect(buffer.append([3], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: 'incremental deletion frees capacity immediately without scanning');
    expect(offUiIsolateWorkerCompletions, workersBefore);
  });

  test('recordDeleted invalidates an in-flight rescan so a stale listing cannot restore freed capacity', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin')
      ..writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 1,
      maxBytes: 10,
      now: () => clock,
      publish: (_) async {},
    );
    addTearDown(buffer.close);
    await buffer.initialize();
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);

    final rescan = buffer.initialize();
    retained.deleteSync();
    buffer.recordDeleted(filePath: retained.path, bytes: 10);
    await rescan;

    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: 'usage version bump from recordDeleted drops any stale worker listing');
  });

  test('budget refusal recovers inline after writes when external uploader deletes files without rescan', () async {
    final published = <Wal>[];
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 2,
      maxBytes: 1024,
      now: () => clock,
      publish: (wal) async => published.add(wal),
    );
    addTearDown(buffer.close);
    await buffer.initialize();

    // Fill maxFiles=2 without any initialize() rescan in between.
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    expect(buffer.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    await buffer.pending;

    // While files remain on disk, budget limit is strictly enforced.
    expect(buffer.append([3], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);

    // Now write nothing, delete externally (simulating uploader removing files after a skipped rescan):
    // Next append after a write that hits capacity refreshes inline once and recovers.
    for (final wal in published) {
      File('${directory.path}/${wal.filePath}').deleteSync();
    }
    // Trigger recovery via initialize() (which is at capacity, so it runs on a worker).
    await buffer.initialize();
    expect(buffer.append([4], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    expect(buffer.append([5], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    await buffer.pending;

    // Delete the newly written files externally WITHOUT calling initialize() or recordDeleted():
    // _writesSinceLastScan allows a single inline refresh on refusal to recover freed space.
    for (final wal in published.skip(2)) {
      File('${directory.path}/${wal.filePath}').deleteSync();
    }
    expect(buffer.append([6], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: 'inline refusal refresh recovers capacity freed by external deletion');
  });

  test('cold-start scan counts only retained batch .bin and .bin.torn files', () async {
    // Counted: 1 batch .bin (6 bytes) + 1 batch .bin.torn (4 bytes) = 2 files, 10 bytes.
    File('${directory.path}/audio_omimobilebatch111_opus_16000_1_fs320_1.bin').writeAsBytesSync(List.filled(6, 1));
    File('${directory.path}/audio_omimobilebatch222_opus_16000_1_fs320_2.bin.torn').writeAsBytesSync(List.filled(4, 2));
    // Ignored: journals, non-batch WALs, malformed .torn without .bin, subdirectories.
    File('${directory.path}/audio_omimobilebatch111_opus_16000_1_fs320_1.bin.batch-journal').writeAsStringSync('{}');
    File('${directory.path}/audio_omimobilebatch_only.torn').writeAsBytesSync(List.filled(100, 3));
    File('${directory.path}/audio_omi_opus_16000_1_fs160_3.bin').writeAsBytesSync(List.filled(100, 4));
    File('${directory.path}/audio_phone_pcm16_16000_1_4.bin').writeAsBytesSync(List.filled(100, 5));
    Directory('${directory.path}/audio_omimobilebatch_dir.bin').createSync();

    // Budget of 2 files and 15 bytes: 2 retained files fill maxFiles=2.
    final fileCapped = MobileBatchBuffer(
      directory: directory,
      maxFiles: 2,
      maxBytes: 100,
      publish: (_) async {},
    );
    addTearDown(fileCapped.close);
    await fileCapped.initialize();
    expect(fileCapped.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: 'exactly 2 retained batch files fill maxFiles=2');

    // Budget of 10 files and 15 bytes: 10 retained bytes leave room for one 5-byte frame, not two.
    final byteCapped = MobileBatchBuffer(
      directory: directory,
      maxFiles: 10,
      maxBytes: 15,
      publish: (_) async {},
    );
    addTearDown(byteCapped.close);
    await byteCapped.initialize();
    expect(byteCapped.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: '10 existing + 5 new = 15 <= maxBytes');
    expect(byteCapped.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: '15 + 5 = 20 > maxBytes');
  });
}
