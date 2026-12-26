import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/wals/watch_live_coverage.dart';
import 'package:omi/utils/off_ui_isolate.dart';

void main() {
  test('a long coverage file is encoded off the UI isolate', () async {
    final dir = await Directory.systemTemp.createTemp('watch_live_coverage');
    addTearDown(() => dir.delete(recursive: true));
    final now = DateTime.utc(2026, 12, 26);
    final start = now.millisecondsSinceEpoch / 1000 - 100000;
    final coverage = WatchLiveCoverage(() async => dir, now: () => now);
    final done = offUiIsolateWorkerCompletions;
    offUiIsolateFallbacks = 0;

    await coverage.recordMany([for (var i = 0; i < 600; i++) ('owner', start + i * 100, start + i * 100 + 50, true)]);

    expect(await File('${dir.path}/watch_live_coverage.json').length(), greaterThan(16 * 1024));
    expect(offUiIsolateFallbacks, 0);
    expect(offUiIsolateWorkerCompletions, done + 1);
  });
}
