import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/ring_framing.dart';

void main() {
  const codec = BleAudioCodec.opusFS320;
  late RingFraming framing;
  setUp(() => framing = RingFraming());
  void record(int count, int size) => framing.observe('cv1', 42, codec, List.filled(count, List.filled(size, 0xb8)));
  int frames(int packets) => framing.estimateFrames('cv1', 42, codec, packets);

  test('cold start uses codec fallback, 32 kbps and CELT 24 kbps use packed 20 ms frames', () {
    expect(frames(50), 100);
    record(5, 80);
    expect(frames(50), 250);
    record(7, 60);
    expect(frames(50), 300);
    for (var i = 0; i < 32; i++) {
      record(7, 60);
    }
    expect(frames(50), 350);
    expect(frames(0), 0);
    expect(framing.estimateFrames('other', 42, codec, 50), 100);
    expect(framing.estimateFrames('cv1', 43, codec, 50), 100);
    expect(framing.estimateFrames('cv1', 42, BleAudioCodec.opus, 50), 250);
  });

  test('quiet VBR frames and densely packed records count, partial tails do not', () {
    final packed = [
      for (var i = 0; i < 10; i++) ...[List.filled(2, 0xb8), List.filled(39, 0xb8)]
    ];
    framing.observe('cv1', 42, codec, packed);
    expect(frames(50), 1000);
    framing.observe('cv1', 42, codec, packed.take(8).toList());
    expect(frames(50), 1000);
    record(21, 19);
    expect(frames(50), 1025);
  });

  test('invalid lengths, impossible packing and short final records do not distort the estimate', () {
    record(7, 60);
    record(0, 0);
    record(2, 60);
    record(2, 200);
    record(100, 1);
    record(8, 60);
    expect(frames(50), 350);
  });
}
