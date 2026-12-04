import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/utils/analytics/capture_stall_day_record.dart';

import 'capture_stall_fakes.dart';

void main() {
  late DateTime now;
  late MemoryCaptureStallStore store;
  late int epoch;
  late bool recording;

  CaptureStallDetector makeDetector() => CaptureStallDetector(
        now: () => now,
        store: store,
        recordEnabled: () => recording,
        identityEpoch: () => epoch,
      );

  Map<String, Object>? fieldsFor(DateTime day) => stallDayFields(store, day, epoch: epoch);

  final start = DateTime(2026, 12, 1, 9);
  final floor = start.add(CaptureStallDetector.stallFloor);

  setUp(() {
    now = start;
    store = MemoryCaptureStallStore();
    epoch = 1;
    recording = true;
  });

  group('phone queue', () {
    test('fires after six hours with no forward progress', () async {
      final detector = makeDetector();
      // The first evaluation of a process only re-baselines.
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor.subtract(const Duration(minutes: 1));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor;
      final firing = await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      expect(firing.keys, [CaptureStallKind.phone]);
      expect(firing[CaptureStallKind.phone]!.since, floor);
      expect(firing[CaptureStallKind.phone]!.pendingSeconds, 12 * 60);
    });

    test('a WAL status change restarts the clock', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      expect(await detector.evaluate(phoneQueued([stallRow('a', status: 'uploading')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10, minutes: 59));
      expect(await detector.evaluate(phoneQueued([stallRow('a', status: 'uploading')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 11));
      final firing = await detector.evaluate(phoneQueued([stallRow('a', status: 'uploading')]), liveCaptureStall);
      expect(firing[CaptureStallKind.phone]!.since, now);
    });

    test('a retry-count change restarts the clock', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = start.add(const Duration(hours: 3));
      expect(await detector.evaluate(phoneQueued([stallRow('a', retryCount: 1)]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 8, minutes: 59));
      expect(await detector.evaluate(phoneQueued([stallRow('a', retryCount: 1)]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 9));
      expect((await detector.evaluate(phoneQueued([stallRow('a', retryCount: 1)]), liveCaptureStall)).keys,
          [CaptureStallKind.phone]);
    });

    test('a completed upload is progress for whichever row', () async {
      final detector = makeDetector();
      final queued = phoneQueued([stallRow('a'), stallRow('b')]);
      await detector.evaluate(queued, liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      detector.noteUploadCompleted();
      expect(await detector.evaluate(queued, liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10, minutes: 59));
      expect(await detector.evaluate(queued, liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 11));
      expect((await detector.evaluate(queued, liveCaptureStall)).keys, [CaptureStallKind.phone]);
    });

    test('needs ten minutes of kept audio', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')], pendingSeconds: 9 * 60), liveCaptureStall);
      now = start.add(const Duration(hours: 7));
      expect(await detector.evaluate(phoneQueued([stallRow('a')], pendingSeconds: 9 * 60), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 8));
      expect(
        (await detector.evaluate(phoneQueued([stallRow('a')], pendingSeconds: 10 * 60), liveCaptureStall)).keys,
        [CaptureStallKind.phone],
      );
    });

    test('is unobserved without a network path and owes the floor once it returns', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      expect(await detector.evaluate(phoneQueued([stallRow('a')], network: false), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 15, minutes: 59));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 16));
      expect((await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall)).keys, [CaptureStallKind.phone]);
    });

    test('a tracked row leaving and an empty queue restart the clock', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a'), stallRow('b')]), liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10));
      expect(await detector.evaluate(phoneQueued([]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10, minutes: 30));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 16, minutes: 29));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 16, minutes: 30));
      expect((await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall)).keys, [CaptureStallKind.phone]);
    });
  });

  group('capture device', () {
    test('fires with thirty minutes on the device after six hours without a drain', () async {
      final detector = makeDetector();
      final holding = deviceHolding(20);
      await detector.evaluate(holding, liveCaptureStall);
      now = start.add(const Duration(hours: 7));
      expect(await detector.evaluate(holding, liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 8));
      final firing = await detector.evaluate(deviceHolding(30), liveCaptureStall);
      expect(firing.keys, [CaptureStallKind.device]);
      expect(firing[CaptureStallKind.device]!.pendingSeconds, 30 * 60);
    });

    test('audio on a disconnected device is not a stall', () async {
      final detector = makeDetector();
      await detector.evaluate(deviceHolding(35), liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      expect(await detector.evaluate(deviceHolding(35, connected: false), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 7));
      expect(await detector.evaluate(deviceHolding(35), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 12, minutes: 59));
      expect(await detector.evaluate(deviceHolding(35), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 13));
      expect((await detector.evaluate(deviceHolding(35), liveCaptureStall)).keys, [CaptureStallKind.device]);
    });

    test('a drain is progress, on either axis', () async {
      final detector = makeDetector();
      await detector.evaluate(deviceHolding(35), liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      expect(await detector.evaluate(deviceDrainedTo(30), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10, minutes: 59));
      expect(await detector.evaluate(deviceDrainedTo(30), liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 11));
      expect((await detector.evaluate(deviceDrainedTo(30), liveCaptureStall)).keys, [CaptureStallKind.device]);
    });

    test('a drain that reaches further is progress even when nothing left the device', () async {
      final detector = makeDetector();
      final drained = deviceDrainedTo(35, storageOffset: 4096);
      await detector.evaluate(deviceHolding(35), liveCaptureStall);
      now = start.add(const Duration(hours: 5));
      expect(await detector.evaluate(drained, liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 10, minutes: 59));
      expect(await detector.evaluate(drained, liveCaptureStall), isEmpty);
      now = start.add(const Duration(hours: 11));
      expect((await detector.evaluate(drained, liveCaptureStall)).keys, [CaptureStallKind.device]);
    });
  });

  group('declarations', () {
    test('both conditions can fire and keep one declaration time', () async {
      final detector = makeDetector();
      final stalled = bothStalled([stallRow('a')], 35);
      await detector.evaluate(stalled, liveCaptureStall);
      now = floor;
      final first = await detector.evaluate(stalled, liveCaptureStall);
      expect(first.keys, unorderedEquals(CaptureStallKind.values));
      now = floor.add(const Duration(hours: 1));
      final again = await detector.evaluate(stalled, liveCaptureStall);
      expect(again[CaptureStallKind.phone]!.since, floor);
      expect(again[CaptureStallKind.device]!.since, floor);
    });

    test('a cleared queue ends the declaration and the next stall is a new one', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      final first = await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor.add(const Duration(hours: 1));
      expect(await detector.evaluate(phoneQueued([]), liveCaptureStall), isEmpty);
      now = floor.add(const Duration(hours: 2));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor.add(const Duration(hours: 8));
      final second = await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      expect(second[CaptureStallKind.phone]!.since, now);
      expect(second[CaptureStallKind.phone]!.since, isNot(first[CaptureStallKind.phone]!.since));
    });

    test('shadow detects and records exactly like live, under its own name', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), shadowCaptureStall);
      now = floor;
      expect(
          (await detector.evaluate(phoneQueued([stallRow('a')]), shadowCaptureStall)).keys, [CaptureStallKind.phone]);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_variant'], 'shadow');
      expect(fieldsFor(start)?['capture_stall_fired'], isTrue);
    });

    test('a restart keeps the progress clock and an open declaration', () async {
      final first = makeDetector();
      await first.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await first.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await first.settle();

      final resumed = makeDetector();
      expect(await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor.add(const Duration(minutes: 1));
      expect((await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall))[CaptureStallKind.phone]!.since,
          floor);
    });

    test('a restart keeps the age of a queue that has been still all along', () async {
      final first = makeDetector();
      await first.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await first.settle();
      final resumed = makeDetector();
      now = floor.add(const Duration(hours: 3));
      expect(await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor.add(const Duration(hours: 3, minutes: 1));
      expect(
        (await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall)).keys,
        [CaptureStallKind.phone],
      );
    });
  });

  group('day record', () {
    test('separates fired from shown and carries the variant', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.noteShown();
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.settle();
      expect(fieldsFor(start), {
        'capture_stall_variant': 'live',
        'capture_stall_fired': true,
        'capture_stall_shown': false,
        'capture_stall_kind': 'phone',
      });
      await detector.noteShown();
      expect(fieldsFor(start)?['capture_stall_shown'], isTrue);
    });

    test('never reads as shown outside the live variant', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), shadowCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), shadowCaptureStall);
      await detector.noteShown();
      final shadow = fieldsFor(start)!;
      expect(shadow['capture_stall_variant'], 'shadow');
      expect(shadow['capture_stall_fired'], isTrue);
      expect(shadow['capture_stall_shown'], isFalse);

      // The day carries the last variant that evaluated it.
      now = floor.add(const Duration(minutes: 1));
      await detector.evaluate(phoneQueued([stallRow('a')]), defaultCaptureStall);
      await detector.noteShown();
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_variant'], 'unresolved');
      expect(fieldsFor(start)?['capture_stall_shown'], isFalse);
    });

    test('a stall still holding a day later is recorded as not cleared', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor.add(const Duration(hours: 24, minutes: 1));
      final firing = await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      expect(firing[CaptureStallKind.phone]!.since, floor);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_cleared_24h'], isFalse);
      expect(fieldsFor(now)?['capture_stall_cleared_24h'], isFalse);
    });

    test('a stall that clears within a day is recorded as cleared', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 2, 9);
      expect(await detector.evaluate(phoneQueued([]), liveCaptureStall), isEmpty);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_cleared_24h'], isTrue);
      expect(fieldsFor(now), {
        'capture_stall_variant': 'live',
        'capture_stall_fired': false,
        'capture_stall_shown': false,
        'capture_stall_kind': 'none',
      });
    });

    test('a stall that clears only after a day counts as not cleared within a day', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 2, 16);
      await detector.evaluate(phoneQueued([]), liveCaptureStall);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_cleared_24h'], isFalse);
    });

    test('a later stall never answers for how an earlier one ended', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 1, 18);
      await detector.evaluate(phoneQueued([]), liveCaptureStall);
      now = DateTime(2026, 12, 1, 19);
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 2, 1);
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 3, 1, 0, 1);
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.settle();
      expect(fieldsFor(DateTime(2026, 12, 1))?['capture_stall_cleared_24h'], isTrue);
      expect(fieldsFor(DateTime(2026, 12, 2))?['capture_stall_cleared_24h'], isFalse);
      expect(fieldsFor(DateTime(2026, 12, 3))?['capture_stall_cleared_24h'], isFalse);
    });

    test('after a restart a resumed stall still does not answer for the day before', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 1, 18);
      await detector.evaluate(phoneQueued([]), liveCaptureStall);
      now = DateTime(2026, 12, 1, 19);
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = DateTime(2026, 12, 2, 1);
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.settle();

      final resumed = makeDetector();
      now = DateTime(2026, 12, 3, 1, 0, 1);
      expect(await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = DateTime(2026, 12, 3, 1, 0, 2);
      final firing = await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      expect(firing[CaptureStallKind.phone]!.since, DateTime(2026, 12, 2, 1));
      await resumed.settle();
      expect(fieldsFor(DateTime(2026, 12, 1))?['capture_stall_cleared_24h'], isTrue);
      expect(fieldsFor(DateTime(2026, 12, 2))?['capture_stall_cleared_24h'], isFalse);
      expect(fieldsFor(DateTime(2026, 12, 3))?['capture_stall_cleared_24h'], isFalse);
    });

    test('the record for today survives a restart', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.noteShown();

      final resumed = makeDetector();
      now = floor.add(const Duration(hours: 1));
      await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor.add(const Duration(hours: 1, minutes: 1));
      await resumed.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await resumed.settle();
      expect(fieldsFor(start)?['capture_stall_shown'], isTrue);
      expect(fieldsFor(start)?['capture_stall_kind'], 'phone');
    });

    test('a day recorded under another identity is not read', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.settle();
      final raw = store.values[CaptureStallDayRecord.dayKey(start)];
      expect(CaptureStallDayRecord.fieldsFrom(raw, identityEpoch: epoch), isNotNull);
      expect(CaptureStallDayRecord.fieldsFrom(raw, identityEpoch: epoch + 1), isNull);
    });

    test('a retired identity drops its clock, declarations and records', () async {
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      await detector.settle();

      epoch = 2;
      now = floor.add(const Duration(hours: 1));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor.add(const Duration(hours: 6, minutes: 59));
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      expect(fieldsFor(start), isNull);
      now = floor.add(const Duration(hours: 7));
      final firing = await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      expect(firing[CaptureStallKind.phone]!.since, now);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_fired'], isTrue);
    });

    test('with device-health recording off nothing is recorded', () async {
      recording = false;
      final detector = makeDetector();
      await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      now = floor;
      expect((await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall)).keys, [CaptureStallKind.phone]);
      await detector.settle();
      expect(store.values.keys, [CaptureStallDetector.stateKey]);
    });

    test('day records older than the catch-up window are pruned', () async {
      store.values['capture_stall_day_2026-11-22'] = '{}';
      store.values['capture_stall_day_2026-11-23'] = '{}';
      await makeDetector().evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
      expect(store.values, isNot(contains('capture_stall_day_2026-11-22')));
      expect(store.values, contains('capture_stall_day_2026-11-23'));
    });
  });

  group('unreadable state', () {
    test('never declares by itself', () async {
      store.values[CaptureStallDetector.stateKey] = '{not json';
      store.values[CaptureStallDayRecord.dayKey(start)] = '[]';
      final detector = makeDetector();
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor;
      expect((await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall)).keys, [CaptureStallKind.phone]);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_fired'], isTrue);
    });

    test('of the wrong shape starts every clock now', () async {
      store.values[CaptureStallDetector.stateKey] = jsonEncode({
        CaptureStallDayRecord.epochKey: epoch,
        'phone': 5,
        'device': 'x',
        'declared': [],
      });
      store.values[CaptureStallDayRecord.dayKey(start)] = jsonEncode({
        CaptureStallDayRecord.epochKey: epoch,
        'variant': 'live',
        'kinds': 5,
      });
      final detector = makeDetector();
      now = floor;
      expect(await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall), isEmpty);
      now = floor.add(CaptureStallDetector.stallFloor);
      expect((await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall)).keys, [CaptureStallKind.phone]);
      await detector.settle();
      expect(fieldsFor(start)?['capture_stall_kind'], 'phone');
    });
  });

  test('concurrent evaluations run one at a time, in call order', () async {
    final detector = makeDetector();
    await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
    now = floor;
    final queued = phoneQueued([stallRow('a')]);
    final results = await Future.wait([
      detector.evaluate(queued, liveCaptureStall),
      detector.evaluate(phoneQueued([stallRow('a')], network: false), liveCaptureStall),
      detector.evaluate(queued, liveCaptureStall),
    ]);
    expect(results[0].keys, [CaptureStallKind.phone]);
    expect(results[1], isEmpty);
    expect(results[2], isEmpty);
    now = floor.add(CaptureStallDetector.stallFloor);
    expect((await detector.evaluate(queued, liveCaptureStall)).keys, [CaptureStallKind.phone]);
  });

  testWidgets('an evaluation started from a real zone does not wait on one left in the test zone', (tester) async {
    final detector = makeDetector();
    // Runs in the test's fake zone. The next one runs in a real zone once that
    // zone has gone idle, as a sync coordinator wake does inside a widget test;
    // a microtask it queued in the fake zone would never run there.
    await detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall);
    now = floor;
    final firing = await tester.runAsync(() async {
      await Future<void>.delayed(Duration.zero);
      return detector.evaluate(phoneQueued([stallRow('a')]), liveCaptureStall).timeout(const Duration(seconds: 5));
    });
    expect(firing?.keys, [CaptureStallKind.phone]);
  });
}
