import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/sherpa_batch_engine.dart';
import 'package:omi/utils/audio/wav_bytes.dart';

void main() {
  group('decodePcm16Wav', () {
    test('reads mono 16-bit samples and the rate', () {
      final pcm = Uint8List(8);
      ByteData.sublistView(pcm)
        ..setInt16(0, 0, Endian.little)
        ..setInt16(2, 16384, Endian.little)
        ..setInt16(4, -32768, Endian.little)
        ..setInt16(6, 32767, Endian.little);
      final wav = WavBytes.fromPcm(pcm, sampleRate: 16000, numChannels: 1).asBytes();
      final decoded = decodePcm16Wav(wav);
      expect(decoded.sampleRate, 16000);
      expect(decoded.samples, hasLength(4));
      expect(decoded.samples[1], closeTo(0.5, 1e-6));
      expect(decoded.samples[2], -1.0);
      expect(decoded.seconds, closeTo(4 / 16000, 1e-9));
    });

    test('rejects empty, odd, truncated, non-PCM and out-of-range audio', () {
      Uint8List wav(int samples, {int rate = 16000}) =>
          WavBytes.fromPcm(Uint8List(samples * 2), sampleRate: rate, numChannels: 1).asBytes();
      final oddSize = wav(2);
      ByteData.sublistView(oddSize).setUint32(40, 3, Endian.little);
      final truncated = wav(2);
      ByteData.sublistView(truncated).setUint32(40, 8, Endian.little);
      final badTag = wav(2)..[36] = 0;
      for (final bytes in [wav(0), oddSize, truncated, badTag, wav(2, rate: 1), wav(2, rate: 96000)]) {
        expect(() => decodePcm16Wav(bytes), throwsFormatException);
      }
    });

    test('caps native PCM at 30 seconds for both pendant sample rates', () {
      for (final rate in [8000, 16000]) {
        Uint8List wav(int samples) =>
            WavBytes.fromPcm(Uint8List(samples * 2), sampleRate: rate, numChannels: 1).asBytes();
        expect(decodePcm16Wav(wav(30 * rate)).seconds, 30);
        expect(() => decodePcm16Wav(wav(30 * rate + 1)), throwsFormatException);
      }
    });

    test('refuses stereo and short input', () {
      final stereo = WavBytes.fromPcm(Uint8List(8), sampleRate: 16000, numChannels: 2).asBytes();
      expect(() => decodePcm16Wav(stereo), throwsFormatException);
      expect(() => decodePcm16Wav(Uint8List(10)), throwsFormatException);
    });
  });

  group('wordsFromTokens', () {
    test('SentencePiece tokens group into timed words', () {
      final words = wordsFromTokens(['▁Hel', 'lo', '▁wor', 'ld', '.'], [0.2, 0.3, 0.8, 0.9, 1.1], 30);
      expect(words.map((w) => w.text), ['Hello', 'world.']);
      expect(words[0].start, 0.2);
      expect(words[0].end, 0.8);
      expect(words[1].start, 0.8);
      expect(words[1].end, closeTo(1.7, 1e-9));
    });

    test('space-prefixed tokens also open words; the last end stays inside the window', () {
      final words = wordsFromTokens([' Bon', 'jour'], [9.6, 9.8], 10);
      expect(words.single.text, 'Bonjour');
      expect(words.single.end, 10);
    });

    test('mismatched or empty input gives no words', () {
      expect(wordsFromTokens([], [], 30), isEmpty);
      expect(wordsFromTokens(['▁a'], [], 30), isEmpty);
    });
  });

  group('sherpaConfigFor', () {
    test('Parakeet is a NeMo transducer', () {
      final config = sherpaConfigFor(asrModelSpec(AsrModelId.parakeetV3), '/m', 'de');
      expect(config.model.modelType, 'nemo_transducer');
      expect(config.model.transducer.encoder, '/m/encoder.int8.onnx');
      expect(config.model.transducer.decoder, '/m/decoder.int8.onnx');
      expect(config.model.transducer.joiner, '/m/joiner.int8.onnx');
      expect(config.model.tokens, '/m/tokens.txt');
      expect(config.model.numThreads, sherpaDecodeThreads);
    });

    test('SenseVoice gets a language hint and inverse text normalization', () {
      final config = sherpaConfigFor(asrModelSpec(AsrModelId.senseVoice), '/m', 'ko');
      expect(config.model.senseVoice.model, '/m/model.int8.onnx');
      expect(config.model.senseVoice.language, 'ko');
      expect(config.model.senseVoice.useInverseTextNormalization, isTrue);
    });

    test('Whisper uses the prefixed files and transcribes (never translates)', () {
      final config = sherpaConfigFor(asrModelSpec(AsrModelId.whisperBase), '/m', 'hi');
      expect(config.model.whisper.encoder, '/m/base-encoder.int8.onnx');
      expect(config.model.whisper.decoder, '/m/base-decoder.int8.onnx');
      expect(config.model.whisper.language, 'hi');
      expect(config.model.whisper.task, 'transcribe');
      expect(config.model.tokens, '/m/base-tokens.txt');
      expect(sherpaConfigFor(asrModelSpec(AsrModelId.whisperSmall), '/m', 'xx').model.whisper.language, '');
    });
  });
}
