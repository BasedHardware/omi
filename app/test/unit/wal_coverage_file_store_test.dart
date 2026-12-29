import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';

// RC1 of the iOS foreground-lag trace: the drain asked WalCoverageWaits about
// every pending WAL through SharedPreferences, and each save JSON-encoded the
// whole index on the UI isolate and wrote it into NSUserDefaults.
void main() {
  final a = {'name': 'audio_a.bin', 'sha256': 'a' * 64};
  final b = {'name': 'audio_b.bin', 'sha256': 'b' * 64};
  const owner = 'account-a';
  const device = 'abcdef01';
  const url = 'https://example.invalid/v2/sync-local-files';

  late DateTime now;
  late Directory dir;
  late Map<String, String> legacy;
  late int legacyWrites;

  // A store keeps the preferences of the test that made it: a save still running when that test ends
  // must not land in the next test's.
  WalCoverageFileStore store({Future<String> Function()? directory}) {
    final (root, prefs) = (dir.path, legacy);
    return WalCoverageFileStore(
      directory ?? () async => root,
      legacyRead: (key) => prefs[key] ?? '',
      legacyWrite: (key, value) async {
        if (identical(prefs, legacy)) legacyWrites++;
        prefs[key] = value;
        return true;
      },
      legacyRemove: (key) async => prefs.remove(key) != null,
    );
  }

  WalCoverageWaits waitsOn(WalCoverageFileStore files) => WalCoverageWaits(
        () => now,
        files.read,
        files.write,
        encode: WalCoverageFileStore.encodeOffIsolate,
        ready: files.ready,
        append: files.append,
        purgeOwner: files.purgeOwner,
        purgeAll: files.purgeAll,
      );

  List<File> storedFiles() {
    final folder = Directory('${dir.path}/${WalCoverageFileStore.folder}');
    return folder.existsSync() ? folder.listSync().whereType<File>().toList() : [];
  }

  File baseFile() => storedFiles().singleWhere((file) => file.path.endsWith('.json'));
  File? deltaLog() => storedFiles().where((file) => file.path.endsWith('.jsonl')).firstOrNull;

  setUp(() async {
    now = DateTime.fromMillisecondsSinceEpoch(1790000000000);
    dir = await Directory.systemTemp.createTemp('wal_coverage_store_');
    legacy = {};
    legacyWrites = 0;
  });

  tearDown(() async {
    for (var i = 0; i < 5; i++) {
      try {
        if (await dir.exists()) await dir.delete(recursive: true);
        return;
      } on FileSystemException {
        await Future<void>.delayed(const Duration(milliseconds: 20));
      }
    }
  });

  test('a drain turn over 6,800 WALs reads storage once, not once per WAL', () async {
    var reads = 0;
    final stored = <String, String>{};
    final waits = WalCoverageWaits(
      () => now,
      (key) {
        reads++;
        return stored[key] ?? '';
      },
      (key, value) async {
        stored[key] = value;
        return true;
      },
    );
    await waits.remember(owner, [a, b], WalCoverageWaits.bundleKey(device, url, [a, b]), null, 120);
    final names = ['audio_a.bin', 'audio_b.bin', for (var i = 0; i < 6798; i++) 'audio_omi_$i.bin'];

    reads = 0;
    final turn = waits.turn(owner);
    expect(reads, 1, reason: 'the turn resolves the owner index once');
    expect(turn.hasAny, isTrue);
    expect(names.where(turn.isPaced), ['audio_a.bin', 'audio_b.bin']);
    expect(names.where(turn.recoveryDue), isEmpty);
    expect(reads, 1, reason: '0 storage reads in the per-WAL loop');

    // The turn answers exactly as the per-call API does.
    for (final name in names.take(50)) {
      expect(turn.isPaced(name), waits.isPacedFilePath(owner, '/docs/$name'));
    }
    now = now.add(const Duration(hours: 24));
    final later = waits.turn(owner);
    expect(later.recoveryDue('audio_a.bin'), isTrue);
    expect(later.isPaced('audio_a.bin'), isFalse);
    expect(later.recoveryDue(''), isFalse);
    expect(waits.turn('').hasAny, isFalse);
    expect(waits.turn('account-b').hasAny, isFalse);
  });

  test('saves go to an atomic per-owner file, never to preferences, and reads stay in memory', () async {
    final files = store();
    final waits = waitsOn(files);
    final key = WalCoverageWaits.bundleKey(device, url, [a, b]);
    await waits.remember(owner, [a, b], key, null, 120);

    expect(legacyWrites, 0, reason: 'no NSUserDefaults write');
    expect(legacy, isEmpty);
    // The save appended its two rows to the owner's delta log.
    final written = storedFiles();
    expect(written, hasLength(1));
    expect(written.single.path, endsWith('.jsonl'));
    expect(jsonDecode(written.single.readAsStringSync().trim()) as List, hasLength(2));

    final disk = files.diskReadsForTesting, prefs = files.legacyReadsForTesting;
    for (var i = 0; i < 1000; i++) {
      waits.isPacedFilePath(owner, '/docs/audio_$i.bin');
      waits.turn(owner);
    }
    expect(files.diskReadsForTesting, disk, reason: 'the in-memory copy is authoritative');
    expect(files.legacyReadsForTesting, prefs);

    // A restart loads the file and keeps the answers.
    final restarted = waitsOn(store());
    await restarted.ready(owner);
    expect(restarted.isPaced(owner, 'audio_a.bin'), isTrue);
    expect(restarted.waitFor(owner, b), waits.waitFor(owner, b));
    // Loading folded the log into the atomic base file.
    expect(deltaLog(), isNull);
    expect((jsonDecode(baseFile().readAsStringSync())['files'] as Map), hasLength(2));
  });

  test('reserveRecovery is durable on disk before it returns true', () async {
    final key = WalCoverageWaits.bundleKey(device, url, [a]);
    await waitsOn(store()).remember(owner, [a], key, null, 30);
    now = now.add(const Duration(hours: 24));

    expect(await waitsOn(store()).reserveRecovery(owner, a), isTrue);
    // A crash right after the grant request: a fresh process sees the slot taken.
    final afterCrash = waitsOn(store());
    expect(await afterCrash.reserveRecovery(owner, a), isFalse);
    expect(afterCrash.isPaced(owner, a['name']!), isTrue);
    expect(storedFiles().where((file) => file.path.endsWith('.tmp')), isEmpty);
  });

  test('a legacy preferences index is migrated once into its file and removed from preferences', () async {
    // An older build wrote the index into SharedPreferences.
    final old = <String, String>{};
    final oldWaits = WalCoverageWaits(() => now, (key) => old[key] ?? '', (key, value) async {
      old[key] = value;
      return true;
    });
    await oldWaits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
    legacy.addAll(old);
    final legacyKey = legacy.keys.single;

    final files = store();
    final waits = waitsOn(files);
    await waits.ready(owner);
    expect(waits.isPaced(owner, 'audio_a.bin'), isTrue, reason: 'the migrated index answers');
    // The next save lands after the migration write; both leave preferences empty.
    await waits.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
    expect(legacy.containsKey(legacyKey), isFalse, reason: 'NSUserDefaults no longer carries the blob');
    expect(legacyWrites, 0);

    // A later process reads only the file, even if a stale copy reappeared.
    legacy[legacyKey] = old[legacyKey]!;
    final later = waitsOn(store());
    await later.ready(owner);
    final stored = jsonDecode(baseFile().readAsStringSync())['files'] as Map;
    expect(stored.values.map((row) => row['name']), unorderedEquals(['audio_a.bin', 'audio_b.bin']));
    expect(later.isPaced(owner, 'audio_b.bin'), isTrue);
    await later.clear(owner, [b], 'unused');
    expect(legacy.containsKey(legacyKey), isFalse);
  });

  test('saves land in call order even when encoding runs off the UI isolate', () async {
    final waits = waitsOn(store());
    final key = WalCoverageWaits.bundleKey(device, url, [a, b]);
    final saves = [
      waits.remember(owner, [a], key, null, 120),
      waits.remember(owner, [b], key, null, 120),
      waits.clear(owner, [a], key),
    ];
    await Future.wait(saves);
    final reloaded = waitsOn(store());
    await reloaded.ready(owner);
    expect(reloaded.hasTrackedName(owner, 'audio_a.bin'), isFalse);
    expect(reloaded.hasTrackedName(owner, 'audio_b.bin'), isTrue);
  });

  test('without a documents directory the waits stay on preferences and never hang', () async {
    final files = store(directory: () async => throw StateError('no path_provider'));
    final waits = waitsOn(files);
    await waits.ready(owner);
    expect(await waits.reserveRecovery(owner, a), isFalse);
    await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
    expect(legacyWrites, 1);
    expect(legacy.values.single, contains('audio_a.bin'));
    expect(waits.isPaced(owner, 'audio_a.bin'), isTrue);
    expect(storedFiles(), isEmpty);
  });

  group('review findings', () {
    // An older build (or a session without a documents directory) left [claims] in preferences.
    Future<String> legacyIndex(List<Map<String, String>> claims) async {
      final old = <String, String>{};
      final oldWaits = WalCoverageWaits(() => now, (key) => old[key] ?? '', (key, value) async {
        old[key] = value;
        return true;
      });
      await oldWaits.remember(owner, claims, WalCoverageWaits.bundleKey(device, url, claims), null, 120);
      legacy.addAll(old);
      return old.keys.single;
    }

    Future<void> chmod(String mode, String path) async {
      final result = await Process.run('chmod', [mode, path]);
      expect(result.exitCode, 0, reason: '${result.stderr}');
    }

    test('a compaction that cannot write (full disk) still loads the merged log', () async {
      final waits = waitsOn(store());
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      await waits.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      final folder = '${dir.path}/${WalCoverageFileStore.folder}';
      await chmod('555', folder);
      addTearDown(() => chmod('755', folder));

      final files = store();
      final reloaded = waitsOn(files);
      await reloaded.ready(owner); // never throws
      expect(files.compactionsForTesting, 1);
      expect(reloaded.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(reloaded.isPaced(owner, 'audio_b.bin'), isTrue);
      expect(deltaLog(), isNotNull, reason: 'the log stays until a base holds it');
      await chmod('755', folder);
      final later = waitsOn(store());
      await later.ready(owner);
      expect(later.isPaced(owner, 'audio_b.bin'), isTrue);
    });

    test('an unreadable base is never written over and its preferences rows are kept', () async {
      final waits = waitsOn(store());
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      await waitsOn(store()).ready(owner); // compacts into the base file
      final base = baseFile();
      final before = base.readAsStringSync();
      final legacyKey = await legacyIndex([b]);
      await chmod('000', base.path);
      addTearDown(() => chmod('644', base.path));

      final locked = waitsOn(store());
      await locked.ready(owner);
      expect(legacy.containsKey(legacyKey), isTrue, reason: 'preferences rows are not dropped');
      expect(locked.isPaced(owner, 'audio_b.bin'), isTrue);
      await locked.remember(owner, [b], 'kb', null, 60);
      expect(legacyWrites, 1, reason: 'this session saves to preferences');
      expect(deltaLog(), isNull, reason: 'no append beside an unread base');

      await chmod('644', base.path);
      expect(base.readAsStringSync(), before, reason: 'the unreadable base was not replaced');
      final unlockedFiles = store();
      final unlocked = waitsOn(unlockedFiles);
      await unlocked.ready(owner);
      expect(unlocked.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(unlocked.isPaced(owner, 'audio_b.bin'), isTrue);
      await unlockedFiles.write('drain', ''); // lands after the migration write
      expect(legacy.containsKey(legacyKey), isFalse, reason: 'removed once the base holds the merged rows');
    });

    test('preferences rows the file lacks are merged in, then removed once the base holds them', () async {
      // A session that ran past the 5 s documents-directory timeout saved [b] to preferences.
      await waitsOn(store()).remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      final legacyKey = await legacyIndex([b]);

      final merged = waitsOn(store());
      await merged.ready(owner);
      expect(merged.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(merged.isPaced(owner, 'audio_b.bin'), isTrue);
      await merged.remember(owner, [a], 'ka', null, 60); // lands after the migration write
      expect(legacy.containsKey(legacyKey), isFalse);
      final stored = jsonDecode(baseFile().readAsStringSync())['files'] as Map;
      expect(stored.values.map((row) => row['name']), unorderedEquals(['audio_a.bin', 'audio_b.bin']));
    });

    test('a failed migration write keeps appends off and the legacy rows in preferences', () async {
      final legacyKey = await legacyIndex([a]);
      await chmod('555', dir.path);
      addTearDown(() => chmod('755', dir.path));

      final files = store();
      final waits = waitsOn(files);
      await waits.ready(owner);
      final c = {'name': 'audio_c.bin', 'sha256': 'c' * 64};
      await waits.remember(owner, [c], WalCoverageWaits.bundleKey(device, url, [c]), null, 120);
      expect(files.appendsForTesting, 0, reason: 'no delta append without a base holding the legacy rows');
      expect(legacy.containsKey(legacyKey), isTrue);
      expect(legacy[legacyKey], contains('audio_c.bin'), reason: 'the save fell back to preferences');

      await chmod('755', dir.path);
      final restarted = waitsOn(store());
      await restarted.ready(owner);
      expect(restarted.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(restarted.isPaced(owner, 'audio_c.bin'), isTrue);
    });

    test('an owner evicted from the decoded cache keeps its appended waits', () async {
      final files = store();
      final waits = waitsOn(files);
      await waits.ready(owner);
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      expect(files.appendsForTesting, 1);
      for (var i = 0; i < 8; i++) {
        await waits.ready('account-$i');
        waits.turn('account-$i');
        waits.hasAnyTracked('account-$i');
      }
      // Each other owner held a decoded index, so owner's was evicted at the cap.
      for (var i = 0; i < 8; i++) {
        await waits.remember('account-$i', [b], 'k$i', null, 60);
      }
      expect(waits.isPaced(owner, 'audio_a.bin'), isTrue, reason: 'the appended wait survives eviction');
      expect(waits.isPaced('account-0', 'audio_b.bin'), isTrue);
      await files.write('drain', ''); // lands after the eviction writes
    });
  });

  group('delta log', () {
    final claims = [
      for (var i = 0; i < 5000; i++) {'name': 'audio_omi_$i.bin', 'sha256': i.toRadixString(16).padLeft(64, '0')},
    ];

    test('reserveRecovery on a 5,000-file index appends one row, never the index, and survives a crash', () async {
      final files = store();
      final waits = waitsOn(files);
      await waits.remember(owner, claims, WalCoverageWaits.bundleKey(device, url, claims.take(1).toList()), null, 30);
      // Start from a compacted 5,000-row base, as after a restart.
      final loaded = waitsOn(store());
      await loaded.ready(owner);
      expect(deltaLog(), isNull);
      final baseBefore = baseFile().readAsStringSync();
      now = now.add(const Duration(hours: 24));

      final fullSaves = WalCoverageWaits.fullSavesForTesting;
      final target = claims[1234];
      expect(await loaded.reserveRecovery(owner, target), isTrue);
      expect(WalCoverageWaits.fullSavesForTesting, fullSaves, reason: 'no whole-index copy or encode');
      final lines = deltaLog()!.readAsLinesSync();
      expect(lines, hasLength(1));
      final ops = jsonDecode(lines.single) as List;
      expect(ops, hasLength(1), reason: 'one file row per reserveRecovery, not 5,000');
      expect(utf8.encode(lines.single).length, lessThan(400));
      expect(baseFile().readAsStringSync(), baseBefore, reason: 'the base is not rewritten per save');

      // A crash right after: a fresh process replays the log and sees the slot taken.
      final afterCrash = waitsOn(store());
      expect(await afterCrash.reserveRecovery(owner, target), isFalse);
      expect(afterCrash.isPaced(owner, target['name']!), isTrue);
      expect(await afterCrash.reserveRecovery(owner, claims[77]), isTrue, reason: 'other files keep their slot');
      expect(deltaLog()!.readAsLinesSync(), hasLength(1), reason: 'the load compacted, then one new row');
      expect((jsonDecode(baseFile().readAsStringSync())['files'] as Map), hasLength(5000));
      expect(storedFiles().where((file) => file.path.endsWith('.tmp')), isEmpty);
    });

    test('a torn trailing append is ignored and earlier rows survive', () async {
      final waits = waitsOn(store());
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      await waits.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      // A crash in the middle of a third append.
      deltaLog()!.writeAsStringSync('[["f","${'c' * 64}",{"id":"x","fir', mode: FileMode.append);

      final reloaded = waitsOn(store());
      await reloaded.ready(owner);
      expect(reloaded.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(reloaded.isPaced(owner, 'audio_b.bin'), isTrue);
      expect((jsonDecode(baseFile().readAsStringSync())['files'] as Map), hasLength(2));
      expect(deltaLog(), isNull);
      // Clearing is a delta too, and replays.
      await reloaded.clear(owner, [a], 'unused');
      final again = waitsOn(store());
      await again.ready(owner);
      expect(again.hasTrackedName(owner, 'audio_a.bin'), isFalse);
      expect(again.hasTrackedName(owner, 'audio_b.bin'), isTrue);
    });

    test('the log compacts into the base after maxDeltaLines appends', () async {
      final files = store();
      final waits = waitsOn(files);
      for (var i = 0; i < WalCoverageFileStore.maxDeltaLines; i++) {
        await waits.remember(owner, [claims[i]], 'k$i', null, 120);
      }
      expect(files.compactionsForTesting, 1);
      expect(deltaLog(), isNull);
      expect(
        (jsonDecode(baseFile().readAsStringSync())['files'] as Map),
        hasLength(WalCoverageFileStore.maxDeltaLines),
      );
      await waits.remember(owner, [a], 'ka', null, 120);
      expect(deltaLog()!.readAsLinesSync(), hasLength(1));
      final reloaded = waitsOn(store());
      await reloaded.ready(owner);
      expect(reloaded.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(reloaded.isPaced(owner, claims[0]['name']!), isTrue);
    });

    test('a torn log left behind by failed compaction starts the next append on a fresh line', () async {
      final first = waitsOn(store());
      await first.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      // Crash leaves an unterminated malformed trailing line in the delta log.
      final log = deltaLog()!;
      log.writeAsStringSync('[["f","${'c' * 64}",{"id":"x","fir', mode: FileMode.append);

      // Block startup compaction by placing a directory at the base .tmp path.
      final basePath = log.path.replaceFirst(RegExp(r'\.jsonl$'), '.json');
      final blocker = Directory('$basePath.tmp')..createSync(recursive: true);

      final loaded = waitsOn(store());
      await loaded.ready(owner);
      expect(loaded.isPaced(owner, 'audio_a.bin'), isTrue);
      expect(deltaLog(), isNotNull, reason: 'compaction failed so the torn log remains on disk');

      // Space returns: reserveRecovery appends onto the existing torn log and must start on a fresh line.
      blocker.deleteSync();
      now = now.add(const Duration(hours: 24));
      expect(await loaded.reserveRecovery(owner, a), isTrue);

      final afterRestart = waitsOn(store());
      await afterRestart.ready(owner);
      expect(
        await afterRestart.reserveRecovery(owner, a),
        isFalse,
        reason: 'the recovery checkpoint landed on its own line and survived restart',
      );
    });

    test('preferences fallback after failed migration preserves newer daily recovery reservation on restart', () async {
      // Seed overdue A on disk and unrelated B in preferences.
      final seeded = waitsOn(store());
      await seeded.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 60);
      final compact = waitsOn(store());
      await compact.ready(owner); // compacts A into base file
      expect(deltaLog(), isNull);
      final basePath = baseFile().path;

      // Put unrelated B into legacy preferences so load enters migration.
      final legacyOnly = WalCoverageWaits(() => now, (k) => legacy[k] ?? '', (k, v) async {
        legacy[k] = v;
        return true;
      });
      await legacyOnly.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 60);

      // Block base rewrite so migration fails and stays unmigrated, falling back to preferences.
      final blocker = Directory('$basePath.tmp')..createSync(recursive: true);

      final duringOutage = waitsOn(store());
      await duringOutage.ready(owner);
      now = now.add(const Duration(hours: 24));
      expect(
        await duringOutage.reserveRecovery(owner, a),
        isTrue,
        reason: 'preferences fallback persists the newer daily reservation',
      );

      // Restart once disk writes work again: merge must keep A's newer nextRecovery from prefs.
      blocker.deleteSync();
      final restarted = waitsOn(store());
      await restarted.ready(owner);
      expect(
        await restarted.reserveRecovery(owner, a),
        isFalse,
        reason: 'same-digest nextRecovery from preferences fallback survived reconciliation',
      );
      expect(restarted.hasTrackedName(owner, 'audio_b.bin'), isTrue);
    });
  });

  group('account purge and sign-out cleanup (F2)', () {
    test('purgeOwner removes only the outgoing owner base, delta log and memory state', () async {
      final files = store();
      final waits = waitsOn(files);
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      await waits.remember('account-b', [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      // Compact owner's log into a base file, then append another delta so both .json and .jsonl exist.
      final restarted = waitsOn(store());
      await restarted.ready(owner);
      await restarted.ready('account-b');
      await restarted.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      expect(storedFiles().length, 3);

      await restarted.purgeOwner(owner);
      expect(restarted.hasTrackedName(owner, 'audio_a.bin'), isFalse);
      expect(restarted.hasTrackedName(owner, 'audio_b.bin'), isFalse);
      expect(restarted.hasTrackedName('account-b', 'audio_b.bin'), isTrue);
      expect(storedFiles(), hasLength(1), reason: 'only account-b base file remains');

      final fresh = waitsOn(store());
      await fresh.ready(owner);
      await fresh.ready('account-b');
      expect(fresh.hasTrackedName(owner, 'audio_a.bin'), isFalse);
      expect(fresh.hasTrackedName('account-b', 'audio_b.bin'), isTrue);
    });

    test('purgeAll empties wal_coverage_waits folder and clears in-memory state even across queued writes', () async {
      final files = store();
      final waits = waitsOn(files);
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      await waits.remember('account-b', [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      expect(storedFiles(), hasLength(2));

      // Queue a save right before purgeAll; purgeAll must serialize after it and leave disk empty.
      final pendingSave = waits.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      await waits.purgeAll();
      await pendingSave;

      expect(storedFiles(), isEmpty);
      expect(Directory('${dir.path}/${WalCoverageFileStore.folder}').existsSync(), isFalse);
      expect(waits.hasTrackedName(owner, 'audio_a.bin'), isFalse);
      expect(waits.hasTrackedName('account-b', 'audio_b.bin'), isFalse);

      // Signing back in later still writes cleanly.
      await waits.remember('account-c', [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      expect(storedFiles(), hasLength(1));
      expect(waits.hasTrackedName('account-c', 'audio_a.bin'), isTrue);
    });

    test('purgeAllActiveOrDisk wipes disk on cold-start sign-out and delegates when registered', () async {
      addTearDown(() => WalCoverageFileStore.registerClearAllHandler(null));
      final files = store();
      final waits = waitsOn(files);
      await waits.remember(owner, [a], WalCoverageWaits.bundleKey(device, url, [a]), null, 120);
      expect(storedFiles(), hasLength(1));

      // Simulate cold-start sign-out before singleton registration: handler is null, disk folder is still deleted.
      WalCoverageFileStore.registerClearAllHandler(null);
      await WalCoverageFileStore.purgeAllActiveOrDisk(directory: () async => dir.path);
      expect(Directory('${dir.path}/${WalCoverageFileStore.folder}').existsSync(), isFalse);

      // With a registered handler, purgeAllActiveOrDisk invokes it to clear both memory and disk.
      await waits.remember(owner, [b], WalCoverageWaits.bundleKey(device, url, [b]), null, 120);
      expect(storedFiles(), hasLength(1));
      WalCoverageFileStore.registerClearAllHandler(waits.purgeAll);
      await WalCoverageFileStore.purgeAllActiveOrDisk();
      expect(storedFiles(), isEmpty);
      expect(waits.hasTrackedName(owner, 'audio_b.bin'), isFalse);
    });
  });
}
