import 'dart:io';
import 'dart:isolate';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/persistent_isolate.dart';

// Per-isolate state: a persistent worker keeps counting, a fresh isolate starts at 1.
int _jobsSeen = 0;
var _stopped = false;
String? _releaseMarker;

class _Refused implements Exception {
  _Refused(this.code);
  final int code;
}

Object? _handle(Object? message) {
  if (message == PersistentIsolate.stop) {
    _stopped = true;
    final marker = _releaseMarker;
    if (marker != null) {
      sleep(const Duration(milliseconds: 200)); // A slow release, like closing a database.
      File(marker).writeAsStringSync('released');
    }
    return null;
  }
  return switch (message) {
    'count' => ++_jobsSeen,
    'name' => Isolate.current.debugName,
    'stopped' => _stopped,
    ['length', final List<Object?> rows] => rows.length,
    ['refuse', final int code] => throw _Refused(code),
    'exit' => Isolate.exit(),
    ['release', final String marker] => _releaseMarker = marker,
    _ => throw ArgumentError(message),
  };
}

void main() {
  late PersistentIsolate worker;
  setUp(() => worker = PersistentIsolate('test_worker', _handle));
  tearDown(() => worker.dispose());

  test('sequential and concurrent requests run in order on one spawned isolate', () async {
    final sequential = [for (var i = 0; i < 20; i++) await worker.request<int>('count')];
    expect(sequential, [for (var i = 1; i <= 20; i++) i]);
    final concurrent = await Future.wait([for (var i = 0; i < 50; i++) worker.request<int>('count')]);
    expect(concurrent, [for (var i = 21; i <= 70; i++) i], reason: 'FIFO');
    expect(await worker.request<String>('name'), 'test_worker');
    expect(worker.spawnCountForTesting, 1);
    expect(_jobsSeen, 0, reason: 'requests never ran on the caller isolate');
  });

  test('data crosses; an error keeps its type and the worker', () async {
    expect(
        await worker.request<int>([
          'length',
          [1, 2, 3]
        ]),
        3);
    await expectLater(
      worker.request<int>(['refuse', 7]),
      throwsA(isA<_Refused>().having((e) => e.code, 'code', 7)),
    );
    expect(await worker.request<int>('count'), 1, reason: 'same isolate after the error');
    expect(worker.spawnCountForTesting, 1);
  });

  test('a dead worker fails its pending call and the next call respawns', () async {
    expect(await worker.request<int>('count'), 1);
    await expectLater(worker.request<int>('exit'), throwsA(isA<RemoteError>()));
    expect(await worker.request<int>('count'), 1, reason: 'a new isolate starts over');
    expect(worker.spawnCountForTesting, 2);
  });

  test('an unsendable request fails at the caller and the worker survives', () async {
    final port = ReceivePort();
    addTearDown(port.close);
    await expectLater(
        worker.request<int>([
          'length',
          [port]
        ]),
        throwsArgumentError);
    expect(await worker.request<int>('count'), 1);
  });

  test('dispose answers earlier requests, stops the handler, and a later request spawns again', () async {
    final earlier = worker.request<int>('count');
    await worker.dispose();
    expect(await earlier, 1, reason: 'a request sent before dispose is still answered');
    expect(await worker.request<bool>('stopped'), isFalse, reason: 'a fresh isolate');
    expect(await worker.request<int>('count'), 1);
    expect(worker.spawnCountForTesting, 2);
  });

  test('dispose completes only after the worker has released what it holds and exited', () async {
    final dir = await Directory.systemTemp.createTemp('persistent_isolate_');
    addTearDown(() => dir.delete(recursive: true));
    final marker = '${dir.path}/released';
    await worker.request<Object?>(['release', marker]);
    await worker.dispose();
    expect(File(marker).existsSync(), isTrue, reason: 'a caller may delete the files the worker held');
  });
}
