import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';
import 'package:omi/services/telemetry/daily_recording_waits.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  var now = DateTime.utc(2026, 12, 24);
  int? epoch;
  late RecordingWaitDeferrals ledger;
  Future<Map<String, int>?> snapshot() => dailyRecordingWaits('owner', ledger.parkReasons('owner'));
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'owner';
    epoch = 7;
    ledger = RecordingWaitDeferrals(() => now, persist: true)..observationEpoch = () => epoch;
  });

  test('one installation can have several refusal causes and daily waits without reporting file counts', () async {
    expect((await snapshot())!.values.every((v) => v == 0), isTrue);
    await ledger.parkRefusal('owner', {'wal:a', 'wal:b'}, reason: 'privacy');
    await ledger.parkRefusal('owner', {'wal:c'}, reason: 'own_key');
    await ledger.parkRefusal('owner', {'wal:d'}, fingerprints: {'wal:d': 'a' * 64});
    await ledger.parkRefusal('owner', {'wal:e'}, reason: 'arbitrary');
    await ledger.defer({'wal:f'}, null, park: true, allowDailyRetry: true);
    expect(await snapshot(),
        {'parked': 1, 'daily': 1, 'unknown': 1, 'privacy': 1, 'own_key': 1, 'account_disabled': 1, 'temporary_503': 0});
    epoch = 8;
    final after = (await snapshot())!;
    expect(after['account_disabled'], 1);
    expect(after['unknown'], 1);
    expect(after['privacy'], 0);
    expect(after['own_key'], 0);
    await ledger.clear({'wal:a', 'wal:b', 'wal:c', 'wal:d', 'wal:e', 'wal:f'});
    expect((await snapshot())!.values.every((v) => v == 0), isTrue);
  });

  test('a late refusal cannot explain an earlier park or attach new proof', () async {
    final keys = {'wal:x'};
    final proofs = {'wal:x': 'a' * 64};
    await ledger.parkRefusal('owner', keys, reason: 'privacy');
    expect(await ledger.parkRefusal('owner', keys, fingerprints: proofs, reason: 'account_disabled'), isEmpty);
    final sameProcess = (await snapshot())!;
    expect(sameProcess['privacy'], 1);
    expect(sameProcess['account_disabled'], 0);
    expect(ledger.isParked('wal:x'), isTrue);

    ledger = RecordingWaitDeferrals(() => now, persist: true)..observationEpoch = () => epoch;
    expect(await ledger.parkRefusal('owner', keys, reason: 'own_key'), isEmpty);
    final restored = (await snapshot())!;
    expect(restored['unknown'], 1);
    expect(restored['own_key'], 0);
    expect(ledger.isParked('wal:x'), isTrue);

    await ledger.clear(keys);
    await ledger.parkRefusal('owner', keys, reason: 'own_key');
    expect((await snapshot())!['own_key'], 1);
  });

  test('a known late temporary error becomes unknown after restart, never inferred from a deadline', () async {
    WalTemporary503Retry.readFlag = (_) => true;
    addTearDown(() => WalTemporary503Retry.readFlag = null);
    await ledger.defer({'wal:x'}, null);
    now = now.add(const Duration(hours: 73));
    await ledger.defer({'wal:x'}, null);
    expect((await snapshot())!['temporary_503'], 1);
    ledger = RecordingWaitDeferrals(() => now, persist: true);
    final after = (await snapshot())!;
    expect(after['unknown'], 1);
    expect(after['temporary_503'], 0);
    expect(ledger.isParked('wal:x'), isTrue);
  });

  test('no observation on ownership mismatch, no retention of reasons across consent', () async {
    epoch = null;
    await ledger.parkRefusal('owner', {'wal:sample'}, reason: 'privacy');
    epoch = 9;
    expect((await snapshot())!['unknown'], 1);
    SharedPreferencesUtil().uid = 'other';
    expect(await snapshot(), isNull);
    expect(ledger.parkReasons('other'), isEmpty);
    await SharedPreferencesUtil().saveString(recordingWaitsKey, '{"owner":"owner","waits":{}}');
    expect(await dailyRecordingWaits('other', {}), isNull);
  });
}
