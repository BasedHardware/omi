// Owns TinyASR model and file handles inside the Android batch worker.
// Converts validated mono PCM16 into bounded 16 kHz input and drains timed words.
import 'dart:convert';
import 'dart:ffi';
import 'dart:math';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';

import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_engine.dart';

typedef _Handle = Pointer<Void>;
typedef _String = Pointer<Utf8>;

/// ABI 10. Created and used synchronously inside the Android decode isolate.
class TinyAsrBatchEngine {
  TinyAsrBatchEngine._(this._lib, this._pack);

  final DynamicLibrary _lib;
  final AsrModelSpec _pack;
  _Handle _models = nullptr;

  late final _load = _lib.lookupFunction<_Handle Function(_String, _String, _String, Size),
      _Handle Function(_String, _String, _String, int)>('tinyasr_load_file');
  late final _free = _lib.lookupFunction<Void Function(_Handle), void Function(_Handle)>('tinyasr_free');
  late final _threads = _lib.lookupFunction<Void Function(_Handle), void Function(_Handle)>('omi_tinyasr_threads');
  late final _newFile = _lib.lookupFunction<_Handle Function(_Handle, _String, Uint32, _String, Size),
      _Handle Function(_Handle, _String, int, _String, int)>('tinyasr_file_new');
  late final _push =
      _lib.lookupFunction<Void Function(_Handle, Pointer<Float>, Size), void Function(_Handle, Pointer<Float>, int)>(
          'tinyasr_file_push');
  late final _next = _lib.lookupFunction<_String Function(_Handle), _String Function(_Handle)>('omi_tinyasr_next');
  late final _finish = _lib.lookupFunction<Void Function(_Handle), void Function(_Handle)>('tinyasr_file_finish');
  late final _freeFile = _lib.lookupFunction<Void Function(_Handle), void Function(_Handle)>('tinyasr_file_free');

  static TinyAsrBatchEngine open(AsrModelSpec pack, String directory, String vadPath, {DynamicLibrary? library}) {
    final engine = TinyAsrBatchEngine._(library ?? DynamicLibrary.open('libtinyasr.so'), pack);
    return using((arena) {
      final path = '$directory/${pack.files.single.unpacked!.name}';
      final error = arena<Uint8>(512).cast<Utf8>();
      engine._models =
          engine._load(path.toNativeUtf8(allocator: arena), vadPath.toNativeUtf8(allocator: arena), error, 512);
      if (engine._models == nullptr) throw StateError(error.toDartString());
      try {
        engine._threads(engine._models);
        return engine;
      } catch (_) {
        engine.close();
        rethrow;
      }
    });
  }

  OnDeviceBatchResult transcribe(Uint8List audio, int rate, String language) {
    if (_models == nullptr) throw StateError('TinyASR closed');
    if (!_pack.languages.contains(language)) throw StateError('Language unavailable in installed pack');
    return using((arena) {
      final error = arena<Uint8>(512).cast<Utf8>();
      final file = _newFile(_models, language.toNativeUtf8(allocator: arena), 0, error, 512);
      if (file == nullptr) throw StateError(error.toDartString());
      try {
        final words = <OnDeviceWord>[];
        void drain() {
          while (true) {
            final json = _next(file);
            if (json == nullptr) return;
            // Native owns this string only until the next call on the file.
            for (final word in jsonDecode(json.toDartString()) as List) {
              words.add(OnDeviceWord(
                  word['text'] as String, (word['start'] as num).toDouble(), (word['end'] as num).toDouble(),
                  join: word['join'] == true));
            }
          }
        }

        final buffer = arena<Float>(16000);
        final samples = buffer.asTypedList(16000);
        final pcm = ByteData.sublistView(audio);
        final count = (audio.length * 8000 / rate).round();
        for (var offset = 0; offset < count; offset += samples.length) {
          final n = min(count - offset, samples.length);
          fillTinyAsrSamples(pcm, rate, offset, samples, n);
          _push(file, buffer, n);
          drain();
        }
        _finish(file);
        drain();
        return OnDeviceBatchResult(engine: 'tinyasr', text: joinOnDeviceWords(words), words: words);
      } finally {
        _freeFile(file);
      }
    });
  }

  void close() {
    if (_models == nullptr) return;
    _free(_models);
    _models = nullptr;
  }
}

/// Convert a bounded slice of mono PCM16 to 16 kHz. Keep phase across buffers
/// and interpolate between samples for the pendant's 8 kHz recordings.
void fillTinyAsrSamples(ByteData pcm, int rate, int offset, Float32List output, int count) {
  final last = pcm.lengthInBytes - 2;
  for (var i = 0; i < count; i++) {
    final source = (offset + i) * rate;
    final index = (source ~/ 16000) * 2;
    final a = pcm.getInt16(index, Endian.little);
    final fraction = source % 16000;
    final b = fraction == 0 ? a : pcm.getInt16(min(index + 2, last), Endian.little);
    output[i] = (a + (b - a) * fraction / 16000) / 32768;
  }
}
