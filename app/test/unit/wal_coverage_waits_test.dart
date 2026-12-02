import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';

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
}
