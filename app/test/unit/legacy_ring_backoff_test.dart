// Off-charger shutdown backoff for CV1 3.0.20/3.0.21 ring reads: a sagging
// cell powers off on the 5 s battery sample during any read, so repeated early
// link losses defer reads instead of re-triggering the shutdown every 15 s.
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/experiments/legacy_ring_fix_gates.dart';
import 'package:omi/services/wals/legacy_ring_backoff.dart';
import 'package:omi/services/wals/legacy_ring_receipts.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_syncs.dart';

import '../support/legacy_ring_model.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late SharedPreferences prefs;
  late LegacyRingBrownoutBackoff backoff;
  final t0 = DateTime.utc(2026, 12, 9, 12);

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-1'});
    await SharedPreferencesUtil.init();
    prefs = await SharedPreferences.getInstance();
    backoff = LegacyRingBrownoutBackoff(prefs: () => prefs);
    LegacyRingFixGates.readFlag = (_) => false;
  });

  tearDown(() => LegacyRingFixGates.readFlag = null);

  Future<void> earlyLoss(DateTime at) => backoff.settlePass(
      deviceId: 'cv1',
      firstReadAt: at,
      lastDataAt: at.add(const Duration(seconds: 5)),
      now: at.add(const Duration(seconds: 6)),
      complete: false,
      linkLost: true,
      charging: false);

  Future<bool> admit(DateTime now, {bool? charging, bool manual = false, String firmware = '3.0.21'}) =>
      backoff.admitRead(deviceId: 'cv1', firmware: firmware, manual: manual, now: now, charging: () async => charging);

  test('three early link losses engage; the cooldown ladder is 5, 15 then 60 minutes', () async {
    await earlyLoss(t0);
    await earlyLoss(t0);
    expect(backoff.engaged('cv1', t0), isFalse);
    expect(await admit(t0), isTrue);
    await earlyLoss(t0);
    expect(backoff.engaged('cv1', t0), isTrue);

    final cooled = t0.add(const Duration(seconds: 6));
    expect(await admit(cooled.add(const Duration(minutes: 4))), isFalse);
    expect(await admit(cooled.add(const Duration(minutes: 5))), isTrue, reason: 'a probe is admitted at expiry');

    final probe = cooled.add(const Duration(minutes: 5));
    await earlyLoss(probe);
    final second = probe.add(const Duration(seconds: 6));
    expect(await admit(second.add(const Duration(minutes: 14))), isFalse);
    expect(await admit(second.add(const Duration(minutes: 15))), isTrue);

    final probe2 = second.add(const Duration(minutes: 15));
    await earlyLoss(probe2);
    await earlyLoss(probe2);
    final third = probe2.add(const Duration(seconds: 6));
    expect(await admit(third.add(const Duration(minutes: 59))), isFalse, reason: 'the ladder tops out at 60 minutes');
    expect(await admit(third.add(const Duration(minutes: 60))), isTrue);
  });

  test('charging clears; unknown charging defers; a manual sync clears', () async {
    for (var i = 0; i < 3; i++) {
      await earlyLoss(t0);
    }
    final now = t0.add(const Duration(minutes: 1));
    expect(await admit(now, charging: null), isFalse, reason: 'unknown is never treated as charging');
    expect(await admit(now, charging: false), isFalse);
    expect(await admit(now, charging: true), isTrue);
    expect(backoff.strikes('cv1', now), 0);

    for (var i = 0; i < 3; i++) {
      await earlyLoss(t0);
    }
    expect(await admit(now, manual: true), isTrue);
    expect(backoff.strikes('cv1', now), 0);
  });

  test('a read that survives 20 s clears; a single completed window does not', () async {
    await earlyLoss(t0);
    await earlyLoss(t0);
    // The first window completed but the link died 10 s into the read: still a strike.
    await backoff.settlePass(
        deviceId: 'cv1',
        firstReadAt: t0,
        lastDataAt: t0.add(const Duration(seconds: 10)),
        now: t0.add(const Duration(seconds: 10)),
        complete: false,
        linkLost: true,
        charging: null);
    expect(backoff.strikes('cv1', t0), 3);
    await backoff.settlePass(
        deviceId: 'cv1',
        firstReadAt: t0,
        lastDataAt: t0.add(const Duration(seconds: 20)),
        now: t0.add(const Duration(seconds: 20)),
        complete: false,
        linkLost: true,
        charging: null);
    expect(backoff.strikes('cv1', t0), 0);
  });

  test('an app cancel or idle expiry is not a strike; a late loss is not a strike; charging is not', () async {
    Future<void> settle({required Duration after, bool linkLost = true, bool? charging = false}) => backoff.settlePass(
        deviceId: 'cv1',
        firstReadAt: t0,
        lastDataAt: t0.add(after),
        now: t0.add(after),
        complete: false,
        linkLost: linkLost,
        charging: charging);
    await settle(after: const Duration(seconds: 5), linkLost: false);
    await settle(after: const Duration(seconds: 16));
    await settle(after: const Duration(seconds: 5), charging: true);
    expect(backoff.strikes('cv1', t0), 0);
  });

  test('survival counts only time spent receiving data, not a silent pendant ended by the idle timer', () async {
    for (var i = 0; i < 3; i++) {
      await earlyLoss(t0);
    }
    Future<void> settle({required Duration lastData, required Duration ended, bool linkLost = false}) =>
        backoff.settlePass(
            deviceId: 'cv1',
            firstReadAt: t0,
            lastDataAt: t0.add(lastData),
            now: t0.add(ended),
            complete: false,
            linkLost: linkLost,
            charging: false);
    // Browned out 10 s in with no stream close; the 15 s idle timer ended the read at 25 s.
    await settle(lastData: const Duration(seconds: 10), ended: const Duration(seconds: 25));
    expect(backoff.strikes('cv1', t0), 3, reason: 'a silent pendant did not survive; strikes are kept');
    await settle(lastData: const Duration(seconds: 10), ended: const Duration(seconds: 25), linkLost: true);
    expect(backoff.strikes('cv1', t0), 3, reason: 'a loss past the strike window neither strikes nor clears');
    await backoff.settlePass(
        deviceId: 'cv1',
        firstReadAt: t0,
        lastDataAt: null,
        now: t0.add(const Duration(seconds: 30)),
        complete: false,
        linkLost: false,
        charging: false);
    expect(backoff.strikes('cv1', t0), 3, reason: 'no data at all is not survival');
    await settle(lastData: const Duration(seconds: 20), ended: const Duration(seconds: 35));
    expect(backoff.strikes('cv1', t0), 0, reason: '20 s of received data clears');
  });

  test('state persists across instances and expires after 24 h or on a clock jump', () async {
    for (var i = 0; i < 3; i++) {
      await earlyLoss(t0);
    }
    final other = LegacyRingBrownoutBackoff(prefs: () => prefs);
    expect(other.engaged('cv1', t0.add(const Duration(minutes: 1))), isTrue);
    expect(other.engaged('cv1', t0.add(const Duration(hours: 25))), isFalse);
    expect(other.engaged('cv1', t0.subtract(const Duration(hours: 2))), isFalse,
        reason: 'a cooldown ending more than 60 minutes ahead means the clock jumped back');
  });

  test('a suffixed build is legacy exactly when its base version is', () {
    for (final version in ['3.0.20', '3.0.21', '3.0.20-name.22', '3.0.21+pr1']) {
      expect(isLegacyRingFirmware(version), isTrue, reason: version);
    }
    for (final version in ['3.0.19+tap7', '3.0.26+pr27714', '3.0.2', '3.0.20 x', null]) {
      expect(isLegacyRingFirmware(version), isFalse, reason: '$version');
    }
  });

  test('only legacy firmware is gated, and the kill switch admits everything', () async {
    for (var i = 0; i < 3; i++) {
      await earlyLoss(t0);
    }
    final now = t0.add(const Duration(minutes: 1));
    expect(await admit(now, firmware: '3.0.25'), isTrue);
    LegacyRingFixGates.readFlag = (key) => key == LegacyRingFixGates.backoffKillSwitch;
    expect(await admit(now), isTrue);
  });

  group('ring sync', () {
    late Directory tempDir;

    setUp(() async {
      tempDir = await Directory.systemTemp.createTemp('legacy_ring_backoff_test_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall methodCall) async => methodCall.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      LegacyRingReceipts.testFactory = () => LegacyRingReceipts(uid: () => '');
    });

    tearDown(() async {
      LegacyRingReceipts.testFactory = null;
      await LegacyRingBrownoutBackoff.shared.clear('cv1', 'test');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    });

    RingStorageSyncImpl syncFor(LegacyRingModel ring, LegacyRingFakeLocalSync local, DateTime Function() clock,
        {Timer Function(Duration, void Function())? transferTimer}) {
      final sync = _ListedRing(LegacyRingTestListener(), clock: clock, transferTimer: transferTimer)
        ..testConnection = ring
        ..testCustody = PendantRingCustody(walValidator: (_) async => false)
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(BtDevice(id: 'cv1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.21'));
      sync.testWals = [
        Wal(
            timerStart: 1000,
            codec: BleAudioCodec.opus,
            seconds: 60,
            totalFrames: (ring.writeSeq - ring.readSeq) * legacyTestFramesPerRecord,
            status: WalStatus.miss,
            storage: WalStorage.sdcard,
            device: 'cv1',
            storageTotalBytes: (ring.writeSeq - ring.readSeq) * 444)
      ];
      return sync;
    }

    test('three early link losses defer the next automatic read until a manual sync', () async {
      final ring = LegacyRingModel(readSeq: 0, writeSeq: 200, firmware: '3.0.21');
      final local = LegacyRingFakeLocalSync();
      var now = t0;
      final sync = syncFor(ring, local, () => now);
      for (var i = 0; i < 3; i++) {
        ring.dropAfterRecords = 5;
        await sync.syncAll();
      }
      expect(ring.reads, hasLength(3), reason: 'each pass lost the link in its first window');
      expect(LegacyRingBrownoutBackoff.shared.engaged('cv1', now), isTrue);

      now = t0.add(const Duration(minutes: 1));
      expect(await sync.syncAll(), isNull);
      expect(ring.reads, hasLength(3), reason: 'off the charger, no read is attempted during the cooldown');

      await sync.syncAll(manual: true);
      expect(ring.reads.length, greaterThan(3));
      expect(LegacyRingBrownoutBackoff.shared.engaged('cv1', now), isFalse);
      expect(ring.readSeq, 200);
    });

    test('a READ_BEGIN after the last DATA does not extend survival when the pendant then goes silent', () async {
      // The first window's DATA arrives at [lastData]; the next window's
      // READ_BEGIN arrives at 21 s, then nothing until the idle timer ends the pass.
      Future<int> strikesAfterPass(Duration lastData) async {
        await LegacyRingBrownoutBackoff.shared.clear('cv1', 'test');
        for (var i = 0; i < 2; i++) {
          await LegacyRingBrownoutBackoff.shared.strike('cv1', t0);
        }
        final ring = _StallingRing(readSeq: 0, writeSeq: 100, firmware: '3.0.21');
        var now = t0;
        ring.beforeRead = (read) {
          now = t0.add(read == 0 ? lastData : const Duration(seconds: 21));
          ring.silentAfterBegin = read > 0;
        };
        final sync = syncFor(ring, LegacyRingFakeLocalSync(), () => now,
            transferTimer: (d, cb) =>
                Timer(d == const Duration(seconds: 15) ? const Duration(milliseconds: 10) : d, cb));
        await sync.syncAll();
        expect(ring.reads, hasLength(greaterThanOrEqualTo(2)), reason: 'the second window began and stalled');
        expect(ring.readSeq, lessThan(100));
        return LegacyRingBrownoutBackoff.shared.strikes('cv1', t0);
      }

      expect(await strikesAfterPass(const Duration(seconds: 20)), 0,
          reason: 'DATA received 20 s after the first READ is survival');
      expect(await strikesAfterPass(const Duration(seconds: 19)), 2,
          reason: 'a READ_BEGIN with no DATA after it is not survival');
    });

    test('a user retry on the coordinated path is a manual sync when the independent drain is off', () async {
      final ring = LegacyRingModel(readSeq: 0, writeSeq: 200, firmware: '3.0.21');
      final local = LegacyRingFakeLocalSync();
      final ringSync = syncFor(ring, local, () => t0);
      final syncs = WalSyncs(LegacyRingTestListener(), ringSync: ringSync, phoneSync: _IdlePhone());
      ringSync.setLocalSync(local); // WalSyncs wires its phone store; this test stores ring audio in the fake.
      syncs.setDevice(BtDevice(id: 'cv1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.21'));
      expect(syncs.usesIndependentRingDrain, isFalse);
      for (var i = 0; i < 3; i++) {
        await LegacyRingBrownoutBackoff.shared.strike('cv1', t0);
      }
      expect(LegacyRingBrownoutBackoff.shared.engaged('cv1', t0), isTrue);

      await syncs.syncAll();
      expect(ring.reads, isEmpty, reason: 'an automatic coordinated pass is still deferred');

      syncs.prepareManualRetry();
      await syncs.syncAll();
      expect(ring.reads, isNotEmpty, reason: 'the user asked for this sync');
      expect(ring.readSeq, 200);
    });
  });
}

/// Ring sync with a fixed WAL list: discovery is not under test.
class _ListedRing extends RingStorageSyncImpl {
  _ListedRing(super.listener, {super.clock, super.transferTimer});

  @override
  Future<void> refreshWalsFromDevice() async {}
}

/// A legacy pendant that lets the test move the clock before each READ.
class _StallingRing extends LegacyRingModel {
  _StallingRing({required super.readSeq, required super.writeSeq, required super.firmware});

  void Function(int read)? beforeRead;

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) {
    beforeRead?.call(reads.length);
    return super.readRingFromSeq(startSeq, packetCount: packetCount, canStart: canStart);
  }
}

class _IdlePhone extends LocalWalSyncImpl {
  _IdlePhone() : super(LegacyRingTestListener());

  @override
  Future<List<Wal>> getMissingWals() async => [];

  @override
  Future<SyncLocalFilesResponse?> syncLiveCaptureOnly(
          {IWalSyncProgressListener? progress, Duration? maxCaptureAge}) async =>
      null;

  @override
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress}) async => null;
}
