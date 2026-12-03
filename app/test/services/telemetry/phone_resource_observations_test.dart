import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/telemetry/phone_resource_observations.dart';

void main() {
  PhoneResourcePoint point(int ms, int cpu, int charge, {bool plugged = false, int? ticks}) =>
      PhoneResourcePoint(ms, ticks ?? ms, cpu, 100, charge, plugged, false, [ms, ms, ms, ms]);

  test('weights counters by observed time, applies a separate unplugged denominator', () {
    final rows = <Map<String, Object>>[];
    const quarter = 900000;
    for (var i = 0; i < 5; i++) {
      rows.add(point(i * quarter, i * 1000, 90 - i)
          .intervalTo(point((i + 1) * quarter, (i + 1) * 1000, 89 - i, plugged: i == 4), 'phone_live')!);
    }
    final summary = summarizePhoneResources(rows);
    expect(summary['phone_endpoint_drop_pp_per_hour'], 4);
    expect(summary['phone_cpu_seconds_per_hour'], 4);
    expect(summary['phone_observed_seconds'], 4500);
    expect(summarizePhoneResources(rows.sublist(3)), isNot(contains('phone_endpoint_drop_pp_per_hour')));
    expect(rows.last, isNot(contains('unplugged_endpoint_drop_pp')));
  });

  test('unequal intervals weight CPU and traffic by elapsed time', () {
    const mib = 1 << 20;
    final a = PhoneResourcePoint(0, 0, 0, 2 * mib, null, null, null, [0, 0, 0, 0]);
    final b = PhoneResourcePoint(600000, 600000, 2000, 3 * mib, null, null, null, [mib, 3 * mib, 0, mib]);
    final c = PhoneResourcePoint(1800000, 1800000, 3000, mib, null, null, null, [4 * mib, 5 * mib, 0, 2 * mib]);
    final summary = summarizePhoneResources([a.intervalTo(b, 'upload')!, b.intervalTo(c, 'upload')!]);
    expect(summary['phone_observed_seconds'], 1800);
    expect(summary['phone_cpu_seconds_per_hour'], 6);
    expect(summary['phone_peak_rss_mib'], 3);
    expect(summary['phone_wal_mib_per_hour'], 8);
    expect(summary['phone_upload_attempt_mib_per_hour'], 10);
    expect(summary['phone_socket_mib_per_hour'], 4);
    final reset = PhoneResourcePoint(1800001, 1800001, 3010, mib, null, null, null, [0, 0, 0, 0]);
    expect(c.intervalTo(reset, 'upload'), isNull);
  });

  test('suspension, clock jumps and invalid process baselines cannot manufacture coverage', () {
    final start = point(100, 5, 91);
    expect(start.intervalTo(point(1200101, 6, 90), 'upload'), isNull);
    expect(start.intervalTo(point(10000, 6, 90, ticks: 200), 'upload'), isNull);
    expect(start.intervalTo(point(90, 6, 90), 'upload'), isNull);
    expect(start.intervalTo(point(200, 0, 92), 'upload'), isNot(contains('cpu_ms')));
    expect(start.intervalTo(point(200, 0, 92), 'upload'), isNot(contains('unplugged_endpoint_drop_pp')));
    expect(summarizePhoneResources([]), isEmpty);
  });
}
