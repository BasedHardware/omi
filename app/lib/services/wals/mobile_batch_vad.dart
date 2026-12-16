import 'dart:ffi' as ffi;
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:flutter/foundation.dart';
import 'package:omi/services/on_device/android_onnx_compatibility.dart';
import 'package:flutter/services.dart';
import 'package:onnxruntime_v2/onnxruntime_v2.dart';
import 'package:opus_dart/opus_dart.dart';

/// VAD sees a decoded COPY; the archive always receives original Opus bytes.
/// One native inference worker, 512 samples at 16kHz. Unknown/error is speech
/// for scheduling, never a reason to discard audio or delay it indefinitely.
abstract interface class MobileBatchVad {
  Future<double> probability(List<int> opus);
  Future<void> close();
}

class SileroMobileBatchVad implements MobileBatchVad {
  SileroMobileBatchVad._(this._decode, this._step, this._release);

  /// [decode] returns 16 kHz mono PCM for one packet. [step] scores one
  /// 576-sample window (64 context + 512 new) and advances its own recurrent
  /// state only when it returns a finite probability.
  @visibleForTesting
  factory SileroMobileBatchVad.forTesting(
          {required Int16List Function(Uint8List opus) decode,
          required Future<double> Function(Float32List window) step}) =>
      SileroMobileBatchVad._(decode, step, () async {});

  static Future<SileroMobileBatchVad> load() async {
    requireCompatibleOnnx();
    final model = await rootBundle.load('assets/models/silero_vad.onnx');
    final options = OrtSessionOptions()
      ..setIntraOpNumThreads(1)
      ..setInterOpNumThreads(1);
    OrtSession? session;
    _SileroStep? step;
    try {
      session = OrtSession.fromBuffer(model.buffer.asUint8List(), options);
      step = _SileroStep(session);
      final decoder = SimpleOpusDecoder(sampleRate: 16000, channels: 1);
      final opened = session, steps = step;
      return SileroMobileBatchVad._((opus) => decoder.decode(input: opus), steps.run, () async {
        decoder.destroy();
        await opened.release();
        steps.release();
        options.release();
      });
    } catch (_) {
      await session?.release();
      step?.release();
      options.release();
      rethrow;
    }
  }

  static const _context = 64, _samples = 512;

  final Int16List Function(Uint8List) _decode;
  final Future<double> Function(Float32List) _step;
  final Future<void> Function() _release;

  // The model input, reused for every window: 64 context samples, then 512
  // new ones. After a window its last 64 samples become the next context.
  final Float32List _window = Float32List(_context + _samples);

  // Decoded samples not yet in a window, scaled as `sample / 32768.0`. Holds
  // under 512 leftover samples plus one packet (an Opus packet is at most
  // 120 ms, 1,920 samples), so it never grows in practice.
  Float32List _pcm = Float32List(4096);
  int _pcmLength = 0;

  /// Typed sample buffers created so far. Steady capture allocates none.
  @visibleForTesting
  int pcmBufferAllocations = 1;

  @override
  Future<double> probability(List<int> opus) async {
    // The decoder copies its input into native memory before it returns, so a
    // packet that is already typed is passed as is.
    final pcm = _decode(opus is Uint8List ? opus : Uint8List.fromList(opus));
    _append(pcm);
    double result = 0;
    var start = 0;
    try {
      while (_pcmLength - start >= _samples) {
        _window.setRange(_context, _context + _samples, _pcm, start);
        start += _samples;
        try {
          final probability = await _step(_window);
          if (probability > result) result = probability;
        } finally {
          // The context advances whether or not the window scored, as before.
          _window.setRange(0, _context, _window, _samples);
        }
      }
    } finally {
      _pcm.setRange(0, _pcmLength - start, _pcm, start);
      _pcmLength -= start;
    }
    return result;
  }

  void _append(Int16List pcm) {
    final length = _pcmLength + pcm.length;
    if (length > _pcm.length) {
      _pcm = Float32List(length * 2)..setRange(0, _pcmLength, _pcm);
      pcmBufferAllocations++;
    }
    for (var i = 0; i < pcm.length; i++) {
      _pcm[_pcmLength + i] = pcm[i] / 32768.0;
    }
    _pcmLength = length;
  }

  @override
  Future<void> close() => _release();
}

// ORT's GetTensorMutableData, typed with dart:ffi pointers only.
final _tensorData = OrtEnv.instance.ortApiPtr.ref.GetTensorMutableData
    .cast<
        ffi.NativeFunction<ffi.Pointer<ffi.Void> Function(ffi.Pointer<ffi.Void>, ffi.Pointer<ffi.Pointer<ffi.Void>>)>>()
    .asFunction<ffi.Pointer<ffi.Void> Function(ffi.Pointer<ffi.Void>, ffi.Pointer<ffi.Pointer<ffi.Void>>)>();

/// One Silero inference per window. The input and state tensors, the constant
/// sample-rate tensor and the run options live as long as the session: ORT
/// reads tensor data in place, so each window is written straight into the
/// input buffer and each new state straight into the state buffer.
class _SileroStep {
  _SileroStep(this._session) {
    _inputData = _floats(_input).asTypedList(_inputLength);
    _stateData = _floats(_state).asTypedList(_stateLength);
  }

  static const _inputLength = 576, _stateLength = 256;

  final OrtSession _session;
  final _input = OrtValueTensor.createTensorWithDataList(Float32List(_inputLength), [1, _inputLength]);
  final _state = OrtValueTensor.createTensorWithDataList(Float32List(_stateLength), [2, 1, 128]);
  final _rate = OrtValueTensor.createTensorWithDataList(Int64List.fromList([16000]), []);
  final _options = OrtRunOptions();
  final _out = calloc<ffi.Pointer<ffi.Void>>();
  late final Float32List _inputData;
  late final Float32List _stateData;
  late final _inputs = <String, OrtValue>{'input': _input, 'state': _state, 'sr': _rate};

  ffi.Pointer<ffi.Float> _floats(OrtValue value) {
    OrtStatus.checkOrtStatus(_tensorData(value.ptr.cast(), _out).cast());
    return _out.value.cast<ffi.Float>();
  }

  Future<double> run(Float32List window) async {
    _inputData.setAll(0, window);
    List<OrtValue?>? outputs;
    try {
      outputs = await _session.runAsync(_options, _inputs);
      if (outputs == null || outputs.length < 2) throw StateError('Missing Silero outputs');
      final probability = _floats(outputs[0]!)[0];
      if (!probability.isFinite) throw StateError('Invalid Silero probability');
      // Row-major [2, 1, 128], the same order the nested output list had.
      final next = _floats(outputs[1]!);
      for (var i = 0; i < _stateLength; i++) {
        _stateData[i] = next[i];
      }
      return probability;
    } finally {
      for (final output in outputs ?? const <OrtValue?>[]) {
        output?.release();
      }
    }
  }

  void release() {
    _input.release();
    _state.release();
    _rate.release();
    _options.release();
    calloc.free(_out);
  }
}
