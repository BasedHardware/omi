import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/telemetry/resource_release_sample.dart';

void main() {
  test('release samples require both endpoints, cap frequency and retain only numeric work and mode', () {
    final sampler = ResourceReleaseSampler();
    const row = <String, Object>{'start_ms': 0, 'end_ms': 900000, 'mode': 'upload', 'cpu_ms': 120, 'path': 'private'};
    Map<String, Object>? emit(int tick, String? build, String journal) =>
        sampler.observe(tick: tick, admittedBuild: build, journal: journal, interval: row);
    expect(emit(0, null, 'off'), isNull);
    expect(emit(900000, '100', 'off'), isNull);
    final first = emit(1800000, '100', 'on')!;
    expect(first, {
      'trigger': 'background',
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
}
