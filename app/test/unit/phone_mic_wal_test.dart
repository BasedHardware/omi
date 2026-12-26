import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';

void main() {
  group('Wal PCM codec support', () {
    test('PCM16 WAL filename contains pcm16 codec', () {
      final wal = Wal(
        timerStart: 1710000000,
        codec: BleAudioCodec.pcm16,
        seconds: 60,
        device: 'phone-mic',
      );
      final filename = wal.getFileName();
      expect(filename, contains('pcm16'));
      expect(filename, contains('phonemic')); // device name sanitized: hyphens removed
      expect(filename, contains('16000'));
      expect(filename, endsWith('.bin'));
    });

    test('PCM8 WAL filename contains pcm8 codec', () {
      final wal = Wal(
        timerStart: 1710000000,
        codec: BleAudioCodec.pcm8,
        seconds: 60,
        device: 'phone-mic',
      );
      final filename = wal.getFileName();
      expect(filename, contains('pcm8'));
    });

    test('Opus WAL filename contains opus codec', () {
      final wal = Wal(
        timerStart: 1710000000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        device: 'omi',
      );
      final filename = wal.getFileName();
      expect(filename, contains('opus'));
    });

    test('PCM16 codec reports non-Opus', () {
      expect(BleAudioCodec.pcm16.isOpusSupported(), isFalse);
    });

    test('PCM8 codec reports non-Opus', () {
      expect(BleAudioCodec.pcm8.isOpusSupported(), isFalse);
    });

    test('Opus codec reports Opus-supported', () {
      expect(BleAudioCodec.opus.isOpusSupported(), isTrue);
    });

    test('OpusFS320 codec reports Opus-supported', () {
      expect(BleAudioCodec.opusFS320.isOpusSupported(), isTrue);
    });

    test('PCM16 frames per second is 100', () {
      expect(BleAudioCodec.pcm16.getFramesPerSecond(), 100);
    });
  });
}
