import 'dart:isolate';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/persistent_isolate.dart';

// Per-isolate state: a persistent worker keeps counting, a fresh isolate starts at 1.
int _jobsSeen = 0;
int _countJob() => ++_jobsSeen;
String _isolateName() => Isolate.current.debugName ?? '';

class _Refused implements Exception {
  _Refused(this.code);
  final int code;
}

void main() {
  late PersistentIsolate worker;
  setUp(() => worker = PersistentIsolate('test_worker'));
  tearDown(() => worker.dispose());

  test('sequential and concurrent jobs run in order on one spawned isolate', () async {
    final sequential = [for (var i = 0; i < 20; i++) await worker.run(_countJob)];
    expect(sequential, [for (var i = 1; i <= 20; i++) i]);
    final concurrent = await Future.wait([for (var i = 0; i < 50; i++) worker.run(_countJob)]);
    expect(concurrent, [for (var i = 21; i <= 70; i++) i], reason: 'FIFO');
    expect(await worker.run(_isolateName), 'test_worker');
    expect(worker.spawnCountForTesting, 1);
    expect(_jobsSeen, 0, reason: 'jobs never ran on the caller isolate');
  });

  test('a captured closure crosses; an error keeps its type and the worker', () async {
    final rows = [
      {'a': 1},
    ];
    expect(await worker.run(() => rows.length + 1), 2);
    await expectLater(
      worker.run<int>(() => throw _Refused(7)),
      throwsA(isA<_Refused>().having((e) => e.code, 'code', 7)),
    );
    expect(await worker.run(_countJob), 1, reason: 'same isolate after the error');
    expect(worker.spawnCountForTesting, 1);
  });

  test('a dead worker fails its pending call and the next call respawns', () async {
    expect(await worker.run(_countJob), 1);
    await expectLater(worker.run<int>(() => Isolate.exit()), throwsA(isA<RemoteError>()));
    expect(await worker.run(_countJob), 1, reason: 'a new isolate starts over');
    expect(worker.spawnCountForTesting, 2);
  });

  test('an unsendable capture runs inline and is counted', () async {
    final port = ReceivePort();
    addTearDown(port.close);
    expect(await worker.run(() => port.hashCode == port.hashCode), isTrue);
    expect(worker.fallbacksForTesting, 1);
  });

  test('dispose stops the worker; a later run spawns again', () async {
    expect(await worker.run(_countJob), 1);
    await worker.dispose();
    expect(await worker.run(_countJob), 1);
    expect(worker.spawnCountForTesting, 2);
  });
}
