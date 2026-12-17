// CV1 3.0.20/3.0.21 legacy ring sync in bounded windows. Field report: one
// unbounded legacy read per pass, a link that drops a few seconds in, and the
// whole ring downloaded again on every reconnect. These tests pin the bounded
// 13-byte READ ladder, its per-device memory, and the kill switch.
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/legacy_ring_fix_gates.dart';
import 'package:omi/services/wals/legacy_ring_receipts.dart';
import 'package:omi/services/wals/legacy_ring_windows.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';

import '../support/legacy_ring_model.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;

  setUp(() async {
    tempDir = await Directory.systemTemp.createTemp('legacy_ring_windows_test_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall methodCall) async => methodCall.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    SharedPreferences.setMockInitialValues({'uid': 'owner-1'});
    await SharedPreferencesUtil.init();
    LegacyRingFixGates.readFlag = (_) => false;
    // Receipts never validate here: no WAL index. legacy_ring_receipts_test covers dedup.
    LegacyRingReceipts.testFactory = () => LegacyRingReceipts(uid: () => '');
  });

  tearDown(() {
    LegacyRingFixGates.readFlag = null;
    LegacyRingReceipts.testFactory = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Wal ringWal(LegacyRingModel ring) => Wal(
        timerStart: 1000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        totalFrames: (ring.writeSeq - ring.readSeq) * legacyTestFramesPerRecord,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: 'cv1',
        storageTotalBytes: (ring.writeSeq - ring.readSeq) * 444,
      );

  RingStorageSyncImpl syncFor(LegacyRingModel ring, LegacyRingFakeLocalSync local, Wal wal,
      {DateTime Function()? clock}) {
    final sync = RingStorageSyncImpl(LegacyRingTestListener(), clock: clock)
      ..testConnection = ring
      ..testCustody = PendantRingCustody(walValidator: (_) async => false)
      ..testLiveMarkSettle = Duration.zero;
    sync.setLocalSync(local);
    sync.setDevice(BtDevice(id: 'cv1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: ring.firmware));
    sync.testWals = [wal];
    return sync;
  }

  int framesStored(LegacyRingFakeLocalSync local) => local.added.fold(0, (sum, w) => sum + w.totalFrames);

  test('the ladder climbs 36 to 576 and READ counts are exactly as requested', () async {
    final ring = LegacyRingModel(readSeq: 100, writeSeq: 100 + 36 + 72 + 144 + 288 + 576 + 600, firmware: '3.0.21');
    final local = LegacyRingFakeLocalSync();
    final wal = ringWal(ring);

    await syncFor(ring, local, wal).syncAll();

    expect(ring.reads, [(100, 36), (136, 72), (208, 144), (352, 288), (640, 576), (1216, 576), (1792, 24)]);
    expect(ring.delivered, List.generate(ring.writeSeq - 100, (i) => 100 + i), reason: 'nothing read twice');
    expect(framesStored(local), (ring.writeSeq - 100) * legacyTestFramesPerRecord);
    expect(local.added.every((w) => w.downloadRingId == null && w.fileSha256 == null), isTrue,
        reason: 'receipts are off here, so no digest is stamped and no ring id is invented');
    expect(wal.status, WalStatus.synced);
  });

  test('3.0.21: DONE frees the window to a lagging confirmed seq and the next ADVANCE is OK', () async {
    final ring = LegacyRingModel(readSeq: 0, writeSeq: 108, firmware: '3.0.21')..confirmLag = 5;
    final local = LegacyRingFakeLocalSync();

    await syncFor(ring, local, ringWal(ring)).syncAll();

    expect(ring.reads, [(0, 36), (36, 72)]);
    expect(ring.advances, [36, 108]);
    expect(ring.advanceStatuses, everyElement(RingProtocol.ackOk));
    expect(ring.readSeq, 108);
  });

  test('3.0.20: one ADVANCE per window, each before the next READ', () async {
    final ring = LegacyRingModel(readSeq: 0, writeSeq: 252, firmware: '3.0.20');
    final local = LegacyRingFakeLocalSync();
    final wal = ringWal(ring);

    await syncFor(ring, local, wal).syncAll();

    expect(ring.reads, [(0, 36), (36, 72), (108, 144)]);
    expect(ring.advances, [36, 108, 252]);
    expect(ring.readSeq, 252);
    expect(wal.status, WalStatus.synced);
  });

  test('a link drop mid-window keeps the delivered records, resets the ladder, and the next pass starts at 36',
      () async {
    final ring = LegacyRingModel(readSeq: 0, writeSeq: 400, firmware: '3.0.21');
    final local = LegacyRingFakeLocalSync();
    final wal = ringWal(ring);
    final sync = syncFor(ring, local, wal);
    // Windows 0..36 and 36..108 complete; the 144-record window drops after 50.
    var reads = 0;
    final armed = () async {
      while (ring.reads.length < 2 || ring.readSeq < 108) {
        await Future<void>.delayed(const Duration(milliseconds: 1));
        if (++reads > 5000) fail('second window never completed');
      }
      ring.dropAfterRecords = 50;
    }();

    await sync.syncAll();
    await armed;

    expect(ring.reads, [(0, 36), (36, 72), (108, 144)]);
    expect(wal.status, WalStatus.miss);
    expect(framesStored(local), (108 + 50) * legacyTestFramesPerRecord,
        reason: 'delivered records are stored on a drop');

    ring.reads.clear();
    await sync.syncAll();

    expect(ring.reads.first, (108, 36), reason: 'the interrupted window resets the ladder to its first rung');
    expect(ring.readSeq, 400);
    expect(wal.status, WalStatus.synced);
  });

  test('a recording without a device clock spanning three windows keeps one clock run', () async {
    final ring = LegacyRingModel(readSeq: 0, writeSeq: 252, firmware: '3.0.21')..rtcValid = false;
    final local = LegacyRingFakeLocalSync();

    await syncFor(ring, local, ringWal(ring)).syncAll();

    expect(ring.reads, [(0, 36), (36, 72), (108, 144)]);
    final runs = local.added.map((w) => w.clockRun).toSet();
    expect(runs, hasLength(1), reason: 'one recording, one estimated clock run');
    expect(runs.single, isNotNull);
    final fps = BleAudioCodec.opus.getFramesPerSecond();
    for (var i = 1; i < local.added.length; i++) {
      final previous = local.added[i - 1];
      expect(local.added[i].timerStart, previous.timerStart + previous.totalFrames ~/ fps,
          reason: 'chunk $i starts where chunk ${i - 1} ended, across the window boundary too');
    }
  });

  test('download progress is monotonic across windows', () async {
    final ring = LegacyRingModel(readSeq: 0, writeSeq: 108, firmware: '3.0.21')
      ..recordDelay = const Duration(milliseconds: 8);
    final local = LegacyRingFakeLocalSync();
    final wal = ringWal(ring);
    final progress = LegacyRingTestProgress();
    final sync = syncFor(ring, local, wal);

    await sync.syncAll(progress: progress);

    expect(progress.fractions.length, greaterThan(2));
    for (var i = 1; i < progress.fractions.length; i++) {
      expect(progress.fractions[i], greaterThanOrEqualTo(progress.fractions[i - 1]));
    }
    expect(progress.fractions.last, greaterThan(0.5), reason: 'the second window adds to the first');
  });

  test('the windows kill switch restores one unbounded 9-byte READ', () async {
    LegacyRingFixGates.readFlag = (key) => key == LegacyRingFixGates.windowsKillSwitch;
    final ring = LegacyRingModel(readSeq: 10, writeSeq: 500, firmware: '3.0.21');
    final local = LegacyRingFakeLocalSync();
    final wal = ringWal(ring);

    await syncFor(ring, local, wal).syncAll();

    expect(ring.reads, [(10, null)]);
    expect(RingProtocol.encodeReadCommand(10).length, 9);
    expect(RingProtocol.encodeReadCommand(10, packetCount: 36).length, 13);
    expect(wal.status, WalStatus.synced);
  });

  test('other caps-0 firmware keeps the single read', () async {
    final ring = LegacyRingModel(readSeq: 10, writeSeq: 200, firmware: '3.0.19');
    final local = LegacyRingFakeLocalSync();

    await syncFor(ring, local, ringWal(ring)).syncAll();

    expect(ring.reads, [(10, null)]);
  });

  group('LegacyRingWindow', () {
    test('grows only after a full rung completes and drops to the first rung on an incomplete window', () {
      final window = LegacyRingWindow();
      expect(window.records, 36);
      window.completed(full: false);
      expect(window.records, 36, reason: 'a short final window says nothing about the link');
      for (final next in [72, 144, 288, 576, 576]) {
        window.completed(full: true);
        expect(window.records, next);
      }
      window.incomplete();
      expect(window.records, 36);
    });

    test('ladders are kept per device, for at most eight devices', () {
      final windows = LegacyRingWindows();
      windows.forDevice('a').completed(full: true);
      expect(windows.forDevice('a').records, 72);
      expect(windows.forDevice('b').records, 36);
      for (var i = 0; i < LegacyRingWindows.maxDevices; i++) {
        windows.forDevice('x$i');
      }
      expect(windows.forDevice('a').records, 36, reason: 'the least recently used ladder was dropped');
    });
  });
}
