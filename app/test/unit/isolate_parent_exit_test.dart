// A FlutterEngine teardown shuts down only its root isolate. Long-lived workers it spawned must exit with it,
// or they keep the isolate group's heap and the process-wide Dart heap fills (Crashlytics 85c581ed).
import 'dart:async';
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/isolate_parent_exit.dart';
import 'package:omi/utils/persistent_isolate.dart';
import 'package:omi/utils/wal_index_lock.dart';
import 'package:omi/utils/wal_index_worker.dart';

const _exitWithin = Duration(seconds: 10);

String? _releaseMarker;

Object? _handle(Object? message) {
  if (message == PersistentIsolate.stop) {
    final marker = _releaseMarker;
    if (marker != null) File(marker).writeAsStringSync('released');
    return null;
  }
  return switch (message) {
    'self' => Isolate.current,
    ['release', final String marker] => _releaseMarker = marker,
    _ => throw ArgumentError(message),
  };
}

/// Stands for an engine's root isolate: starts the worker, reports it, and stays alive until killed.
Future<void> _rootWithPersistentWorker((SendPort, String) start) async {
  final (report, marker) = start;
  RawReceivePort(null, 'engine_alive');
  final worker = PersistentIsolate('leak_probe', _handle);
  await worker.request<void>(['release', marker]);
  report.send(await worker.request<Isolate>('self'));
}

/// Stands for a caller that finishes its work and ends on its own.
Future<void> _shortCallerWithPersistentWorker(SendPort report) async {
  final finish = ReceivePort();
  final worker = PersistentIsolate('leak_probe_short', _handle);
  report.send((await worker.request<Isolate>('self'), finish.sendPort));
  await finish.first;
}

Map<String, dynamic> _row(int start) =>
    Wal(timerStart: start, codec: BleAudioCodec.opus, seconds: 30, storage: WalStorage.disk, device: 'phone').toJson();

Future<void> _rootWithIndexWorker((SendPort, String, bool) start) async {
  final (report, path, journal) = start;
  RawReceivePort(null, 'engine_alive');
  final worker = await WalIndexWorker.start(path);
  await worker.apply({0: _row(1000)}, const [], journal: journal);
  report.send(worker.isolateForTesting);
}

/// Starts a write that waits at the worker's test hook, before it takes the writer lock.
Future<void> _rootWritingThroughHook((SendPort, SendPort, String) start) async {
  final (report, beforeWrite, path) = start;
  RawReceivePort(null, 'engine_alive');
  final worker = await WalIndexWorker.start(path, beforeWriteForTesting: beforeWrite);
  report.send(worker.isolateForTesting);
  unawaited(worker.apply({0: _row(1000)}, const []));
}

/// Stands for a sherpa or Silero worker: echoes requests until its port ends.
Future<void> _workerPortEcho((SendPort, Isolate) start) async {
  final (report, parent) = start;
  final port = WorkerPort(parent);
  report.send((Isolate.current, port.sendPort));
  try {
    await for (final message in port.requests) {
      report.send(message);
    }
    report.send(('ended', port.parentExited));
  } finally {
    port.close();
  }
}

Future<void> _rootWithWorkerPortEcho(SendPort report) async {
  RawReceivePort(null, 'engine_alive');
  await Isolate.spawn(_workerPortEcho, (report, Isolate.current));
}

/// Watches a parent that never answers, then stops on its own once told to.
Future<void> _watchThenStop((SendPort, Isolate) start) async {
  final (report, parent) = start;
  final port = ReceivePort();
  final stop = sendWhenParentExits(parent, port.sendPort);
  final go = ReceivePort();
  report.send(go.sendPort);
  await go.first;
  stop();
  port.close();
}

final _lib = DynamicLibrary.process();
final _flock = _lib.lookupFunction<Int32 Function(Int32, Int32), int Function(int, int)>('flock');
final _fopen = _lib.lookupFunction<Pointer<Void> Function(Pointer<Utf8>, Pointer<Utf8>),
    Pointer<Void> Function(Pointer<Utf8>, Pointer<Utf8>)>('fopen');
final _fileno = _lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fileno');
final _fclose = _lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fclose');

/// Whether a separate open of [path] can take the writer lock now. Releases it again.
bool _lockIsFree(String path) {
  final probe = WalIndexLockHandle.open(path)!;
  try {
    if (_flock(probe.fd, 2 | 4) != 0) return false;
    _flock(probe.fd, 8);
    return true;
  } finally {
    probe.close();
  }
}

/// Enough garbage for full collections, which run the native finalizers of what a dead isolate left.
void _collectGarbage() {
  var keep = 0;
  for (var i = 0; i < 768; i++) {
    keep ^= Uint8List(1 << 20).length;
    keep ^= List<Object?>.filled(4096, null).length;
  }
  expect(keep, 0);
}

Future<Isolate> _deadIsolate() async {
  final goneExit = ReceivePort();
  final gone = await Isolate.spawn((_) {}, null, onExit: goneExit.sendPort);
  await goneExit.first.timeout(_exitWithin);
  return gone;
}

Future<void> _expectExits(Isolate isolate) async {
  final exited = ReceivePort();
  isolate.addOnExitListener(exited.sendPort);
  // A ping it answers shows it was alive when the listener was added, so the exit seen below is a real one.
  final pong = ReceivePort();
  isolate.ping(pong.sendPort, priority: Isolate.immediate);
  await pong.first.timeout(_exitWithin);
  await exited.first.timeout(_exitWithin);
}

void main() {
  late Directory directory;
  setUp(() async => directory = await Directory.systemTemp.createTemp('isolate_parent_exit'));
  tearDown(() => directory.delete(recursive: true));

  test('a PersistentIsolate worker releases its handler and exits once its root isolate is killed', () async {
    final marker = '${directory.path}/released';
    final report = ReceivePort();
    final root = await Isolate.spawn(_rootWithPersistentWorker, (report.sendPort, marker));
    final worker = await report.first.timeout(_exitWithin) as Isolate;

    final exit = _expectExits(worker);
    await Future<void>.delayed(const Duration(milliseconds: 200));
    expect(File(marker).existsSync(), isFalse, reason: 'the worker stays while its root isolate lives');

    root.kill(priority: Isolate.immediate);
    await exit;
    expect(File(marker).readAsStringSync(), 'released', reason: 'the handler saw stop before the worker exited');
  });

  test('a PersistentIsolate worker exits with a caller that returns on its own', () async {
    final report = ReceivePort();
    await Isolate.spawn(_shortCallerWithPersistentWorker, report.sendPort);
    final (worker, finish) = await report.first.timeout(_exitWithin) as (Isolate, SendPort);
    final exit = _expectExits(worker);
    await Future<void>.delayed(const Duration(milliseconds: 200));
    finish.send(null);
    await exit;
  });

  for (final journal in [false, true]) {
    test('a WalIndexWorker exits once its root isolate is killed, and the index stays usable (journal: $journal)',
        () async {
      final path = '${directory.path}/wals.json';
      final report = ReceivePort();
      final root = await Isolate.spawn(_rootWithIndexWorker, (report.sendPort, path, journal));
      final worker = await report.first.timeout(_exitWithin) as Isolate;

      final exit = _expectExits(worker);
      root.kill(priority: Isolate.immediate);
      await exit;
      expect(_lockIsFree('$path.writer.lock'), isTrue);

      final next = await WalIndexWorker.start(path, seedFromDisk: true);
      addTearDown(next.close);
      await next.apply({1: _row(2000)}, const []);
      expect(File(path).readAsStringSync(), allOf(contains('"timer_start":1000'), contains('"timer_start":2000')));
    });
  }

  test('a WalIndexWorker whose root died keeps its own lock handle through a write after a full collection', () async {
    final path = '${directory.path}/wals.json';
    final report = ReceivePort();
    final beforeWrite = ReceivePort();
    final rootExit = ReceivePort();
    final root = await Isolate.spawn(_rootWritingThroughHook, (report.sendPort, beforeWrite.sendPort, path),
        onExit: rootExit.sendPort);
    final worker = await report.first.timeout(_exitWithin) as Isolate;
    final resume = await beforeWrite.first.timeout(_exitWithin) as SendPort;
    final errors = <Object?>[];
    final errorPort = ReceivePort()..listen(errors.add);
    addTearDown(errorPort.close);
    worker.addErrorListener(errorPort.sendPort);
    final exit = _expectExits(worker);

    // The root's handle on the lock is now unreachable, and a collection closes it.
    root.kill(priority: Isolate.immediate);
    await rootExit.first.timeout(_exitWithin);
    _collectGarbage();
    resume.send(null);
    await exit;

    expect(errors, isEmpty);
    expect(File(path).readAsStringSync(), contains('"timer_start":1000'), reason: 'the write took the lock');
    expect(_lockIsFree('$path.writer.lock'), isTrue, reason: 'the worker released its lock as it exited');
  });

  test("closing the spawning isolate's lock handle releases a lock a killed worker took through a duplicate", () {
    final path = '${directory.path}/wals.json.writer.lock';
    final parent = WalIndexLockHandle.open(path)!;
    final worker = WalIndexLockHandle.adopt(WalIndexLockHandle.dupFd(parent.fd))!;
    expect(_flock(worker.fd, 2 | 4), 0);
    expect(_lockIsFree(path), isFalse, reason: 'the duplicate shares the parent handle\'s lock');
    parent.close();
    expect(_lockIsFree(path), isTrue);
    worker.close();
  });

  test('a WalIndexWorker locks through a descriptor taken before the spawn, never a number its parent closed',
      () async {
    final path = '${directory.path}/wals.json';
    final lockPath = '$path.writer.lock';
    final opens = <Pointer<Void>>[];
    addTearDown(() {
      WalIndexWorker.beforeSpawnForTesting = null;
      for (final open in opens) {
        _fclose(open);
      }
    });
    // The parent's handle closes before the worker's first line. A new engine's open of the same lock takes
    // its number and holds the lock: a worker that duplicated that number would share the lock, not wait for it.
    WalIndexWorker.beforeSpawnForTesting = (handle) {
      final closed = handle!.fd;
      handle.close();
      for (var i = 0; i < 64; i++) {
        final open =
            using((arena) => _fopen(lockPath.toNativeUtf8(allocator: arena), 'a+'.toNativeUtf8(allocator: arena)));
        opens.add(open);
        if (_fileno(open) == closed) {
          expect(_flock(closed, 2 | 4), 0);
          return;
        }
      }
      fail('no open took descriptor $closed');
    };

    var started = false;
    final starting = WalIndexWorker.start(path);
    unawaited(starting.then((_) => started = true));
    await Future<void>.delayed(const Duration(milliseconds: 500));
    expect(started, isFalse, reason: 'the worker waits for the lock the other open holds');

    _flock(_fileno(opens.last), 8);
    final worker = await starting.timeout(_exitWithin);
    addTearDown(worker.close);
    await worker.apply({0: _row(1000)}, const []);
    expect(File(path).readAsStringSync(), contains('"timer_start":1000'));
  });

  test('a WorkerPort, as the sherpa and Silero workers use, ends at null or once its root isolate is killed', () async {
    final report = ReceivePort();
    final messages = StreamIterator<Object?>(report);
    final root = await Isolate.spawn(_rootWithWorkerPortEcho, report.sendPort);
    expect(await messages.moveNext().timeout(_exitWithin), isTrue);
    final (worker, requests) = messages.current as (Isolate, SendPort);
    final exit = _expectExits(worker);
    requests.send('decode');
    expect(await messages.moveNext().timeout(_exitWithin), isTrue);
    expect(messages.current, 'decode', reason: 'the worker serves requests while its root isolate lives');

    root.kill(priority: Isolate.immediate);
    expect(await messages.moveNext().timeout(_exitWithin), isTrue);
    expect(messages.current, ('ended', true), reason: 'the Silero worker frees the shared ONNX handles only then');
    await exit;

    await Isolate.spawn(_workerPortEcho, (report.sendPort, Isolate.current));
    expect(await messages.moveNext().timeout(_exitWithin), isTrue);
    final (stopped, stop) = messages.current as (Isolate, SendPort);
    final stoppedExit = _expectExits(stopped);
    stop.send(null);
    expect(await messages.moveNext().timeout(_exitWithin), isTrue);
    expect(messages.current, ('ended', false), reason: 'after null the parent frees the shared handles itself');
    await stoppedExit;
    await messages.cancel();
  });

  test('a parent that exited before the listener was added still sends the message', () async {
    final gone = await _deadIsolate();
    final port = ReceivePort();
    sendWhenParentExits(gone, port.sendPort,
        timeout: const Duration(milliseconds: 200), confirm: const Duration(milliseconds: 200));
    expect(await port.first.timeout(_exitWithin), parentExitedMessage);
  });

  test('a live parent sends nothing', () async {
    final port = ReceivePort();
    addTearDown(port.close);
    final messages = <Object?>[];
    port.listen(messages.add);
    addTearDown(sendWhenParentExits(Isolate.current, port.sendPort,
        timeout: const Duration(milliseconds: 200), confirm: const Duration(milliseconds: 200)));
    await Future<void>.delayed(const Duration(milliseconds: 800));
    expect(messages, isEmpty);
  });

  test('a live parent whose answer comes after the deadline, as after a frozen process, sends nothing', () async {
    final port = ReceivePort();
    addTearDown(port.close);
    final messages = <Object?>[];
    port.listen(messages.add);
    // A zero deadline fires before any answer can arrive, as a timer does when a frozen process wakes.
    addTearDown(sendWhenParentExits(Isolate.current, port.sendPort,
        timeout: Duration.zero, confirm: const Duration(seconds: 1)));
    await Future<void>.delayed(const Duration(milliseconds: 1500));
    expect(messages, isEmpty);
  });

  test('a worker that stops on its own exits at once, even while a dead parent leaves its ping unanswered', () async {
    final gone = await _deadIsolate();
    final report = ReceivePort();
    final worker = await Isolate.spawn(_watchThenStop, (report.sendPort, gone));
    final go = await report.first.timeout(_exitWithin) as SendPort;
    final exit = _expectExits(worker);
    final stopped = Stopwatch()..start();
    go.send(null);
    await exit;
    expect(stopped.elapsed, lessThan(const Duration(seconds: 5)), reason: 'not held by the 25 s ping deadline');
  });
}
