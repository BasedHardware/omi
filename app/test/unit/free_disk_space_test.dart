// How long one free-space answer may stand in for the next volume query.
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/utils/free_disk_space.dart';

const _mib = 1024 * 1024;

void main() {
  test('nothing is kept where the ledger acts', () {
    expect(FreeDiskSpace.floor, LocalAudioRetention.lowDiskFloorBytes);
    expect(lowPhoneStorageWarningBytes, lessThan(FreeDiskSpace.floor));
    expect(minFreeDiskReserveBytes, lessThan(FreeDiskSpace.floor));
  });

  test('ten locked hours of ten-second probes ask a roomy volume once per five minutes', () async {
    var now = DateTime.utc(2026, 12, 22);
    final space = FreeDiskSpace(query: (_) async => 200 * 1024 * _mib, now: () => now);
    for (var i = 0; i < 3600; i++) {
      expect(await space.bytes('/docs'), 200 * 1024 * _mib);
      now = now.add(const Duration(seconds: 10));
    }
    expect(space.queries, 120, reason: 'was 3,600');
  });

  test('an answer is kept no longer than the space above the next floor could last', () async {
    var now = DateTime.utc(2026, 12, 22);
    var free = 0;
    Future<int> queriesOver(int bytes, Duration span) async {
      free = bytes;
      final space = FreeDiskSpace(query: (_) async => free, now: () => now);
      for (var s = 0; s <= span.inSeconds; s++) {
        await space.bytes('/docs');
        now = now.add(const Duration(seconds: 1));
      }
      return space.queries;
    }

    const minute = Duration(seconds: 59);
    const floor = FreeDiskSpace.floor;
    expect(await queriesOver(floor, minute), 60, reason: 'at the floor every caller asks');
    expect(await queriesOver(floor + 31 * _mib, minute), 60);
    expect(await queriesOver(floor + 320 * _mib, minute), 6, reason: '320 MiB lasts ten seconds');
    for (final low in [floor - 1, 1536 * _mib, 1024 * _mib, 100 * _mib]) {
      expect(await queriesOver(low, minute), 60, reason: 'cleanup may run at $low bytes');
    }
  });

  test('two sweeps in one second reclaim one shortage, not two', () async {
    final now = DateTime.utc(2026, 12, 22);
    var free = 1536 * _mib, reclaimed = 0;
    final space = FreeDiskSpace(query: (_) async => free, now: () => now);
    for (var sweep = 0; sweep < 2; sweep++) {
      if ((await space.bytes('/docs'))! >= LocalAudioRetention.lowDiskFloorBytes) continue;
      free += 1024 * _mib;
      reclaimed++;
    }
    expect(reclaimed, 1);
  });

  test('an unknown answer, a failed query, a fresh read and a clock moved back all ask again', () async {
    var now = DateTime.utc(2026, 12, 22);
    int? free;
    Object? error;
    final space = FreeDiskSpace(
        query: (_) async {
          if (error != null) throw error;
          return free;
        },
        now: () => now);
    expect(await space.bytes('/docs'), isNull);
    error = StateError('volume');
    await expectLater(space.bytes('/docs'), throwsStateError);
    error = null;
    free = 200 * 1024 * _mib;
    expect(await space.bytes('/docs'), free);
    expect(space.queries, 3);
    free = 100 * 1024 * _mib;
    expect(await space.bytes('/docs', fresh: true), free);
    expect(space.queries, 4);
    now = now.subtract(const Duration(hours: 1));
    expect(await space.bytes('/docs'), free);
    expect(space.queries, 5);
  });

  test('concurrent callers of one path share a query', () async {
    final answer = Completer<int?>();
    final space = FreeDiskSpace(query: (_) => answer.future);
    final asked = [space.bytes('/docs'), space.bytes('/docs', fresh: true), space.bytes('/docs')];
    answer.complete(7);
    expect(await Future.wait(asked), [7, 7, 7]);
    expect(space.queries, 1);
  });
}
