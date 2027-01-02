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
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/debug_log_manager.dart';

import '../support/wals/ring_update.dart' show RingClockTransport;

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
    required this.transport,
  });

  final RingInfo ringInfo;
  final int rtcValid;
  final bool captureMuteSupported;
  @override
  DeviceTransport transport;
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
  int? clockSkewSeconds = 0,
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
    transport: RingClockTransport(clockSkewSeconds == null ? null : phoneNowSec + clockSkewSeconds),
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

class _FeaturesTransport extends DeviceTransport {
  _FeaturesTransport({required this.deviceId, required this.failCount, required this.features});

  @override
  final String deviceId;
  int failCount;
  final int features;
  int reads = 0;

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => const Stream.empty();

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (characteristicUuid == OmiDeviceConnection.featuresCharacteristicUuid) {
      reads++;
      if (failCount > 0) {
        failCount--;
        throw StateError('transient BLE error');
      }
      return [
        features & 0xff,
        (features >> 8) & 0xff,
        (features >> 16) & 0xff,
        (features >> 24) & 0xff,
      ];
    }
    return [];
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {}

  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();

  @override
  Future<void> dispose() async {}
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
    OmiDeviceConnection.captureMuteRetryDelay = Duration.zero;
  });

  tearDown(() {
    LegacyPauseRingDropGate.readFlag = null;
    OmiDeviceConnection.captureMuteRetryDelay = const Duration(milliseconds: 500);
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

  for (final skew in [-120, 120]) {
    test('allows a timestamp-only pause drop at ${skew}s of clock skew', () async {
      await SharedPreferencesUtil().setCaptureMuted(true);
      final wals = await _runRingSync(
        records: [_buildRecord(_baseTime + 10)],
        phoneNowSec: _baseTime + 300,
        clockSkewSeconds: skew,
      );
      expect(wals, isEmpty);
    });
  }

  for (final skew in <int?>[null, -121, 121, -3600, 3600, 86400]) {
    test('uses only the pause watermark when RTC skew in seconds is $skew', () async {
      await SharedPreferencesUtil().setCaptureMuted(true);
      await LegacyPauseWindowStore.recordPausedStartSeq(
        SharedPreferencesUtil.rawPreferences,
        'cv1-legacy',
        102,
        currentlyMuted: true,
      );
      // All timestamps match the pause, but only sequences 102 and 103 are covered.
      final wals = await _runRingSync(
        records: [for (var i = 0; i < 4; i++) _buildRecord(_baseTime + 10 + i, tag: i + 1)],
        phoneNowSec: _baseTime + 4000,
        clockSkewSeconds: skew,
      );
      expect(wals.single.timerStart, _baseTime + 10);
      expect(wals.single.totalFrames, 10);
    });
  }

  for (final connectedAtResume in [true, false]) {
    test('skewed clock requires a real resume watermark (connected: $connectedAtResume)', () async {
      await SharedPreferencesUtil().setCaptureMuted(true);
      final prefs = SharedPreferencesUtil.rawPreferences;
      await LegacyPauseWindowStore.recordPausedStartSeq(prefs, 'cv1-legacy', 101, currentlyMuted: true);
      LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 60) * 1000);
      if (connectedAtResume) {
        await LegacyPauseWindowStore.recordPausedEndSeq(prefs, 'cv1-legacy', 103, currentlyMuted: true);
      }
      await SharedPreferencesUtil().setCaptureMuted(false);
      // The phone sees writeSeq 105 at reconnect. Sequences 103 and 104
      // were recorded after resume and must survive either way.
      final wals = await _runRingSync(
        records: [for (var i = 0; i < 5; i++) _buildRecord(_baseTime + 10 + i, tag: i + 1)],
        phoneNowSec: _baseTime + 4000,
        clockSkewSeconds: 3600,
      );
      expect(wals.map((wal) => wal.totalFrames), connectedAtResume ? [5, 10] : [25]);
      expect(wals.last.timerStart, _baseTime + (connectedAtResume ? 13 : 10));
    });
  }

  test('falls back to pausedWriteSeq when rtcValid == 0 while currently muted', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    await LegacyPauseWindowStore.recordPausedStartSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      102,
      currentlyMuted: true,
    );

    // seq 100, 101 kept; seq 102, 103 dropped.
    final records = [
      for (var i = 0; i < 4; i++) _buildRecord(0, tag: i + 1),
    ];
    final wals = await _runRingSync(records: records, startSeq: 100, rtcValid: 0, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 2 * 5);
  });

  for (final resumedFirst in [false, true]) {
    test('sound recorded during a pause stays dropped after a sign-out (resumed first: $resumedFirst)', () async {
      void at(int seconds) =>
          LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + seconds) * 1000);
      at(100);
      await SharedPreferencesUtil().setCaptureMuted(true);
      if (resumedFirst) {
        at(200);
        await SharedPreferencesUtil().setCaptureMuted(false);
      }
      at(250);
      await clearPreferencesForSignOut();
      at(260);
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().uid = 'owner';

      // One record from before the pause, four from during it.
      final records = [
        _buildRecord(_baseTime + 50, tag: 1),
        for (var i = 0; i < 4; i++) _buildRecord(_baseTime + 120 + i, tag: 2 + i),
      ];
      final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
      expect(wals.fold<int>(0, (sum, wal) => sum + wal.totalFrames), 5);
    });
  }

  test('F1: startup reconciliation closes orphaned open window when capturePolicy is unmuted', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      SharedPreferencesUtil.capturePolicyKey: '{"version":1,"revision":4,"muted":false}',
      LegacyPauseWindowStore.windowsPrefsKey: '[{"start":${_baseTime + 100}}]',
    });
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 200) * 1000);
    await SharedPreferencesUtil.init();

    // Closed at t+200: t+150 inside orphaned pause is dropped; t+250 after startup is kept.
    final records = [
      _buildRecord(_baseTime + 150, tag: 1),
      _buildRecord(_baseTime + 250, tag: 2),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 5);
  });

  test('F1: forRead ignores an orphaned open window when currentlyMuted is false', () async {
    await SharedPreferencesUtil.rawPreferences!.setString(
      LegacyPauseWindowStore.windowsPrefsKey,
      '[{"start":${_baseTime + 100}}]',
    );
    // capturePolicy is unmuted (muted == false) so an orphaned open window must not drop audio.
    final records = [
      _buildRecord(_baseTime + 250, tag: 1),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 5);
  });

  test('F2: drops paused records after resume when rtcValid == 0 (connected resume seals endSeq)', () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    await LegacyPauseWindowStore.recordPausedStartSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      102,
      currentlyMuted: true,
    );
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 200) * 1000);
    await LegacyPauseWindowStore.recordPausedEndSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      105,
      currentlyMuted: true,
    );
    await SharedPreferencesUtil().setCaptureMuted(false);

    // seq 100,101 kept (pre-pause); 102,103,104 dropped (paused); 105,106 kept (post-resume).
    final records = [
      for (var i = 0; i < 7; i++) _buildRecord(0, tag: i + 1),
    ];
    final wals = await _runRingSync(records: records, startSeq: 100, rtcValid: 0, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(2));
    expect(wals[0].totalFrames, 2 * 5);
    expect(wals[1].totalFrames, 2 * 5);
  });

  test('F2: drops paused records after disconnected resume when rtcValid == 0 and seals at reconnect writeSeq',
      () async {
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    await LegacyPauseWindowStore.recordPausedStartSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      102,
      currentlyMuted: true,
    );
    // User taps Resume while pendant is disconnected (no endSeq recorded yet).
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 200) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(false);

    // Reconnects with writeSeq=105 (records 100..104) and rtcValid==0:
    // 100,101 kept; 102,103,104 dropped and window sealed at endSeq=105.
    final firstPass = [
      for (var i = 0; i < 5; i++) _buildRecord(0, tag: i + 1),
    ];
    final wals1 = await _runRingSync(records: firstPass, startSeq: 100, rtcValid: 0, phoneNowSec: _baseTime + 300);
    expect(wals1, hasLength(1));
    expect(wals1.single.totalFrames, 2 * 5);

    // Subsequent post-reconnect records at seq 105,106 with rtcValid==0 must be kept.
    final secondPass = [
      for (var i = 0; i < 2; i++) _buildRecord(0, tag: 10 + i),
    ];
    final wals2 = await _runRingSync(records: secondPass, startSeq: 105, rtcValid: 0, phoneNowSec: _baseTime + 400);
    expect(wals2, hasLength(1));
    expect(wals2.single.totalFrames, 2 * 5);
  });

  test('F4: new pause episode refreshes startSeq instead of reusing prior episode anchor', () async {
    // Episode 1: paused at seq 100, resumed at seq 102.
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    await LegacyPauseWindowStore.recordPausedStartSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      100,
      currentlyMuted: true,
    );
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 150) * 1000);
    await LegacyPauseWindowStore.recordPausedEndSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      102,
      currentlyMuted: true,
    );
    await SharedPreferencesUtil().setCaptureMuted(false);

    // Episode 2: paused at seq 105 (device.setCaptureMuted runs right before prefs.setCaptureMuted).
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 200) * 1000);
    await LegacyPauseWindowStore.recordPausedStartSeq(
      SharedPreferencesUtil.rawPreferences,
      'cv1-legacy',
      105,
      currentlyMuted: false,
    );
    await SharedPreferencesUtil().setCaptureMuted(true);

    // seq 102,103,104 were recorded unmuted between episode 1 & 2 and must be kept;
    // seq 105,106 were recorded during episode 2 and must be dropped.
    final records = [
      for (var i = 0; i < 5; i++) _buildRecord(0, tag: i + 1),
    ];
    final wals = await _runRingSync(records: records, startSeq: 102, rtcValid: 0, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));
    expect(wals.single.totalFrames, 3 * 5);
  });

  test('F3: supportsCaptureMute retries once and falls back to persisted known-legacy status on error', () async {
    final device = BtDevice(id: 'cv1-f3', name: 'Omi', type: DeviceType.omi, rssi: -50);

    // First connection: features read fails once then returns legacy features (no captureMute bit).
    final t1 = _FeaturesTransport(deviceId: device.id, failCount: 1, features: 0);
    final conn1 = OmiDeviceConnection(device, t1);
    expect(await conn1.supportsCaptureMute(), isFalse);
    expect(t1.reads, 2);
    expect(LegacyPauseWindowStore.isKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, device.id), isTrue);

    // Reconnect: features read fails twice; falls back to persisted known-legacy=false instead of true.
    final t2 = _FeaturesTransport(deviceId: device.id, failCount: 5, features: 0);
    final conn2 = OmiDeviceConnection(device, t2);
    expect(await conn2.supportsCaptureMute(), isFalse);
    expect(t2.reads, 2);

    // After firmware upgrade to 3.0.23+: features bit is present and clears known-legacy status.
    final t3 = _FeaturesTransport(deviceId: device.id, failCount: 0, features: OmiFeatures.captureMute);
    final conn3 = OmiDeviceConnection(device, t3);
    expect(await conn3.supportsCaptureMute(), isTrue);
    expect(LegacyPauseWindowStore.isKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, device.id), isFalse);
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

  test('legacy_pause_ring_drop log includes self-explanatory reason and matched pause window bounds', () async {
    await DebugLogManager.setEnabled(true);
    await DebugLogManager.clear();
    addTearDown(() async {
      await DebugLogManager.clear();
      await DebugLogManager.setEnabled(false);
    });

    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 100) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(true);
    LegacyPauseWindowStore.clock = () => DateTime.fromMillisecondsSinceEpoch((_baseTime + 200) * 1000);
    await SharedPreferencesUtil().setCaptureMuted(false);

    final records = [
      _buildRecord(_baseTime + 90, tag: 1),
      _buildRecord(_baseTime + 120, tag: 2),
      _buildRecord(_baseTime + 150, tag: 3),
    ];
    final wals = await _runRingSync(records: records, phoneNowSec: _baseTime + 300);
    expect(wals, hasLength(1));

    var logs = '';
    for (var i = 0; i < 100; i++) {
      final file = await DebugLogManager.getLogFile();
      logs = file != null && await file.exists() ? await file.readAsString() : '';
      if (logs.contains('"type":"legacy_pause_ring_drop"')) break;
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(logs, contains('"type":"legacy_pause_ring_drop"'));
    expect(logs, contains('"reason":"user_paused_on_legacy_firmware_without_hardware_mute"'));
    expect(logs, contains('"dropped_records":2'));
    expect(logs, contains('"kept_records":1'));
    expect(logs, contains('"currently_muted":false'));
    expect(logs, contains('"pause_window_start_sec":${_baseTime + 100}'));
    expect(logs, contains('"pause_window_end_sec":${_baseTime + 200}'));
  });
}
