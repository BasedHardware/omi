import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  final a = {'name': 'audio_a.bin', 'sha256': 'a' * 64};
  final b = {'name': 'audio_b.bin', 'sha256': 'b' * 64};
  const owner = 'account-a';
  const otherOwner = 'account-b';
  const device = 'abcdef01';
  const url = 'https://example.invalid/v2/sync-local-files';

  late DateTime now;
  late Map<String, String> preferences;
  WalCoverageWaits restart() => WalCoverageWaits(() => now, (key) => preferences[key] ?? '', (key, value) async {
        preferences[key] = value;
        return true;
      });
  String ticket() => '${now.millisecondsSinceEpoch ~/ 1000 + 3600}.${'a' * 64}.${'b' * 64}.437000.${'c' * 64}';

  setUp(() {
    now = DateTime.fromMillisecondsSinceEpoch(1790000000000);
    preferences = {};
  });

  test('exact ticket survives restart, claim order, and account boundaries', () async {
    final key = WalCoverageWaits.bundleKey(device, url, [a, b]);
    final original = ticket();
    await restart().remember(owner, [a, b], key, original, 30);
    final loaded = restart();
    expect(loaded.ticketFor(owner, WalCoverageWaits.bundleKey(device, url, [b, a])), original);
    expect(loaded.ticketFor(otherOwner, key), isNull);
    expect(loaded.ticketFor(owner, WalCoverageWaits.bundleKey('new-device', url, [a, b])), isNull);
    expect(loaded.ticketFor(owner, WalCoverageWaits.bundleKey(device, url, [a])), isNull);
    expect(loaded.waitFor(owner, {...a, 'sha256': 'c' * 64}), isNull);
    now = now.add(const Duration(hours: 1));
    expect(loaded.ticketFor(owner, key), isNull);
  });

  test('renewal and rebundling keep the original member deadline', () async {
    final first = now.millisecondsSinceEpoch;
    final original = WalCoverageWaits.bundleKey(device, url, [a]);
    await restart().remember(owner, [a], original, ticket(), 1800);
    expect(restart().waitFor(owner, a)?.dueMs, first + const Duration(minutes: 30).inMilliseconds);

    now = now.add(const Duration(hours: 23, minutes: 50));
    final rebundled = WalCoverageWaits.bundleKey(device, url, [a, b]);
    await restart().remember(owner, [a, b], rebundled, ticket(), 1800);
    final loaded = restart();
    expect(loaded.waitFor(owner, a),
        (firstMs: first, dueMs: first + const Duration(hours: 24).inMilliseconds, nextRecoveryMs: 0, retain: false));
    expect(loaded.waitFor(owner, b)?.firstMs, now.millisecondsSinceEpoch);
    expect(loaded.waitFor(owner, b)?.dueMs, now.add(const Duration(minutes: 30)).millisecondsSinceEpoch);
    expect(
      WalCoverageWaits.recoveryAt('audio_1790000000.bin', first),
      first + const Duration(hours: 24).inMilliseconds,
    );

    now = now.add(const Duration(days: 7));
    final old = now.subtract(const Duration(days: 28)).millisecondsSinceEpoch ~/ 1000;
    expect(
      WalCoverageWaits.recoveryAt('audio_$old.bin', now.millisecondsSinceEpoch),
      lessThanOrEqualTo(now.millisecondsSinceEpoch),
    );
  });

  test('Limitless millisecond names reach the same capture-age bound as second names', () {
    final first = now.millisecondsSinceEpoch;
    final captureMs = first - const Duration(days: 28, hours: 1).inMilliseconds;
    expect(
      WalCoverageWaits.recoveryAt('audio_limitless_opus_16000_1_fs320_r123_4_$captureMs.bin', first),
      captureMs + const Duration(days: 28).inMilliseconds,
    );
  });

  test('recovery uses one durable daily slot and retains unresolved bytes across a rollback', () async {
    final key = WalCoverageWaits.bundleKey(device, url, [a]);
    final first = now.millisecondsSinceEpoch;
    await restart().remember(owner, [a], key, null, 30);
    expect(await restart().reserveRecovery(owner, a), isFalse);

    now = now.add(const Duration(hours: 24));
    expect(restart().recoveryDue(owner, a['name']!), isTrue);
    expect(await restart().reserveRecovery(owner, a), isTrue);
    expect(await restart().reserveRecovery(owner, a), isFalse);
    expect(restart().isPaced(owner, a['name']!), isTrue);
    expect(restart().hasTrackedName(otherOwner, a['name']!), isFalse);

    // A server without the recovery flag sends no grant. The checkpoint
    // and lookback protection survive that response and a phone restart.
    now = now.add(const Duration(minutes: 30));
    await restart().remember(owner, [a, b], WalCoverageWaits.bundleKey(device, url, [a, b]), ticket(), 30);
    expect(restart().waitFor(owner, a)?.firstMs, first);
    expect(restart().hasTrackedName(owner, a['name']!), isTrue);
    expect(await restart().reserveRecovery(owner, a), isFalse);

    now = now.add(const Duration(hours: 24));
    expect(await restart().reserveRecovery(owner, a), isTrue);
    await restart().retainLocally(owner, a);
    now = now.add(const Duration(days: 2));
    expect(await restart().reserveRecovery(owner, a), isFalse);
    expect(restart().hasTrackedName(owner, a['name']!), isTrue);
  });

  group('WalCoverageWaits.basename exact Uri.file equivalence', () {
    test('matches Uri.file(path, windows: false).pathSegments.last for POSIX paths', () {
      const posixCases = [
        'audio_1790000000.bin',
        '/audio_1790000000.bin',
        '/var/mobile/Containers/Data/Application/UUID/Documents/audio_omi_1790000000.bin',
        'relative/dir/audio_omi_1790000000.bin',
        'a//b/audio.bin',
        '/a/b/',
        'a/b/',
        'a/b/audio with spaces.bin',
        'a/b/100%20real%25name.bin',
        'a/b/file#frag?q=1.bin',
        '.',
        '..',
        '/a/./b',
        '/a/../b',
        '/a/b/.',
        '/a/b/..',
        '...',
      ];
      for (final path in posixCases) {
        final expected = Uri.file(path, windows: false).pathSegments.last;
        expect(WalCoverageWaits.basename(path), expected, reason: 'posix path=$path');
      }
      // Bare filename returns identical String instance (zero allocation).
      const bare = 'audio_omi_1790000000.bin';
      expect(identical(WalCoverageWaits.basename(bare), bare), isTrue);
      // Empty and bare root return empty string safely without throwing.
      expect(WalCoverageWaits.basename(''), '');
      expect(WalCoverageWaits.basename('/'), '');
      expect(WalCoverageWaits.basename(r'\'), '');
    });

    test('matches Uri.file(path, windows: true).pathSegments.last for Windows paths', () {
      const winCases = [
        r'C:\Users\omi\Documents\audio_1790000000.bin',
        r'C:\Users\omi\audio with spaces.bin',
        r'C:\Users\omi\100%20real.bin',
        r'C:\Users\omi\',
        r'C:\',
        r'a\b\audio.bin',
        r'a\b/audio.bin',
        r'a/b\audio.bin',
      ];
      for (final path in winCases) {
        final expected = Uri.file(path, windows: true).pathSegments.last;
        expect(WalCoverageWaits.basename(path), expected, reason: 'windows path=$path');
      }
    });
  });

  group('filePath coverage pacing helpers & zero-wait fast path', () {
    test('hasTrackedFilePath, isPacedFilePath, recoveryDueForFilePath handle edge cases and active vs empty waits',
        () async {
      final waits = restart();
      expect(waits.hasAnyTracked(owner), isFalse);
      expect(waits.hasTrackedFilePath(owner, null), isFalse);
      expect(waits.hasTrackedFilePath(owner, ''), isFalse);
      expect(waits.isPacedFilePath(owner, '/deep/path/audio with spaces %20.bin'), isFalse);
      expect(waits.recoveryDueForFilePath(owner, '/deep/path/audio with spaces %20.bin'), isFalse);

      final spacedClaim = {'name': 'audio with spaces %20.bin', 'sha256': 'd' * 64};
      final key = WalCoverageWaits.bundleKey(device, url, [spacedClaim]);
      await waits.remember(owner, [spacedClaim], key, null, 120);

      expect(waits.hasAnyTracked(owner), isTrue);
      expect(waits.hasAnyTracked(otherOwner), isFalse);
      expect(waits.hasAnyTracked(''), isFalse);

      for (final path in [
        'audio with spaces %20.bin',
        '/var/mobile/Documents/audio with spaces %20.bin',
        r'C:\Users\omi\audio with spaces %20.bin',
      ]) {
        expect(waits.hasTrackedFilePath(owner, path), isTrue, reason: 'path=$path');
        expect(waits.isPacedFilePath(owner, path), isTrue, reason: 'path=$path');
        expect(waits.recoveryDueForFilePath(owner, path), isFalse, reason: 'path=$path');
      }
      expect(waits.hasTrackedFilePath(owner, '/var/mobile/Documents/'), isFalse);
      expect(waits.hasTrackedFilePath(owner, null), isFalse);
      expect(waits.hasTrackedFilePath(owner, ''), isFalse);

      now = now.add(const Duration(hours: 24));
      expect(waits.recoveryDueForFilePath(owner, '/deep/dir/audio with spaces %20.bin'), isTrue);
      expect(waits.isPacedFilePath(owner, '/deep/dir/audio with spaces %20.bin'), isFalse);
    });

    test('top-level syncWal coverage helpers respect SharedPreferencesUtil().uid and active vs empty waits', () async {
      SharedPreferences.setMockInitialValues({'uid': 'coverage-test-uid'});
      await SharedPreferencesUtil.init();

      expect(syncWalHasAnyCoverageWaits(), isFalse);
      expect(syncWalHasUnresolvedCoverage(null), isFalse);
      expect(syncWalHasUnresolvedCoverage(''), isFalse);
      expect(syncWalHasUnresolvedCoverage('/docs/audio_empty.bin'), isFalse);
      expect(syncWalCoverageIsPaced('/docs/audio_empty.bin'), isFalse);
      expect(syncWalCoverageRecoveryDue('/docs/audio_empty.bin'), isFalse);

      // Persist an active wait under the same SharedPreferences key format and verify top-level wrappers.
      final liveWaits = WalCoverageWaits(
        DateTime.now,
        (k) => SharedPreferencesUtil().getString(k),
        (k, v) => SharedPreferencesUtil().saveString(k, v),
      );
      final claim = {'name': 'audio_top level%20.bin', 'sha256': 'e' * 64};
      final bundleKey = WalCoverageWaits.bundleKey(device, url, [claim]);
      await liveWaits.remember('coverage-test-uid', [claim], bundleKey, null, 120);

      expect(syncWalHasAnyCoverageWaits(), isTrue);
      expect(syncWalHasUnresolvedCoverage('/var/docs/audio_top level%20.bin'), isTrue);
      expect(syncWalCoverageIsPaced('/var/docs/audio_top level%20.bin'), isTrue);
      expect(syncWalCoverageRecoveryDue('/var/docs/audio_top level%20.bin'), isFalse);
      expect(syncWalHasUnresolvedCoverage('/var/docs/other.bin'), isFalse);

      await liveWaits.clear('coverage-test-uid', [claim], bundleKey);
      expect(syncWalHasAnyCoverageWaits(), isFalse);
      expect(syncWalCoverageIsPaced('/var/docs/audio_top level%20.bin'), isFalse);
    });
  });

  group('drain-scan cost', () {
    final paths = ['/docs/audio_a.bin', '/docs/audio_b.bin', for (var i = 0; i < 500; i++) '/docs/other_$i.bin'];

    test('drain lookups never hash, and a save never rebuilds the index', () async {
      final waits = restart();
      final key = WalCoverageWaits.bundleKey(device, url, [a, b]);
      await waits.remember(owner, [a, b], key, null, 120);

      WalCoverageWaits.keyHashesForTesting = 0;
      final decodes = WalCoverageWaits.decodesForTesting;
      for (var pass = 0; pass < 3; pass++) {
        expect(paths.where((p) => waits.isPacedFilePath(owner, p)), ['/docs/audio_a.bin', '/docs/audio_b.bin']);
        expect(paths.where((p) => waits.recoveryDueForFilePath(owner, p)), isEmpty);
        expect(paths.where((p) => waits.hasTrackedFilePath(owner, p)), hasLength(2));
        // A probe between drain passes saves; the next pass must reuse the index.
        await waits.remember(owner, [a], key, null, 120);
      }
      expect(WalCoverageWaits.decodesForTesting, decodes, reason: 'our own saves never re-decode the stored index');
      WalCoverageWaits.keyHashesForTesting = 0;
      for (final path in paths) {
        waits.isPacedFilePath(owner, path);
      }
      expect(WalCoverageWaits.keyHashesForTesting, 0, reason: 'no SHA-256 or jsonEncode per lookup');

      // A restart decodes once and still finds both files by name, without hashing.
      final restarted = restart();
      WalCoverageWaits.keyHashesForTesting = 0;
      expect(paths.where((p) => restarted.isPacedFilePath(owner, p)), ['/docs/audio_a.bin', '/docs/audio_b.bin']);
      expect(WalCoverageWaits.keyHashesForTesting, 0);

      // Past every due time: the pacing check needs no lookup at all.
      now = now.add(const Duration(minutes: 3));
      final fresh = restart();
      expect(paths.where((p) => fresh.isPacedFilePath(owner, p)), isEmpty);
      expect(fresh.hasTrackedFilePath(owner, '/docs/audio_a.bin'), isTrue);

      // A retained file paces indefinitely after recovery, so the fast path must not skip it.
      now = now.add(const Duration(hours: 24));
      await fresh.retainLocally(owner, a);
      expect(fresh.isPacedFilePath(owner, '/docs/audio_a.bin'), isTrue);
      expect(fresh.isPacedFilePath(owner, '/docs/audio_b.bin'), isFalse);
      expect(fresh.recoveryDueForFilePath(owner, '/docs/audio_b.bin'), isTrue);

      // A changed wait changes the answers.
      await fresh.clear(owner, [a], key);
      expect(fresh.isPacedFilePath(owner, '/docs/audio_a.bin'), isFalse);
      await fresh.remember(owner, [a], key, null, 60);
      expect(fresh.isPacedFilePath(owner, '/docs/audio_a.bin'), isTrue);
    });

    test('rows an older build stored without names are found by hash once, then by name', () async {
      final key = WalCoverageWaits.bundleKey(device, url, [a, b]);
      await restart().remember(owner, [a, b], key, null, 120);
      // An older build wrote the same rows without the name field.
      final stored = preferences.entries.single;
      final legacy = jsonDecode(stored.value) as Map<String, dynamic>;
      for (final row in (legacy['files'] as Map<String, dynamic>).values) {
        (row as Map<String, dynamic>).remove('name');
      }
      preferences[stored.key] = jsonEncode(legacy);

      final waits = restart();
      WalCoverageWaits.keyHashesForTesting = 0;
      expect(paths.where((p) => waits.isPacedFilePath(owner, p)), ['/docs/audio_a.bin', '/docs/audio_b.bin']);
      final warmUp = WalCoverageWaits.keyHashesForTesting;
      expect(warmUp, lessThanOrEqualTo(paths.length), reason: 'each name hashed at most once');
      for (var pass = 0; pass < 3; pass++) {
        expect(paths.where((p) => waits.isPacedFilePath(owner, p)), ['/docs/audio_a.bin', '/docs/audio_b.bin']);
      }
      expect(WalCoverageWaits.keyHashesForTesting, warmUp, reason: 'zero hashes after warm-up');
      expect(waits.waitFor(owner, a), isNotNull);

      // The next save stores the learned names; a restart then never hashes.
      await waits.remember(owner, [b], key, null, 120);
      expect((jsonDecode(preferences[stored.key]!)['files'] as Map).values.map((row) => row['name']),
          unorderedEquals(['audio_a.bin', 'audio_b.bin']));
      final upgraded = restart();
      WalCoverageWaits.keyHashesForTesting = 0;
      expect(paths.where((p) => upgraded.isPacedFilePath(owner, p)), ['/docs/audio_a.bin', '/docs/audio_b.bin']);
      expect(WalCoverageWaits.keyHashesForTesting, 0);
    });

    test('9,000 names, a failed write, an external replacement and an owner switch keep exact answers', () async {
      final key = WalCoverageWaits.bundleKey(device, url, [a, b]);
      var failWrites = false;
      final waits = WalCoverageWaits(() => now, (k) => preferences[k] ?? '', (k, value) async {
        if (failWrites) throw StateError('preferences unavailable');
        preferences[k] = value;
        return true;
      });
      await waits.remember(owner, [a], key, null, 120);
      final many = ['/docs/audio_a.bin', for (var i = 0; i < 9000; i++) '/docs/many_$i.bin'];
      WalCoverageWaits.keyHashesForTesting = 0;
      for (var pass = 0; pass < 2; pass++) {
        expect(many.where((p) => waits.isPacedFilePath(owner, p)), ['/docs/audio_a.bin']);
      }
      expect(WalCoverageWaits.keyHashesForTesting, 0, reason: 'past the old 8,192-name memo, still no hashing');

      // A failed write keeps the pacing hint in memory, as before.
      failWrites = true;
      await waits.remember(owner, [b], key, null, 120);
      expect(waits.isPacedFilePath(owner, '/docs/audio_b.bin'), isTrue);
      failWrites = false;

      // Another writer replaced the stored index: it is decoded and wins.
      final other = WalCoverageWaits(() => now, (k) => preferences[k] ?? '', (k, value) async {
        preferences[k] = value;
        return true;
      });
      await other.clear(owner, [a], key);
      final decodes = WalCoverageWaits.decodesForTesting;
      expect(waits.isPacedFilePath(owner, '/docs/audio_a.bin'), isFalse);
      expect(WalCoverageWaits.decodesForTesting, decodes + 1);

      // Another account sees none of this owner's waits.
      expect(many.where((p) => waits.isPacedFilePath(otherOwner, p)), isEmpty);
      expect(waits.isPacedFilePath(owner, '/docs/audio_a.bin'), isFalse);
    });
  });
}
