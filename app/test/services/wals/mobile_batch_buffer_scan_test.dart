import 'dart:io';

import 'package:flutter/foundation.dart';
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

    await buffer.initialize();
    final workersBefore = offUiIsolateWorkerCompletions;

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
    expect(offUiIsolateWorkerCompletions, workersBefore + 1, reason: 'the first scan runs on a worker (SCA-9445)');

    for (var i = 0; i < 4; i++) {
      clock = clock.add(const Duration(minutes: 1));
      lane.authorize(true);
      await lane.pendingInitialization;
    }
    expect(offUiIsolateWorkerCompletions, workersBefore + 1,
        reason: 'repeated reauthorization retries below budget must not enumerate Documents');
  });

  test('30 locked minutes near budget never rescan Documents after writes', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin')
      ..writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 2,
      maxBytes: 100,
      rescanMinInterval: const Duration(minutes: 2),
      now: () => clock,
      publish: (_) async {},
    );
    addTearDown(buffer.close);
    await buffer.initialize();

    final workersBefore = offUiIsolateWorkerCompletions;
    for (var i = 0; i < 4; i++) {
      clock = clock.add(const Duration(minutes: 3));
      await buffer.initialize(background: true);
    }
    expect(
      offUiIsolateWorkerCompletions,
      workersBefore,
      reason: 'external actors only delete: unchanged counts need no Documents enumeration',
    );

    // Even updated counts are conservative. Replay both 5 and 10 minute wakes.
    expect(buffer.append([1, 2, 3], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    buffer.seal();
    await buffer.pending;
    final before = MobileBatchBuffer.usageScansForTesting;
    for (var minute = 5; minute <= 30; minute += 5) {
      clock = clock.add(const Duration(minutes: 5));
      await buffer.initialize(background: true);
      if (minute % 10 == 0) await buffer.initialize(background: true);
    }
    expect(MobileBatchBuffer.usageScansForTesting, before);
    expect(offUiIsolateWorkerCompletions, workersBefore);

    // Foreground keeps the proactive rescan that recovers external deletions off the UI isolate.
    retained.deleteSync();
    clock = clock.add(const Duration(minutes: 3));
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workersBefore + 1);
  });

  test('SCA-7309: an external deletion with no background rescan is still recovered at the budget refusal', () async {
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
    await buffer.initialize();
    retained.deleteSync();
    clock = clock.add(const Duration(minutes: 3));
    final workersBefore = offUiIsolateWorkerCompletions;
    await buffer.initialize(background: true);
    expect(offUiIsolateWorkerCompletions, workersBefore);
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: 'the refusal starts a worker re-scan instead of reading Documents inline (SCA-9445)');
    await buffer.rescanIdle;
    expect(offUiIsolateWorkerCompletions, workersBefore + 1);
    expect(
      buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock),
      isTrue,
      reason: 'the next frame sees the re-scanned counts',
    );
  });

  test('SCA-7309: a locked lane re-authorizing near budget does not enumerate Documents', () async {
    ListenClientState.instance.resetForTest(foreground: false);
    File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin').writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 1,
      maxBytes: 100,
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
    lane.authorize(true);
    await lane.pendingInitialization;

    final workersBefore = offUiIsolateWorkerCompletions;
    for (var i = 0; i < 4; i++) {
      clock = clock.add(const Duration(minutes: 3));
      lane.authorize(true);
      await lane.pendingInitialization;
    }
    expect(offUiIsolateWorkerCompletions, workersBefore);
  });

  for (final warm in [false, true]) {
    test('iOS BLE bounces over 30 locked minutes never load ONNX or scan Documents (warm=$warm)', () async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      final state = ListenClientState.instance;
      addTearDown(() {
        debugDefaultTargetPlatformOverride = null;
        state.resetForTest();
      });
      var loads = 0;
      final lane = MobileStandardBatch(
        buffer: MobileBatchBuffer(directory: directory, publish: (_) async {}),
        loadVad: () async {
          loads++;
          return _NoopVad();
        },
        freeDiskBytes: () async => 1 << 40,
        visibility: state,
        ownerUid: () => 'owner',
        now: () => clock,
      );
      addTearDown(lane.close);
      state.addListener(lane.visibilityChanged);
      addTearDown(() => state.removeListener(lane.visibilityChanged));
      if (warm) {
        lane.authorize(true);
        await lane.pendingInitialization;
        expect(lane.eligible, isTrue);
      }
      state.resetForTest(foreground: false);
      final before = MobileBatchBuffer.usageScansForTesting;
      for (var minute = 1; minute <= 30; minute++) {
        clock = clock.add(const Duration(minutes: 1));
        if (minute == 2 || minute == 19) {
          lane.authorize(false);
          expect(lane.eligible, isFalse);
        }
        lane.authorize(true);
        await lane.pendingInitialization;
        expect(lane.route([1], codec: BleAudioCodec.opus, realtimeConsumer: false), warm);
        await lane.pendingInference;
      }
      expect(loads, warm ? 1 : 0);
      expect(MobileBatchBuffer.usageScansForTesting, before);
      state.resetForTest();
      await lane.pendingInitialization;
      expect(lane.eligible, isTrue);
      expect(loads, 1);
    });
  }

  test('an expired locked grant cannot cold-start VAD on unlock', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final state = ListenClientState.instance;
    state.resetForTest(foreground: false);
    addTearDown(() {
      debugDefaultTargetPlatformOverride = null;
      state.resetForTest();
    });
    var loads = 0;
    final lane = MobileStandardBatch(
      buffer: MobileBatchBuffer(directory: directory, publish: (_) async {}),
      loadVad: () async {
        loads++;
        return _NoopVad();
      },
      freeDiskBytes: () async => 1 << 40,
      visibility: state,
      ownerUid: () => 'owner',
      now: () => clock,
    );
    addTearDown(lane.close);
    lane.authorize(true);
    clock = clock.add(const Duration(minutes: 2));
    state.resetForTest();
    lane.visibilityChanged();
    await lane.pendingInitialization;
    expect(lane.eligible, isFalse);
    expect(loads, 0);
  });

  test('failed optional VAD keeps journal custody through a locked bounce and retries once on resume', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    final state = ListenClientState.instance;
    addTearDown(() {
      debugDefaultTargetPlatformOverride = null;
      state.resetForTest();
    });
    var loads = 0;
    final lane = MobileStandardBatch(
      buffer: MobileBatchBuffer(directory: directory, publish: (_) async {}),
      loadVad: () async {
        if (++loads == 1) throw StateError('model unavailable');
        return _NoopVad();
      },
      freeDiskBytes: () async => 1 << 40,
      visibility: state,
      ownerUid: () => 'owner',
      now: () => clock,
    );
    addTearDown(lane.close);
    state.addListener(lane.visibilityChanged);
    addTearDown(() => state.removeListener(lane.visibilityChanged));
    lane.authorize(true);
    await lane.pendingInitialization;
    await pumpEventQueue();
    state.capturePageOpened();
    state.resetForTest(foreground: false);
    lane.authorize(false);
    lane.authorize(true);
    expect(lane.route([1], codec: BleAudioCodec.opus, realtimeConsumer: false), isTrue);
    expect(loads, 1);
    state.resetForTest();
    await pumpEventQueue();
    expect(loads, 2);
    expect(lane.eligible, isTrue);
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

    await buffer.initialize();
    final workersBefore = offUiIsolateWorkerCompletions;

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

    await buffer.initialize();
    final workersBefore = offUiIsolateWorkerCompletions;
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

  test('budget refusal recovers after throttled initialize and external deletion with zero writes', () async {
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

    // Cold-start scan sees 1 file (at capacity); first worker rescan completes at t=0.
    await buffer.initialize();
    await buffer.initialize();

    // Retry inside rescanMinInterval is throttled and returns without scanning.
    clock = clock.add(const Duration(seconds: 30));
    await buffer.initialize();

    // External uploader deletes the file with zero writes since the last scan and no further initialize().
    retained.deleteSync();

    // Inside rescanMinInterval, refusal remains bounded without running inline directory scans.
    clock = clock.add(const Duration(seconds: 30));
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: 'inline refusal scan stays bounded inside rescanMinInterval');

    // Once rescanMinInterval elapses, a refusal starts one worker re-scan and recovers without initialize().
    clock = clock.add(const Duration(seconds: 60));
    expect(buffer.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: 'never an inline Documents scan on the frame path (SCA-9445)');
    await buffer.rescanIdle;
    expect(buffer.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: 'bounded interval refusal refresh prevents permanent at-budget lockup');
  });

  test('budget refusal after writes is bounded to once per rescanMinInterval and recovers when elapsed', () async {
    final published = <Wal>[];
    final buffer = MobileBatchBuffer(
      directory: directory,
      maxFiles: 2,
      maxBytes: 1024,
      rescanMinInterval: const Duration(minutes: 2),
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

    // Delete the files externally WITHOUT calling initialize().
    for (final wal in published) {
      File('${directory.path}/${wal.filePath}').deleteSync();
    }
    // Within rescanMinInterval of cold start, refusal does not spam synchronous UI-isolate scans.
    clock = clock.add(const Duration(seconds: 60));
    expect(buffer.append([4], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);

    // Once rescanMinInterval elapses, a single worker re-scan recovers freed space.
    clock = clock.add(const Duration(seconds: 60));
    expect(buffer.append([5], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);
    await buffer.rescanIdle;
    expect(buffer.append([5], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: 'the refusal re-scan recovers capacity freed by external deletion once interval elapses');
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

    // Budget of 10 files and 17 bytes: 10 retained audio bytes plus the 2-byte journal leave room for one 5-byte frame, not two.
    final byteCapped = MobileBatchBuffer(
      directory: directory,
      maxFiles: 10,
      maxBytes: 17,
      publish: (_) async {},
    );
    addTearDown(byteCapped.close);
    await byteCapped.initialize();
    expect(byteCapped.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue,
        reason: '10 audio + 2 journal + 5 new = 17 <= maxBytes');
    expect(byteCapped.append([2], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
        reason: '17 + 5 = 22 > maxBytes');
  });

  // SCA-9445 (M7 trace): the budget counted every batch file in Documents, so a heavy user's synced copies,
  // kept by their local-audio retention, held the buffer at budget for good. Every frame was refused, and
  // a refused frame re-read Documents on the UI isolate every 2 min.
  group('the budget bounds unacknowledged batch audio only (SCA-9445)', () {
    void seedPublished(int count) {
      for (var i = 0; i < count; i++) {
        File('${directory.path}/audio_omimobilebatch${i}_opus_16000_1_fs320_$i.bin')
            .writeAsBytesSync(List.filled(64, i));
      }
    }

    test('synced copies kept on the phone never hold the buffer at budget', () async {
      seedPublished(5);
      final buffer = MobileBatchBuffer(
        directory: directory,
        maxFiles: 2,
        maxBytes: 128,
        now: () => clock,
        pendingPublishedUsage: () => (files: 0, bytes: 0), // the index: all five are synced
        publish: (_) async {},
      );
      addTearDown(buffer.close);
      await buffer.initialize();
      expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    });

    // Astra pre-release review of #28889, finding 7: the budget's cache check reused no timestamp.
    test('admitting frames reads no clock beyond the timestamp each append carries', () async {
      var clockReads = 0;
      final buffer = MobileBatchBuffer(
        directory: directory,
        now: () {
          clockReads++;
          return clock;
        },
        pendingPublishedUsage: () => (files: 0, bytes: 0),
        publish: (_) async {},
      );
      addTearDown(buffer.close);
      await buffer.initialize(now: clock);
      buffer.append([0], uid: 'u', codec: BleAudioCodec.opus, now: clock);
      final before = clockReads;
      for (var i = 1; i <= 40; i++) {
        expect(buffer.append([i], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
      }
      expect(clockReads - before, 0);
    });

    test('published audio the server has not acknowledged still counts', () async {
      seedPublished(5);
      final buffer = MobileBatchBuffer(
        directory: directory,
        maxFiles: 2,
        now: () => clock,
        pendingPublishedUsage: () => (files: 2, bytes: 128),
        publish: (_) async {},
      );
      addTearDown(buffer.close);
      await buffer.initialize();
      expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);
    });

    test('with no index answer, every published batch file counts, as before', () async {
      seedPublished(5);
      for (final reader in <({int files, int bytes})? Function()?>[null, () => null]) {
        final buffer = MobileBatchBuffer(
          directory: directory,
          maxFiles: 2,
          now: () => clock,
          pendingPublishedUsage: reader,
          publish: (_) async {},
        );
        await buffer.initialize();
        expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);
        await buffer.close();
      }
    });

    // iPhone checkup 2026-12-22: a phone whose refused uploads filled the budget enumerated Documents (1.8 s of CPU)
    // every two minutes all night, while the index already said no scan could free anything.
    test('ten hours at a budget the index alone fills never enumerate Documents, and acceptance reopens it', () async {
      var pending = (files: 3, bytes: 4096);
      var reads = 0;
      final buffer = MobileBatchBuffer(
        directory: directory,
        maxBytes: 4096,
        now: () => clock,
        pendingPublishedUsage: () {
          reads++;
          return pending;
        },
        publish: (_) async {},
      );
      addTearDown(buffer.close);
      await buffer.initialize();
      final scans = MobileBatchBuffer.usageScansForTesting;
      reads = 0;
      for (var second = 0; second < 36000; second++) {
        clock = clock.add(const Duration(seconds: 1));
        for (var frame = 0; frame < 3; frame++) {
          expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse);
        }
      }
      expect(MobileBatchBuffer.usageScansForTesting - scans, 0, reason: 'was one per two minutes: 300');
      expect(reads, lessThanOrEqualTo(3601), reason: 'one index read per ten seconds, never one per frame');

      pending = (files: 2, bytes: 1024);
      clock = clock.add(const Duration(seconds: 10));
      expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue);
    });

    test('unpublished audio at budget rescans ever less often while nothing changes, and still recovers', () async {
      final torn = File('${directory.path}/audio_omimobilebatch_torn.bin.torn')..writeAsBytesSync(List.filled(4096, 1));
      final buffer = MobileBatchBuffer(
        directory: directory,
        maxBytes: 4096,
        now: () => clock,
        pendingPublishedUsage: () => (files: 0, bytes: 0),
        publish: (_) async {},
      );
      addTearDown(buffer.close);
      await buffer.initialize();
      final scans = MobileBatchBuffer.usageScansForTesting;
      Future<bool> refusedFor(Duration span) async {
        for (var minute = 0; minute < span.inMinutes; minute++) {
          clock = clock.add(const Duration(minutes: 1));
          if (buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: clock)) return false;
          await buffer.rescanIdle;
        }
        return true;
      }

      expect(await refusedFor(const Duration(minutes: 2)), isTrue);
      expect(MobileBatchBuffer.usageScansForTesting - scans, 1, reason: 'the first look is as soon as before');
      expect(await refusedFor(const Duration(hours: 10)), isTrue);
      expect(MobileBatchBuffer.usageScansForTesting - scans, lessThanOrEqualTo(25), reason: 'was 300');

      torn.deleteSync();
      expect(await refusedFor(const Duration(minutes: 32)), isFalse, reason: 'a later look sees the deletion');
    });

    test("a file this buffer publishes moves to the index's count", () async {
      var acknowledged = true;
      final published = <Wal>[];
      final buffer = MobileBatchBuffer(
        directory: directory,
        maxFiles: 2,
        now: () => clock,
        pendingPublishedUsage: () =>
            acknowledged ? (files: 0, bytes: 0) : (files: published.length, bytes: published.length * 8),
        publish: (wal) async => published.add(wal),
      );
      addTearDown(buffer.close);
      await buffer.initialize();
      for (var i = 0; i < 4; i++) {
        expect(buffer.append([i], uid: 'u', codec: BleAudioCodec.opus, now: clock), isTrue, reason: 'file $i');
        buffer.seal();
        await buffer.pending;
      }
      expect(published, hasLength(4), reason: 'acknowledged files free their slots');
      acknowledged = false;
      clock = clock.add(const Duration(seconds: 11)); // past the index read's 10 s cache
      expect(buffer.append([9], uid: 'u', codec: BleAudioCodec.opus, now: clock), isFalse,
          reason: 'four unacknowledged files exceed the two-file budget');
    });
  });
}
