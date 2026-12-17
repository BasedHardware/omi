// A FlutterEngine teardown shuts down only its root isolate. Long-lived workers it spawned must exit with it,
// or they keep the isolate group's heap and the process-wide Dart heap fills (Crashlytics 85c581ed).
import 'dart:io';
import 'dart:isolate';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/isolate_parent_exit.dart';
import 'package:omi/utils/persistent_isolate.dart';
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

Future<void> _rootWithIndexWorker((SendPort, String) start) async {
  final (report, path) = start;
  RawReceivePort(null, 'engine_alive');
  final worker = await WalIndexWorker.start(path);
  await worker.apply({0: _row(1000)}, const []);
  report.send(worker.isolateForTesting);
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

  test('a WalIndexWorker exits once its root isolate is killed, and the index stays usable', () async {
    final path = '${directory.path}/wals.json';
    final report = ReceivePort();
    final root = await Isolate.spawn(_rootWithIndexWorker, (report.sendPort, path));
    final worker = await report.first.timeout(_exitWithin) as Isolate;

    final exit = _expectExits(worker);
    root.kill(priority: Isolate.immediate);
    await exit;

    final next = await WalIndexWorker.start(path, seedFromDisk: true);
    addTearDown(next.close);
    await next.apply({1: _row(2000)}, const []);
    expect(File(path).readAsStringSync(), allOf(contains('"timer_start":1000'), contains('"timer_start":2000')));
  });

  test('a parent that exited before the listener was added still sends the message', () async {
    final goneExit = ReceivePort();
    final gone = await Isolate.spawn((_) {}, null, onExit: goneExit.sendPort);
    await goneExit.first.timeout(_exitWithin);

    final port = ReceivePort();
    sendWhenParentExits(gone, port.sendPort, timeout: const Duration(milliseconds: 200));
    expect(await port.first.timeout(_exitWithin), parentExitedMessage);
  });

  test('a live parent sends nothing', () async {
    final port = ReceivePort();
    addTearDown(port.close);
    final messages = <Object?>[];
    port.listen(messages.add);
    sendWhenParentExits(Isolate.current, port.sendPort, timeout: const Duration(milliseconds: 200));
    await Future<void>.delayed(const Duration(milliseconds: 600));
    expect(messages, isEmpty);
  });
}
