import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/recording_inventory.dart';

import '../support/custody_test_helpers.dart';

const _bytes = [1, 0, 0, 0, 5];

int get _now => DateTime.now().millisecondsSinceEpoch ~/ 1000;
RecordingSignIn _session(int auth, {bool Function()? current, int? issued}) =>
    (auth: auth, issued: issued ?? _now, current: current ?? () => true);

File _file(Directory dir, int start, {String marker = 'omibatchphone'}) =>
    File('${dir.path}/audio_${marker}_opus_16000_1_fs320_$start.bin');

void main() {
  tearDown(() {
    LegacyRecordingOwners.signInForTesting = null;
    LegacyRecordingOwners.retryClockForTesting = null;
  });

  for (final offset in [-240, 0, 240]) {
    test('start times around sign-in with clock offset $offset seconds', () async {
      final dir = await custodyDirectory();
      addTearDown(() => dir.delete(recursive: true));
      final local = _now - 7200;
      final server = local - offset;
      var reads = 0;
      LegacyRecordingOwners.signInForTesting = (_) async {
        reads++;
        return _session(server, issued: _now - offset);
      };
      const earlier = [-60, -5, 0, 1];
      const later = [5, 60, 540];
      for (final delta in [...earlier, ...later]) {
        await _file(dir, local + delta, marker: 'omibatch').writeAsBytes(_bytes);
      }
      final ledger = await custodyLedger();
      await NativeRecordingIntake(ledger).scan();
      expect((await ledger.getAllWals()).map((w) => w.timerStart), unorderedEquals(later.map((d) => local + d)));
      expect(reads, 1);
      for (final delta in earlier) {
        expect(await _file(dir, local + delta, marker: 'omibatch').readAsBytes(), _bytes);
      }
    });
  }

  test('the start of a fifteen minute file controls intake', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final local = _now - 1800;
    final starts = [local - 5, local + 300];
    for (final start in starts) {
      final file =
          await _file(dir, start, marker: 'omibatch').writeAsBytes([for (var i = 0; i < 45000; i++) ..._bytes]);
      await file.setLastModified(DateTime.fromMillisecondsSinceEpoch((start + 900) * 1000));
    }
    LegacyRecordingOwners.signInForTesting = (_) async => _session(local);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    final row = (await ledger.getAllWals()).single;
    expect(row.timerStart, local + 300);
    expect(row.seconds, 900);
    expect(await _file(dir, starts.first, marker: 'omibatch').length(), 45000 * _bytes.length);
  });

  test('repeated overflow scans pause until a file, session, network or interval changes', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final local = _now - 7200;
    final file = await _file(dir, local - 60, marker: 'omibatchoverflow').writeAsBytes(_bytes);
    final ledger = await custodyLedger();
    var reads = 0;
    LegacyRecordingOwners.signInForTesting = (_) async {
      reads++;
      return _session(local);
    };
    Future<void> scan(int elapsed, {int session = 1, int network = 0}) {
      LegacyRecordingOwners.retryClockForTesting = (session: session, reconnections: network, elapsed: elapsed);
      return intakeOnDeviceOverflow(ledger, force: true);
    }

    for (var tick = 0; tick < 120; tick++) {
      await scan(30 * tick);
    }
    expect(reads, 1);
    expect(await ledger.getAllWals(), isEmpty);
    await _file(dir, local + 5, marker: 'omibatchoverflow').writeAsBytes(_bytes);
    await scan(3600);
    expect(reads, 2);
    expect((await ledger.getAllWals()).single.timerStart, local + 5);
    await scan(10799);
    expect(reads, 2);
    await scan(10800);
    expect(reads, 3);
    await scan(10801, session: 2);
    expect(reads, 4);
    await scan(10802, session: 2, network: 1);
    expect(reads, 5);
    await file.writeAsBytes([..._bytes, ..._bytes]);
    await scan(10803, session: 2, network: 1);
    expect(reads, 6);
  });

  test('an unanswered check retries after five minutes and a clock mismatch after three hours', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final start = _now - 7200;
    final file = await _file(dir, start).writeAsBytes(_bytes);
    final ledger = await custodyLedger();
    final intake = NativeRecordingIntake(ledger);
    var reads = 0;
    LegacyRecordingOwners.signInForTesting = (_) async {
      reads++;
      if (reads == 1) return null;
      return _session(start - 60, issued: reads == 2 ? _now - 3600 : _now);
    };
    for (final (elapsed, expected) in [(0, 1), (299, 1), (300, 2), (11099, 2), (11100, 3)]) {
      LegacyRecordingOwners.retryClockForTesting = (session: 1, reconnections: 0, elapsed: elapsed);
      await intake.scan();
      expect(reads, expected);
      expect(await ledger.getAllWals(), hasLength(expected == 3 ? 1 : 0));
      expect(await file.readAsBytes(), _bytes);
    }
  });

  test('the next scan refreshes the clock after an offline scan', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final start = _now - 7200;
    final file = await _file(dir, start).writeAsBytes(_bytes);
    final ledger = await custodyLedger();
    var online = false;
    var reads = 0;
    LegacyRecordingOwners.retryClockForTesting = (session: 1, reconnections: 0, elapsed: 0);
    LegacyRecordingOwners.signInForTesting = (_) async {
      reads++;
      return online ? _session(start - 7200) : null;
    };
    final intake = NativeRecordingIntake(ledger);
    await intake.scan();
    expect(await ledger.getAllWals(), isEmpty);
    expect(await file.readAsBytes(), _bytes);
    await intake.scan();
    expect(reads, 1);
    online = true;
    LegacyRecordingOwners.retryClockForTesting = (session: 1, reconnections: 1, elapsed: 3);
    await intake.scan();
    expect(reads, 2);
    expect((await ledger.getAllWals()).single.timerStart, start);
    await intake.scan();
    expect(await ledger.getAllWals(), hasLength(1));
  });

  test('a changed file is checked on the next pass', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final start = _now - 3600;
    final file = await _file(dir, start).writeAsBytes(_bytes);
    var reads = 0;
    LegacyRecordingOwners.signInForTesting = (_) async {
      if (++reads == 1) await file.writeAsBytes([..._bytes, ..._bytes]);
      return _session(start - 5);
    };
    final ledger = await custodyLedger();
    final intake = NativeRecordingIntake(ledger);
    await intake.scan();
    expect(await ledger.getAllWals(), isEmpty);
    await intake.scan();
    expect(reads, 2);
    expect((await ledger.getAllWals()).single.timerStart, start);
  });

  test('a slow phone does not move the pendant clock boundary earlier', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final server = _now - 7200;
    final file = await _file(dir, server - 5, marker: 'omibatchlimitless').writeAsBytes(_bytes);
    LegacyRecordingOwners.signInForTesting = (_) async => _session(server, issued: _now + 240);
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    expect(await ledger.getAllWals(), isEmpty);
    expect(await file.readAsBytes(), _bytes);
  });

  test('a known recording remains available offline with its original time', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final file = await _file(dir, _now - 7200).writeAsBytes(_bytes);
    final uid = SharedPreferencesUtil().uid;
    await File('${dir.path}/omibatch_owners.json').writeAsString(jsonEncode({file.uri.pathSegments.last: uid}));
    LegacyRecordingOwners.signInForTesting = (_) => throw StateError('unexpected refresh');
    final ledger = await custodyLedger();
    await NativeRecordingIntake(ledger).scan();
    expect((await ledger.getAllWals()).single.ownerUid, uid);
    await ledger.purgeAccountWals(uid);
    expect(await file.exists(), isFalse);
  });

  test('a recording finalized after signing back in keeps its original start', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final uid = SharedPreferencesUtil().uid;
    final first = await custodyLedger();
    final auth = _now - 3600;
    final file = _file(dir, auth - 120);
    final part = await File('${file.path}.part').writeAsBytes(_bytes);
    first.clearUserData();
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = uid;
    await part.rename(file.path);
    await _file(dir, auth + 601).writeAsBytes(_bytes);
    LegacyRecordingOwners.signInForTesting = (_) async => _session(auth);
    final second = await custodyLedger();
    await NativeRecordingIntake(second).scan();
    expect((await second.getAllWals()).single.timerStart, auth + 601);
    expect(await file.readAsBytes(), _bytes);
  });

  test('a session ending during refresh defers intake', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final file = await _file(dir, _now - 3600).writeAsBytes(_bytes);
    final read = Completer<void>();
    final reply = Completer<RecordingSignIn?>();
    LegacyRecordingOwners.signInForTesting = (_) {
      read.complete();
      return reply.future;
    };
    final ledger = await custodyLedger();
    final scan = NativeRecordingIntake(ledger).scan();
    await read.future;
    ledger.clearUserData();
    reply.complete(_session(_now - 7200, current: () => false));
    await scan;
    expect(await (await custodyLedger()).getAllWals(), isEmpty);
    expect(await file.readAsBytes(), _bytes);
  });

  test('clock and session checks run before admission', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final start = _now - 3600;
    final file = await _file(dir, start).writeAsBytes(_bytes);
    final ledger = await custodyLedger();
    final scan = NativeRecordingIntake(ledger);
    var generation = 0;
    for (final login in [_session(start - 7200, issued: start), _session(start - 7200, current: () => false)]) {
      LegacyRecordingOwners.retryClockForTesting = (session: ++generation, reconnections: 0, elapsed: 0);
      LegacyRecordingOwners.signInForTesting = (_) async => login;
      await scan.scan();
      expect(await ledger.getAllWals(), isEmpty);
    }
    expect(await file.readAsBytes(), _bytes);
  });

  test('an earlier index entry can wait through account cleanup', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final start = _now - 7200;
    final file = await _file(dir, start).writeAsBytes(_bytes);
    final uid = SharedPreferencesUtil().uid;
    LegacyRecordingOwners.signInForTesting = (_) async => _session(start - 7200);
    final first = await custodyLedger();
    await NativeRecordingIntake(first).scan();
    final row = (await first.getAllWals()).single;
    row.ownerUid = null;
    await first.persistRetryMetadata(row);

    LegacyRecordingOwners.signInForTesting = (_) async => _session(start + 3600);
    final second = await custodyLedger();
    await NativeRecordingIntake(second).scan();
    expect(await second.getAllWals(), isEmpty);
    expect(second.testForeignWals.single.ownerUid, isNull);
    await second.deleteAllSyncedWals();
    await second.applySyncedCopyRetention();
    await second.purgeAccountWals(uid);
    expect(await file.readAsBytes(), _bytes);
    expect(second.testForeignWals.single.ownerUid, isNull);
  });

  test('space, age and account cleanup keep deferred files through restart', () async {
    final dir = await custodyDirectory();
    addTearDown(() => dir.delete(recursive: true));
    final uid = SharedPreferencesUtil().uid;
    final start = _now - 90 * 86400;
    final files = [
      for (final marker in ['omibatch', 'omibatchphoneauto', 'omibatchlimitless', 'omibatchoverflow'])
        await _file(dir, start, marker: marker).writeAsBytes(_bytes)
    ];
    for (final file in files) {
      await file.setLastModified(DateTime.fromMillisecondsSinceEpoch(start * 1000));
    }
    LegacyRecordingOwners.signInForTesting = (_) async => _session(_now - 7200);
    final ledger = LocalWalSyncImpl(CustodyListener(), freeDiskBytes: () async => 511 * 1024 * 1024);
    await ledger.loadForOnDeviceWorker();
    await ledger.intakeNativeRecordings();
    await intakeOnDeviceOverflow(ledger, force: true);
    expect(await ledger.getAllWals(), isEmpty);
    final census = await captureRecordingCensus(
      documents: dir.path,
      memoryBuckets: ledger.recordingInventorySnapshot,
      phoneSeconds: _now,
      currentOwner: uid,
      bounded: false,
    );
    expect(census.orphans.map((f) => f.filePath), unorderedEquals(files.map((file) => file.path)));
    expect(census.orphans.map((f) => f.reclaimSkipReason(DateTime.now())), everyElement('working'));
    expect(await ledger.ensureStorageAdmission(bytes: 1, admittedGeneration: ledger.sessionGeneration), isFalse);
    await ledger.deleteAllSyncedWals();
    await ledger.deleteAllPendingWals();
    await ledger.deleteAllCorruptedWals();
    await ledger.applySyncedCopyRetention();
    await ledger.reclaimOrphanAudio();
    await ledger.purgeAccountWals(uid);
    ledger.clearUserData();
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = uid;
    final next = await custodyLedger();
    await next.intakeNativeRecordings();
    expect(await next.getAllWals(), isEmpty);
    for (final file in files) {
      expect(await file.readAsBytes(), _bytes);
    }
  });

  for (final (marker, before, offset) in [
    ('omibatch', 5, 240),
    ('omibatchphone', 60, -240),
    ('omibatchphoneauto', 3600, 0)
  ]) {
    test('recording list after a session change for $marker', () async {
      final dir = await custodyDirectory();
      addTearDown(() => dir.delete(recursive: true));
      final start = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 7200;
      final name = 'audio_${marker}_opus_16000_1_fs320_$start.bin';
      SharedPreferencesUtil().uid = 'invented-a';
      final first = await custodyLedger();
      await File('${dir.path}/$name').writeAsBytes([1, 0, 0, 0, 5]);
      first.clearUserData();
      await clearPreferencesForSignOut();
      SharedPreferencesUtil().uid = 'invented-b';
      LegacyRecordingOwners.signInForTesting = (_) async => _session(start + before - offset, issued: _now - offset);
      final second = await custodyLedger();
      await NativeRecordingIntake(second).scan();
      final all = await second.getAllWals();
      expect(all, isEmpty);
      expect(await File('${dir.path}/$name').readAsBytes(), _bytes);
    });
  }
}
