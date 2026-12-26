// Converts arbitrary microphone samples into the Opus frames used by capture.
// Sample positions count real input and exclude final-frame padding.
import 'dart:typed_data';

import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:opus_dart/opus_dart.dart';
import 'package:uuid/uuid.dart';

/// Converts arbitrary little-endian mono PCM chunks to 10 ms Opus packets.
class MicrophoneFrames {
  MicrophoneFrames(this.encode, this.epoch);

  factory MicrophoneFrames.opus(SimpleOpusEncoder encoder) =>
      MicrophoneFrames((pcm) => encoder.encode(input: pcm, maxOutputSizeBytes: 80), const Uuid().v4());

  final Uint8List Function(Int16List) encode;
  final String epoch;
  final _pcm = Uint8List(320);
  int _used = 0;
  int _samples = 0;

  void add(Uint8List chunk, void Function(WalFrame) consume) {
    var offset = 0;
    while (offset < chunk.length) {
      final count = (chunk.length - offset).clamp(0, _pcm.length - _used);
      _pcm.setRange(_used, _used + count, chunk, offset);
      _used += count;
      offset += count;
      if (_used == _pcm.length) _emit(consume);
    }
  }

  void finish(void Function(WalFrame) consume) {
    if (_used == 0) return;
    if (_used.isOdd) throw const FormatException('Incomplete PCM sample');
    _pcm.fillRange(_used, _pcm.length, 0);
    _emit(consume);
  }

  void _emit(void Function(WalFrame) consume) {
    final frame = WalFrame(
      payload: encode(_pcm.buffer.asInt16List()),
      syncKey: FrameSyncKey.fromIndex(_samples ~/ 160),
      micEpoch: _used == _pcm.length ? epoch : null,
      micSampleStart: _used == _pcm.length ? _samples : null,
    );
    consume(frame);
    _samples += _used ~/ 2;
    _used = 0;
  }
}
