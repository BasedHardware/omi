// Host smoke test. See android/tinyasr/README.md for inputs.
import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/tiny_asr_batch_engine.dart';

void main() {
  test('TinyASR ABI decodes speech twice with the bundled Silero graph', () {
    const dir = String.fromEnvironment('TINYASR_DIR');
    const wav = String.fromEnvironment('TINYASR_WAV');
    final bytes = File(wav).readAsBytesSync();
    final data = ByteData.sublistView(bytes);
    expect(data.getUint32(24, Endian.little), 16000);
    final start = String.fromCharCodes(bytes).indexOf('data') + 8;
    expect(start, greaterThanOrEqualTo(44));
    final audio = Uint8List.sublistView(bytes, start, start + data.getUint32(start - 4, Endian.little));
    final engine = TinyAsrBatchEngine.open(tinyAsrPack('en')!, dir, 'assets/models/silero_vad.onnx',
        library: DynamicLibrary.open('$dir/libtinyasr.dylib'));
    try {
      for (final invalid in ['', 'multi', 'ja']) {
        expect(() => engine.transcribe(audio, 16000, invalid), throwsStateError);
      }
      for (var run = 0; run < 2; run++) {
        final result = engine.transcribe(audio, 16000, 'en');
        expect(result.engine, 'tinyasr');
        expect(result.text, isNotEmpty);
        expect(result.words.length, greaterThan(1));
        expect(result.words.last.end, greaterThan(result.words.first.start));
        for (final word in result.words) {
          expect(word.start, greaterThanOrEqualTo(0));
          expect(word.end, greaterThanOrEqualTo(word.start));
        }
      }
    } finally {
      engine.close();
    }
    expect(() => engine.transcribe(audio, 16000, 'en'), throwsStateError);
  });
}
