import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/telemetry/resource_release_sample.dart';

void main() {
  test('release samples require both endpoints, cap frequency and retain only numeric work and mode', () {
    final sampler = ResourceReleaseSampler();
    const row = <String, Object>{
      'start_ms': 0,
      'end_ms': 900000,
      'mode': 'upload',
      'cpu_ms': 120,
      'app_state': 'resumed',
      'path': 'private'
    };
    Map<String, Object>? emit(int tick, String? build, String journal) =>
        sampler.observe(tick: tick, admittedBuild: build, journal: journal, interval: row);
    expect(emit(0, null, 'off'), isNull);
    expect(emit(900000, '100', 'off'), isNull);
    final first = emit(1800000, '100', 'on')!;
    expect(first, {
      'trigger': 'system',
      'interval_app_state': 'resumed',
      'observation_build': '100',
      'wal_journal_setting': 'mixed',
      'observed_ms': 900000,
      'mode': 'upload',
      'cpu_ms': 120,
    });
    expect(emit(2700000, '100', 'on'), isNull);
    expect(emit(5400000, '101', 'on'), isNull);
    expect(emit(6300000, '101', 'on')?['observation_build'], '101');
    expect(emit(10000000, null, 'off'), isNull);
    expect(emit(10900000, '101', 'off'), isNull);
  });
  test('retiring endpoints on identity or consent change preserves the process-wide hourly limit', () {
    final sampler = ResourceReleaseSampler();
    const minute = Duration.millisecondsPerMinute;
    const row = <String, Object>{'start_ms': 0, 'end_ms': minute, 'mode': 'upload'};
    Map<String, Object>? observe(int tick) =>
        sampler.observe(interval: row, tick: tick, admittedBuild: '100', journal: 'on');
    expect(observe(0), isNull);
    expect(observe(minute), isNotNull);
    sampler.clearEndpoints();
    expect(observe(2 * minute), isNull);
    expect(observe(3 * minute), isNull);
    expect(observe(61 * minute), isNotNull);
  });

  test('fresh enrollment and unchanged local consent and identity are required at send time', () async {
    final sent = <Map<String, Object>>[];
    const sample = <String, Object>{'cpu_ms': 12};
    var eligible = true;
    final refresh = Completer<bool>();
    final pending = ResourceReleaseSampler.publish(
      sample,
      refresh: () => refresh.future,
      stillEligible: () => eligible,
      send: sent.add,
    );
    eligible = false;
    refresh.complete(true);
    await pending;
    eligible = true;
    await ResourceReleaseSampler.publish(sample,
        refresh: () async => false, stillEligible: () => eligible, send: sent.add);
    expect(sent, isEmpty);
    await ResourceReleaseSampler.publish(sample,
        refresh: () async => true, stillEligible: () => eligible, send: sent.add);
    expect(sent, [sample]);
  });
}
