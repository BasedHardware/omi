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

  WalCoverageFileStore store({Future<String> Function()? directory}) => WalCoverageFileStore(
        directory ?? () async => dir.path,
        legacyRead: (key) => legacy[key] ?? '',
        legacyWrite: (key, value) async {
          legacyWrites++;
          legacy[key] = value;
          return true;
        },
        legacyRemove: (key) async => legacy.remove(key) != null,
      );

  WalCoverageWaits waitsOn(WalCoverageFileStore files) => WalCoverageWaits(
        () => now,
        files.read,
        files.write,
        encode: WalCoverageFileStore.encodeOffIsolate,
        ready: files.ready,
      );

  List<File> storedFiles() {
    final folder = Directory('${dir.path}/${WalCoverageFileStore.folder}');
    return folder.existsSync() ? folder.listSync().whereType<File>().toList() : [];
  }

  setUp(() async {
    now = DateTime.fromMillisecondsSinceEpoch(1790000000000);
    dir = await Directory.systemTemp.createTemp('wal_coverage_store_');
    legacy = {};
    legacyWrites = 0;
  });

  tearDown(() => dir.delete(recursive: true));

  test('a drain turn over 6,800 WALs reads storage once, not once per WAL', () async {
    var reads = 0;
    final stored = <String, String>{};
    final waits = WalCoverageWaits(() => now, (key) {
      reads++;
      return stored[key] ?? '';
    }, (key, value) async {
      stored[key] = value;
      return true;
    });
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
    final written = storedFiles();
    expect(written, hasLength(1));
    expect(written.single.path, endsWith('.json'));
    expect((jsonDecode(written.single.readAsStringSync())['files'] as Map), hasLength(2));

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
    final stored = jsonDecode(storedFiles().single.readAsStringSync())['files'] as Map;
    expect(stored.values.map((row) => row['name']), unorderedEquals(['audio_a.bin', 'audio_b.bin']));

    // A later process reads only the file, even if a stale copy reappeared.
    legacy[legacyKey] = old[legacyKey]!;
    final later = waitsOn(store());
    await later.ready(owner);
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
}
