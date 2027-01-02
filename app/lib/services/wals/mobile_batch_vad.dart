import 'dart:async';
import 'dart:ffi' as ffi;
import 'dart:isolate';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:flutter/foundation.dart';
import 'package:omi/services/on_device/android_onnx_compatibility.dart';
import 'package:omi/utils/isolate_parent_exit.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/utils/logger.dart';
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
  SileroMobileBatchVad._(this._decode, this._step, this._destroyDecoder, this._releaseNative, this.runTimeout);

  /// [decode] returns 16 kHz mono PCM for one packet. [step] scores one
  /// 576-sample window (64 context + 512 new) and advances its own recurrent
  /// state only when it returns a finite probability. [release] frees what
  /// [step] reads and writes; it runs once, after the last [step] returns.
  @visibleForTesting
  factory SileroMobileBatchVad.forTesting(
          {required Int16List Function(Uint8List opus) decode,
          required Future<double> Function(Float32List window) step,
          Future<void> Function()? release,
          Duration runTimeout = defaultRunTimeout}) =>
      SileroMobileBatchVad._(decode, step, () {}, release ?? () async {}, runTimeout);

  /// The bound onnxruntime_v2 put on one run before this owned the worker.
  static const defaultRunTimeout = Duration(seconds: 60);

  static Future<SileroMobileBatchVad> load({bool Function()? canStart, String trigger = 'direct'}) async {
    requireCompatibleOnnx();
    final model = await rootBundle.load('assets/models/silero_vad.onnx');
    // The phone may have locked while the asset was being read.
    if (canStart != null && !canStart()) throw StateError('Silero VAD startup deferred');
    return acquireOrRelease((releases) async {
      final options = OrtSessionOptions();
      releases.add(options.release);
      options
        ..setIntraOpNumThreads(1)
        ..setInterOpNumThreads(1);
      if (defaultTargetPlatform == TargetPlatform.iOS) {
        final foreground = ListenClientState.instance.value.foreground;
        final log = foreground ? Logger.info : Logger.warning;
        log('[ONNX VAD] init owner=MobileStandardBatch trigger=$trigger foreground=$foreground');
      }
      final session = OrtSession.fromBuffer(model.buffer.asUint8List(), options);
      releases.add(() => unawaited(session.release()));
      final step = await _SileroStep.open(session);
      releases.add(step.release);
      final decoder = SimpleOpusDecoder(sampleRate: 16000, channels: 1);
      return SileroMobileBatchVad._((opus) => decoder.decode(input: opus), step.run, decoder.destroy, () async {
        step.release();
        await session.release();
        options.release();
      }, defaultRunTimeout);
    });
  }

  static const _context = 64, _samples = 512;

  final Int16List Function(Uint8List) _decode;
  final void Function() _destroyDecoder;
  final Future<void> Function() _releaseNative;
  final Duration runTimeout;

  // Null once retired by a timed-out run or close: nothing calls it again, so
  // nothing writes into the buffers a late native run may still be using.
  Future<double> Function(Float32List)? _step;

  // The run that has not yet returned, if any. Native resources outlive it.
  Future<void>? _running;
  Future<void>? _closing;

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
    if (_step == null) throw StateError('Silero VAD is closed or retired after a timed-out run');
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
          final probability = await _score();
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

  Future<double> _score() async {
    final step = _step;
    if (step == null) throw StateError('Silero VAD is closed or retired after a timed-out run');
    final run = step(_window);
    _running = run.then<void>((_) {}, onError: (Object _) {});
    try {
      final probability = await run.timeout(runTimeout);
      _running = null;
      return probability;
    } on TimeoutException {
      // Native inference may still be reading the input and writing the state.
      // Retire the step and close now: [close] releases them once that run
      // returns, even if the owner keeps this VAD until it re-initializes.
      _step = null;
      unawaited(close());
      rethrow;
    } catch (_) {
      _running = null;
      rethrow;
    }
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

  /// Idempotent: re-authorization and dispose can both close the same VAD.
  @override
  Future<void> close() => _closing ??= _close();

  Future<void> _close() async {
    _step = null;
    _destroyDecoder();
    final running = _running;
    if (running == null) return _releaseNative();
    // Do not wait on a run that may never return; free its memory when it does.
    // A native run that never returns keeps its worker, session and buffers for
    // the life of the process: bounded to one step per stuck run, and freeing
    // them under it would be a use-after-free.
    unawaited(running.then((_) => _releaseNative()));
  }
}

/// Runs [acquire]; if it throws, calls every release it registered, newest
/// first, then rethrows. A partly built native resource set never leaks.
@visibleForTesting
Future<T> acquireOrRelease<T>(Future<T> Function(List<void Function()> releases) acquire) async {
  final releases = <void Function()>[];
  try {
    return await acquire(releases);
  } catch (_) {
    for (final release in releases.reversed) {
      release();
    }
    rethrow;
  }
}

// ORT's GetTensorMutableData, typed with dart:ffi pointers only.
final _tensorData = OrtEnv.instance.ortApiPtr.ref.GetTensorMutableData
    .cast<
        ffi.NativeFunction<ffi.Pointer<ffi.Void> Function(ffi.Pointer<ffi.Void>, ffi.Pointer<ffi.Pointer<ffi.Void>>)>>()
    .asFunction<ffi.Pointer<ffi.Void> Function(ffi.Pointer<ffi.Void>, ffi.Pointer<ffi.Pointer<ffi.Void>>)>();

ffi.Pointer<ffi.Float> _floats(OrtValue value, ffi.Pointer<ffi.Pointer<ffi.Void>> out) {
  OrtStatus.checkOrtStatus(_tensorData(value.ptr.cast(), out).cast());
  return out.value.cast<ffi.Float>();
}

const _inputLength = 576, _stateLength = 256;

/// One Silero inference per window on a worker isolate this class owns. The
/// input, state and sample-rate tensors and the run options live as long as
/// the session: ORT reads tensor data in place, so each window is written
/// straight into the input buffer and the worker writes each new state
/// straight into the state buffer. The worker has no timeout of its own, so a
/// reply always means the native run has returned; [release] is only called
/// after that.
class _SileroStep {
  _SileroStep._(this._inputData, this._requests, this._replies, this._resources);

  static Future<_SileroStep> open(OrtSession session) => acquireOrRelease((releases) async {
        final input = OrtValueTensor.createTensorWithDataList(Float32List(_inputLength), [1, _inputLength]);
        releases.add(input.release);
        final state = OrtValueTensor.createTensorWithDataList(Float32List(_stateLength), [2, 1, 128]);
        releases.add(state.release);
        final rate = OrtValueTensor.createTensorWithDataList(Int64List.fromList([16000]), []);
        releases.add(rate.release);
        final options = OrtRunOptions();
        releases.add(options.release);
        final out = calloc<ffi.Pointer<ffi.Void>>();
        releases.add(() => calloc.free(out));
        final inputData = _floats(input, out).asTypedList(_inputLength);
        final replies = ReceivePort('silero_vad_replies');
        releases.add(replies.close);
        final messages = StreamIterator<Object?>(replies);
        await Isolate.spawn(
            _sileroWorker,
            (
              replies.sendPort,
              Isolate.current,
              session.address,
              options.address,
              input.address,
              state.address,
              rate.address
            ),
            // A worker that dies sends null, so no caller waits on it forever.
            onExit: replies.sendPort,
            debugName: 'silero_vad');
        if (!await messages.moveNext() || messages.current is! SendPort) {
          throw StateError('Silero worker did not start');
        }
        return _SileroStep._(inputData, messages.current as SendPort, messages, [...releases]);
      });

  final Float32List _inputData;
  final SendPort _requests;
  final StreamIterator<Object?> _replies;
  final List<void Function()> _resources;

  Future<double> run(Float32List window) async {
    _inputData.setAll(0, window);
    _requests.send(true);
    if (!await _replies.moveNext()) throw StateError('Silero worker stopped');
    final reply = _replies.current;
    if (reply is double) return reply;
    throw StateError('Silero run failed: $reply');
  }

  /// Only while the worker is idle: it has replied to every request.
  void release() {
    // The worker frees its own allocation, closes its port and exits.
    _requests.send(null);
    for (final release in _resources.reversed) {
      release();
    }
  }
}

/// The worker's out-pointer and its view of the state tensor's data. The
/// shutdown message frees [out]; if the lookup throws first, it is freed here.
@visibleForTesting
(ffi.Pointer<ffi.Pointer<ffi.Void>>, Float32List) workerStateBuffer(
    ffi.Pointer<ffi.Float> Function(ffi.Pointer<ffi.Pointer<ffi.Void>> out) lookup,
    {ffi.Allocator allocator = calloc}) {
  final out = allocator<ffi.Pointer<ffi.Void>>();
  try {
    return (out, lookup(out).asTypedList(_stateLength));
  } catch (_) {
    allocator.free(out);
    rethrow;
  }
}

/// Runs synchronously on the worker, one request at a time, so a reply is sent
/// only after the native run has returned. Replies with the probability or an
/// error string; the state advances only on a finite probability.
void _sileroWorker((SendPort, Isolate, int, int, int, int, int) setup) {
  final (replies, parent, sessionAddress, optionsAddress, inputAddress, stateAddress, rateAddress) = setup;
  final session = OrtSession.fromAddress(sessionAddress);
  final options = OrtRunOptions.fromAddress(optionsAddress);
  final state = OrtValueTensor.fromAddress(stateAddress);
  final inputs = <String, OrtValue>{
    'input': OrtValueTensor.fromAddress(inputAddress),
    'state': state,
    'sr': OrtValueTensor.fromAddress(rateAddress),
  };
  final (out, stateData) = workerStateBuffer((out) => _floats(state, out));
  // Also ends when a destroyed engine never sends null, so the isolate group can go.
  final requests = WorkerPort(parent);
  requests.requests.listen((request) {
    Object reply;
    List<OrtValue?>? outputs;
    try {
      outputs = session.run(options, inputs);
      if (outputs.length < 2) throw StateError('Missing Silero outputs');
      final probability = _floats(outputs[0]!, out)[0];
      if (!probability.isFinite) throw StateError('Invalid Silero probability');
      // Row-major [2, 1, 128], the same order the nested output list had.
      final next = _floats(outputs[1]!, out);
      for (var i = 0; i < _stateLength; i++) {
        stateData[i] = next[i];
      }
      reply = probability;
    } catch (error) {
      reply = '$error';
    } finally {
      for (final output in outputs ?? const <OrtValue?>[]) {
        output?.release();
      }
    }
    // Sent last: once main has the reply, this worker touches no native memory.
    replies.send(reply);
  }, onDone: () {
    calloc.free(out);
    requests.close();
    // A destroyed engine never runs [_SileroStep.release] or the VAD's close, so
    // nothing else frees these. After a null request the parent frees them
    // itself, so they are freed here only when the parent exited.
    if (requests.parentExited) {
      options.release();
      for (final tensor in inputs.values) {
        tensor.release();
      }
      unawaited(session.release());
    }
  });
  replies.send(requests.sendPort);
}
