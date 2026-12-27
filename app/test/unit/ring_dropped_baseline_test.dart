import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_dropped_baseline.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/debug_log_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _FakeLocalSync implements LocalWalSync {
  final added = <Wal>[];

  @override
  int get sessionGeneration => 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async => added.add(wal);

  @override
  Future<void Function()?> reserveStorageSpool(int bytes, {required int admittedGeneration}) async => () {};

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeRingConnection implements DeviceConnection {
  _FakeRingConnection({required this.ringInfo});

  RingInfo ringInfo;
  void Function(List<int>)? onBytes;
  final controller = StreamController<List<int>>.broadcast();
  Completer<void> readReady = Completer<void>();

  void emit(List<int> bytes) => onBytes?.call(bytes);

  @override
  Future<bool> supportsCaptureMute() async => true;

  @override
  Future<RingInfo?> getRingInfo() async => ringInfo;

  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: ringInfo.unreadPackets, freeBytes: 0, rtcValid: 1);

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (!readReady.isCompleted) readReady.complete();
    return true;
  }

  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(int newReadSeq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener(
      {required void Function(List<int>) onStorageBytesReceived}) async {
    onBytes = onStorageBytesReceived;
    return controller.stream.listen((_) {});
  }

  @override
  Future<BleAudioCodec> getAudioCodec() async => BleAudioCodec.opusFS320;

  @override
  int get ringCustodyEpoch => 1;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => 0;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Uint8List _buildRecord(int timestampSeconds) {
  final rec = Uint8List(RingProtocol.recordSize);
  ByteData.sublistView(rec).setUint32(0, timestampSeconds, Endian.big);
  var off = RingProtocol.timestampBytes;
  for (var i = 0; i < 5; i++) {
    rec[off] = 40;
    rec[off + 1] = 0xb8;
    rec[off + 2] = 1;
    rec[off + 3] = i;
    off += 41;
  }
  return rec;
}

Uint8List _readBeginPacket(int startSeq, int packetCount) {
  final out = ByteData(13)
    ..setUint8(0, RingProtocol.notifyReadBegin)
    ..setUint64(1, startSeq, Endian.big)
    ..setUint32(9, packetCount, Endian.big);
  return out.buffer.asUint8List();
}

Uint8List _donePacket(int nextSeq) {
  final out = ByteData(10);
  out.setUint8(0, RingProtocol.notifyDone);
  out.setUint8(1, 0);
  out.setUint64(2, nextSeq, Endian.big);
  return out.buffer.asUint8List();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('RingDroppedBaselineStore', () {
    test('records baseline across restarts, reports zero delta when unchanged, and catches new drops or resets',
        () async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();

      final firstRun = RingDroppedBaselineStore();
      expect(firstRun.peekDelta('dev1:null', 836356, prefs: prefs), isNull);
      expect(firstRun.observe('dev1:null', 836356, prefs: prefs), isNull);
      expect(firstRun.peekDelta('dev1:null', 836356, prefs: prefs), 0);

      // Flush unawaited prefs write.
      await Future<void>.delayed(Duration.zero);

      // Fresh instance simulates app restart: unchanged lifetime counter produces delta 0.
      final secondRun = RingDroppedBaselineStore();
      expect(secondRun.peekDelta('dev1:null', 836356, prefs: prefs), 0);
      expect(secondRun.observe('dev1:null', 836356, prefs: prefs), 0);

      // Real overflow adds 500 new dropped packets.
      expect(secondRun.observe('dev1:null', 836856, prefs: prefs), 500);
      await Future<void>.delayed(Duration.zero);

      // Ring cleared -> counter resets to 0 (delta 0) then overflows by 42.
      final thirdRun = RingDroppedBaselineStore();
      expect(thirdRun.observe('dev1:null', 0, prefs: prefs), 0);
      expect(thirdRun.observe('dev1:null', 42, prefs: prefs), 42);

      // Direct reset + overflow below prior baseline reports the new count.
      expect(thirdRun.observe('dev1:null', 15, prefs: prefs), 15);
    });

    test('bounds persisted entries to maxEntries', () async {
      SharedPreferences.setMockInitialValues({});
      final prefs = await SharedPreferences.getInstance();
      final store = RingDroppedBaselineStore();
      for (var i = 0; i < RingDroppedBaselineStore.maxEntries + 5; i++) {
        store.observe('dev$i:null', i, prefs: prefs);
      }
      await Future<void>.delayed(Duration.zero);

      final reloaded = RingDroppedBaselineStore();
      // Oldest 5 entries evicted.
      expect(reloaded.peekDelta('dev0:null', 0, prefs: prefs), isNull);
      // Newest entries preserved.
      expect(reloaded.peekDelta('dev${RingDroppedBaselineStore.maxEntries + 4}:null', 100, prefs: prefs),
          100 - (RingDroppedBaselineStore.maxEntries + 4));
    });
  });

  group('RingStorageSyncImpl delta overwrite warnings', () {
    late Directory root;

    setUpAll(() async {
      root = await Directory.systemTemp.createTemp('ring_dropped_warn_');
    });

    tearDownAll(() async {
      await root.delete(recursive: true);
    });

    setUp(() async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => root.path,
      );
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await DebugLogManager.setEnabled(true);
      await DebugLogManager.clear();
    });

    tearDown(() async {
      await DebugLogManager.clear();
      await DebugLogManager.setEnabled(false);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        null,
      );
    });

    Future<String> readLogs({String? waitFor}) async {
      for (var i = 0; i < 100; i++) {
        final file = await DebugLogManager.getLogFile();
        final text = file != null && await file.exists() ? await file.readAsString() : '';
        if (waitFor == null || text.contains(waitFor)) return text;
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      final file = await DebugLogManager.getLogFile();
      return file != null && await file.exists() ? await file.readAsString() : '';
    }

    Future<void> runSync({
      required _FakeRingConnection conn,
      required int nextSeq,
    }) async {
      final device = BtDevice(
        name: 'Omi',
        id: 'dev-rafferty',
        type: DeviceType.omi,
        rssi: -50,
        firmwareRevision: '3.0.21',
      );
      final custody = PendantRingCustody(walValidator: (_) async => true);
      final sync = RingStorageSyncImpl(
        _Listener(),
        connectionResolver: (_) async => conn,
        clock: () => DateTime.fromMillisecondsSinceEpoch(1796716800000, isUtc: true),
      )..testCustody = custody;
      sync.setLocalSync(_FakeLocalSync());
      sync.setDevice(device);
      final wal = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: 1796716700,
        storage: WalStorage.sdcard,
        device: device.id,
        seconds: 10,
      );
      sync.testWals = [wal];
      final startSeq = conn.ringInfo.readSeq;
      final fut = sync.syncWal(wal: wal);
      await conn.readReady.future;
      conn.emit(_readBeginPacket(startSeq, 1));
      conn.emit([RingProtocol.notifyData, ..._buildRecord(1796716750)]);
      conn.emit(_donePacket(nextSeq));
      await fut;
      await sync.stop();
      await custody.flush();
    }

    test('logs INFO baseline once, stays silent across restart when unchanged, and WARNs only on new drops', () async {
      // Pass 1: first-ever observation of historical 836,356 drops -> INFO baseline, NO WARN.
      final conn1 = _FakeRingConnection(
        ringInfo:
            RingInfo(readSeq: 100, writeSeq: 101, capacityPackets: 1115064, droppedPackets: 836356, packetSize: 444),
      );
      await runSync(conn: conn1, nextSeq: 101);
      await Future<void>.delayed(Duration.zero);

      var logs = await readLogs(waitFor: 'observed lifetime ring overwrites baseline=836356');
      expect(logs, contains('observed lifetime ring overwrites baseline=836356'));
      expect(logs, isNot(contains('"level":"WARN"')));

      // Pass 2: brand-new RingStorageSyncImpl (simulating app restart), same 836,356 -> NO WARN.
      await DebugLogManager.clear();
      final conn2 = _FakeRingConnection(
        ringInfo:
            RingInfo(readSeq: 101, writeSeq: 102, capacityPackets: 1115064, droppedPackets: 836356, packetSize: 444),
      );
      await runSync(conn: conn2, nextSeq: 102);
      await Future<void>.delayed(const Duration(milliseconds: 50));

      logs = await readLogs(waitFor: '"action":"sync_advance"');
      expect(logs, isNot(contains('"level":"WARN"')));
      expect(logs, isNot(contains('observed lifetime ring overwrites baseline')));
      expect(logs, contains('"dropped_delta":0'));

      // Pass 3: 250 new packets actually overwritten (836,356 -> 836,606) -> WARN with delta=250.
      await DebugLogManager.clear();
      final conn3 = _FakeRingConnection(
        ringInfo:
            RingInfo(readSeq: 102, writeSeq: 103, capacityPackets: 1115064, droppedPackets: 836606, packetSize: 444),
      );
      await runSync(conn: conn3, nextSeq: 103);
      await Future<void>.delayed(Duration.zero);

      logs = await readLogs(waitFor: 'ring overwrote 250 new packets');
      expect(logs, contains('"level":"WARN"'));
      expect(logs, contains('ring overwrote 250 new packets before sync (lifetime=836606)'));
      expect(logs, contains('"new_dropped_packets":250'));
      expect(logs, contains('"lifetime_dropped_packets":836606'));

      await conn1.controller.close();
      await conn2.controller.close();
      await conn3.controller.close();
    });

    test('records dropped baseline on a zero-unread snapshot so subsequent new drops emit WARN', () async {
      final device = BtDevice(
        name: 'Omi',
        id: 'dev-zero-unread',
        type: DeviceType.omi,
        rssi: -50,
        firmwareRevision: '3.0.21',
      );
      final connZero = _FakeRingConnection(
        ringInfo: RingInfo(readSeq: 50, writeSeq: 50, capacityPackets: 1115064, droppedPackets: 100, packetSize: 444),
      );
      final syncZero = RingStorageSyncImpl(
        _Listener(),
        connectionResolver: (_) async => connZero,
        clock: () => DateTime.fromMillisecondsSinceEpoch(1796716800000, isUtc: true),
      );
      syncZero.setLocalSync(_FakeLocalSync());
      syncZero.setDevice(device);
      final zeroWal = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: 1796716700,
        storage: WalStorage.sdcard,
        device: device.id,
        seconds: 10,
      );
      syncZero.testWals = [zeroWal];
      await syncZero.syncWal(wal: zeroWal);
      await syncZero.stop();
      await Future<void>.delayed(Duration.zero);

      var logs = await readLogs(waitFor: 'observed lifetime ring overwrites baseline=100');
      expect(logs, contains('observed lifetime ring overwrites baseline=100'));
      expect(logs, isNot(contains('"level":"WARN"')));

      // Next sync has unread data and 10 newly overwritten packets (100 -> 110) -> must WARN.
      await DebugLogManager.clear();
      final connNext = _FakeRingConnection(
        ringInfo: RingInfo(readSeq: 50, writeSeq: 51, capacityPackets: 1115064, droppedPackets: 110, packetSize: 444),
      );
      final custody = PendantRingCustody(walValidator: (_) async => true);
      final syncNext = RingStorageSyncImpl(
        _Listener(),
        connectionResolver: (_) async => connNext,
        clock: () => DateTime.fromMillisecondsSinceEpoch(1796716800000, isUtc: true),
      )..testCustody = custody;
      syncNext.setLocalSync(_FakeLocalSync());
      syncNext.setDevice(device);
      syncNext.testWals = [zeroWal];
      final fut = syncNext.syncWal(wal: zeroWal);
      await connNext.readReady.future;
      connNext.emit(_readBeginPacket(50, 1));
      connNext.emit([RingProtocol.notifyData, ..._buildRecord(1796716750)]);
      connNext.emit(_donePacket(51));
      await fut;
      await syncNext.stop();
      await custody.flush();
      await Future<void>.delayed(Duration.zero);

      logs = await readLogs(waitFor: 'ring overwrote 10 new packets');
      expect(logs, contains('"level":"WARN"'));
      expect(logs, contains('ring overwrote 10 new packets before sync (lifetime=110)'));
      await connZero.controller.close();
      await connNext.controller.close();
    });
  });
}
