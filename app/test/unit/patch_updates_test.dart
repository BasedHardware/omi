import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/app_update/patch_updates.dart';
import 'package:shorebird_code_push/shorebird_code_push.dart';

class _Updater implements ShorebirdUpdater {
  @override
  bool isAvailable = true;
  int checks = 0;
  int downloads = 0;
  Patch? current;
  Future<Patch?>? pendingRead;
  Future<UpdateStatus> Function() check = () async => UpdateStatus.outdated;

  @override
  Future<Patch?> readCurrentPatch() => pendingRead ?? Future.value(current);
  @override
  Future<Patch?> readNextPatch() async => throw StateError('A pending patch is not running');
  @override
  Future<UpdateStatus> checkForUpdate({UpdateTrack? track}) {
    checks++;
    return check();
  }

  @override
  Future<void> update({UpdateTrack? track}) async {
    downloads++;
  }
}

void main() {
  late PatchUpdates updates;
  late _Updater updater;
  late DateTime now;
  final patches = <int>[];
  final errors = <Object>[];

  setUp(() {
    patches.clear();
    errors.clear();
    updater = _Updater();
    now = DateTime.utc(2026);
    updates = PatchUpdates(updater: updater, now: () => now, onRunningPatch: patches.add, onError: errors.add);
  });

  tearDown(() => updates.pause());

  Future<PatchUpdates?> prepare() => PatchUpdates.prepare(
        createUpdater: () async => updater,
        onRunningPatch: patches.add,
        onError: errors.add,
      );

  testWidgets('preparing before the first frame only reads the running patch', (tester) async {
    updater.current = const Patch(number: 9);
    final service = await prepare();
    expect(patches, [9]);
    await tester.pump(PatchUpdates.interval);
    expect(updater.checks, 0);
    service!.resume();
    await tester.pump();
    expect(patches, [9]);
    expect(updater.checks, 0);
    service.pause();
  });

  testWidgets('no engine or a blocked native read never reports a false base', (tester) async {
    updater.isAvailable = false;
    expect(await prepare(), isNull);
    updater.isAvailable = true;
    final pending = Completer<Patch?>();
    updater.pendingRead = pending.future;
    final future = prepare();
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
    final service = await future;
    expect(patches, isEmpty);
    expect(errors.single, isA<TimeoutException>());
    updater.pendingRead = null;
    service!.resume();
    await tester.pump();
    pending.complete(const Patch(number: 42));
    await tester.pump();
    expect(patches, [0]);
    expect(updater.checks, 0);
    service.pause();
  });

  test('initialization failure leaves patch identity unknown', () async {
    final result = await PatchUpdates.prepare(
      createUpdater: () async => throw StateError('unavailable'),
      onRunningPatch: patches.add,
      onError: errors.add,
    );
    expect(result, isNull);
    expect(patches, isEmpty);
    expect(errors.single, isA<StateError>());
  });

  testWidgets('startup reports only the running patch and leaves the first download to the engine', (tester) async {
    updater.current = const Patch(number: 7);
    updates.resume();
    updates.resume();
    await tester.pump();
    expect(patches, [7]);
    expect(updater.checks, 0);
    now = now.add(PatchUpdates.interval);
    await tester.pump(PatchUpdates.interval);
    expect(updater.checks, 1);
    expect(updater.downloads, 1);
    expect(patches, [7]);
    updates.pause();
  });

  testWidgets('no checks while paused, short resumes throttled, long resumes check immediately', (tester) async {
    updates.resume();
    await tester.pump();
    updates.pause();
    updates.resume();
    await tester.pump();
    expect(updater.checks, 0);
    updates.pause();
    now = now.add(PatchUpdates.interval);
    await tester.pump(PatchUpdates.interval);
    expect(updater.checks, 0);
    updates.resume();
    await tester.pump();
    expect(updater.downloads, 1);
    expect(patches, [0]);
    updates.pause();
  });

  testWidgets('returning just before a check keeps the original deadline and cadence', (tester) async {
    Future<void> advance(Duration duration) async {
      now = now.add(duration);
      await tester.pump(duration);
    }

    updates.resume();
    await tester.pump();
    const remaining = Duration(minutes: 1);
    for (var i = 0; i < 2; i++) {
      updates.pause();
      await advance(PatchUpdates.interval - remaining);
      updates.resume();
      updates.resume();
      await tester.pump();
      expect(updater.checks, i);
      await advance(remaining);
      expect(updater.downloads, i + 1);
    }
    await advance(PatchUpdates.interval);
    expect(updater.checks, 3);
    expect(updater.downloads, 3);
    expect(patches, [0]);
    updates.pause();
  });

  testWidgets('a second pause cancels the remaining delay and a late resume checks once', (tester) async {
    updates.resume();
    await tester.pump();
    updates.pause();
    now = now.add(const Duration(minutes: 14));
    updates.resume();
    updates.pause();
    now = now.add(const Duration(minutes: 2));
    await tester.pump(const Duration(minutes: 2));
    expect(updater.checks, 0);
    updates.resume();
    await tester.pump();
    expect(updater.downloads, 1);
    updates.pause();
  });

  testWidgets('one check at a time and a pending answer cannot start a background download', (tester) async {
    final pending = Completer<UpdateStatus>();
    updater.check = () => pending.future;
    updates.resume();
    await tester.pump();
    for (var i = 0; i < 2; i++) {
      now = now.add(PatchUpdates.interval);
      await tester.pump(PatchUpdates.interval);
    }
    expect(updater.checks, 1);
    updates.pause();
    pending.complete(UpdateStatus.outdated);
    await tester.pump();
    expect(updater.downloads, 0);
  });

  testWidgets('offline failures retry, a rollback never triggers an install or forced restart', (tester) async {
    updater.check = () async => throw StateError('offline');
    updates.resume();
    await tester.pump();
    now = now.add(PatchUpdates.interval);
    await tester.pump(PatchUpdates.interval);
    expect(errors, hasLength(1));
    updater.check = () async => UpdateStatus.restartRequired;
    now = now.add(PatchUpdates.interval);
    await tester.pump(PatchUpdates.interval);
    expect(updater.checks, 2);
    expect(updater.downloads, 0);
    updates.pause();
  });

  testWidgets('plain Flutter builds do no work', (tester) async {
    updater.isAvailable = false;
    updates.resume();
    await tester.pump(PatchUpdates.interval);
    expect(updater.checks, 0);
    expect(patches, isEmpty);
  });
}
