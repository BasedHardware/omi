import 'dart:async';
import 'dart:isolate';

import 'package:flutter/foundation.dart';
import 'package:sherpa_onnx/sherpa_onnx.dart' as sherpa;

import 'package:omi/services/on_device/android_onnx_compatibility.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/sockets/on_device_transcript_quality_gate.dart';

/// Decoder threads. Two keeps a charging run off the phone's big cores most of the time; energy and
/// thermal behaviour on real phones is unmeasured.
const int sherpaDecodeThreads = 2;

/// Mono 16-bit PCM WAV as float samples in [-1, 1).
@immutable
class PcmSamples {
  const PcmSamples(this.samples, this.sampleRate);
  final Float32List samples;
  final int sampleRate;
  double get seconds => sampleRate == 0 ? 0 : samples.length / sampleRate;
}

/// Reads the canonical WAV the runner's transcoders write (44-byte header, PCM16 mono).
PcmSamples decodePcm16Wav(Uint8List bytes) {
  if (bytes.length < 44) throw const FormatException('WAV too short');
  final header = ByteData.sublistView(bytes);
  final format = header.getUint16(20, Endian.little);
  final channels = header.getUint16(22, Endian.little);
  final rate = header.getUint32(24, Endian.little);
  final bits = header.getUint16(34, Endian.little);
  var length = header.getUint32(40, Endian.little);
  if (format != 1 || channels != 1 || bits != 16 || rate == 0) {
    throw const FormatException('Expected mono 16-bit PCM WAV');
  }
  if (length > bytes.length - 44) length = bytes.length - 44;
  final count = length ~/ 2;
  final pcm = ByteData.sublistView(bytes, 44, 44 + count * 2);
  final samples = Float32List(count);
  for (var i = 0; i < count; i++) {
    samples[i] = pcm.getInt16(i * 2, Endian.little) / 32768.0;
  }
  return PcmSamples(samples, rate);
}

/// Word timings from a transducer result: a token that starts with a space or SentencePiece's `▁`
/// opens a word. A word ends where the next one starts; the last ends at most 0.6 s after its last
/// token, inside the window.
List<OnDeviceWord> wordsFromTokens(List<String> tokens, List<double> timestamps, double windowSeconds) {
  if (tokens.isEmpty || tokens.length != timestamps.length) return const [];
  final starts = <double>[];
  final texts = <StringBuffer>[];
  for (var i = 0; i < tokens.length; i++) {
    final token = tokens[i];
    final opens = token.startsWith(' ') || token.startsWith('▁');
    if (opens || texts.isEmpty) {
      starts.add(timestamps[i]);
      texts.add(StringBuffer());
    }
    texts.last.write(token.replaceAll('▁', ' '));
  }
  final words = <OnDeviceWord>[];
  for (var i = 0; i < texts.length; i++) {
    final text = texts[i].toString().trim();
    if (text.isEmpty) continue;
    final start = starts[i].clamp(0.0, windowSeconds);
    final lastToken = i + 1 < starts.length ? starts[i + 1] : (timestamps.last + 0.6);
    final end = lastToken.clamp(start, windowSeconds);
    words.add(OnDeviceWord(text, start, end));
  }
  return words;
}

/// The sherpa-onnx recognizer config for [spec] installed in [dir].
sherpa.OfflineRecognizerConfig sherpaConfigFor(AsrModelSpec spec, String dir, String language,
    {int threads = sherpaDecodeThreads}) {
  String path(String suffix) => '$dir/${spec.file(suffix).name}';
  final tokens = path('tokens.txt');
  switch (spec.id) {
    case AsrModelId.parakeetV3:
      return sherpa.OfflineRecognizerConfig(
        model: sherpa.OfflineModelConfig(
          transducer: sherpa.OfflineTransducerModelConfig(
            encoder: path('encoder.int8.onnx'),
            decoder: path('decoder.int8.onnx'),
            joiner: path('joiner.int8.onnx'),
          ),
          tokens: tokens,
          modelType: 'nemo_transducer',
          numThreads: threads,
          debug: false,
        ),
      );
    case AsrModelId.senseVoice:
      return sherpa.OfflineRecognizerConfig(
        model: sherpa.OfflineModelConfig(
          senseVoice: sherpa.OfflineSenseVoiceModelConfig(
            model: path('model.int8.onnx'),
            language: senseVoiceLanguageHint(language),
            useInverseTextNormalization: true,
          ),
          tokens: tokens,
          numThreads: threads,
          debug: false,
        ),
      );
    case AsrModelId.whisperSmall:
    case AsrModelId.whisperBase:
      return sherpa.OfflineRecognizerConfig(
        model: sherpa.OfflineModelConfig(
          whisper: sherpa.OfflineWhisperModelConfig(
            encoder: path('encoder.int8.onnx'),
            decoder: path('decoder.int8.onnx'),
            language: whisperLanguageHint(language),
            task: 'transcribe',
          ),
          tokens: tokens,
          numThreads: threads,
          debug: false,
        ),
      );
  }
}

class _WorkerStart {
  const _WorkerStart(this.reply, this.spec, this.dir, this.language);
  final SendPort reply;
  final AsrModelId spec;
  final String dir;
  final String language;
}

/// One recognizer in a worker isolate, loaded once and reused for every window of a run, so the
/// UI isolate never blocks on a decode. The runner calls [transcribe] one window at a time.
class SherpaBatchEngine {
  SherpaBatchEngine._(this.spec, this._isolate, this._requests, this._replies);

  final AsrModelSpec spec;
  final Isolate _isolate;
  final SendPort _requests;
  final StreamIterator<dynamic> _replies;
  bool _closed = false;

  /// Whisper writes `[Music]`-style annotations and fillers on near-silence; the same gate the live
  /// whisper.cpp provider uses drops them.
  final OnDeviceTranscriptQualityGate _whisperGate = OnDeviceTranscriptQualityGate();

  /// Loads [spec] from [dir]. Throws (audio stays queued) when the native library or model fails.
  static Future<SherpaBatchEngine> open(AsrModelSpec spec, String dir, {required String language}) async {
    requireCompatibleOnnx();
    final port = ReceivePort();
    final replies = StreamIterator<dynamic>(port);
    final isolate = await Isolate.spawn(_worker, _WorkerStart(port.sendPort, spec.id, dir, language),
        onError: port.sendPort, onExit: port.sendPort, debugName: 'sherpa-asr');
    if (!await replies.moveNext()) throw StateError('Speech engine did not start');
    final first = replies.current;
    if (first is! SendPort) {
      isolate.kill(priority: Isolate.immediate);
      port.close();
      throw StateError('Speech engine failed to load: $first');
    }
    return SherpaBatchEngine._(spec, isolate, first, replies);
  }

  /// Decodes one window (WAV, at most 30 seconds). [language] is fixed when the engine opens.
  Future<OnDeviceBatchResult> transcribe(Uint8List wav, {required String language}) async {
    if (_closed) throw StateError('Speech engine closed');
    _requests.send(TransferableTypedData.fromList([wav]));
    if (!await _replies.moveNext()) throw StateError('Speech engine stopped');
    final reply = _replies.current;
    if (reply is! List || reply.isEmpty || reply.first != 'ok') {
      throw StateError('Speech engine failed: $reply');
    }
    var text = (reply[1] as String).trim();
    if (spec.id == AsrModelId.whisperSmall || spec.id == AsrModelId.whisperBase) {
      text = _whisperGate.filter(text, audioData: wav) ?? '';
    }
    final tokens = (reply[2] as List).cast<String>();
    final timestamps = (reply[3] as List).cast<double>();
    final seconds = reply[4] as double;
    final words = spec.id == AsrModelId.parakeetV3 ? wordsFromTokens(tokens, timestamps, seconds) : <OnDeviceWord>[];
    return OnDeviceBatchResult(engine: spec.engine, text: text, words: words);
  }

  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    _requests.send(null);
    // The worker frees the recognizer and exits; never wait on a stuck native call.
    final exited = await _replies.moveNext().timeout(const Duration(seconds: 5), onTimeout: () => false);
    if (!exited) _isolate.kill(priority: Isolate.immediate);
    await _replies.cancel();
  }

  static void _worker(_WorkerStart start) {
    final sherpa.OfflineRecognizer recognizer;
    try {
      sherpa.initBindings();
      recognizer = sherpa.OfflineRecognizer(sherpaConfigFor(asrModelSpec(start.spec), start.dir, start.language));
    } catch (e) {
      start.reply.send('load: $e');
      return;
    }
    final port = ReceivePort();
    start.reply.send(port.sendPort);
    port.listen((message) {
      if (message == null) {
        recognizer.free();
        port.close();
        return;
      }
      try {
        final pcm = decodePcm16Wav((message as TransferableTypedData).materialize().asUint8List());
        final stream = recognizer.createStream();
        try {
          stream.acceptWaveform(samples: pcm.samples, sampleRate: pcm.sampleRate);
          recognizer.decode(stream);
          final result = recognizer.getResult(stream);
          start.reply.send(['ok', result.text, result.tokens, result.timestamps, pcm.seconds]);
        } finally {
          stream.free();
        }
      } catch (e) {
        start.reply.send(['error', '$e']);
      }
    });
  }
}
