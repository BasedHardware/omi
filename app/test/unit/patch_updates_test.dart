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
  Future<UpdateStatus> Function() check = () async => UpdateStatus.outdated;

  @override
  Future<Patch?> readCurrentPatch() async => current;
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
