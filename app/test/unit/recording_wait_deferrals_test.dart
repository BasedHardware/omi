import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:shared_preferences/shared_preferences.dart';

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

  test('a failed hold is remembered across an accepted resend and a restart, until it settles', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'owner';
    var now = DateTime.utc(2026, 12, 23, 12);
    RecordingWaitDeferrals open() => RecordingWaitDeferrals(() => now, persist: true);
    await open().deferFailedHold('wal:a.bin');
    now = now.add(const Duration(hours: 23));
    expect(open().isWaiting('wal:a.bin'), isTrue);
    await open().clear({'wal:a.bin'});
    expect(open().isWaiting('wal:a.bin'), isFalse);
    expect(open().failedHold('wal:a.bin'), isTrue);
    await open().settleFailedHold('wal:a.bin');
    expect(open().failedHold('wal:a.bin'), isFalse);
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

  test('a 503 after a long offline gap moves only that file to the daily retry', () async {
    var now = DateTime.utc(2026, 12, 1);
    final expired = <(int, bool)>[];
    final waits = RecordingWaitDeferrals(() => now)
      ..onExpired503 = (files, {required parked}) => expired.add((files, parked));
    const keys = {'wal:one', 'group:session'};
    await waits.defer(keys, 30);
    now = now.add(const Duration(hours: 2));
    await waits.defer(keys, 30);
    now = now.add(const Duration(seconds: 59));
    expect(waits.isWaiting('wal:one'), isTrue);
    now = DateTime.utc(2026, 12, 4);
    expect(waits.isWaiting('wal:one'), isFalse);
    await waits.defer(keys, 30);
    expect(waits.isParked('wal:one'), isFalse);
    now = now.add(const Duration(hours: 23));
    expect(waits.isWaiting('wal:one'), isTrue);
    now = now.add(const Duration(hours: 1));
    expect(waits.isWaiting('wal:one'), isFalse);
    await waits.defer(keys, 30);
    expect(expired, [(1, false)], reason: 'counted once, when it leaves the ordinary backoff');
    await waits.defer({'wal:one'}, null, park: true);
    expect(waits.isParked('wal:one'), isTrue);
    now = now.add(const Duration(days: 1));
    expect(waits.isWaiting('group:session'), isFalse);
    expect(waits.isWaiting('wal:two'), isFalse);
    await waits.clear(keys);
    expect(waits.hasActiveWaits, isFalse);
  });

  test('switch off: a 503 after a long offline gap parks the file', () async {
    WalTemporary503Retry.readFlag = (flag) => flag == WalTemporary503Retry.killSwitchFlag;
    addTearDown(() => WalTemporary503Retry.readFlag = null);
    var now = DateTime.utc(2026, 12, 1);
    final expired = <(int, bool)>[];
    final waits = RecordingWaitDeferrals(() => now)
      ..onExpired503 = (files, {required parked}) => expired.add((files, parked));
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
    expect(waits.isParked('wal:one'), isTrue);
    expect(expired, [(1, true)]);
    expect(waits.isWaiting('group:session'), isFalse);
    expect(waits.isWaiting('wal:two'), isFalse);
    await waits.clear(keys);
    expect(waits.hasActiveWaits, isFalse);
  });

  test('a park saved by an earlier build stays parked', () async {
    // A 503 and a privacy refusal that followed a 503 wait saved this same row.
    final now = DateTime.utc(2026, 12, 10);
    const file = 'wal:old';
    String digest(String value) => sha256.convert(utf8.encode(value)).toString();
    final first = now.subtract(const Duration(days: 6)).millisecondsSinceEpoch;
    SharedPreferences.setMockInitialValues({
      'uid': 'first',
      'recordingCustodyWaitsV2.${digest('first')}': jsonEncode({
        'owner': 'first',
        'waits': {
          digest(file): [-1, 60, first],
        },
      }),
    });
    await SharedPreferencesUtil.init();
    final waits = RecordingWaitDeferrals(() => now, persist: true);
    await waits.defer({file}, 30);
    expect(waits.isParked(file), isTrue);
  });

  test('a daily probe survives restart without reviving old parks or holding siblings', () async {
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();
    var now = DateTime.utc(2026, 12, 1);
    RecordingWaitDeferrals restart() => RecordingWaitDeferrals(() => now, persist: true);
    const file = 'wal:delayed';
    const old = 'wal:old';
    await restart().defer({old}, null, park: true);
    await restart().defer({file, old}, null, park: true, allowDailyRetry: true);
    final waits = restart();
    expect(waits.isParked(file), isFalse);
    expect(waits.isWaiting(file), isTrue);
    expect(waits.blocksRecovery(file), isTrue);
    expect(waits.isWaiting('wal:sibling'), isFalse);
    expect(waits.isWaiting('group:session'), isFalse);
    await prefs.saveString('uid', 'second');
    expect(waits.blocksRecovery(file), isFalse);
    await prefs.saveString('uid', 'first');
    now = now.add(const Duration(hours: 23));
    expect(waits.blocksRecovery(file), isTrue);
    now = now.add(const Duration(hours: 1));
    expect(waits.blocksRecovery(file), isFalse);
    expect(waits.isWaiting(file), isFalse);
    expect(waits.isParked(old), isTrue);
    await waits.clear({file});
    await waits.defer({file}, 30);
    expect(restart().blocksRecovery(file), isFalse);
    expect(restart().isParked(old), isTrue);
  });

  test('a daily file still parks on an explicit privacy or BYOK refusal', () async {
    var now = DateTime.utc(2026, 12, 1);
    final waits = RecordingWaitDeferrals(() => now);
    const file = 'wal:delayed';
    await waits.defer({file}, null, park: true, allowDailyRetry: true);
    now = now.add(const Duration(days: 1));
    await waits.defer({file}, 30);
    expect(waits.blocksRecovery(file), isTrue);
    now = now.add(const Duration(days: 1));
    expect(waits.blocksRecovery(file), isFalse);
    await waits.defer({file}, null, park: true);
    now = now.add(const Duration(days: 90));
    expect(waits.isParked(file), isTrue);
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
}
