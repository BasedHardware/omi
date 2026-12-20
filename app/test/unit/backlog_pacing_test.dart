import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/wals/backlog_pacing.dart';

Map<String, Object?> _snapshot({bool charging = false, String? thermal = 'serious', bool saver = false}) => {
      'battery_charging': charging,
      'battery_level': 40,
      if (thermal != null) 'thermal_state': thermal,
      'os_battery_saver': saver,
    };

class _Harness {
  _Harness() {
    pacing = BacklogPacing(
      readBattery: () async {
        reads++;
        final error = readError;
        if (error != null) throw error;
        return snapshot;
      },
      clock: () => now,
    );
  }

  DateTime now = DateTime.utc(2026, 12, 6, 12);
  Map<String, Object?>? snapshot = _snapshot();
  Object? readError;
  int reads = 0;
  late final BacklogPacing pacing;

  Future<bool> background({bool retentionRisk = false}) =>
      pacing.shouldPace(foreground: false, retentionRisk: retentionRisk);

  void advance(Duration d) => now = now.add(d);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('thermal labels', () {
    test('iOS and Android labels map to one coarse scale', () {
      expect(phoneThermalLevel('nominal'), PhoneThermalLevel.nominal);
      expect(phoneThermalLevel('none'), PhoneThermalLevel.nominal);
      expect(phoneThermalLevel('fair'), PhoneThermalLevel.fair);
      expect(phoneThermalLevel('light'), PhoneThermalLevel.fair);
      expect(phoneThermalLevel('moderate'), PhoneThermalLevel.fair);
      for (final label in ['serious', 'critical', 'severe', 'emergency', 'shutdown']) {
        expect(phoneThermalLevel(label), PhoneThermalLevel.serious, reason: label);
      }
      expect(phoneThermalLevel(null), isNull);
      expect(phoneThermalLevel('bogus'), isNull);
    });
  });

  group('when pacing applies', () {
    test('serious thermal pressure, unplugged, in the background paces', () async {
      final h = _Harness();
      expect(await h.background(), isTrue);
      expect(h.pacing.active, isTrue);
    });

    test('critical / Android severe pace too', () async {
      for (final label in ['critical', 'severe']) {
        final h = _Harness()..snapshot = _snapshot(thermal: label);
        expect(await h.background(), isTrue, reason: label);
      }
    });

    test('fair thermal pressure paces only with the OS battery saver on', () async {
      final h = _Harness()..snapshot = _snapshot(thermal: 'fair');
      expect(await h.background(), isFalse);
      final saver = _Harness()..snapshot = _snapshot(thermal: 'fair', saver: true);
      expect(await saver.background(), isTrue);
    });

    test('nominal never paces, even with the battery saver on', () async {
      final h = _Harness()..snapshot = _snapshot(thermal: 'nominal', saver: true);
      expect(await h.background(), isFalse);
    });

    test('charging never paces', () async {
      final h = _Harness()..snapshot = _snapshot(charging: true, thermal: 'critical', saver: true);
      expect(await h.background(), isFalse);
    });

    test('the foreground never paces and reads nothing', () async {
      final h = _Harness();
      expect(await h.pacing.shouldPace(foreground: true, retentionRisk: false), isFalse);
      expect(h.reads, 0);
    });

    test('a storage retention risk never paces and reads nothing', () async {
      final h = _Harness();
      expect(await h.background(retentionRisk: true), isFalse);
      expect(h.reads, 0);
    });

    test('an unknown thermal state, a missing snapshot or a failed read never paces', () async {
      final noThermal = _Harness()..snapshot = _snapshot(thermal: null, saver: true);
      expect(await noThermal.background(), isFalse);
      final missing = _Harness()..snapshot = null;
      expect(await missing.background(), isFalse);
      final failing = _Harness()..readError = PlatformException(code: 'battery_unavailable');
      expect(await failing.background(), isFalse);
    });
  });

  group('ending pacing', () {
    test('ends at once on foreground, charging, cooling or retention risk', () async {
      final h = _Harness();
      expect(await h.background(), isTrue);
      expect(await h.pacing.shouldPace(foreground: true, retentionRisk: false), isFalse);
      expect(h.pacing.active, isFalse);

      expect(await h.background(), isTrue);
      expect(await h.background(retentionRisk: true), isFalse);

      expect(await h.background(), isTrue);
      h
        ..snapshot = _snapshot(charging: true)
        ..advance(BacklogPacing.readInterval);
      expect(await h.background(), isFalse);

      h
        ..snapshot = _snapshot()
        ..advance(BacklogPacing.readInterval);
      expect(await h.background(), isTrue);
      h
        ..snapshot = _snapshot(thermal: 'fair')
        ..advance(BacklogPacing.readInterval);
      expect(await h.background(), isFalse, reason: 'fair without battery saver');
    });

    test('ends after two hours of continuous deferral and stays off until the pressure clears', () async {
      final h = _Harness();
      expect(await h.background(), isTrue);
      h.advance(BacklogPacing.maxDeferral - const Duration(minutes: 1));
      expect(await h.background(), isTrue);
      h.advance(const Duration(minutes: 1));
      expect(await h.background(), isFalse, reason: 'two hours deferred');
      h.advance(const Duration(minutes: 30));
      expect(await h.background(), isFalse, reason: 'still the same continuous stretch');

      // The pressure clears once: a later stretch may pace again for up to two hours.
      h
        ..snapshot = _snapshot(thermal: 'nominal')
        ..advance(BacklogPacing.readInterval);
      expect(await h.background(), isFalse);
      h
        ..snapshot = _snapshot()
        ..advance(BacklogPacing.readInterval);
      expect(await h.background(), isTrue);
    });

    test('foreground return resets the two-hour stretch', () async {
      final h = _Harness();
      expect(await h.background(), isTrue);
      h.advance(const Duration(minutes: 110));
      h.pacing.end();
      h.advance(const Duration(minutes: 20));
      expect(await h.background(), isTrue, reason: 'a new stretch began after the foreground');
    });
  });

  group('snapshot reads', () {
    test('the native snapshot is read at most once per 60 s', () async {
      final h = _Harness();
      await h.background();
      h.advance(const Duration(seconds: 30));
      await h.background();
      await h.background();
      expect(h.reads, 1);
      h.advance(const Duration(seconds: 30));
      await h.background();
      expect(h.reads, 2);
    });

    test('a cached reading keeps pacing until the next read sees the change', () async {
      final h = _Harness();
      expect(await h.background(), isTrue);
      h
        ..snapshot = _snapshot(charging: true)
        ..advance(const Duration(seconds: 10));
      expect(await h.background(), isTrue, reason: 'within the read interval');
      h.advance(BacklogPacing.readInterval);
      expect(await h.background(), isFalse);
    });

    test('concurrent callers share one read', () async {
      final h = _Harness();
      final results = await Future.wait([h.background(), h.background(), h.background()]);
      expect(results, [true, true, true]);
      expect(h.reads, 1);
    });

    test('the production reader treats a missing plugin as no snapshot', () async {
      final pacing = BacklogPacing();
      expect(await pacing.shouldPace(foreground: false, retentionRisk: false), isFalse);
    });
  });
}
