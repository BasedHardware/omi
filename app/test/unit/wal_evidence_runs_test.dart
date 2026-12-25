import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_evidence_runs.dart';

/// Frames at consecutive source positions whose live ordinals are [ordinals].
List<WalFrame> _frames(List<int?> ordinals, {int ring = 42, int epoch = 1}) => [
      for (final (i, ordinal) in ordinals.indexed)
        WalFrame(
          payload: [i],
          syncKey: FrameSyncKey([i, 0, 0]),
          captureRoot: 'root',
          sourceFramePosition: i,
          sourceClockEpoch: 0,
          connectionEpoch: ordinal == null ? null : epoch,
          liveOrdinal: ordinal,
          liveRingId: ordinal == null ? null : ring,
        ),
    ];

void main() {
  List<(int, int)> runs(List<WalFrame> frames) => [for (final r in walEvidenceRunRanges(frames)) (r.start, r.end)];

  test('a run splits where a live packet was lost, so each side keeps its own ring proof', () {
    expect(runs(_frames([5, 6, 7, 10, 11])), [(0, 3), (3, 5)]);
    expect(runs(_frames([5, 6, 7, 8])), [(0, 4)]);
  });

  test('frames without live evidence stay one run, apart from those with it', () {
    expect(runs(_frames([null, null, null])), [(0, 3)]);
    expect(runs(_frames([null, null, 0, 1])), [(0, 2), (2, 4)]);
  });

  test('a reconnect or another ring splits the run', () {
    final frames = _frames([5, 6]);
    expect(
        runs([
          frames.first,
          _frames([5, 6], epoch: 2).last
        ]),
        [(0, 1), (1, 2)]);
    expect(
        runs([
          frames.first,
          _frames([5, 6], ring: 43).last
        ]),
        [(0, 1), (1, 2)]);
  });

  test('a stored run is not extended across a lost packet', () {
    final wal = Wal(
        timerStart: 1,
        codec: BleAudioCodec.opus,
        seconds: 1,
        totalFrames: 3,
        captureRoot: 'root',
        sourceFrameStart: 0,
        sourceClockEpoch: 0,
        liveRingId: 42,
        liveOrdinalStart: 5,
        liveOrdinalEnd: 8);
    const run = (start: 0, end: 1, claimable: true);
    expect(walExtendsRun(wal, run, _frames([5, 6, 7, 8]).last), isTrue);
    expect(walExtendsRun(wal, run, _frames([5, 6, 7, 9]).last), isFalse);
  });
}
