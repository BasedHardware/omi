import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';

import 'capture_stall_fakes.dart';

class _ThrowingDetector extends CaptureStallDetector {
  @override
  Future<Map<CaptureStallKind, CaptureStallReading>> evaluate(
    CaptureStallObservation observation,
    CaptureStallTreatment treatment,
  ) =>
      throw StateError('detector failed');
}

void main() {
  late DateTime now;
  late MemoryCaptureStallStore store;
  late CaptureStallTreatment treatment;
  late int transferRetries;
  CaptureStallDetector? stallDetector;

  CaptureStallDetector detector() =>
      CaptureStallDetector(now: () => now, store: store, recordEnabled: () => true, identityEpoch: () => 1);

  CaptureWedgeMonitor makeMonitor({CaptureStallDetector? withDetector, bool withRetry = true}) {
    stallDetector = withDetector ?? detector();
    final monitor = CaptureWedgeMonitor(
      now: () => now,
      featureGate: () async => true,
      track: (event, properties) {},
      bleRetry: (_) async {},
      transferRetry: withRetry ? () async => transferRetries++ : null,
      appBuild: () => '987',
      platform: () => 'ios',
      stallDetector: stallDetector,
      stallTreatment: () async => treatment,
    );
    addTearDown(monitor.dispose);
    return monitor;
  }

  final queued = phoneQueued([stallRow('a')]);

  /// Brings a monitor from a fresh clock to a declared phone-queue stall.
  Future<void> declarePhoneStall(CaptureWedgeMonitor monitor) async {
    await monitor.observeCaptureStall(queued);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(queued);
  }

  setUp(() {
    now = DateTime(2026, 9, 25, 12);
    store = MemoryCaptureStallStore();
    treatment = liveCaptureStall;
    transferRetries = 0;
  });

  test('the live variant exposes a declared phone-queue stall', () async {
    final monitor = makeMonitor();
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall, isNull);
    await declarePhoneStall(monitor);
    final stall = monitor.captureStall!;
    expect(stall.kind, CaptureStallKind.phone);
    expect(stall.since, now);
    expect(stall.pendingSeconds, 12 * 60);
    expect(monitor.hasCaptureAttention, isTrue);
    expect(monitor.hasUnseenCaptureAttention.value, isTrue);
    monitor.markCaptureAttentionSeen();
    expect(monitor.hasUnseenCaptureAttention.value, isFalse);
    expect(monitor.hasCaptureAttention, isTrue);
  });

  test('listeners hear only a new declaration or a changed minute count', () async {
    final monitor = makeMonitor();
    var changes = 0;
    monitor.captureStallListenable.addListener(() => changes++);
    await declarePhoneStall(monitor);
    expect(changes, 1);
    await monitor.observeCaptureStall(queued);
    await monitor.observeCaptureStall(phoneQueued([stallRow('a')], pendingSeconds: 12 * 60 + 30));
    expect(changes, 1);
    now = now.add(const Duration(minutes: 5));
    await monitor.observeCaptureStall(phoneQueued([stallRow('a')], pendingSeconds: 17 * 60));
    expect(changes, 2);
    expect(monitor.captureStall!.pendingSeconds, 17 * 60);
    expect(monitor.captureStall!.since.isBefore(now), isTrue);
  });

  test('audio stuck on the device leads the phone queue', () async {
    final monitor = makeMonitor();
    final both = bothStalled([stallRow('a')], 35);
    await monitor.observeCaptureStall(both);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(both);
    expect(monitor.captureStall!.kind, CaptureStallKind.device);
    // The device drains; the phone queue is still stuck.
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall!.kind, CaptureStallKind.phone);
  });

  test('the shadow variant detects without a row', () async {
    treatment = shadowCaptureStall;
    final monitor = makeMonitor();
    await declarePhoneStall(monitor);
    expect(monitor.captureStall, isNull);
    expect(monitor.hasCaptureAttention, isFalse);
    await stallDetector!.settle();
    expect(stallDayFields(store, now, epoch: 1)?['capture_stall_variant'], 'shadow');
    expect(stallDayFields(store, now, epoch: 1)?['capture_stall_fired'], isTrue);
  });

  test('the off variant returns to today\'s behaviour and drops the clock once', () async {
    final monitor = makeMonitor();
    await declarePhoneStall(monitor);
    expect(monitor.captureStall, isNotNull);

    treatment = offCaptureStall;
    await monitor.observeCaptureStall(queued);
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall, isNull);
    expect(monitor.hasCaptureAttention, isFalse);

    // Back on: the queue owes the full floor again.
    treatment = liveCaptureStall;
    now = now.add(const Duration(minutes: 1));
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall, isNull);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall!.kind, CaptureStallKind.phone);
  });

  test('a disconnected device ends its row now and a returning one owes the floor', () async {
    final monitor = makeMonitor();
    await monitor.observeCaptureStall(deviceHolding(35));
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(deviceHolding(35));
    expect(monitor.captureStall!.kind, CaptureStallKind.device);

    await monitor.onCaptureDeviceConnectionChanged(connected: false);
    expect(monitor.captureStall, isNull);
    await monitor.onCaptureDeviceConnectionChanged(connected: true);
    expect(monitor.captureStall, isNull);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.onCaptureDeviceConnectionChanged(connected: true);
    expect(monitor.captureStall!.kind, CaptureStallKind.device);
  });

  test('a connection change before any observation changes nothing', () async {
    final monitor = makeMonitor();
    await monitor.onCaptureDeviceConnectionChanged(connected: false);
    await monitor.onCaptureDeviceConnectionChanged(connected: true);
    expect(monitor.captureStall, isNull);
    expect(store.values, isEmpty);
  });

  test('Retry runs the monitor\'s transfer retry', () async {
    final monitor = makeMonitor();
    await monitor.observeCaptureStall(deviceHolding(35));
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(deviceHolding(35));
    expect(monitor.captureStall!.kind, CaptureStallKind.device);
    monitor.retryCaptureStall();
    expect(transferRetries, 1);

    final withoutRetry = makeMonitor(withRetry: false);
    await withoutRetry.observeCaptureStall(deviceHolding(35));
    now = now.add(CaptureStallDetector.stallFloor);
    await withoutRetry.observeCaptureStall(deviceHolding(35));
    withoutRetry.retryCaptureStall();
    expect(transferRetries, 1);
  });

  test('Home showing the row marks the day record', () async {
    final monitor = makeMonitor();
    await declarePhoneStall(monitor);
    await stallDetector!.settle();
    expect(stallDayFields(store, now, epoch: 1)?['capture_stall_shown'], isFalse);
    await monitor.markCaptureStallShown();
    expect(stallDayFields(store, now, epoch: 1)?['capture_stall_shown'], isTrue);
  });

  test('a completed upload restarts the clock through the monitor', () async {
    final monitor = makeMonitor();
    await monitor.observeCaptureStall(queued);
    now = now.add(const Duration(hours: 5));
    monitor.onUploadCompleted();
    await monitor.observeCaptureStall(queued);
    now = now.add(const Duration(hours: 5, minutes: 59, seconds: 59));
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall, isNull);
    now = now.add(const Duration(seconds: 1));
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall!.kind, CaptureStallKind.phone);
  });

  test('reset clears the row and the detector state', () async {
    final monitor = makeMonitor();
    await declarePhoneStall(monitor);
    monitor.reset();
    expect(monitor.captureStall, isNull);
    expect(monitor.hasCaptureAttention, isFalse);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall, isNull);
    now = now.add(CaptureStallDetector.stallFloor);
    await monitor.observeCaptureStall(queued);
    expect(monitor.captureStall!.kind, CaptureStallKind.phone);
  });

  test('a failing flag read or detector never breaks the caller', () async {
    final throwing = makeMonitor(withDetector: _ThrowingDetector());
    await expectLater(throwing.observeCaptureStall(queued), completes);
    expect(throwing.captureStall, isNull);

    final broken = CaptureWedgeMonitor(
      now: () => now,
      featureGate: () async => true,
      track: (event, properties) {},
      bleRetry: (_) async {},
      appBuild: () => '987',
      platform: () => 'ios',
      stallDetector: detector(),
      stallTreatment: () async => throw StateError('flag store failed'),
    );
    addTearDown(broken.dispose);
    await expectLater(broken.observeCaptureStall(queued), completes);
    expect(broken.captureStall, isNull);
  });

  test('without a detector the observation is not evaluated', () async {
    final monitor = CaptureWedgeMonitor(
      now: () => now,
      featureGate: () async => true,
      track: (event, properties) {},
      bleRetry: (_) async {},
      appBuild: () => '987',
      platform: () => 'ios',
    );
    addTearDown(monitor.dispose);
    await monitor.observeCaptureStall(queued);
    await monitor.onCaptureDeviceConnectionChanged(connected: false);
    await monitor.markCaptureStallShown();
    expect(monitor.captureStall, isNull);
  });
}
