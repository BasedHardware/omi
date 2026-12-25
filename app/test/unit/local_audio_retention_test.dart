import '../support/wal_audio_proof.dart';
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:clock/clock.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _day = 86400;
const _mb = 1024 * 1024;
final _now = DateTime.now().millisecondsSinceEpoch ~/ 1000;

/// A recording that ended [daysAgo] days ago, confirmed [confirmedDaysAgo] days ago.
Wal _wal(
  double daysAgo, {
  double? confirmedDaysAgo,
  WalStatus status = WalStatus.synced,
  int syncedAt = -1,
  bool onDevice = false,
  bool hold = false,
  WalStorage storage = WalStorage.disk,
  int offset = 0,
}) {
  final end = _now - (daysAgo * _day).round() + offset;
  final wal = Wal(
    timerStart: end - 60,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: status,
    storage: storage,
    holdForUser: hold,
    custodyDigest: confirmedDigest([1]),
    audioEvidence: status == WalStatus.synced && !onDevice ? WalAudioEvidence.serverAudio : null,
    filePath: 'retention_${end}_$offset.bin',
    syncedAt: syncedAt >= 0 ? syncedAt : _now - ((confirmedDaysAgo ?? daysAgo) * _day).round(),
  );
  if (onDevice) wal.onDeviceConversation = {'id': 'c'};
  return wal;
}

void main() {
  test('upgrades require seven days after confirmation, even under pressure', () {
    bool eligible(Wal wal) => LocalAudioRetention.existingInstallEligible(wal, _now);
    for (final status in WalStatus.values.where((s) => s != WalStatus.synced)) {
      expect(eligible(_wal(80, status: status)), isFalse, reason: status.name);
    }
    for (final wal in [
      _wal(80, hold: true),
      _wal(80, onDevice: true),
      _wal(80, syncedAt: 0),
      _wal(80, confirmedDaysAgo: 6.99),
      _wal(80, confirmedDaysAgo: 0.9),
      _wal(80)..isSyncing = true,
      _wal(80)..filePath = 'audio.bin.part',
      _wal(80, confirmedDaysAgo: 59)..audioEvidence = WalAudioEvidence.transcriptOnly,
      _wal(80, confirmedDaysAgo: 59)..markSpeechDetectedNoText(),
    ]) {
      expect(eligible(wal), isFalse);
    }
    expect(eligible(_wal(80, confirmedDaysAgo: 7)), isTrue);
    expect(eligible(_wal(80, confirmedDaysAgo: 60)..markSpeechDetectedNoText()), isTrue);
    expect(eligible(_wal(80, confirmedDaysAgo: 60)..audioEvidence = WalAudioEvidence.transcriptOnly), isFalse);
  });

  group('selection', () {
    const policy = LocalAudioRetention(capBytes: 100 * _mb);
    int size(Wal _) => 10 * _mb;

    test('speech verdict keeps old audio until 60 days after confirmation', () {
      final ordinary = _wal(80, confirmedDaysAgo: 59);
      final protected = _wal(81, confirmedDaysAgo: 59)..markSpeechDetectedNoText();
      final expired = _wal(82, confirmedDaysAgo: 60)..markSpeechDetectedNoText();
      expect(policy.select([ordinary, protected, expired], nowSeconds: _now, sizeOf: size), [expired, ordinary]);
    });

    test('storage pressure evicts other eligible audio first', () {
      final protected = _wal(45)..markSpeechDetectedNoText();
      final other = _wal(2);
      const capped = LocalAudioRetention(capBytes: 10 * _mb);
      expect(capped.select([protected, other], nowSeconds: _now, sizeOf: size), [other]);
      expect(
        policy.select(
          [protected, other],
          nowSeconds: _now,
          sizeOf: size,
          freeBytes: LocalAudioRetention.lowDiskFloorBytes - 1,
        ),
        [other, protected],
      );
    });

    test('recordings older than 7 days go once confirmed for a day', () {
      final old = _wal(8);
      final fresh = _wal(6);
      final justUploaded = _wal(20, confirmedDaysAgo: 0.1);
      final chosen = policy.select([old, fresh, justUploaded], nowSeconds: _now, sizeOf: size);
      expect(chosen, [old]);
    });

    test('custody, holds, on-device pending, sole copies and unknown sync times are never chosen', () {
      final rows = [
        _wal(40, status: WalStatus.miss, syncedAt: 0),
        _wal(40, status: WalStatus.uploaded, syncedAt: 0),
        _wal(40, status: WalStatus.uploadRejected, syncedAt: 0),
        _wal(40, status: WalStatus.synced, syncedAt: 0),
        _wal(40, hold: true),
        _wal(40, onDevice: true),
        _wal(40, storage: WalStorage.sdcard),
      ];
      expect(policy.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: 0), isEmpty);
    });

    test('over the cap, the oldest go first until it fits', () {
      final rows = [for (var i = 0; i < 12; i++) _wal(6 - i * 0.4, offset: i)];
      final chosen = policy.select(rows, nowSeconds: _now, sizeOf: size);
      expect(chosen, rows.take(2), reason: '12 × 10 MB against a 100 MB cap');
    });

    test('low disk frees the oldest until the target is free, unless the payload turns it off', () {
      final rows = [for (var i = 0; i < 5; i++) _wal(5 - i * 0.5, offset: i)];
      const lowDisk = LocalAudioRetention();
      const floor = LocalAudioRetention.lowDiskFloorBytes;
      const shortBy = LocalAudioRetention.lowDiskTargetBytes - (floor - 5 * _mb);
      final chosen = lowDisk.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: floor - 5 * _mb);
      expect(chosen, rows.take((shortBy / (10 * _mb)).ceil().clamp(0, 5)));
      expect(lowDisk.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: floor + _mb), isEmpty);
      const off = LocalAudioRetention(lowDiskEnabled: false);
      expect(off.select(rows, nowSeconds: _now, sizeOf: size, freeBytes: 0), isEmpty);
    });

    test('a file being played is never chosen', () {
      final old = _wal(9);
      expect(policy.select([old], nowSeconds: _now, sizeOf: size, protectedIds: {old.id}), isEmpty);
    });

    test('confirmed live onDeviceOnly backups keep the 24h confirmation grace even under cap or low-disk pressure', () {
      final freshOnDevice = _wal(2, confirmedDaysAgo: 0.1, offset: 1)..onDeviceOnly = true;
      final gracedOnDevice = _wal(2, confirmedDaysAgo: 1.5, offset: 2)..onDeviceOnly = true;
      const tight = LocalAudioRetention(capBytes: 0, lowDiskEnabled: true);
      final chosen = tight.select([freshOnDevice, gracedOnDevice], nowSeconds: _now, sizeOf: size, freeBytes: 0);
      expect(chosen, [gracedOnDevice]);
    });
  });

  final start = DateTime.utc(2026, 12, 13);
  final end = DateTime.utc(2027, 1, 8);
  const gb = 1024 * _mb;
  LocalAudioRetention policyAt(DateTime date, [Object? payload]) =>
      withClock(Clock.fixed(date), () => LocalAudioRetention.fromPayload(payload));

  test('hold includes Dec 13 and ends at midnight UTC even on first launch after expiry', () {
    for (final time in [start, end.subtract(const Duration(seconds: 1))]) {
      expect(policyAt(time).days, 30);
      expect(policyAt(time).capBytes, 10 * gb);
    }
    for (final time in [start.subtract(const Duration(seconds: 1)), end, end.add(const Duration(seconds: 1))]) {
      expect(policyAt(time).days, 7);
      expect(policyAt(time).capBytes, 2 * gb);
    }
  });

  test('a stuck in-window clock still trims oldest first by cap and low disk', () {
    final policy = policyAt(start, {'days': 1, 'cap_mb': 256});
    final old = _wal(8);
    final fresh = _wal(2);
    final expired = _wal(31);
    expect(policy.select([fresh, old, expired], nowSeconds: _now, sizeOf: (_) => 5 * gb), [expired]);
    expect(policy.select([fresh, old], nowSeconds: _now, sizeOf: (_) => 6 * gb), [old]);
    expect(policy.select([fresh, old], nowSeconds: _now, sizeOf: (_) => gb, freeBytes: 2 * gb - 1), [old]);
    expect(policyAt(start, {'low_disk': false}).lowDiskEnabled, isFalse);
  });

  test('clock years behind keeps future recordings by age but restores the normal cap', () {
    final past = DateTime.utc(2001);
    expect(policyAt(past).expiresByAge(_wal(8), past.millisecondsSinceEpoch ~/ 1000), isFalse);
    expect(policyAt(past).capBytes, 2 * gb);
  });

  test('fast clock beyond the window resumes normal age and cap early', () {
    final policy = policyAt(DateTime.utc(2030));
    expect(policy.expiresByAge(_wal(8), _now), isTrue);
    expect(policy.select([_wal(1)], nowSeconds: _now, sizeOf: (_) => 3 * gb), hasLength(1));
  });

  test('remote tuning is clamped defensively; anything unreadable keeps the defaults', () {
    final tuned = policyAt(end, '{"days": 3, "cap_mb": 1024.0, "low_disk": false}');
    expect(tuned.days, 3);
    expect(tuned.capBytes, 1024 * _mb);
    expect(tuned.lowDiskEnabled, isFalse);
    for (final payload in [
      null,
      'nope',
      42,
      [1, 2],
      '{"days": 0, "cap_mb": 99999}',
      '{"days": 2.5, "cap_mb": "512", "low_disk": "no"}',
      {'days': double.nan, 'cap_mb': -1, 'low_disk': 0},
    ]) {
      final value = policyAt(end, payload);
      expect(value.days, LocalAudioRetention.defaultDays, reason: '$payload');
      expect(value.capBytes, LocalAudioRetention.defaultCapBytes, reason: '$payload');
      expect(value.lowDiskEnabled, isTrue, reason: '$payload');
    }
  });

  test('sizes come from the index without touching the disk', () {
    expect(LocalAudioRetention.estimatedBytes(_wal(1)), 60 * 4600);
    final pcm = Wal(timerStart: 1, codec: BleAudioCodec.pcm16, seconds: 10, sampleRate: 16000);
    expect(LocalAudioRetention.estimatedBytes(pcm), 10 * 32400);
    expect(LocalAudioRetention.estimatedBytes(pcm..storageTotalBytes = 1234), 1234);
  });

  final registerTest = test;
  group('ledger sweep', () {
    // Exercise the ordinary policy regardless of the date on the CI runner.
    void test(String name, Future<void> Function() body) => registerTest(name, () => withClock(Clock.fixed(end), body));

    late LocalWalSyncImpl sync;
    late Directory documents;
    var v2Off = false;
    var stats = 0;

    setUp(() async {
      TestWidgetsFlutterBinding.ensureInitialized();
      documents = await Directory.systemTemp.createTemp('local_audio_retention_');
      addTearDown(() => documents.delete(recursive: true));
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async =>
            const {'getApplicationDocumentsDirectory', 'getApplicationSupportDirectory'}.contains(call.method)
                ? documents.path
                : null,
      );
      await WalFileManager.init();
      v2Off = false;
      stats = 0;
      sync = LocalWalSyncImpl(
        _Listener(),
        freeDiskBytes: () async => 50 * 1024 * _mb,
        walFileLength: (_) async {
          stats++;
          return 10 * _mb;
        },
        retentionPayload: () async => null,
        retentionV2Off: () => v2Off,
        playbackCopyPath: (filePath) async => '${documents.path}/${filePath!.split('/').last}',
      );
    });

    test('a launch without flags holds confirmed audio only for recent installs', () async {
      final prefs = SharedPreferencesUtil();
      prefs.localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final old = _wal(8);
      final copy = Wal(
        timerStart: _now - 7 * _day - 60,
        seconds: 60,
        codec: BleAudioCodec.opus,
        storage: WalStorage.disk,
        status: WalStatus.synced,
        filePath: '$walPlaybackCopyDirectory/pc_hold.bin',
        playbackCopy: true,
      );
      final file = await File('${documents.path}/pc_hold.bin').writeAsBytes([1]);
      sync.testWals = [old, _wal(31), copy];
      await withClock(Clock.fixed(start), () async {
        expect(await sync.enforceSyncedCopyRetentionForTesting(), 2);
        expect(await file.exists(), isFalse);
        expect(sync.testWals, [old]);
      });
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
    });

    test('new installs: the 7-day policy deletes expired confirmed audio and keeps everything else', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final old = _wal(8);
      final fresh = _wal(2);
      final waiting = _wal(30, status: WalStatus.miss, syncedAt: 0);
      final sole = _wal(30, onDevice: true);
      sync.testWals = [old, fresh, waiting, sole];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
      expect(sync.testWals, [fresh, waiting, sole]);
    });

    test('Always keeps everything, under either policy', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
      sync.testWals = [_wal(400)];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 0);
    });

    test('a leased file survives until the player releases it', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final old = _wal(9);
      sync.testWals = [old];
      sync.leasePlayback([old.id]);
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 0);
      sync.releasePlayback([old.id]);
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
    });

    test('20k confirmed rows: one quick pass, no per-file stat while under the cap', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final rows = [for (var i = 0; i < 20000; i++) _wal(8 + i / 1000, offset: i)];
      final recent = [for (var i = 0; i < 500; i++) _wal(1 + i / 1000, offset: 30000 + i)];
      sync.testWals = [...rows, ...recent];
      final clock = Stopwatch()..start();
      final removed = await sync.enforceSyncedCopyRetentionForTesting();
      clock.stop();
      // ignore: avoid_print
      print('retention pass over 20500 rows: ${clock.elapsedMilliseconds} ms');
      expect(removed, 20000);
      expect(sync.testWals, hasLength(500));
      expect(stats, 0, reason: '500 recent minutes of Opus are far under the 2 GB cap');
      expect(clock.elapsed, lessThan(const Duration(seconds: 10)), reason: '${clock.elapsedMilliseconds} ms');
    });

    test('6,800 rows, 500 doomed live-write copies: reference checks reuse each row\'s basename', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final doomed = <Wal>[];
      final files = <File>[];
      for (var i = 0; i < 500; i++) {
        final row = _wal(8 + i / 1000, offset: i);
        final id = LiveWalReceipt.newId();
        row
          ..filePath = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_${row.timerStart}_$i.bin', id)
          ..liveFileWriteId = id;
        files.add(await File('${documents.path}/${row.filePath}').writeAsBytes([1]));
        doomed.add(row);
      }
      // 30 s each: under the size cap, so exactly the 500 expired copies are doomed.
      final kept = [for (var i = 0; i < 6300; i++) _wal(1 + i / 10000, offset: 10000 + i)..seconds = 30];
      sync.testWals = [...kept, ...doomed];
      Wal.basenameComputations = 0;
      walReferenceCheckVisitsForTesting = 0;
      await sync.enforceSyncedCopyRetentionForTesting();
      // ignore: avoid_print
      print('reference check visits: $walReferenceCheckVisitsForTesting (rows 6800, doomed 500)');
      expect(walReferenceCheckVisitsForTesting, lessThanOrEqualTo(6800 + 500),
          reason: 'one count per sweep and one lookup per doomed row, not rows x doomed');
      expect(doomed.where(sync.testWals.contains), isEmpty, reason: 'every doomed live-write row went');
      expect(sync.testWals, hasLength(kept.length), reason: 'only the 500 were doomed');
      for (final file in files) {
        expect(await file.exists(), isFalse);
      }
      // Each check used to split every row's path: 500 × 6,800 = 3.4M splits. Now each row splits once,
      // and the checks do go through the memo.
      expect(Wal.basenameComputations, inInclusiveRange(500, 6800));
    });

    for (final liveFirst in [true, false]) {
      test(
          'two expired rows name one file, one of them live-write (${liveFirst ? 'live' : 'plain'} first): '
          'the last reference unlinks it', () async {
        SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
        final id = LiveWalReceipt.newId();
        final name = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_mixed.bin', id);
        // Deletion goes oldest first.
        final live = _wal(liveFirst ? 9 : 8, offset: 1)
          ..filePath = name
          ..liveFileWriteId = id;
        final plain = _wal(liveFirst ? 8 : 9, offset: 2)..filePath = name;
        final file = await File('${documents.path}/$name').writeAsBytes([1]);
        sync.testWals = [live, plain, _wal(1)];
        expect(await sync.enforceSyncedCopyRetentionForTesting(), 2);
        expect(sync.testWals.where((w) => w.filePath == name), isEmpty);
        expect(await file.exists(), isFalse, reason: 'no row names it any more');
      });
    }

    test('a malformed receipt on a shared live row keeps that row and its file; the pass goes on (r3 #3)', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final id = LiveWalReceipt.newId();
      final name = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_bad.bin', id);
      final first = _wal(10, offset: 3);
      final firstFile = await File('${documents.path}/${first.filePath}').writeAsBytes([1]);
      // A valid binding, so the receipt is read; its JSON is not.
      final live = _wal(9, offset: 1)
        ..filePath = name
        ..liveFileWriteId = id
        ..ownerUid = 'owner-a'
        ..fileSha256 = 'a' * 64;
      final plain = _wal(8, offset: 2)..filePath = name;
      final file = await File('${documents.path}/$name').writeAsBytes([1]);
      final receipts = await LiveWalReceipt.directory(documents).create();
      await File('${receipts.path}/$name.json').writeAsString('{not json');
      final kept = _wal(1);
      sync.testWals = [first, live, plain, kept];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 2);
      expect(sync.testWals, [live, kept], reason: 'only the row with the bad receipt stays');
      expect(await firstFile.exists(), isFalse);
      expect(await file.exists(), isTrue, reason: 'the kept row still names it');
    });

    Wal playbackCopy(String name) {
      final end = _now - 9 * _day;
      File('${documents.path}/$name').writeAsBytesSync([1, 2, 3]);
      return Wal(
        timerStart: end - 60,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: '$walPlaybackCopyDirectory/$name',
        playbackCopy: true,
      );
    }

    LocalWalSyncImpl ledgerWithPathHook(void Function(String name) onPath) => LocalWalSyncImpl(
          _Listener(),
          freeDiskBytes: () async => 50 * 1024 * _mb,
          retentionPayload: () async => null,
          retentionV2Off: () => false,
          playbackCopyPath: (filePath) async {
            final name = filePath!.split('/').last;
            onPath(name);
            return '${documents.path}/$name';
          },
        );

    test('a ledger change mid-pass recounts at once instead of deferring to the next trigger (r3 #4)', () async {
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      final copies = [for (var i = 0; i < 3; i++) playbackCopy('pc_recount_$i.bin')];
      late LocalWalSyncImpl ledger;
      var appended = 0;
      ledger = ledgerWithPathHook((_) {
        // An unrelated row joins the ledger while the unlinks wait, once per count.
        if (appended < 2) {
          appended++;
          ledger.testWals.add(_wal(0.5, offset: 100 + appended));
        }
      });
      ledger.testWals = [...copies];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 3);
      expect(appended, 2);
      for (var i = 0; i < 3; i++) {
        expect(File('${documents.path}/pc_recount_$i.bin').existsSync(), isFalse);
      }
    });

    test('a ledger that changes on every count stops after 3 recounts and keeps its files (r3 #4)', () async {
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      final copy = playbackCopy('pc_churn.bin');
      late LocalWalSyncImpl ledger;
      var calls = 0;
      ledger = ledgerWithPathHook((_) => ledger.testWals.add(_wal(0.5, offset: 200 + calls++)));
      ledger.testWals = [copy];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(calls, 4, reason: 'one count, then 3 recounts');
      expect(File('${documents.path}/pc_churn.bin').existsSync(), isTrue);
    });

    test('a playback lease taken while the unlink awaits keeps the file (r3 #5)', () async {
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      final copy = playbackCopy('pc_leased.bin');
      late LocalWalSyncImpl ledger;
      ledger = ledgerWithPathHook((_) => ledger.leasePlayback([copy.id]));
      ledger.testWals = [copy];
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0);
      expect(File('${documents.path}/pc_leased.bin').existsSync(), isTrue);
    });

    test('a single-row live-write delete counts as removed, so the pass saves', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final row = _wal(8);
      final id = LiveWalReceipt.newId();
      row
        ..filePath = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_${row.timerStart}.bin', id)
        ..liveFileWriteId = id;
      final file = await File('${documents.path}/${row.filePath}').writeAsBytes([1]);
      sync.testWals = [row, _wal(1)];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
      expect(await file.exists(), isFalse);
    });

    test('sweeps never overlap: a second trigger joins, and one during an account purge skips', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final gate = Completer<void>();
      var sweeps = 0;
      final ledger = LocalWalSyncImpl(
        _Listener(),
        freeDiskBytes: () async {
          sweeps++;
          await gate.future;
          return 50 * 1024 * _mb;
        },
        retentionPayload: () async => null,
        retentionV2Off: () => false,
      );
      ledger.testWals = [_wal(8), _wal(1)];
      final first = ledger.enforceSyncedCopyRetentionForTesting();
      await pumpEventQueue();
      final joined = ledger.enforceSyncedCopyRetentionForTesting();
      await pumpEventQueue();
      expect(sweeps, 1, reason: 'the second trigger joined the running sweep');
      final purge = ledger.purgeAccountWals('someone-else');
      await pumpEventQueue();
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 0, reason: 'skipped while a purge waits');
      expect(sweeps, 1);
      gate.complete();
      // The running sweep stops at its next row for the purge; the next trigger deletes.
      expect(await joined, await first);
      await purge;
      expect(await ledger.enforceSyncedCopyRetentionForTesting(), 1);
      expect(sweeps, 2);
      expect(ledger.testWals, hasLength(1));
    });

    test('the cap in play stats only the rows the age rule keeps', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final old = [for (var i = 0; i < 3000; i++) _wal(9 + i / 1000, offset: i)];
      // 2 GB × 0.8 needs about 6,000 estimated Opus minutes inside the window.
      final kept = [for (var i = 0; i < 7000; i++) _wal(0.5 + i / 2000, offset: 10000 + i)];
      sync.testWals = [...old, ...kept];
      await sync.enforceSyncedCopyRetentionForTesting();
      expect(stats, 7000);
    });

    test('the kill switch restores the 30-day sweep for new installs', () async {
      SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      v2Off = true;
      final eightDays = _wal(8, offset: 1);
      final fortyDays = _wal(40, offset: 2);
      sync.testWals = [eightDays, fortyDays];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1);
      expect(sync.testWals, [eightDays]);
    });

    test('playback copies age out and missing ones are pruned under every policy, Always included', () async {
      SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
      Wal copy(double daysAgo, String name, {bool onDisk = true}) {
        final end = _now - (daysAgo * _day).round();
        final wal = Wal(
          timerStart: end - 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          device: 'omi',
          filePath: '$walPlaybackCopyDirectory/$name',
          playbackCopy: true,
        );
        final file = File('${documents.path}/$name');
        if (onDisk) {
          file.writeAsBytesSync([1, 2, 3]);
        } else if (file.existsSync()) {
          file.deleteSync();
        }
        return wal;
      }

      final old = copy(9, 'pc_old.bin');
      final fresh = copy(1, 'pc_fresh.bin');
      final missing = copy(1, 'pc_missing.bin', onDisk: false);
      final confirmed = _wal(400);
      sync.testWals = [old, fresh, missing, confirmed];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 2);
      expect(sync.testWals, [fresh, confirmed], reason: 'Always keeps confirmed audio, never stale copies');
      expect(File('${documents.path}/pc_old.bin').existsSync(), isFalse);
    });

    test('a pending receipt protects an indexed copy until retirement', () async {
      final row = _wal(8);
      final id = LiveWalReceipt.newId();
      final name = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_${row.timerStart}.bin', id);
      row
        ..filePath = name
        ..liveFileWriteId = id;
      row.custodyDigest = confirmedDigest([7]);
      final file = await File('${documents.path}/$name').writeAsBytes([7]);
      final receipts = await LiveWalReceipt.directory(documents).create();
      final pending = await File('${receipts.path}/$name.json').writeAsString('{}');
      final ledger = LocalWalSyncImpl(_Listener(),
          loadWals: () async => [row], persistWals: (_) async {}, existingRetentionOff: () async => false);
      addTearDown(ledger.stop);
      // F1: before startup admission completes (walReady), existing-install retention must not run.
      expect(await ledger.applySyncedCopyRetention(), 0);
      ledger.start();
      await ledger.walReady;
      expect(await ledger.applySyncedCopyRetention(), 0);
      expect(await file.exists(), isTrue);
      await pending.delete();
      expect(await ledger.applySyncedCopyRetention(), 1);
      expect(await file.exists(), isFalse);
      expect(row.custodyPath, isEmpty);
    });

    for (final flag in ['true', 'absent', 'unreadable', 'false']) {
      test('existing install retention off=$flag, real file and export/playback leases', () async {
        SharedPreferencesUtil().autoRemoveSyncedCopies = false;
        final row = _wal(8)..custodyDigest = confirmedDigest();
        final file = await File('${documents.path}/${row.filePath}').writeAsBytes([1, 2, 3]);
        final ledger = LocalWalSyncImpl(_Listener(),
            now: () => DateTime.fromMillisecondsSinceEpoch(_now * 1000),
            loadWals: () async => [row],
            persistWals: (_) async {},
            existingRetentionOff: () async => switch (flag) {
                  'absent' => null,
                  'unreadable' => throw StateError('flag offline'),
                  _ => flag == 'true',
                });
        addTearDown(ledger.stop);
        expect(await ledger.applySyncedCopyRetention(), 0, reason: 'F1: gated until walReady');
        ledger.start();
        await ledger.walReady;
        ledger.leasePlayback([row.id]);
        expect(await ledger.applySyncedCopyRetention(), 0);
        ledger.releasePlayback([row.id]);
        await ledger.holdingReclaimForExport(() async {
          expect(await ledger.applySyncedCopyRetention(), 0);
        });
        expect(await file.exists(), isTrue);
        expect(await ledger.applySyncedCopyRetention(), flag == 'false' ? 1 : 0);
        expect(await file.exists(), flag != 'false');
        expect(row.audioReclaimed, flag == 'false');
        expect(ledger.testWals, [row]);
      });
    }

    test('reclaimed confirmed onDeviceOnly row clears local-only flags in inventory (F2)', () async {
      SharedPreferencesUtil().autoRemoveSyncedCopies = false;
      final row = _wal(8)
        ..onDeviceOnly = true
        ..custodyDigest = confirmedDigest();
      await File('${documents.path}/${row.filePath}').writeAsBytes([1, 2, 3]);
      final ledger = LocalWalSyncImpl(_Listener(),
          now: () => DateTime.fromMillisecondsSinceEpoch(_now * 1000),
          loadWals: () async => [row],
          persistWals: (_) async {},
          existingRetentionOff: () async => false);
      addTearDown(ledger.stop);
      ledger.start();
      await ledger.walReady;
      expect(ledger.recordingInventorySnapshot['active']!.single.onDeviceOnly, isTrue);
      expect(await ledger.applySyncedCopyRetention(), 1);
      expect(row.audioReclaimed, isTrue);
      expect(ledger.recordingInventorySnapshot['active']!.single.onDeviceOnly, isFalse);
      expect(ledger.recordingInventorySnapshot['active']!.single.holdForUser, isFalse);
    });

    test('upgraded installs keep the legacy sweep, which now never deletes a sole copy', () async {
      SharedPreferencesUtil().autoRemoveSyncedCopies = true;
      final old = _wal(40);
      final sole = _wal(40, onDevice: true);
      final recent = _wal(8);
      sync.testWals = [old, sole, recent];
      expect(await sync.enforceSyncedCopyRetentionForTesting(), 1, reason: 'legacy 30 days, not the new 7');
      expect(sync.testWals, [sole, recent]);
    });
  });

  group('new installs only', () {
    test('an install not yet onboarded gets the 7-day policy', () async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, SharedPreferencesUtil.localAudioRecent);
      expect(SharedPreferencesUtil().localAudioRecentPolicy, isTrue);
    });

    test('an upgraded install keeps its behaviour, and a later launch never changes it', () async {
      SharedPreferences.setMockInitialValues({'onboardingCompleted': true});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, '');
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, '');
    });

    test('a new install that onboards later keeps the policy it was given', () async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      SharedPreferencesUtil().onboardingCompleted = true;
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
      expect(SharedPreferencesUtil().localAudioRetention, SharedPreferencesUtil.localAudioRecent);
    });
  });
}
