import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/tts.dart';

void main() {
  test('wearable PCM rejects MP3 without consuming the stream', () async {
    var opened = false;
    var cancelled = false;
    Stream<List<int>> mp3() async* {
      opened = true;
      yield [0x49, 0x44, 0x33, 0x04];
    }

    final audio = TtsAudioStream(
      bytes: mp3(),
      contentLength: 4,
      contentType: 'audio/mpeg',
      cancel: () async => cancelled = true,
    );

    expect(await collectTtsAudio(audio, outputFormat: 'pcm_16000'), isNull);
    expect(opened, isFalse);
    expect(cancelled, isTrue);
  });

  test('accepts whole PCM16 samples but rejects a partial sample', () async {
    TtsAudioStream audio(List<int> bytes) => TtsAudioStream(
          bytes: Stream.value(bytes),
          contentLength: bytes.length,
          contentType: 'audio/pcm',
          cancel: () async {},
        );

    expect(await collectTtsAudio(audio([0x80, 0x01]), outputFormat: 'pcm_16000'), [0x80, 0x01]);
    expect(await collectTtsAudio(audio([0x80]), outputFormat: 'pcm_16000'), isNull);
  });
}
