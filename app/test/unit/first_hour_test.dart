import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/experiments/first_hour.dart';

void main() {
  final assigned = DateTime.utc(2026, 12, 29, 12);
  DateTime at(int minutes) => assigned.add(Duration(minutes: minutes));

  FirstHourArm? arm(
          {String uid = 'a',
          bool enabled = true,
          bool iphone = true,
          bool complete = true,
          bool free = true,
          DeviceType? connected = DeviceType.omi,
          int? paired = -1}) =>
      FirstHour.assignment(
          uid: uid,
          enabled: enabled,
          isIPhone: iphone,
          firstPairedAt: paired == null ? null : at(paired),
          now: assigned,
          onboardingComplete: complete,
          connectedDevice: connected,
          homeUnobstructed: free);

  test('wait for unobstructed Home with the paired Omi, within a day of pairing', () {
    expect(arm(), isNotNull);
    expect([
      arm(enabled: false),
      arm(uid: ''),
      arm(iphone: false),
      arm(complete: false),
      arm(free: false),
      arm(connected: null),
      arm(connected: DeviceType.appleWatch),
      arm(paired: null),
      arm(paired: 1),
      arm(paired: -1440)
    ], everyElement(isNull));
    expect(arm(paired: -1439), isNotNull);
  });

  test('stable account assignment with approximately one in ten on usual Home', () {
    final arms = List.generate(10000, (i) => arm(uid: 'owner-$i'));
    expect(arms.where((value) => value == FirstHourArm.usualHome).length, inInclusiveRange(900, 1100));
    expect(arm(uid: 'owner-37', paired: -100), arms[37]);
    expect(arms, isNot(contains(null)));
  });

  FirstHourSpan span(int from, int to,
          {CaptureSource source = CaptureSource.pendant, DeviceType? device = DeviceType.omi, bool sample = false}) =>
      (start: at(from), end: at(to), source: source, device: device, sample: sample);

  test('no progress before Start or after Not now', () {
    for (final start in [null, at(-1), at(60), at(1440)]) {
      expect(
          FirstHour.progress(assignedAt: assigned, startedAt: start, now: at(60), spans: [span(0, 60)]), Duration.zero);
    }
  });

  test('pauses for gaps and counts overlapping live and sync spans once in either order', () {
    final spans = [span(20, 45), span(0, 10), span(20, 45), span(30, 50), span(22, 24), span(60, 55)];
    for (final rows in [spans, spans.reversed]) {
      expect(FirstHour.progress(assignedAt: assigned, startedAt: at(5), now: at(65), spans: rows),
          const Duration(minutes: 35));
    }
  });

  test('exclude samples, phone, other devices and future audio', () {
    expect(
        FirstHour.progress(assignedAt: assigned, startedAt: assigned, now: at(30), spans: [
          span(0, 20, sample: true),
          span(0, 20, source: CaptureSource.phone),
          span(0, 20, device: DeviceType.bee),
          span(0, 20, device: null),
          span(20, 45)
        ]),
        const Duration(minutes: 10));
  });

  test('uses the assignment deadline even after a late Start and caps the goal', () {
    expect(FirstHour.progress(assignedAt: assigned, startedAt: at(1430), now: at(1600), spans: [span(1400, 1500)]),
        const Duration(minutes: 10));
    expect(FirstHour.progress(assignedAt: assigned, startedAt: assigned, now: at(90), spans: [span(0, 90)]),
        const Duration(hours: 1));
  });

  test('return uses original speech session start in [24h, 48h), even after delayed sync', () {
    bool returns(int minute,
            {CaptureSource source = CaptureSource.pendant, DeviceType? device = DeviceType.omi, bool speech = true}) =>
        FirstHour.countsAsReturn(
            assignedAt: assigned, sessionStartedAt: at(minute), source: source, device: device, hasSpeech: speech);
    expect(returns(1439), isFalse);
    expect(returns(1440), isTrue);
    expect(returns(2879), isTrue);
    expect(returns(2880), isFalse);
    expect(returns(1500, source: CaptureSource.phone), isFalse);
    expect(returns(1500, device: DeviceType.limitless), isFalse);
    expect(returns(1500, speech: false), isFalse);
  });
}
