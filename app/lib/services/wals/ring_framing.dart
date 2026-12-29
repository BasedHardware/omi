import 'dart:collection';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/ring_protocol.dart';

/// CV1 stores whole length-prefixed frames, with padding at the end of
/// each record. Count the frames actually packed, including that padding
/// cost, rather than extrapolating from the codec's maximum frame size.
class RingFraming {
  final _counts = ListQueue<int>();
  int _sum = 0;
  (String, int?, BleAudioCodec)? _source;

  void observe(String device, int? ring, BleAudioCodec codec, List<List<int>> frames) {
    // Ignore markers, implausible lengths and short tail records. A full
    // record has no space for another average frame and its size byte.
    if (frames.length < 2 || frames.length > 14) return;
    var used = 0;
    for (final frame in frames) {
      if (frame.length < 30 || frame.length > LegacyRingFrames.maxFrameBytes) return;
      used += frame.length + 1;
    }
    const capacity = RingProtocol.audioPayloadBytes - 1;
    if (used > capacity || used + used ~/ frames.length <= capacity) return;
    final source = (device, ring, codec);
    if (_source != source) {
      _source = source;
      _counts.clear();
      _sum = 0;
    }
    if (_counts.length == 32) _sum -= _counts.removeFirst();
    _counts.addLast(frames.length);
    _sum += frames.length;
  }

  int estimateFrames(String device, int? ring, BleAudioCodec codec, int records) {
    if (_source == (device, ring, codec)) return records * _sum ~/ _counts.length;
    return records * (RingProtocol.audioPayloadBytes ~/ (codec.getFramesLengthInBytes() + 1));
  }
}
