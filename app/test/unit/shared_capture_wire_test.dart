// Verify source-frame borrowing without changing the original phone WAL.
// Range endpoints are exclusive and include the first source ordinal.
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/shared_capture_wire.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/reliability_experiments.dart';

void main() {
  final wal = Uint8List.fromList([
    for (var i = 0; i < 60; i++) ...[2, 0, 0, 0, i, 255]
  ]);
  test('a minute with three live checkpoints sends only the final 15 payloads', () {
    final plan = sparseCaptureWire(wal, 10, 60, [
      [40, 55],
      [10, 25],
      [25, 40]
    ])!;
    expect(plan.digest, sha256.convert(wal).toString());
    expect(plan.bytes, [...Uint8List(45 * 4), ...wal.sublist(45 * 6)]);
  });
  test('newly sealed audio cannot change the admission key of a pending positioned WAL', () {
    ReliabilityExperiments.overrideForTesting({'shared_capture_receipts'});
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal chunk(int first) => Wal(
        timerStart: now - 120 + first,
        seconds: 60,
        codec: BleAudioCodec.opus,
        status: WalStatus.miss,
        conversationId: 'one',
        filePath: 'audio_omi_opus_16000_1_fs160_${now - 120 + first}.bin',
        captureRoot: '6789abcd-1234-4567-89ab-000000000001',
        sourceClockEpoch: 1,
        sourceFrameStart: first,
        totalFrames: 60);
    final first = chunk(0), next = chunk(60);
    expect(nextSyncUploadBatch([first], now), [first]);
    final afterSeal = nextSyncUploadBatch([first, next], now);
    expect(afterSeal, hasLength(1));
    expect(nextSyncUploadBatch([first, next]..remove(afterSeal.single), now), hasLength(1));
  });
  test('disjoint overlapping receipts omit exactly the union', () {
    final plan = sparseCaptureWire(wal, 0, 60, [
      [12, 15],
      [10, 13],
      [45, 60]
    ])!;
    expect(plan.bytes, [...wal.sublist(0, 60), ...Uint8List(20), ...wal.sublist(90, 270), ...Uint8List(60)]);
  });
  test('malformed, stale and torn evidence leaves the original upload available', () {
    for (final ranges in [
      [],
      [
        [-1, 2]
      ],
      [
        [1, 61]
      ],
      [
        [10, 2]
      ],
      [
        ['1', 2]
      ]
    ]) {
      expect(sparseCaptureWire(wal, 0, 60, ranges), isNull);
    }
    expect(
        sparseCaptureWire(wal, 0, 59, [
          [0, 4]
        ]),
        isNull);
    expect(
        sparseCaptureWire(Uint8List.sublistView(wal, 0, wal.length - 1), 0, 60, [
          [0, 4]
        ]),
        isNull);
  });
}
