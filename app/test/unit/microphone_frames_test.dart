import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:opus_dart/opus_dart.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_frames.dart';

void main() {
  final opus = Platform.environment['OMI_TEST_OPUS_LIBRARY'];
  test('native Opus packets decode to the pendant frame duration including the short tail', () {
    // opus_flutter's loader returns the platform FFI implementation dynamically.
    final dynamic library = DynamicLibrary.open(opus!);
    initOpus(library);
    final encoder = SimpleOpusEncoder(sampleRate: 16000, channels: 1, application: Application.voip);
    final decoder = SimpleOpusDecoder(sampleRate: 16000, channels: 1);
    addTearDown(encoder.destroy);
    addTearDown(decoder.destroy);
    final input = MicrophoneFrames.opus(encoder);
    final frames = <WalFrame>[];
    input.add(Uint8List.fromList(List.generate(322, (i) => i % 256)), frames.add);
    input.finish(frames.add);
    expect(frames, hasLength(2));
    for (final frame in frames) {
      expect(decoder.decode(input: Uint8List.fromList(frame.payload)), hasLength(160));
    }
  }, skip: opus == null ? 'Set OMI_TEST_OPUS_LIBRARY to the host libopus for the native round trip' : false);

  test('one encoding per frame across chunk boundaries, no padded sample proof', () {
    final inputs = <Int16List>[];
    final frames = <WalFrame>[];
    final source = MicrophoneFrames((pcm) {
      inputs.add(Int16List.fromList(pcm));
      return Uint8List.fromList([inputs.length]);
    }, 'epoch');
    source.add(Uint8List.fromList([9]), frames.add);
    source.add(Uint8List.fromList([1, ...List.filled(318, 0), 2, 0]), frames.add);
    source.finish(frames.add);
    source.finish(frames.add);
    expect(inputs.map((pcm) => pcm.first), [265, 2]);
    expect(inputs.last.skip(1), everyElement(0));
    expect(frames.map((f) => f.payload.single), [1, 2]);
    expect(frames.map((f) => f.micSampleStart), [0, null]);
    expect(frames.map((f) => f.micEpoch), ['epoch', null]);
  });
}
