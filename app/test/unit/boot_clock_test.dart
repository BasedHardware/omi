import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/boot_clock.dart';

void main() {
  test('the clock since the phone started runs in real time and never stands for the date', () async {
    final before = sinceBoot()!;
    final watch = Stopwatch()..start();
    await Future<void>.delayed(const Duration(milliseconds: 50));
    final after = sinceBoot()!;
    expect(after - before, greaterThanOrEqualTo(const Duration(milliseconds: 45)));
    expect(after - before, lessThanOrEqualTo(watch.elapsed + const Duration(seconds: 1)));
    expect(after, lessThan(const Duration(days: 365 * 10)), reason: 'not the time since 1970');
    if (Platform.isLinux) {
      final uptime = double.parse(File('/proc/uptime').readAsStringSync().split(' ').first);
      expect(sinceBoot()!.inSeconds, closeTo(uptime, 2));
    }
  });
}
