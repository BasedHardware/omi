import 'dart:async';
import 'dart:isolate';
import 'dart:math';

import 'package:crypto/crypto.dart';

import 'package:flutter/foundation.dart';
import 'package:sherpa_onnx/sherpa_onnx.dart' as sherpa;

import 'package:omi/services/on_device/android_onnx_compatibility.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_tuning.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:omi/services/sockets/on_device_transcript_quality_gate.dart';
import 'package:omi/utils/audio/wav_bytes.dart';
import 'package:omi/utils/isolate_parent_exit.dart';
import 'package:omi/utils/logger.dart';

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

/// Reads one bounded native decode window from a canonical mono PCM16 WAV.
PcmSamples decodePcm16Wav(Uint8List bytes, {AsrModelId model = AsrModelId.parakeetV3}) {
  final (pcm, rate) = _readWav(bytes);
  return _decodePcm(pcm, rate, model);
}

/// Server-held WAVs can contain longer audio and trailing RIFF metadata.
(Uint8List, int) _readWav(Uint8List bytes) {
  if (bytes.length < 44) throw const FormatException('WAV too short');
  final header = ByteData.sublistView(bytes);
  bool tag(int offset, String value) => String.fromCharCodes(bytes.sublist(offset, offset + 4)) == value;
  final rate = header.getUint32(24, Endian.little);
  final length = header.getUint32(40, Endian.little);
  if (!tag(0, 'RIFF') ||
      !tag(8, 'WAVE') ||
      !tag(12, 'fmt ') ||
      !tag(36, 'data') ||
      header.getUint32(4, Endian.little) != bytes.length - 8 ||
      header.getUint32(16, Endian.little) != 16 ||
      header.getUint16(20, Endian.little) != 1 ||
      header.getUint16(22, Endian.little) != 1 ||
      rate < 8000 ||
      rate > 48000 ||
      header.getUint32(28, Endian.little) != rate * 2 ||
      header.getUint16(32, Endian.little) != 2 ||
      header.getUint16(34, Endian.little) != 16 ||
      length == 0 ||
      length.isOdd ||
      length > bytes.length - 44) {
    throw const FormatException('Invalid mono PCM16 WAV');
  }
  return (Uint8List.sublistView(bytes, 44, 44 + length), rate);
}

class SherpaShortWindow extends FormatException {
  const SherpaShortWindow() : super('PCM too short for a speech frame');
}

// Parakeet needs half a 10 ms feature shift to produce even one frame.
// Below that, ONNX can throw across the native boundary and abort the app.
int _minimumSamples(int rate) => (rate + 199) ~/ 200;

/// Keep the last two windows of a long WAV decodable without padding or losing samples.
Iterable<({int offset, Uint8List bytes})> sherpaPcmWindows(Uint8List audio, int rate,
    {AsrModelId model = AsrModelId.parakeetV3}) sync* {
  if (rate <= 0) throw const FormatException('Invalid sample rate');
  final maxBytes = rate * 2 * OnDeviceTuning.decodeChunkSeconds;
  for (var offset = 0; offset < audio.length;) {
    var end = min(offset + maxBytes, audio.length);
    final tail = audio.length - end;
    if (model == AsrModelId.parakeetV3 && tail > 0 && tail < 2 * _minimumSamples(rate)) {
      end -= 2 * ((rate + 99) ~/ 100);
    }
    yield (offset: offset, bytes: Uint8List.sublistView(audio, offset, end));
    offset = end;
  }
}

PcmSamples _decodePcm(Uint8List bytes, int rate, AsrModelId model) {
  if (model == AsrModelId.parakeetV3 && bytes.length < 2 * _minimumSamples(rate)) {
    throw const SherpaShortWindow();
  }
  if (bytes.length > rate * 2 * OnDeviceTuning.decodeChunkSeconds) {
    throw const FormatException('WAV exceeds the native decode window');
  }
  final pcm = ByteData.sublistView(bytes);
  final samples = Float32List(bytes.length ~/ 2);
  for (var i = 0; i < samples.length; i++) {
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
  const _WorkerStart(this.reply, this.parent, this.spec, this.dir, this.language, this.guard);
  final SendPort reply;
  final Isolate parent;
  final AsrModelId spec;
  final String dir;
  final String language;
  final SherpaDecodeGuard? guard;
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

  static Future<void> checkModel(AsrModelSpec spec, SherpaDecodeGuard guard) async {
    try {
      await guard.checkModel();
    } on SherpaDecodeQuarantined catch (error) {
      _throwWorkerFailure(error, spec);
    }
  }

  /// Loads [spec] from [dir]. Throws (audio stays queued) when the native library or model fails.
  static Future<SherpaBatchEngine> open(AsrModelSpec spec, String dir,
      {required String language, SherpaDecodeGuard? guard}) async {
    requireCompatibleOnnx();
    final port = ReceivePort();
    final replies = StreamIterator<dynamic>(port);
    Isolate? isolate;
    try {
      isolate = await Isolate.spawn(
          _worker, _WorkerStart(port.sendPort, Isolate.current, spec.id, dir, language, guard),
          onError: port.sendPort, onExit: port.sendPort, debugName: 'sherpa-asr');
      if (!await replies.moveNext()) throw StateError('Speech engine did not start');
      final first = replies.current;
      if (first is! SendPort) _throwWorkerFailure(first, spec);
      return SherpaBatchEngine._(spec, isolate, first, replies);
    } catch (_) {
      isolate?.kill(priority: Isolate.immediate);
      port.close();
      await replies.cancel();
      rethrow;
    }
  }

  /// The engine's language is fixed when it opens. Longer recordings are decoded in bounded windows.
  Future<OnDeviceBatchResult> transcribe(Uint8List wav, {required String language, bool allowLongAudio = false}) async {
    if (_closed) throw StateError('Speech engine closed');
    _requests.send((TransferableTypedData.fromList([wav]), allowLongAudio));
    if (!await _replies.moveNext()) throw StateError('Speech engine stopped');
    final reply = _replies.current;
    if (reply is OnDeviceBatchResult) return reply;
    _throwWorkerFailure(reply, spec);
  }

  static Never _throwWorkerFailure(Object? reply, AsrModelSpec spec) {
    if (reply is SherpaDecodeQuarantined) {
      Logger.warning({
        'event': 'sherpa_decode_quarantined',
        'model': spec.id.name,
        'revision': spec.revision,
        'scope': reply.scope.name,
      });
      throw reply;
    }
    if (reply is FormatException) throw reply;
    throw StateError('Speech engine failed: $reply');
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

  static Future<void> _worker(_WorkerStart start) async {
    final spec = asrModelSpec(start.spec);
    final sherpa.OfflineRecognizer recognizer;
    try {
      await start.guard?.checkModel();
      sherpa.initBindings();
      recognizer = sherpa.OfflineRecognizer(sherpaConfigFor(spec, start.dir, start.language));
    } on SherpaDecodeQuarantined catch (error) {
      start.reply.send(error);
      return;
    } catch (error) {
      start.reply.send('load: $error');
      return;
    }
    final isWhisper = spec.id == AsrModelId.whisperSmall || spec.id == AsrModelId.whisperBase;
    final whisperGate = isWhisper ? OnDeviceTranscriptQualityGate() : null;
    // Also ends when a destroyed engine never sends null, so the recognizer and the isolate group go too.
    final port = WorkerPort(start.parent);
    start.reply.send(port.sendPort);
    try {
      await for (final message in port.requests) {
        try {
          final (buffer, allowLongAudio) = message as (TransferableTypedData, bool);
          final (audio, rate) = _readWav(buffer.materialize().asUint8List());
          final windowBytes = rate * 2 * OnDeviceTuning.decodeChunkSeconds;
          if (!allowLongAudio && audio.length > windowBytes) {
            throw const FormatException('WAV exceeds the native decode window');
          }
          final texts = <String>[];
          final words = <OnDeviceWord>[];
          for (final (:offset, bytes: window) in sherpaPcmWindows(audio, rate, model: spec.id)) {
            final pcm = _decodePcm(window, rate, spec.id);
            sherpa.OfflineRecognizerResult decode() {
              final stream = recognizer.createStream();
              try {
                stream.acceptWaveform(samples: pcm.samples, sampleRate: pcm.sampleRate);
                recognizer.decode(stream);
                return recognizer.getResult(stream);
              } finally {
                stream.free();
              }
            }

            final guard = start.guard;
            final result = guard == null ? decode() : await guard.decode('$rate:${sha256.convert(window)}', decode);
            var text = result.text.trim();
            if (whisperGate != null) {
              final windowWav = WavBytes.fromPcm(window, sampleRate: rate, numChannels: 1).asBytes();
              text = whisperGate.filter(text, audioData: windowWav) ?? '';
            }
            if (text.isNotEmpty) texts.add(text);
            var localWords = spec.id == AsrModelId.parakeetV3
                ? wordsFromTokens(result.tokens, result.timestamps, pcm.seconds)
                : <OnDeviceWord>[];
            if (audio.length > windowBytes && localWords.isEmpty && text.isNotEmpty) {
              localWords = [OnDeviceWord(text, 0, pcm.seconds)];
            }
            final secondsOffset = offset / (rate * 2);
            words.addAll(localWords
                .map((word) => OnDeviceWord(word.text, word.start + secondsOffset, word.end + secondsOffset)));
          }
          start.reply.send(OnDeviceBatchResult(engine: spec.engine, text: texts.join(' '), words: words));
        } on SherpaDecodeQuarantined catch (error) {
          start.reply.send(error);
        } on FormatException catch (error) {
          start.reply.send(error);
        } catch (error) {
          start.reply.send('decode: $error');
        }
      }
    } finally {
      recognizer.free();
      port.close();
    }
  }
}
