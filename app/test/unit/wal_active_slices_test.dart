// The incremental ledger slices must hold exactly the rows a full pass over the ledger would pick.
import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_active_slices.dart';
import 'package:omi/services/wals/wal_index_inventory.dart';

Wal _wal(int i, Random random) => Wal(
      timerStart: 1790000000 + i * 10,
      codec: BleAudioCodec.opus,
      seconds: 10,
      totalFrames: 1 + random.nextInt(500),
      status: WalStatus.values[random.nextInt(WalStatus.values.length)],
      storage: random.nextBool() ? WalStorage.disk : WalStorage.mem,
      device: random.nextBool() ? 'omi-1' : 'omi-2',
      storageTotalBytes: random.nextInt(4096),
      filePath: random.nextBool() ? 'audio_omimobilebatch_$i.bin' : 'audio_omi_$i.bin',
    );

void _expectParity(WalActiveSlices slices, WalTrackedList active, String reason) {
  slices.sync(active);
  final full = WalActiveSlices(WalIndexInventory())..sync(WalIndexInventory().track(active.toList()));
  for (final (name, got, want) in [
    ('mem', slices.mem, full.mem),
    ('commitDisk', slices.commitDisk, full.commitDisk),
    ('transcriptReleased', slices.transcriptReleased, full.transcriptReleased),
    ('autoUpload', slices.autoUpload, full.autoUpload),
    ('clockRetry', slices.clockRetry, full.clockRetry),
  ]) {
    expect(got.length, want.length, reason: '$name $reason');
    expect(got.containsAll(want), isTrue, reason: '$name $reason');
  }
  expect(slices.unacknowledgedBatch, full.unacknowledgedBatch, reason: reason);
  for (final device in ['omi-1', 'omi-2']) {
    expect(slices.memFrames(device), full.memFrames(device), reason: '$device $reason');
  }
}

void main() {
  test('2,000 random ledger edits keep every slice equal to a full pass', () {
    final random = Random(20261222);
    final inventory = WalIndexInventory();
    final slices = WalActiveSlices(inventory);
    var next = 40;
    var active = inventory.track([for (var i = 0; i < 40; i++) _wal(i, random)]);
    final retired = inventory.track([]);
    for (var step = 0; step < 2000; step++) {
      final wal = active.isEmpty ? null : active[random.nextInt(active.length)];
      switch (random.nextInt(14)) {
        case 0:
          active.add(_wal(next++, random));
        case 1:
          active.insert(random.nextInt(active.length + 1), _wal(next++, random));
        case 2 when wal != null:
          active.removeAt(active.indexWhere((w) => identical(w, wal)));
          retired.add(wal);
        case 3 when wal != null:
          wal.status = WalStatus.values[random.nextInt(WalStatus.values.length)];
        case 4 when wal != null:
          wal.storage = random.nextBool() ? WalStorage.disk : WalStorage.mem;
        case 5 when wal != null:
          wal.holdForUser = !wal.holdForUser;
        case 6 when wal != null:
          wal.onDeviceOnly = !wal.onDeviceOnly;
        case 7 when wal != null:
          wal.retryCount = random.nextInt(5);
        case 8 when wal != null:
          wal.syncedAt = random.nextBool() ? 0 : 1790000000;
        case 9 when wal != null:
          wal.storageTotalBytes = random.nextInt(4096);
        case 10 when wal != null:
          wal.filePath = random.nextBool() ? 'audio_omimobilebatch_x$step.bin' : 'audio_omi_x$step.bin';
        case 11 when wal != null:
          wal.totalFrames = 1 + random.nextInt(500);
        case 12 when wal != null:
          wal.device = random.nextBool() ? 'omi-1' : 'omi-2';
        case 13 when random.nextInt(10) == 0:
          final previous = active;
          active = inventory.track(active.toList()..shuffle(random));
          previous.clear();
        default:
      }
      if (random.nextInt(3) == 0) _expectParity(slices, active, 'after step $step');
    }
    _expectParity(slices, active, 'at the end');
  });

  test('a row listed twice leaves the slices only with its last entry', () {
    final random = Random(1);
    final inventory = WalIndexInventory();
    final slices = WalActiveSlices(inventory);
    final wal = _wal(1, random)..storage = WalStorage.mem;
    final active = inventory.track([wal, wal]);
    slices.sync(active);
    active.removeAt(0);
    slices.sync(active);
    expect(slices.mem, [wal]);
    active.removeAt(0);
    slices.sync(active);
    expect(slices.mem, isEmpty);
  });
}
