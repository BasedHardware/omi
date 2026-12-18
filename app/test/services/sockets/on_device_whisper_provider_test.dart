import 'package:omi/services/on_device/on_device_engine.dart';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/sockets/on_device_whisper_provider.dart';
import 'package:omi/services/sockets/pure_polling.dart';
import 'package:omi/services/wals/backlog_pacing.dart';

import '../../support/on_device_fakes.dart';

void main() {
  group('OnDeviceWhisperProvider heat', () {
    test('decodes on four threads by default and two once the phone is warm', () {
      final provider = OnDeviceWhisperProvider(modelPath: '/models/ggml-tiny.bin');

      expect(provider.buildTranscribeRequest('/tmp/audio.wav').threads, 4);
      expect(OnDeviceWhisperProvider.threadsFor(null), 4);
      expect(OnDeviceWhisperProvider.threadsFor(PhoneThermalLevel.nominal), 4);
      expect(OnDeviceWhisperProvider.threadsFor(PhoneThermalLevel.fair), 2);
      expect(provider.buildTranscribeRequest('/tmp/audio.wav', threads: 2).threads, 2);
    });

    test('a hot phone defers decoding as a retryable failure, so polling keeps the audio', () async {
      final provider = OnDeviceWhisperProvider(
        modelPath: '/models/does-not-exist.bin',
        power: FakePhonePowerSource(const PhonePowerState(isCharging: true, thermal: PhoneThermalLevel.serious)),
      );

      // Not a LocalSttFailure('model_missing'): the model is never opened while the phone is hot.
      await expectLater(
        provider.transcribe(Uint8List(64)),
        throwsA(
          isA<SttProviderFailure>()
              .having((f) => f.kind, 'kind', SttFailureKind.retryable)
              .having((f) => f.reason, 'reason', 'phone_hot')
              .having((f) => f.retryAfter, 'retryAfter', OnDeviceWhisperProvider.hotRetryAfter),
        ),
      );
    });

    test('the heat wait is bounded: a phone that stays hot decodes slowly instead of deferring forever', () async {
      const hot = PhonePowerState(isCharging: true, thermal: PhoneThermalLevel.serious);
      final power = FakePhonePowerSource(hot);
      final provider = OnDeviceWhisperProvider(modelPath: '/models/does-not-exist.bin', power: power);
      final deferred = throwsA(isA<SttProviderFailure>().having((f) => f.reason, 'reason', 'phone_hot'));
      // Past the heat gate the call reaches the decoder, which here has no model to open.
      final reachesDecoder = throwsA(isNot(isA<SttProviderFailure>()));

      for (var i = 0; i < OnDeviceWhisperProvider.defaultMaxHotDeferrals; i++) {
        await expectLater(provider.transcribe(Uint8List(64)), deferred);
      }
      await expectLater(provider.transcribe(Uint8List(64)), reachesDecoder);
      await expectLater(provider.transcribe(Uint8List(64)), reachesDecoder, reason: 'still hot: keeps draining');

      // Cooling resets the budget, so the next hot spell gets its rest again.
      power.state = const PhonePowerState(isCharging: true, thermal: PhoneThermalLevel.nominal);
      await expectLater(provider.transcribe(Uint8List(64)), reachesDecoder);
      power.state = hot;
      await expectLater(provider.transcribe(Uint8List(64)), deferred);
    });

    test('a provider with no deferral limit keeps skipping while hot (live preview)', () async {
      final provider = OnDeviceWhisperProvider(
        modelPath: '/models/does-not-exist.bin',
        maxHotDeferrals: null,
        power: FakePhonePowerSource(const PhonePowerState(isCharging: false, thermal: PhoneThermalLevel.serious)),
      );
      for (var i = 0; i < 10; i++) {
        await expectLater(provider.transcribe(Uint8List(64)), throwsA(isA<SttProviderFailure>()));
      }
    });
  });

  group('OnDeviceWhisperProvider.buildTranscribeRequest', () {
    // Regression: transcribe()'s optional `language` parameter shadowed the
    // provider's `language` field, so the configured language was silently
    // dropped and whisper always ran with '' (auto-detect).
    test('falls back to the provider language when no per-call language is given', () {
      final provider = OnDeviceWhisperProvider(modelPath: '/models/ggml-tiny.bin', language: 'ru');

      final req = provider.buildTranscribeRequest('/tmp/audio.wav');

      expect(req.language, 'ru');
      expect(req.audio, '/tmp/audio.wav');
    });

    test('per-call language overrides the provider language', () {
      final provider = OnDeviceWhisperProvider(modelPath: '/models/ggml-tiny.bin', language: 'ru');

      final req = provider.buildTranscribeRequest('/tmp/audio.wav', language: 'de');

      expect(req.language, 'de');
    });

    test("maps 'multi' to an empty string so whisper auto-detects", () {
      final provider = OnDeviceWhisperProvider(modelPath: '/models/ggml-tiny.bin', language: 'multi');

      final req = provider.buildTranscribeRequest('/tmp/audio.wav');

      expect(req.language, '');
    });
  });

  group('pcmWavDurationSeconds', () {
    // Regression: transcribe() derived the segment duration from the whole
    // WAV buffer length divided by a hardcoded 32000 (16000 Hz * 2 bytes).
    // The buffer is a WAV container, so the 44-byte header was counted as
    // audio, and an 8 kHz WAV (the pcm8 codec path) was reported at half its
    // real length. Both corrupt the segment timeline that the conversation
    // is persisted from.
    Uint8List wav({required int sampleRate, required int pcmBytes}) {
      final header = ByteData(44);
      header.setUint32(24, sampleRate, Endian.little); // SampleRate
      header.setUint32(40, pcmBytes, Endian.little); // data chunk size
      final out = Uint8List(44 + pcmBytes);
      out.setRange(0, 44, header.buffer.asUint8List());
      return out;
    }

    test('uses the WAV sample rate and excludes the 44-byte header', () {
      // 16000 Hz, 16-bit mono => 32000 bytes per second.
      final bytes = wav(sampleRate: 16000, pcmBytes: 32000);
      expect(pcmWavDurationSeconds(bytes), closeTo(1.0, 0.001));
    });

    test('reports an 8 kHz WAV at its real length, not half', () {
      // 8000 Hz, 16-bit mono => 16000 bytes per second.
      final bytes = wav(sampleRate: 8000, pcmBytes: 16000);
      expect(pcmWavDurationSeconds(bytes), closeTo(1.0, 0.001));
    });

    test('falls back to 16 kHz for non-WAV input', () {
      final raw = Uint8List(32000);
      expect(pcmWavDurationSeconds(raw), closeTo(1.0, 0.001));
    });
  });
}
