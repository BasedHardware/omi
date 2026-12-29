import 'dart:async';
import 'dart:ffi' as ffi;
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:ffi/ffi.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/wal.dart';

// A deterministic stand-in for Silero with the same contract: float32 window
// and state in, float32 probability and next state out. The probability
// depends on the context, the new samples and the state, and the next state
// rotates, so any change to window contents, context carry or state order
// changes every later output. A window whose first new sample is full scale
// scores NaN, the model-failure path.
(double, Float32List) _model(Float32List window, Float32List state) {
  if (window[64] == 32767 / 32768) return (double.nan, Float32List(256));
  var energy = 0.0;
  for (var i = 0; i < window.length; i++) {
    energy += window[i] * window[i];
  }
  var memory = 0.0;
  for (var i = 0; i < state.length; i++) {
    memory += state[i] * (i + 1);
  }
  final probability = Float32List(1)..[0] = (energy / window.length * 30 + memory.abs() / 4096).clamp(0.0, 1.0);
  final next = Float32List(256);
  for (var i = 0; i < 256; i++) {
    next[i] = state[(i + 1) % 256] * 0.5 + window[i] + window[575 - i] * 0.25;
  }
  return (probability[0], next);
}

/// The pre-change SileroMobileBatchVad.probability, kept verbatim except that
/// the ONNX tensors and run are replaced by [_model] over the same float32 data.
class _LegacyVad implements MobileBatchVad {
  _LegacyVad(this._decode);
  final Int16List Function(Uint8List) _decode;
  final List<double> _samples = [];
  Float32List _state = Float32List(256);
  Float32List _context = Float32List(64);
  final windows = <Float32List>[];

  @override
  Future<double> probability(List<int> opus) async {
    final pcm = _decode(Uint8List.fromList(opus));
    _samples.addAll(pcm.map((value) => value / 32768.0));
    double result = 0;
    while (_samples.length >= 512) {
      final window = Float32List(576)
        ..setRange(0, 64, _context)
        ..setRange(64, 576, _samples.take(512));
      _samples.removeRange(0, 512);
      _context = Float32List.fromList(window.sublist(512));
      // createTensorWithDataList copies the float32 data into the tensor.
      final input = Float32List.fromList(window);
      final state = Float32List.fromList(_state);
      windows.add(input);
      await Future<void>.delayed(Duration.zero);
      final (raw, nextState) = _model(input, state);
      // OrtValueTensor.value: nested lists of doubles, [1, 1] and [2, 1, 128].
      final outputs = [
        [
          [raw]
        ],
        [
          for (var plane = 0; plane < 2; plane++)
            [
              [for (var k = 0; k < 128; k++) nextState[plane * 128 + k]]
            ]
        ],
      ];
      final probability = (outputs[0] as List)[0][0] as double;
      if (!probability.isFinite) throw StateError('Invalid Silero probability');
      if (probability > result) result = probability;
      _state = Float32List.fromList((outputs[1] as List)
          .expand((plane) => (plane as List).expand((row) => List<double>.from(row as List)))
          .toList());
    }
    return result;
  }

  @override
  Future<void> close() async {}
}

/// The new step contract around the same [_model]: it owns its float32 state
/// and advances it only on a finite probability.
class _Step {
  final Float32List state = Float32List(256);
  final windows = <Float32List>[];
  final seen = <Float32List>{};
  Completer<void>? gate;
  int calls = 0;

  Future<double> call(Float32List window) async {
    calls++;
    seen.add(window);
    windows.add(Float32List.fromList(window));
    await Future<void>.delayed(Duration.zero);
    if (gate != null) await gate!.future;
    final (probability, next) = _model(window, state);
    if (!probability.isFinite) throw StateError('Invalid Silero probability');
    state.setAll(0, next);
    return probability;
  }
}

/// Fake Opus: byte 0 is the kind (1 speech, 0 silence, 2 NaN-provoking),
/// bytes 1-2 the sample count, bytes 3-4 a sequence number.
Int16List Function(Uint8List) _decoder({List<Uint8List>? inputs}) => (Uint8List opus) {
      inputs?.add(opus);
      final kind = opus[0];
      final count = opus[1] | (opus[2] << 8);
      final sequence = opus[3] | (opus[4] << 8);
      final pcm = Int16List(count);
      for (var i = 0; i < count; i++) {
        final t = sequence * count + i;
        pcm[i] = switch (kind) {
          1 => (9000 * math.sin(2 * math.pi * 210 * t / 16000) + 3000 * math.sin(t * 0.37)).round(),
          2 => 32767,
          _ => ((t * 7919) % 97) - 48,
        };
      }
      return pcm;
    };

Uint8List _packet(int kind, int samples, int sequence) =>
    Uint8List.fromList([kind, samples & 0xff, samples >> 8, sequence & 0xff, (sequence >> 8) & 0xff]);

/// One packet per 10 ms (160 samples) for 60 s.
List<Uint8List> _pattern(String name) => [
      for (var i = 0; i < 6000; i++)
        _packet(
            switch (name) {
              'speech' => 1,
              'silence' => 0,
              _ => (i ~/ 250).isEven ? 1 : 0, // alternating 2.5 s
            },
            160,
            i),
    ];

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('locking during the asset read defers native session creation', () async {
    var foreground = true;
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMessageHandler('flutter/assets', (_) async {
      foreground = false;
      return ByteData(1);
    });
    addTearDown(() => messenger.setMockMessageHandler('flutter/assets', null));
    await expectLater(SileroMobileBatchVad.load(canStart: () => foreground),
        throwsA(isA<StateError>().having((e) => e.message, 'message', 'Silero VAD startup deferred')));
  });

  group('window and state parity with the previous implementation', () {
    for (final name in ['speech', 'silence', 'alternating']) {
      test('60 s of $name: identical probabilities and windows, one reused window, flat buffers', () async {
        final packets = _pattern(name);
        final legacy = _LegacyVad(_decoder());
        final step = _Step();
        final inputs = <Uint8List>[];
        final vad = SileroMobileBatchVad.forTesting(decode: _decoder(inputs: inputs), step: step.call);
        final expected = <double>[], actual = <double>[];
        for (final packet in packets) {
          expected.add(await legacy.probability(packet));
          actual.add(await vad.probability(packet));
        }
        expect(actual, expected);
        expect(step.windows.length, 6000 * 160 ~/ 512);
        expect(step.windows, legacy.windows);
        // Per-window Dart objects: one window instance, one sample buffer, and
        // the typed packet handed to the decoder without a copy.
        expect(step.seen.length, 1);
        expect(vad.pcmBufferAllocations, 1);
        expect(inputs.length, packets.length);
        for (var i = 0; i < packets.length; i++) {
          expect(identical(inputs[i], packets[i]), isTrue);
        }
        if (name != 'silence') expect(expected.any((p) => p >= 0.35), isTrue);
        if (name != 'speech') expect(expected.any((p) => p < 0.35), isTrue);
      });
    }

    test('ragged packets, untyped input and a growth past the buffer stay identical', () async {
      final random = math.Random(7);
      final sizes = [
        for (var i = 0; i < 400; i++) random.nextInt(1921),
        5000, // larger than any Opus packet: the one growth
        for (var i = 0; i < 50; i++) random.nextInt(1921),
      ];
      final legacy = _LegacyVad(_decoder());
      final step = _Step();
      final vad = SileroMobileBatchVad.forTesting(decode: _decoder(), step: step.call);
      for (var i = 0; i < sizes.length; i++) {
        final packet = _packet(i % 3 == 0 ? 0 : 1, sizes[i], i);
        final List<int> untyped = List<int>.of(packet);
        expect(await vad.probability(i.isEven ? packet : untyped), await legacy.probability(packet));
      }
      expect(step.windows, legacy.windows);
      expect(step.seen.length, 1);
      expect(vad.pcmBufferAllocations, 2);
    });

    test('an invalid probability fails the same packet and leaves the same state and context', () async {
      final legacy = _LegacyVad(_decoder());
      final step = _Step();
      final vad = SileroMobileBatchVad.forTesting(decode: _decoder(), step: step.call);
      final outcomes = <(Object?, Object?)>[];
      for (var i = 0; i < 60; i++) {
        final packet = _packet(i == 20 ? 2 : 1, i == 20 ? 1024 : 160, i);
        Object? oldOutcome, newOutcome;
        try {
          oldOutcome = await legacy.probability(packet);
        } on StateError {
          oldOutcome = StateError;
        }
        try {
          newOutcome = await vad.probability(packet);
        } on StateError {
          newOutcome = StateError;
        }
        outcomes.add((oldOutcome, newOutcome));
      }
      expect(outcomes.where((o) => o.$1 == StateError), isNotEmpty);
      for (final (old, current) in outcomes) {
        expect(current, old);
      }
      expect(step.windows, legacy.windows);
    });
  });

  group('Standard batch lane', () {
    late Directory directory;
    final state = ListenClientState.instance;
    setUp(() async {
      directory = await Directory.systemTemp.createTemp('mobile_batch_vad_');
      state.resetForTest();
    });
    tearDown(() async => directory.delete(recursive: true));

    Future<Map<String, Object?>> runLane(MobileBatchVad vad, List<Uint8List> packets, {int? endAt}) async {
      final dir = await directory.createTemp();
      final published = <Wal>[];
      final edges = <(String, DateTime?)>[];
      final speech = <DateTime>[];
      final start = DateTime.utc(2026, 12, 16);
      var clock = start;
      final buffer = MobileBatchBuffer(directory: dir, publish: (wal) async => published.add(wal), now: () => clock);
      final lane = MobileStandardBatch(
          buffer: buffer,
          onSilenceChanged: (id, at) => edges.add((id, at)),
          loadVad: () async => vad,
          freeDiskBytes: () async => 1 << 40,
          visibility: state,
          ownerUid: () => 'owner',
          now: () => clock);
      lane.onSpeech = (_, at, __) => speech.add(at);
      lane.authorize(true);
      await lane.pendingInitialization;
      final ends = <bool>[];
      for (var i = 0; i < packets.length; i++) {
        clock = start.add(Duration(milliseconds: 10 * i));
        expect(lane.route(packets[i], codec: BleAudioCodec.opus, realtimeConsumer: false, recordingSessionId: 'rec'),
            isTrue);
        await lane.pendingInference;
        if (endAt != null && i + 1 == endAt) ends.add(lane.sealForEnd(recordingId: 'rec'));
      }
      await lane.close();
      return {
        'files': [
          for (final wal in published)
            [
              wal.totalFrames,
              wal.timerStart,
              wal.storageTotalBytes,
              wal.fileSha256,
              wal.sealedAtMs,
              wal.fileSha256 == _sha256Of(File('${dir.path}/${wal.filePath}')),
            ]
        ],
        'edges': edges,
        'speech': speech,
        'ends': ends,
      };
    }

    for (final name in ['speech', 'silence', 'alternating']) {
      for (final end in [null, 5990, 6000]) {
        test('$name, End ${end == null ? 'none' : '${end / 100} s'}: same 2 s seals, edges and files', () async {
          final packets = _pattern(name);
          final old = await runLane(_LegacyVad(_decoder()), packets, endAt: end);
          final step = _Step();
          final current =
              await runLane(SileroMobileBatchVad.forTesting(decode: _decoder(), step: step.call), packets, endAt: end);
          expect(current, old);
          final files = (current['files'] as List).cast<List>();
          expect(files.every((f) => f[5] == true), isTrue, reason: 'fileSha256 equals a full reread');
          final frames = [for (final f in files) f[0] as int];
          expect(frames.fold<int>(0, (sum, n) => sum + n), 6000);
          if (name != 'alternating') expect(frames, end == 5990 ? [5990, 10] : [6000]);
          if (name == 'alternating') expect(files.length, greaterThan(5));
        });
      }
    }

    test('overload seals once and keeps later packets in the batch lane without scoring', () async {
      final dir = await directory.createTemp();
      final published = <Wal>[];
      final buffer = MobileBatchBuffer(directory: dir, publish: (wal) async => published.add(wal));
      final step = _Step()..gate = Completer<void>();
      final lane = MobileStandardBatch(
          buffer: buffer,
          loadVad: () async => SileroMobileBatchVad.forTesting(decode: _decoder(), step: step.call),
          freeDiskBytes: () async => 1 << 40,
          visibility: state,
          ownerUid: () => 'owner',
          now: () => DateTime.utc(2026, 12, 16));
      lane.authorize(true);
      await lane.pendingInitialization;
      await pumpEventQueue(); // The fake VAD loads independently of buffer readiness.
      final routed = [
        for (var i = 0; i < 40; i++) lane.route(_packet(1, 160, i), codec: BleAudioCodec.opus, realtimeConsumer: false)
      ];
      // Packet 33 seals the backlog before any queued scores can start.
      expect(routed, everyElement(isTrue));
      expect(lane.eligible, isTrue);
      step.gate!.complete();
      await lane.pendingInference;
      await lane.close();
      expect(published.map((wal) => wal.totalFrames), [33, 7]);
      expect(step.calls, 0);
    });
  });

  group('native resource ownership', () {
    late Directory directory;
    final state = ListenClientState.instance;
    setUp(() async {
      directory = await Directory.systemTemp.createTemp('mobile_batch_vad_native_');
      state.resetForTest();
    });
    tearDown(() async => directory.delete(recursive: true));

    test('F1: a timed-out run retires the step; its buffers are never written again and outlive the run', () async {
      final native = _NativeStep();
      final vad = SileroMobileBatchVad.forTesting(
          decode: _decoder(), step: native.run, release: native.release, runTimeout: const Duration(milliseconds: 20));
      await expectLater(vad.probability(_packet(1, 512, 0)), throwsA(isA<TimeoutException>()));
      expect(native.writes, 1);
      final written = Float32List.fromList(native.input);

      // Queued packets after the timeout fall back without touching the retired buffers.
      for (var i = 1; i < 8; i++) {
        await expectLater(vad.probability(_packet(1, 512, i)), throwsStateError);
      }
      expect(native.writes, 1);
      expect(native.input, written);

      // close() neither waits on the stuck run nor frees what it is using.
      await vad.close();
      expect(native.events, ['write']);
      native.late.complete(0.9);
      await pumpEventQueue();
      expect(native.events, ['write', 'returned', 'release']);
      await vad.close();
      expect(native.events, ['write', 'returned', 'release']);
    });

    test('a timed-out VAD frees its native resources when the late run returns, without waiting for close', () async {
      final native = _NativeStep();
      final vad = SileroMobileBatchVad.forTesting(
          decode: _decoder(), step: native.run, release: native.release, runTimeout: const Duration(milliseconds: 20));
      await expectLater(vad.probability(_packet(1, 512, 0)), throwsA(isA<TimeoutException>()));
      await pumpEventQueue();
      expect(native.events, ['write']);
      native.late.complete(0.5);
      await pumpEventQueue();
      expect(native.events, ['write', 'returned', 'release']);
      // The owner's later close finds it already closed and releases nothing more.
      await vad.close();
      expect(native.events, ['write', 'returned', 'release']);
    });

    test('F1: through the lane, a timeout keeps batch ownership and defers release to the late return', () async {
      final native = _NativeStep();
      final dir = await directory.createTemp();
      final published = <Wal>[];
      final buffer = MobileBatchBuffer(directory: dir, publish: (wal) async => published.add(wal));
      final lane = MobileStandardBatch(
          buffer: buffer,
          loadVad: () async => SileroMobileBatchVad.forTesting(
              decode: _decoder(),
              step: native.run,
              release: native.release,
              runTimeout: const Duration(milliseconds: 20)),
          freeDiskBytes: () async => 1 << 40,
          visibility: state,
          ownerUid: () => 'owner',
          now: () => DateTime.utc(2026, 12, 16));
      lane.authorize(true);
      await lane.pendingInitialization;
      await pumpEventQueue(); // The fake VAD loads independently of buffer readiness.
      final routed = [
        for (var i = 0; i < 12; i++) lane.route(_packet(1, 160, i), codec: BleAudioCodec.opus, realtimeConsumer: false)
      ];
      expect(routed, everyElement(isTrue));
      await lane.pendingInference;
      expect(native.writes, 1, reason: 'later queued windows never reach the retired step');
      expect(lane.route(_packet(1, 160, 12), codec: BleAudioCodec.opus, realtimeConsumer: false), isTrue);
      await lane.close();
      expect(published.map((wal) => wal.totalFrames), [12, 1]);
      expect(native.events, ['write']);
      native.late.complete(0.1);
      await pumpEventQueue();
      expect(native.events, ['write', 'returned', 'release']);
    });

    test('F2: re-authorization and dispose during a pending inference release the VAD exactly once', () async {
      final releases = <int>[];
      final steps = <_Step>[];
      final dir = await directory.createTemp();
      final buffer = MobileBatchBuffer(directory: dir, publish: (_) async {});
      final lane = MobileStandardBatch(
          buffer: buffer,
          loadVad: () async {
            final id = steps.length;
            final step = _Step()..gate = id == 0 ? Completer<void>() : null;
            steps.add(step);
            return SileroMobileBatchVad.forTesting(
                decode: _decoder(),
                step: step.call,
                release: () async {
                  releases.add(id);
                  // A slow native release keeps the first closer suspended, as on device.
                  await Future<void>.delayed(const Duration(milliseconds: 20));
                });
          },
          freeDiskBytes: () async => 1 << 40,
          visibility: state,
          ownerUid: () => 'owner',
          now: () => DateTime.utc(2026, 12, 16));
      lane.authorize(true);
      await lane.pendingInitialization;
      // Overload while inference is blocked, so the lane needs re-initialization.
      for (var i = 0; i < 34; i++) {
        lane.route(_packet(1, 160, i), codec: BleAudioCodec.opus, realtimeConsumer: false);
      }
      lane.authorize(true);
      await pumpEventQueue(); // re-initialization is now waiting on the pending inference
      final disposing = lane.close(); // and dispose waits on it too
      steps.first.gate!.complete();
      await disposing;
      await lane.pendingInitialization;
      expect(releases.where((id) => id == 0).length, 1);
    });

    // Astra's F4 repro: 10 ms packets, last speech on packet 16, the window on
    // packet 215 (+1.99 s) times out with packet 216 (+2.00 s) queued behind it,
    // then the lane re-authorizes and capture continues in silence.
    Future<Map<String, Object?>> timeoutScenario({required bool timeout}) async {
      final dir = await directory.createTemp();
      final published = <Wal>[];
      final edges = <(String, DateTime?, DateTime)>[];
      final start = DateTime.utc(2026, 12, 16);
      var clock = start;
      final late = <Completer<double>>[];
      var hang = false;
      final buffer = MobileBatchBuffer(directory: dir, publish: (wal) async => published.add(wal), now: () => clock);
      final lane = MobileStandardBatch(
          buffer: buffer,
          onSilenceChanged: (id, at) => edges.add((id, at, clock)),
          loadVad: () async => SileroMobileBatchVad.forTesting(
              decode: _decoder(),
              step: (window) {
                if (!hang) return Future.value(window[64] > 0.5 ? 0.9 : 0.0);
                hang = false;
                return (late..add(Completer<double>())).last.future;
              },
              runTimeout: const Duration(milliseconds: 20)),
          freeDiskBytes: () async => 1 << 40,
          visibility: state,
          ownerUid: () => 'owner',
          now: () => clock);
      lane.authorize(true);
      await lane.pendingInitialization;
      await pumpEventQueue(); // The fake VAD loads independently of buffer readiness.
      bool route(int i) {
        clock = start.add(Duration(milliseconds: 10 * i));
        // One 512-sample window per packet; full scale is speech.
        return lane.route(_packet(i <= 16 ? 2 : 0, 512, i),
            codec: BleAudioCodec.opus, realtimeConsumer: false, recordingSessionId: 'rec');
      }

      for (var i = 0; i < 215; i++) {
        expect(route(i), isTrue);
        await lane.pendingInference;
      }
      hang = timeout;
      expect(route(215), isTrue);
      expect(route(216), isTrue);
      await lane.pendingInference;
      lane.authorize(true);
      await lane.pendingInitialization;
      for (var i = 217; i < 231; i++) {
        expect(route(i), isTrue);
        await lane.pendingInference;
      }
      await lane.close();
      for (final run in late) {
        run.complete(0);
      }
      return {
        'files': [for (final wal in published) wal.totalFrames],
        'edges': edges,
      };
    }

    test('F4: a timeout seals the queued frames but cannot certify a 2 s silence edge', () async {
      final expected = await timeoutScenario(timeout: false);
      final actual = await timeoutScenario(timeout: true);
      expect(expected['files'], [217, 14]);
      expect(actual['files'], expected['files']);
      final start = DateTime.utc(2026, 12, 16);
      final seal = start.add(const Duration(milliseconds: 2160));
      expect(expected['edges'], [('rec', null, start), ('rec', start.add(const Duration(milliseconds: 160)), seal)]);
      expect(actual['edges'], [('rec', null, start), ('rec', null, seal)]);
    });

    test('F3: the worker frees its out-pointer when the state lookup fails at startup', () {
      final allocator = _CountingAllocator();
      expect(() => workerStateBuffer((_) => throw StateError('GetTensorMutableData failed'), allocator: allocator),
          throwsStateError);
      expect((allocator.allocated, allocator.freed), (1, 1));

      final data = calloc<ffi.Float>(256);
      final (out, view) = workerStateBuffer((_) => data, allocator: allocator);
      expect((allocator.allocated, allocator.freed, view.length), (2, 1, 256));
      allocator.free(out);
      calloc.free(data);
    });

    test('F3: a failure partway through acquisition releases everything acquired, newest first', () async {
      final released = <String>[];
      await expectLater(acquireOrRelease<void>((releases) async {
        releases.add(() => released.add('input'));
        releases.add(() => released.add('state'));
        releases.add(() => released.add('out'));
        throw StateError('GetTensorMutableData failed');
      }), throwsStateError);
      expect(released, ['out', 'state', 'input']);

      released.clear();
      final value = await acquireOrRelease((releases) async {
        releases.add(() => released.add('input'));
        return 7;
      });
      expect(value, 7);
      expect(released, isEmpty);
    });
  });
}

class _CountingAllocator implements ffi.Allocator {
  int allocated = 0, freed = 0;
  @override
  ffi.Pointer<T> allocate<T extends ffi.NativeType>(int byteCount, {int? alignment}) {
    allocated++;
    return calloc.allocate<T>(byteCount, alignment: alignment);
  }

  @override
  void free(ffi.Pointer<ffi.NativeType> pointer) {
    freed++;
    calloc.free(pointer);
  }
}

/// A native step whose run outlives the VAD timeout. [input] stands for the
/// native input buffer: [run] writes the window into it, as _SileroStep does.
class _NativeStep {
  final Float32List input = Float32List(576);
  final late = Completer<double>();
  final events = <String>[];
  int writes = 0;

  Future<double> run(Float32List window) async {
    input.setAll(0, window);
    writes++;
    events.add('write');
    final probability = await late.future;
    events.add('returned');
    return probability;
  }

  Future<void> release() async {
    expect(late.isCompleted, isTrue, reason: 'released while the native run may still be using the buffers');
    events.add('release');
  }
}

String _sha256Of(File file) => sha256.convert(file.readAsBytesSync()).toString();
