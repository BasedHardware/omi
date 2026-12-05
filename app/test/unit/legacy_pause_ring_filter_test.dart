// SCA-7060: Dropping legacy CV1 ring records captured during an explicit user
// pause window on firmware without hardware captureMute (3.0.20 / 3.0.21).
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
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

const int _baseTime = 1796336000; // 2026-12-03 UTC

Uint8List _buildRecord(int timestampSeconds, {int tag = 1}) {
  final rec = Uint8List(RingProtocol.recordSize);
  ByteData.sublistView(rec).setUint32(0, timestampSeconds, Endian.big);
  // 5 valid 20ms CELT mono Opus frames (size=40, TOC=0xb8, tag byte for identity).
  var off = RingProtocol.timestampBytes;
  for (var i = 0; i < 5; i++) {
    rec[off] = 40;
    rec[off + 1] = 0xb8;
    rec[off + 2] = tag & 0xff;
    rec[off + 3] = i;
    off += 41;
  }
  return rec;
}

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
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeRingConnection implements DeviceConnection {
  _FakeRingConnection({
    required this.ringInfo,
    required this.rtcValid,
    required this.captureMuteSupported,
  });

  final RingInfo ringInfo;
  final int rtcValid;
  final bool captureMuteSupported;
  void Function(List<int>)? onBytes;
  final controller = StreamController<List<int>>.broadcast();
  final _readReady = Completer<void>();

  void emit(List<int> bytes) => onBytes?.call(bytes);
  Future<void> get readReady => _readReady.future;

  @override
  Future<bool> supportsCaptureMute() async => captureMuteSupported;

  @override
  Future<RingInfo?> getRingInfo() async => ringInfo;

  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: ringInfo.unreadPackets, freeBytes: 0, rtcValid: rtcValid);

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (!_readReady.isCompleted) _readReady.complete();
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
  int get ringCustodyEpoch => 1;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => ringInfo.effectiveCaps;

  @override
  RingInfo? get lastRingInfo => ringInfo;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<int> _readBegin(int startSeq, int packetCount) {
  final bd = ByteData(13)
    ..setUint8(0, RingProtocol.notifyReadBegin)
    ..setUint64(1, startSeq, Endian.big)
    ..setUint32(9, packetCount, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> _done(int nextSeq) {
  final bd = ByteData(10)
    ..setUint8(0, RingProtocol.notifyDone)
    ..setUint8(1, 0)
    ..setUint64(2, nextSeq, Endian.big);
  return bd.buffer.asUint8List();
}

Future<List<Wal>> _runRingSync({
  required List<Uint8List> records,
  required int phoneNowSec,
  int startSeq = 100,
  int rtcValid = 1,
  bool captureMuteSupported = false,
  int? ringId,
  int advertisedCaps = 0,
  int contractVersion = 0,
  int infoBytes = 31,
  String firmware = '3.0.21',
}) async {
  final conn = _FakeRingConnection(
    ringInfo: RingInfo(
      readSeq: startSeq,
      writeSeq: startSeq + records.length,
      capacityPackets: 4096,
      droppedPackets: 0,
      packetSize: RingProtocol.recordSize,
      advertisedCaps: advertisedCaps,
      contractVersion: contractVersion,
      ringId: ringId,
      infoBytes: infoBytes,
    ),
    rtcValid: rtcValid,
    captureMuteSupported: captureMuteSupported,
  );
  final local = _FakeLocalSync();
  final wal = Wal(
    timerStart: _baseTime,
    codec: BleAudioCodec.opusFS320,
    seconds: 60,
    status: WalStatus.miss,
    storage: WalStorage.sdcard,
    device: 'cv1-legacy',
    storageTotalBytes: records.length * RingProtocol.recordSize,
  );
  final custody = PendantRingCustody(walValidator: (_) async => true);
  final sync = RingStorageSyncImpl(
    _Listener(),
    clock: () => DateTime.fromMillisecondsSinceEpoch(phoneNowSec * 1000),
  )
    ..testConnection = conn
    ..testCustody = custody;
  sync.setLocalSync(local);
  sync.setDevice(BtDevice(id: 'cv1-legacy', name: 'Omi', type: DeviceType.omi, rssi: -50, firmwareRevision: firmware));
  sync.testWals = [wal];
  try {
    final pending = sync.syncWal(wal: wal);
    await conn.readReady;
    conn.emit(_readBegin(startSeq, records.length));
    for (final rec in records) {
      conn.emit([RingProtocol.notifyData, ...rec]);
    }
    conn.emit(_done(startSeq + records.length));
    await pending;
  } finally {
    await sync.stop();
    await conn.controller.close();
    await custody.flush();
  }
  return local.added;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;

  setUp(() async {
    SharedPreferencesUtil.capturePolicyBridgeForTesting = (method, args) async => method == 'getRevision' ? 0 : true;
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch(_baseTime * 1000);
    await SharedPreferencesUtil.init();
    tempDir = await Directory.systemTemp.createTemp('legacy_pause_ring_filter_test_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    LegacyPauseRingDropGate.readFlag = (_) => false;
  });

  tearDown(() {
    LegacyPauseRingDropGate.readFlag = null;
    LegacyPauseWindowStore.clock = DateTime.now;
    SharedPreferencesUtil.capturePolicyBridgeForTesting = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  test('drops all legacy 3.0.21 ring records captured while paused (zero WALs persisted)', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);

    final records = [
      for (var i = 0; i < 6; i++) _buildRecord(_baseTime + 200 + i, tag: i + 1),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, isEmpty);
  });

  test('preserves pre-pause backlog while dropping post-pause records in the same read', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);

    // 3 records before pause (t+50..t+52) + 4 records during pause (t+120..t+123).
    final records = [
      for (var i = 0; i < 3; i++) _buildRecord(_baseTime + 50 + i, tag: 10 + i),
      for (var i = 0; i < 4; i++) _buildRecord(_baseTime + 120 + i, tag: 20 + i),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 3 * 5);
  });

  test('splits pre-pause and post-resume recordings into separate WALs when middle records are dropped', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 200) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(false);

    // Before pause (t+90..91), during pause (t+110..112), after resume (t+205..206).
    final records = [
      _buildRecord(_baseTime + 90, tag: 1),
      _buildRecord(_baseTime + 91, tag: 2),
      _buildRecord(_baseTime + 110, tag: 3),
      _buildRecord(_baseTime + 111, tag: 4),
      _buildRecord(_baseTime + 112, tag: 5),
      _buildRecord(_baseTime + 205, tag: 6),
      _buildRecord(_baseTime + 206, tag: 7),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(2));
    expect(wals[0].totalFrames, 2 * 5);
    expect(wals[1].totalFrames, 2 * 5);
  });

  test('seeds an open pause interval on startup when upgrading while already muted', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      SharedPreferencesUtil.capturePolicyKey: '{"version":1,"revision":3,"muted":true}',
    });
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil.init();

    // Older pre-upgrade record kept; post-startup record dropped.
    final records = [
      _buildRecord(_baseTime + 20, tag: 1),
      _buildRecord(_baseTime + 150, tag: 2),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 5);
  });

  test('falls back to pausedWriteSeq when rtcValid == 0 while currently muted', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    await LegacyPauseWindowStore.recordPausedWriteSeqIfUnset(SharedPreferencesUtil.rawPreferences, 'cv1-legacy', 102);

    // seq 100, 101 kept; seq 102, 103 dropped.
    final records = [
      for (var i = 0; i < 4; i++) _buildRecord(0, tag: i + 1),
    ];
    final wals = await _runRingSync(records: records, startSeq: 100, rtcValid: 0, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 2 * 5);
  });

  test('does not touch modern firmware that supports hardware captureMute', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);

    final records = [
      for (var i = 0; i < 4; i++) _buildRecord(_baseTime + 200 + i, tag: i + 1),
    ];
    final wals = await _runRingSync(
      records: records,
      phoneNowSec: _baseTime + 300,
      captureMuteSupported: true,
      firmware: '3.0.25',
    );
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 4 * 5);
  });

  test('kill switch on restores legacy behavior and keeps records', () async {
    LegacyPauseRingDropGate.readFlag = (key) => key == LegacyPauseRingDropGate.killSwitchFlag;
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);

    final records = [
      for (var i = 0; i < 4; i++) _buildRecord(_baseTime + 200 + i, tag: i + 1),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 4 * 5);
  });
}
