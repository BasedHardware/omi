import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';

void main() {
  test('a recording wait holds only its own conversation until it expires', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);

    await waits.defer({'stuck-conversation'}, 30);

    expect(waits.isWaiting('stuck-conversation'), isTrue);
    expect(waits.isWaiting('other-conversation'), isFalse);
    expect(waits.isWaiting(null), isFalse);
    now = now.add(const Duration(seconds: 29));
    expect(waits.isWaiting('stuck-conversation'), isTrue);
    now = now.add(const Duration(seconds: 8));
    expect(waits.isWaiting('stuck-conversation'), isFalse);
  });

  test('the larger server hint wins up to one day', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);

    await waits.defer({'header'}, 999999);
    await waits.defer({'recording'}, 3600, recordingWaitSeconds: 30);
    now = now.add(const Duration(minutes: 5));

    expect(waits.isWaiting('header'), isTrue);
    expect(waits.isWaiting('recording'), isTrue);
    now = now.add(const Duration(minutes: 55));
    expect(waits.isWaiting('header'), isTrue);
    now = now.add(const Duration(hours: 23));
    expect(waits.isWaiting('header'), isFalse);
    expect(waits.isWaiting('recording'), isFalse);
  });

  test('a recognized wait without server pacing still holds for the default', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);

    await waits.defer({'a'}, null);
    await waits.defer({'b'}, 0);

    expect(waits.isWaiting('a'), isTrue);
    expect(waits.isWaiting('b'), isTrue);
    now = now.add(const Duration(seconds: RecordingWaitDeferrals.defaultWaitSeconds - 1));
    expect(waits.isWaiting('a'), isTrue);
    expect(waits.isWaiting('b'), isTrue);
    now = now.add(const Duration(seconds: 8));
    expect(waits.isWaiting('a'), isFalse);
    expect(waits.isWaiting('b'), isFalse);
  });

  test('repeated refusals grow the delay within the jitter window and reset on acceptance', () async {
    var now = DateTime.utc(2026, 11, 7, 12);
    final waits = RecordingWaitDeferrals(() => now);
    const keys = {'recording'};

    for (final base in [30, 60, 120, 240, 480, 960]) {
      await waits.defer(keys, 30);
      now = now.add(Duration(seconds: base - 1));
      expect(waits.isWaiting(keys.single), isTrue);
      now = now.add(Duration(seconds: base ~/ 4 + 1));
      expect(waits.isWaiting(keys.single), isFalse);
    }

    await waits.clear(keys);
    await waits.defer(keys, 30);
    now = now.add(const Duration(seconds: 37));
    expect(waits.isWaiting(keys.single), isFalse);
  });

  test('a long offline gap preserves the streak but only another refusal parks the file', () async {
    var now = DateTime.utc(2026, 12, 1);
    final waits = RecordingWaitDeferrals(() => now);
    const keys = {'wal:one', 'group:session'};
    await waits.defer(keys, 30);
    now = now.add(const Duration(hours: 2));
    await waits.defer(keys, 30);
    now = now.add(const Duration(seconds: 59));
    expect(waits.isWaiting('wal:one'), isTrue);
    now = DateTime.utc(2026, 12, 4);
    expect(waits.isWaiting('wal:one'), isFalse);
    await waits.defer(keys, 30);
    now = now.add(const Duration(days: 30));
    expect(waits.isWaiting('wal:one'), isTrue);
    expect(waits.isWaiting('group:session'), isFalse);
    expect(waits.isWaiting('wal:two'), isFalse);
    await waits.clear(keys);
    expect(waits.hasActiveWaits, isFalse);
  });

  test('only a record_capture_pending body carries recording pacing', () {
    expect(
      syncUploadServerWaitSeconds(
          http.Response('{"code":"record_capture_pending","detail":"x","retry_after_seconds":1800}', 503)),
      1800,
    );
    expect(syncUploadServerWaitSeconds(http.Response('{"code":"record_capture_pending"}', 503)), isNull);
    expect(
        syncUploadServerWaitSeconds(
            http.Response('{"code":"sync_dispatch_unavailable","retry_after_seconds":30}', 503)),
        isNull);
    expect(syncUploadServerWaitSeconds(http.Response('Service Unavailable', 503)), isNull);
  });

  group('loadedParked, the read for builds', () {
    Future<void> saveParks(String owner, Iterable<String> files) async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().uid = owner;
      final writer = RecordingWaitDeferrals(DateTime.now, persist: true);
      await writer.defer({for (final f in files) RecordingWaitDeferrals.key(filePath: f)!}, null, park: true);
    }

    Future<void> nextTick(RecordingWaitDeferrals waits) {
      final done = Completer<void>();
      void listener() => done.isCompleted ? null : done.complete();
      waits.parkRevision.addListener(listener);
      return done.future.timeout(const Duration(seconds: 10)).whenComplete(() {
        waits.parkRevision.removeListener(listener);
      });
    }

    test('a cold owner answers null in the build and loads after it', () async {
      await saveParks('owner-a', ['a.bin']);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      final key = RecordingWaitDeferrals.key(filePath: 'a.bin');
      final tick = nextTick(waits);
      expect(waits.loadedParked(key), isNull, reason: 'no decode inside the build');
      await tick;
      expect(waits.loadedParked(key), isTrue);
      expect(waits.loadedParked(RecordingWaitDeferrals.key(filePath: 'b.bin')), isFalse);
    });

    test('a large saved map loads off the UI isolate with the same answers', () async {
      final files = [for (var i = 0; i < 800; i++) 'audio_$i.bin'];
      await saveParks('owner-big', files);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      final tick = nextTick(waits);
      expect(waits.loadedParked(RecordingWaitDeferrals.key(filePath: files.last)), isNull);
      await tick;
      for (final f in [files.first, files[400], files.last]) {
        expect(waits.loadedParked(RecordingWaitDeferrals.key(filePath: f)), isTrue);
        expect(waits.isParked(RecordingWaitDeferrals.key(filePath: f)), isTrue);
      }
    });

    test('a load for an earlier account is dropped, and the gate\'s own read stands', () async {
      await saveParks('owner-a', ['a.bin']);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      final key = RecordingWaitDeferrals.key(filePath: 'a.bin');
      expect(waits.loadedParked(key), isNull);
      SharedPreferencesUtil().uid = 'owner-b';
      await Future<void>.delayed(Duration.zero);
      expect(waits.loadedParked(key), isNull, reason: 'owner-a parks never answer for owner-b');
      await Future<void>.delayed(Duration.zero);
      expect(waits.loadedParked(key), isFalse);

      // The gate reads in line while a build load is pending; the gate's state wins.
      SharedPreferencesUtil().uid = 'owner-a';
      expect(waits.loadedParked(key), isNull);
      expect(waits.isParked(key), isTrue);
      await Future<void>.delayed(Duration.zero);
      expect(waits.loadedParked(key), isTrue);
    });

    test('a gate read during the load still tells the build, and newer state is never overwritten', () async {
      await saveParks('owner-race', ['a.bin']);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      final key = RecordingWaitDeferrals.key(filePath: 'a.bin');
      final revision = waits.parkRevision.value;
      final tick = nextTick(waits);
      expect(waits.loadedParked(key), isNull);
      // The gate loads the owner in line, then the park is cleared: newer than the pending load.
      expect(waits.hasActiveWaits, isTrue);
      await waits.clear({key!});
      await tick;
      expect(waits.parkRevision.value, greaterThan(revision));
      await Future<void>.delayed(Duration.zero);
      expect(waits.loadedParked(key), isFalse, reason: 'the stale load never restores the cleared park');
      expect(waits.isParked(key), isFalse);
    });

    test('the build hears the load finish even when the gate loaded the owner in line first', () async {
      await saveParks('owner-inline', ['a.bin']);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      final key = RecordingWaitDeferrals.key(filePath: 'a.bin');
      final tick = nextTick(waits);
      expect(waits.loadedParked(key), isNull);
      expect(waits.hasActiveWaits, isTrue);
      await tick;
      expect(waits.loadedParked(key), isTrue);
    });

    test('a load finishing after an account switch never answers for the new account', () async {
      await saveParks('owner-a', ['a.bin']);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      final key = RecordingWaitDeferrals.key(filePath: 'a.bin');
      expect(waits.loadedParked(key), isNull);
      SharedPreferencesUtil().uid = 'owner-b';
      expect(waits.isParked(key), isFalse, reason: 'the gate loads owner-b in line');
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);
      expect(waits.loadedParked(key), isFalse);
    });

    for (final size in [1, 800]) {
      test('A to B to A with a park written between: a stale load never replaces newer state ($size saved)', () async {
        final files = [for (var i = 0; i < size; i++) 'old_$i.bin'];
        await saveParks('owner-a', files);
        final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
        final fresh = RecordingWaitDeferrals.key(filePath: 'new.bin')!;
        final tick = nextTick(waits);
        expect(waits.loadedParked(fresh), isNull, reason: 'a cold build read starts a load of the old snapshot');
        // In one synchronous run: the gate loads A and parks another file, loads B, and A returns.
        final write = waits.defer({fresh}, null, park: true);
        SharedPreferencesUtil().uid = 'owner-b';
        expect(waits.isParked(fresh), isFalse);
        SharedPreferencesUtil().uid = 'owner-a';
        // The stale load (microtask, or compute for the large map) finishes now and must stand down.
        await tick;
        await write;
        expect(waits.isParked(fresh), isTrue, reason: 'the gate reloads A with the newer park');
        expect(waits.loadedParked(fresh), isTrue);
        expect(waits.loadedParked(RecordingWaitDeferrals.key(filePath: files.last)), isTrue);
        // A second reader built from the same preferences agrees with the live gate.
        final reader = RecordingWaitDeferrals(DateTime.now, persist: true);
        expect(reader.isParked(fresh), isTrue);
      });
    }

    test('a temporary wait coming and going never ticks the park revision', () async {
      await saveParks('owner-quiet', ['a.bin']);
      final waits = RecordingWaitDeferrals(DateTime.now, persist: true);
      expect(waits.isParked(RecordingWaitDeferrals.key(filePath: 'a.bin')), isTrue);
      final revision = waits.parkRevision.value;
      await waits.defer({'group:session-1'}, 30);
      await waits.clear({'group:session-1'});
      await waits.defer({RecordingWaitDeferrals.key(filePath: 'b.bin')!}, 30);
      expect(waits.parkRevision.value, revision);
      await waits.defer({RecordingWaitDeferrals.key(filePath: 'b.bin')!}, null, park: true);
      expect(waits.parkRevision.value, revision + 1);
    });
  });
}
