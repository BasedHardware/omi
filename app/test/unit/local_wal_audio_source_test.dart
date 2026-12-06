import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/services/playback/local_wal_audio_source.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/audio/pcm_wav_header.dart';

void main() {
  const rate = 16000, channels = 1, bps = 32000;
  const length = 44 + 60 * bps;

  test('the whole file when nothing is trimmed', () {
    final window = wavDataWindow(fileLength: length, sampleRate: rate, channels: channels);
    expect(window, (from: 44, to: length));
  });

  test('a trimmed head and a clipped length stay sample-aligned', () {
    final window = wavDataWindow(
      fileLength: length,
      sampleRate: rate,
      channels: channels,
      skipSeconds: 0.50003,
      seconds: 10,
    );
    expect(window.from, 44 + 16000);
    expect(window.to - window.from, 10 * bps);
    expect((window.from - 44) % 2, 0);
  });

  test('never reaches past the file, even for a short or empty one', () {
    expect(wavDataWindow(fileLength: length, sampleRate: rate, channels: channels, skipSeconds: 90).from, length);
    expect(wavDataWindow(fileLength: 10, sampleRate: rate, channels: channels), (from: 44, to: 44));
  });

  test('a trimmed source serves a valid WAV of exactly its slice, in any byte range', () async {
    final dir = await Directory.systemTemp.createTemp('omi-slice-');
    addTearDown(() => dir.delete(recursive: true));
    // 2 s of 16 kHz mono PCM16 whose bytes count up, so slices are recognisable.
    final data = Uint8List.fromList(List.generate(2 * bps, (i) => i % 251));
    final file = File('${dir.path}/w.wav')
      ..writeAsBytesSync(
          [...pcmWavHeader(sampleRate: rate, channels: 1, bitsPerSample: 16, dataSize: data.length), ...data]);
    final wal = Wal(timerStart: 1, codec: BleAudioCodec.pcm16, seconds: 2);
    final source = LocalWalAudioSource(
      wal,
      LocalWalWavCache(decoder: (_, __) async => file, tempDirectory: () async => dir.path),
      skipSeconds: 0.5,
      seconds: 1,
    );
    Future<List<int>> read([int? start, int? end]) async {
      final response = await source.request(start, end);
      return [for (final chunk in await response.stream.toList()) ...chunk];
    }

    final whole = await read();
    expect(whole, hasLength(44 + bps));
    expect(ByteData.sublistView(Uint8List.fromList(whole)).getUint32(40, Endian.little), bps, reason: 'data size');
    expect(whole.sublist(44), data.sublist(bps ~/ 2, bps ~/ 2 + bps));
    expect(await read(40, 60), whole.sublist(40, 60), reason: 'a range across the header and the data');
    expect(await read(1000, 1010), whole.sublist(1000, 1010));
  });
}
