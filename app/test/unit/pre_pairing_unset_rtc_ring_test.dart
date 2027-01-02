import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/device_pairing_state.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/experiments/legacy_pause_ring_drop_gate.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _AuthStub implements AuthService {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _TestListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _TestLocalSync implements LocalWalSync {
  final added = <Wal>[];
  final persistedEmptyMarkers = <(int, int, int)>[];

  @override
  int sessionGeneration = 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    wal.ownerUid = SharedPreferencesUtil().uid;
    added.add(wal);
    await WalFileManager.saveWals([...await WalFileManager.loadIndexedWals(), wal]);
  }

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<int> _makeOpusRecord({required int rawTimestamp, int seed = 1}) {
  // 10 valid CELT-only 20ms mono frames (TOC 0xb8, size 20 -> 210 bytes + 230 zero bytes = 440 bytes).
  final audio = <int>[];
  for (var i = 0; i < 10; i++) {
    audio.add(20);
    audio.add(0xb8);
    audio.addAll(List<int>.filled(19, (seed + i) & 0xFF));
  }
  audio.addAll(List<int>.filled(440 - audio.length, 0));
  final ts = ByteData(4)..setUint32(0, rawTimestamp, Endian.big);
  return [RingProtocol.notifyData, ...ts.buffer.asUint8List(), ...audio];
}

List<int> _readBegin(int startSeq, int packetCount) {
  final bd = ByteData(13)
    ..setUint8(0, RingProtocol.notifyReadBegin)
    ..setUint64(1, startSeq, Endian.big)
    ..setUint32(9, packetCount, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> _done(int nextSeq, {int status = 0}) {
  final bd = ByteData(10)
    ..setUint8(0, RingProtocol.notifyDone)
    ..setUint8(1, status)
    ..setUint64(2, nextSeq, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> _v1InfoPayload({
  int readSeq = 0,
  int writeSeq = 0,
  int caps = 0x0F,
  int ringId = 0x1122334455667788,
}) {
  final bd = ByteData(41)
    ..setUint8(0, RingProtocol.notifyInfo)
    ..setUint64(1, readSeq, Endian.big)
    ..setUint64(9, writeSeq, Endian.big)
    ..setUint32(17, 1024, Endian.big)
    ..setUint64(21, 0, Endian.big)
    ..setUint16(29, 444, Endian.big)
    ..setUint8(31, caps)
    ..setUint8(32, RingProtocol.custodyContractVersion)
    ..setUint64(33, ringId, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> _statusPayload({int used = 0, int unread = 0, int free = 4096, required int rtcValid}) {
  final bd = ByteData(16)
    ..setUint32(0, used, Endian.little)
    ..setUint32(4, unread, Endian.little)
    ..setUint32(8, free, Endian.little)
    ..setUint32(12, rtcValid, Endian.little);
  return bd.buffer.asUint8List();
}

class _FakeConnectTransport extends DeviceTransport {
  _FakeConnectTransport({
    required this.infoPayload,
    required this.statusPayload,
    this.firmwareRevision = '3.0.24',
    this.initialSkewSeconds,
  });

  final List<int> infoPayload;
  List<int> statusPayload;
  final String firmwareRevision;
  final String serialNumber = 'A1B2C3D4E5F60708';

  final int? initialSkewSeconds;
  bool timeSynced = false;
  final writes = <String>[];
  final _notify = StreamController<List<int>>.broadcast();
  final _state = StreamController<DeviceTransportState>.broadcast();

  @override
  String get deviceId => 'conn-dev-1';

  @override
  Future<void> connect() async {
    _state.add(DeviceTransportState.connected);
    await Future<void>.delayed(Duration.zero);
  }

  @override
  Future<void> disconnect() async {
    _state.add(DeviceTransportState.disconnected);
  }

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => _notify.stream;

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (characteristicUuid == timeSyncReadCharacteristicUuid) {
      final skew = timeSynced ? 0 : initialSkewSeconds;
      if (skew == null) return [];
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      return (ByteData(4)..setUint32(0, now + skew, Endian.little)).buffer.asUint8List();
    }
    if (characteristicUuid == storageReadControlCharacteristicUuid) {
      return statusPayload;
    }
    if (characteristicUuid == firmwareRevisionCharacteristicUuid) {
      return firmwareRevision.codeUnits;
    }
    if (characteristicUuid == serialNumberCharacteristicUuid) {
      return serialNumber.codeUnits;
    }
    if (characteristicUuid == modelNumberCharacteristicUuid) {
      return 'Omi CV 1'.codeUnits;
    }
    if (characteristicUuid == hardwareRevisionCharacteristicUuid) {
      return 'CV1'.codeUnits;
    }
    if (characteristicUuid == manufacturerNameCharacteristicUuid) {
      return 'Based Hardware'.codeUnits;
    }
    return const [];
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    writes.add('$characteristicUuid:${data.isNotEmpty ? data[0] : -1}');
    if (characteristicUuid == timeSyncWriteCharacteristicUuid) {
      timeSynced = true;
      // Firmware immediately flips rtcValid=1 once time sync lands.
      statusPayload = _statusPayload(rtcValid: 1);
      return;
    }
    if (characteristicUuid == storageDataStreamCharacteristicUuid &&
        data.isNotEmpty &&
        data[0] == RingProtocol.cmdInfo) {
      _notify.add(infoPayload);
    }
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;

  @override
  Future<void> dispose() async {
    await _notify.close();
    await _state.close();
  }
}

class _PendantRingDevice implements DeviceConnection {
  _PendantRingDevice({
    required this.readSeq,
    required this.writeSeq,
    required this.recordTimestamp,
    this.firmware = '3.0.24',
    this.serialNumber = 'A1B2C3D4E5F60708',
    this.caps = 0x0F,
    this.rtcValidAtConnectValue = false,
    this.wasLocallyPairedBeforeConnectValue = false,
    this.rtcValidNow = true,
    this.ringId = 0x1122334455667788,
    this.dropOnReadCall,
    this.dropAfterRecords,
  });

  int readSeq;
  int writeSeq;
  final int Function(int seq) recordTimestamp;
  final String firmware;
  final String? serialNumber;
  final int caps;
  final bool? rtcValidAtConnectValue;
  final bool? wasLocallyPairedBeforeConnectValue;
  final bool rtcValidNow;
  final int ringId;
  int? dropOnReadCall;
  int? dropAfterRecords;

  int epoch = 1;
  final reads = <(int, int?)>[];
  final advances = <(int, int?)>[];
  int clearCalls = 0;

  void Function(List<int>)? _onBytes;
  StreamController<List<int>> _controller = StreamController<List<int>>.broadcast();

  @override
  BtDevice get device => BtDevice(
        id: 'AA:BB:CC:DD:EE:FF',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -40,
        firmwareRevision: firmware,
        serialNumber: serialNumber,
      );

  @override
  bool? get rtcValidAtConnect => rtcValidAtConnectValue;

  @override
  bool? get wasLocallyPairedBeforeConnect => wasLocallyPairedBeforeConnectValue;

  @override
  Future<BleAudioCodec> getAudioCodec() async => BleAudioCodec.opus;

  RingInfo get _info => RingInfo(
        readSeq: readSeq,
        writeSeq: writeSeq,
        capacityPackets: 4096,
        droppedPackets: 0,
        packetSize: 444,
        advertisedCaps: caps,
        contractVersion: caps == 0 ? 0 : 1,
        ringId: caps == 0 ? null : ringId,
        infoBytes: caps == 0 ? 31 : 41,
      );

  @override
  Future<RingInfo?> getRingInfo() async => _info;

  @override
  Future<RingStatus?> getRingStatus() async => RingStatus(
        usedBytes: (writeSeq - readSeq) * 444,
        unreadPackets: writeSeq - readSeq,
        freeBytes: 4096 * 444,
        rtcValid: rtcValidNow ? 1 : 0,
      );

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (canStart?.call() == false) return false;
    reads.add((startSeq, packetCount));
    final available = writeSeq - startSeq;
    final count = (packetCount == null || packetCount > available) ? available : packetCount;
    final shouldDropThisRead = dropOnReadCall == null || dropOnReadCall == reads.length;
    final dropAt = shouldDropThisRead ? dropAfterRecords : null;
    if (shouldDropThisRead) dropAfterRecords = null;
    scheduleMicrotask(() async {
      _onBytes?.call(_readBegin(startSeq, count));
      for (var i = 0; i < count; i++) {
        if (dropAt != null && i == dropAt) {
          epoch++;
          await _controller.close();
          _controller = StreamController<List<int>>.broadcast();
          return;
        }
        final seq = startSeq + i;
        _onBytes?.call(_makeOpusRecord(rawTimestamp: recordTimestamp(seq), seed: seq + 1));
        if (i % 25 == 24) await Future<void>.delayed(Duration.zero);
      }
      _onBytes?.call(_done(startSeq + count));
    });
    return true;
  }

  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(
    int newReadSeq, {
    required int expectedEpoch,
    required int? expectedRingId,
  }) async {
    if (expectedEpoch != epoch) return const RingCommandAck(status: RingProtocol.ackRingIdMismatch);
    advances.add((newReadSeq, expectedRingId));
    if (newReadSeq > readSeq) readSeq = newReadSeq;
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  Future<bool> performAdvanceRing(int newReadSeq) async {
    advances.add((newReadSeq, null));
    if (newReadSeq > readSeq) readSeq = newReadSeq;
    return true;
  }

  @override
  Future<bool> advanceRing(int newReadSeq) => performAdvanceRing(newReadSeq);

  @override
  Future<bool> clearRing() async {
    clearCalls++;
    readSeq = writeSeq;
    return true;
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    _onBytes = onStorageBytesReceived;
    return _controller.stream.listen((_) {});
  }

  @override
  int get ringCustodyEpoch => epoch;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => caps;

  @override
  RingInfo? get lastRingInfo => _info;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  final custodies = <PendantRingCustody>[];

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'test-user-1'});
    await SharedPreferencesUtil.init();
    tempDir = await Directory.systemTemp.createTemp('pre_pairing_ring_test_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall methodCall) async {
        if (methodCall.method == 'getApplicationDocumentsDirectory') return tempDir.path;
        return null;
      },
    );
    await WalFileManager.init();
    Env.clearApiBaseUrlOverrideForTesting();
  });

  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    for (final custody in custodies) {
      await custody.flush();
    }
    custodies.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  PendantRingCustody newCustody() {
    final custody = PendantRingCustody(
      walValidator: (ref) async {
        final path = await Wal.getFilePath(ref.fileName);
        if (path == null) return false;
        final f = File(path);
        return f.existsSync() && await f.length() == ref.bytes;
      },
    );
    custodies.add(custody);
    return custody;
  }

  Wal makeRingWal(_PendantRingDevice ring) => Wal(
        timerStart: 1000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        totalFrames: (ring.writeSeq - ring.readSeq) * 10,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: ring.device.id,
        storageTotalBytes: (ring.writeSeq - ring.readSeq) * 444,
      );

  group('OmiDeviceConnection.rtcValidAtConnect', () {
    for (final skew in <int?>[0, 3600, null]) {
      test('syncing time cannot hide the original backlog clock skew of $skew seconds', () async {
        final transport = _FakeConnectTransport(
          infoPayload: _v1InfoPayload(writeSeq: 5),
          statusPayload: _statusPayload(unread: 5, rtcValid: 1),
          initialSkewSeconds: skew,
        );
        final device =
            BtDevice(id: 'conn-dev-1', name: 'Omi', type: DeviceType.omi, rssi: -45, firmwareRevision: '3.0.24');
        final conn = OmiDeviceConnection(device, transport);
        LegacyPauseRingDropGate.readFlag = (_) => false;
        addTearDown(() => LegacyPauseRingDropGate.readFlag = null);
        final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
        final prefs = SharedPreferencesUtil.rawPreferences!;
        await prefs.setString(
            LegacyPauseWindowStore.windowsPrefsKey,
            jsonEncode([
              {'start': now - 120, 'end': now - 60}
            ]));
        await conn.connect();
        expect(transport.timeSynced, isTrue);
        // The raw clock now agrees even if it was an hour ahead at capture.
        expect(await LegacyPauseRingFilter.readDeviceUtcNow(conn), closeTo(now, 10));
        final filter = LegacyPauseRingFilter.forRead(
          legacyNoCaptureMute: true,
          deviceId: device.id,
          rtcValid: true,
          deviceUtcNow: await conn.readPauseClock(),
          phoneNow: now,
          currentlyMuted: false,
          prefs: prefs,
        )!;
        expect(filter.shouldDropRecord(seq: 0, rawTs: now - 90, recordTimePlausible: true), skew == 0);
        expect(filter.advanceProvenOverDropped(0), skew == 0 ? 1 : 0);
        await conn.disconnect();
        await PendantRingCustody.shared.flush();
        expect(await conn.readPauseClock(), isNull);
      });
    }

    test('captures rtcValid=0 before performSyncTime() sets RTC valid on device', () async {
      final transport = _FakeConnectTransport(
        infoPayload: _v1InfoPayload(readSeq: 0, writeSeq: 20),
        statusPayload: _statusPayload(unread: 20, rtcValid: 0),
      );
      final device = BtDevice(
        id: 'conn-dev-1',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -45,
        firmwareRevision: 'Unknown',
      );
      final conn = OmiDeviceConnection(device, transport);
      await conn.connect();
      await PendantRingCustody.shared.flush();

      expect(transport.timeSynced, isTrue);
      expect(conn.rtcValidAtConnect, isFalse);
      final currentStatus = await conn.getRingStatus();
      expect(currentStatus?.isRtcValid, isTrue);
      expect(conn.rtcValidAtConnect, isFalse);

      await conn.disconnect();
      await PendantRingCustody.shared.flush();
      expect(conn.rtcValidAtConnect, isNull);
    });

    test('captures rtcValid=1 when RTC is already valid at connect', () async {
      final transport = _FakeConnectTransport(
        infoPayload: _v1InfoPayload(readSeq: 0, writeSeq: 5),
        statusPayload: _statusPayload(unread: 5, rtcValid: 1),
      );
      final device = BtDevice(
        id: 'conn-dev-1',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -45,
        firmwareRevision: '3.0.24',
      );
      final conn = OmiDeviceConnection(device, transport);
      await conn.connect();
      await PendantRingCustody.shared.flush();

      expect(conn.rtcValidAtConnect, isTrue);
      await conn.disconnect();
      await PendantRingCustody.shared.flush();
    });

    test('leaves rtcValidAtConnect null when legacy firmware returns short/empty status', () async {
      final transport = _FakeConnectTransport(
        infoPayload: _v1InfoPayload(readSeq: 0, writeSeq: 5, caps: 0, ringId: 0).sublist(0, 31),
        statusPayload: const [1, 2, 3], // < 16 bytes
        firmwareRevision: '3.0.21',
      );
      final device = BtDevice(
        id: 'conn-dev-1',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -45,
        firmwareRevision: '3.0.21',
      );
      final conn = OmiDeviceConnection(device, transport);
      await conn.connect();
      await PendantRingCustody.shared.flush();

      expect(conn.rtcValidAtConnect, isNull);
      await conn.disconnect();
      await PendantRingCustody.shared.flush();
    });

    test('captures wasLocallyPairedBeforeConnect from pre-existing pairedDeviceIds before connect', () async {
      // Fresh pairing: pairedDeviceIds is empty
      final freshTransport = _FakeConnectTransport(
        infoPayload: _v1InfoPayload(readSeq: 0, writeSeq: 0),
        statusPayload: _statusPayload(unread: 0, rtcValid: 0),
      );
      final freshConn = OmiDeviceConnection(
        BtDevice(id: 'conn-dev-1', name: 'Omi', type: DeviceType.omi, rssi: -45, firmwareRevision: '3.0.24'),
        freshTransport,
      );
      await freshConn.connect();
      await PendantRingCustody.shared.flush();
      expect(freshConn.wasLocallyPairedBeforeConnect, isFalse);
      await freshConn.disconnect();
      await PendantRingCustody.shared.flush();

      // Upgrading user: pairedDeviceIds already contains this device id
      await SharedPreferencesUtil().saveStringList('pairedDeviceIds:test-user-1', ['conn-dev-1']);
      final existingTransport = _FakeConnectTransport(
        infoPayload: _v1InfoPayload(readSeq: 0, writeSeq: 0),
        statusPayload: _statusPayload(unread: 0, rtcValid: 0),
      );
      final existingConn = OmiDeviceConnection(
        BtDevice(id: 'conn-dev-1', name: 'Omi', type: DeviceType.omi, rssi: -45, firmwareRevision: '3.0.24'),
        existingTransport,
      );
      await existingConn.connect();
      await PendantRingCustody.shared.flush();
      expect(existingConn.wasLocallyPairedBeforeConnect, isTrue);
      await existingConn.disconnect();
      await PendantRingCustody.shared.flush();
    });
  });

  group('pairing-state HTTP helper and session cache', () {
    test('sends POST v1/users/devices/pairing-state with Bearer header and fails safe on 404/500/timeout', () async {
      Env.overrideApiBaseUrl('https://api.example.test/');
      final requests = <ApiRequest>[];
      final fallbacks = <ApiFallbackEvent>[];
      var nextStatus = 200;
      var nextBody = jsonEncode({
        'previously_paired': false,
        'first_paired_at': null,
        'first_device_paired_at': null,
        'account_created_at': '2026-12-01T00:00:00Z',
      });
      Object? nextError;

      final seams = ApiExecutionSeams(
        auth: _AuthStub(),
        headers: (req) async => {'Authorization': 'Bearer test-jwt', ...req.headers},
        transport: (req) async {
          requests.add(req);
          if (nextError != null) throw nextError;
          return http.Response(nextBody, nextStatus);
        },
      );

      final res = await checkOrMarkDevicePairingState(
        deviceKey: 'aa:bb:cc-dd',
        firmwareVersion: '3.0.24',
        markPaired: false,
        execution: seams,
        fallback: fallbacks.add,
      );
      expect(res, isNotNull);
      expect(res!.previouslyPaired, isFalse);
      expect(res.accountCreatedAt, '2026-12-01T00:00:00Z');
      expect(res.isFirstTimeBuyer, isNull);
      expect(res.firstPairingSeenAt, isNull);
      expect(requests.single.url, 'https://api.example.test/v1/users/devices/pairing-state');
      expect(requests.single.method, 'POST');
      expect(requests.single.headers['Authorization'], 'Bearer test-jwt');
      expect(jsonDecode(requests.single.body), {
        'device_key': 'AABBCCDD',
        'firmware_version': '3.0.24',
        'mark_paired': false,
      });

      for (final status in [404, 500]) {
        nextStatus = status;
        final errRes = await checkOrMarkDevicePairingState(
          deviceKey: 'A1B2C3D4E5F60708',
          markPaired: false,
          execution: seams,
          fallback: fallbacks.add,
        );
        expect(errRes, isNull);
      }

      nextError = TimeoutException('timed out');
      final timeoutRes = await checkOrMarkDevicePairingState(
        deviceKey: 'A1B2C3D4E5F60708',
        markPaired: false,
        execution: seams,
        fallback: fallbacks.add,
      );
      expect(timeoutRes, isNull);
      expect(fallbacks.length, 3);
    });

    test('DevicePairingStateTracker caches previously_paired==true per (uid, deviceKey) only', () async {
      var uid = 'account-1';
      var calls = 0;
      var serverPreviouslyPaired = false;
      final tracker = DevicePairingStateTracker(
        currentUid: () => uid,
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls++;
          return DevicePairingState(previouslyPaired: markPaired ? true : serverPreviouslyPaired);
        },
      );

      // false must NOT be cached
      final first = await tracker.getOrMark(deviceKey: 'A1B2C3D4E5F60708', markPaired: false);
      expect(first?.previouslyPaired, isFalse);
      final second = await tracker.getOrMark(deviceKey: 'A1B2C3D4E5F60708', markPaired: false);
      expect(second?.previouslyPaired, isFalse);
      expect(calls, 2);

      // true MUST be cached per (uid, deviceKey)
      serverPreviouslyPaired = true;
      await tracker.getOrMark(deviceKey: 'A1B2C3D4E5F60708', markPaired: false);
      await tracker.getOrMark(deviceKey: 'A1B2C3D4E5F60708', markPaired: false);
      expect(calls, 3);

      // Different uid or different deviceKey must query server again
      uid = 'account-2';
      await tracker.getOrMark(deviceKey: 'A1B2C3D4E5F60708', markPaired: false);
      expect(calls, 4);
      await tracker.getOrMark(deviceKey: '0011223344556677', markPaired: false);
      expect(calls, 5);
    });

    test('DevicePairingState.fromJson parses is_first_time_buyer and first_pairing_seen_at backward-compatibly', () {
      final full = DevicePairingState.fromJson({
        'previously_paired': false,
        'first_paired_at': null,
        'first_device_paired_at': null,
        'account_created_at': '2026-12-10T00:00:00Z',
        'is_first_time_buyer': true,
        'first_pairing_seen_at': '2026-12-18T12:00:00Z',
      });
      expect(full.previouslyPaired, isFalse);
      expect(full.accountCreatedAt, '2026-12-10T00:00:00Z');
      expect(full.isFirstTimeBuyer, isTrue);
      expect(full.firstPairingSeenAt, '2026-12-18T12:00:00Z');

      final existingUser = DevicePairingState.fromJson({
        'previously_paired': false,
        'is_first_time_buyer': false,
        'first_pairing_seen_at': null,
      });
      expect(existingUser.isFirstTimeBuyer, isFalse);
      expect(existingUser.firstPairingSeenAt, isNull);

      final legacy = DevicePairingState.fromJson({
        'previously_paired': true,
        'first_paired_at': '2026-11-01T00:00:00Z',
      });
      expect(legacy.previouslyPaired, isTrue);
      expect(legacy.isFirstTimeBuyer, isNull);
      expect(legacy.firstPairingSeenAt, isNull);
    });
  });

  group('RingStorageSyncImpl pre-pairing unset-RTC protection', () {
    test(
        'Scenario 1: brand-new 3.0.24 full of 0x80000000 records skips all WALs, reclaims via ADVANCE_ID, then marks paired',
        () async {
      const fixedNowMs = 1796100060000;
      const recentCreatedIso = '2026-11-30T23:00:00Z';
      final calls = <({String deviceKey, bool markPaired, int readSeqAtCall})>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 12,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (100 + seq),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add((deviceKey: deviceKey, markPaired: markPaired, readSeqAtCall: ring.readSeq));
          return DevicePairingState(
            previouslyPaired: markPaired,
            accountCreatedAt: DateTime.fromMillisecondsSinceEpoch(fixedNowMs, isUtc: true)
                .subtract(const Duration(hours: 1))
                .toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(fixedNowMs),
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testWindowRecords = 5
        ..testLiveMarkSettle = Duration.zero;
      expect(recentCreatedIso, isNotEmpty);
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(local.added, isEmpty);
      expect(ring.clearCalls, 0);
      expect(ring.readSeq, 12);
      expect(ring.advances.any((a) => a.$1 == 12 && a.$2 == ring.ringId), isTrue);
      expect(wal.status, WalStatus.synced);
      expect(calls.length, 2);
      expect(calls[0].markPaired, isFalse);
      expect(calls[0].deviceKey, 'A1B2C3D4E5F60708');
      expect(calls[1].markPaired, isTrue);
      // Crash-safety: mark_paired=true MUST happen AFTER ADVANCE_ID reclaimed the ring.
      expect(calls[1].readSeqAtCall, 12);
    });

    test('Scenario 1b: mid-pass BLE drop never calls mark_paired: true prematurely', () async {
      const fixedNowMs = 1796100060000;
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 12,
        rtcValidAtConnectValue: false,
        dropOnReadCall: 2,
        dropAfterRecords: 3,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (100 + seq),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            accountCreatedAt: DateTime.fromMillisecondsSinceEpoch(fixedNowMs, isUtc: true)
                .subtract(const Duration(hours: 1))
                .toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(fixedNowMs),
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testWindowRecords = 5
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(local.added, isEmpty);
      expect(ring.readSeq, 5); // Window 1 reclaimed, window 2 dropped
      expect(wal.status, WalStatus.miss);
      expect(calls, [false]); // mark_paired: true NOT called!

      // Next connect finishes remaining pre-pairing records and then marks paired.
      await sync.syncAll();
      expect(local.added, isEmpty);
      expect(ring.readSeq, 12);
      expect(wal.status, WalStatus.synced);
      expect(calls, [false, false, true]);
    });

    test('Scenario 1c: empty ring on brand-new 3.0.24 calls mark_paired: true right away', () async {
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 0,
        rtcValidAtConnectValue: false,
        recordTimestamp: (_) => 0,
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(previouslyPaired: markPaired);
        },
      );
      final local = _TestLocalSync();
      final sync = RingStorageSyncImpl(_TestListener(), pairingState: tracker)
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);

      await sync.refreshWalsFromDevice();

      expect(calls, [false, true]);
    });

    test(
        'Scenario 2: leading 0x80000000 factory records followed by valid-UTC user audio skips ONLY prefix and preserves all valid-UTC audio',
        () async {
      final calls = <bool>[];
      const validTsBase = 1796100000;
      final now = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final ring = _PendantRingDevice(
        readSeq: 100,
        writeSeq: 112,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) =>
            seq < 105 ? (RingProtocol.recordTimestampUptimeFlag | (seq - 100 + 1)) : (validTsBase + (seq - 105) * 10),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            accountCreatedAt: now.subtract(const Duration(hours: 2)).toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000),
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testWindowRecords = 120
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      // Pre-pairing records [100, 105) skipped and reclaimed first; [105, 112) preserved 100% (7 * 10 = 70 frames).
      expect(ring.clearCalls, 0);
      expect(ring.advances.any((a) => a.$1 == 105 && a.$2 == ring.ringId), isTrue);
      expect(ring.advances.any((a) => a.$1 == 112 && a.$2 == ring.ringId), isTrue);
      expect(ring.readSeq, 112);
      expect(local.added, isNotEmpty);
      final totalFrames = local.added.fold<int>(0, (sum, w) => sum + w.totalFrames);
      expect(totalFrames, 70);
      expect(local.added.first.downloadSeqStart, 105);
      expect(local.added.last.downloadSeqEnd, 112);
      expect(local.added.first.timerStart, validTsBase);
      expect(calls, [false, true]);
    });

    test('Scenario 2b: lazy record-level 0x80000000 detection works even when rtcValidAtConnect is true', () async {
      final calls = <bool>[];
      const validTsBase = 1796100000;
      final now = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        rtcValidAtConnectValue: true,
        recordTimestamp: (seq) =>
            seq < 3 ? (RingProtocol.recordTimestampUptimeFlag | (seq + 1)) : (validTsBase + seq * 10),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            accountCreatedAt: now.subtract(const Duration(hours: 2)).toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000),
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(ring.readSeq, 6);
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 30);
      expect(local.added.first.downloadSeqStart, 3);
      expect(calls, [false, true]);
    });

    test('Scenario 3: reinstalled app / second phone (previously_paired==true) keeps ALL dead-battery 0x80000000 WALs',
        () async {
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 50,
        writeSeq: 58,
        rtcValidAtConnectValue: false,
        rtcValidNow: false,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq - 50 + 5),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return const DevicePairingState(previouslyPaired: true, firstPairedAt: '2026-11-01T00:00:00Z');
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(1796100000000),
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 80);
      expect(ring.readSeq, 58);
      expect(calls, [false]); // Cached true; never calls mark_paired: true.

      // Reconnect in the same session hits in-memory cache without spamming server.
      ring.writeSeq = 62;
      final wal2 = makeRingWal(ring);
      sync.testWals = [wal2];
      await sync.syncAll();
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 120);
      expect(calls, [false]);
    });

    test('Scenario 4: server unreachable / 404 / 500 fails safe — preserves all records and custody untouched',
        () async {
      Env.overrideApiBaseUrl('https://api.example.test/');
      final failures = <Object>[404, 500, TimeoutException('offline')];
      for (var idx = 0; idx < failures.length; idx++) {
        final failure = failures[idx];
        final ring = _PendantRingDevice(
          readSeq: 0,
          writeSeq: 6,
          ringId: 0x1122334455667788 + idx,
          rtcValidAtConnectValue: false,
          rtcValidNow: false,
          recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq + 1),
        );
        final seams = ApiExecutionSeams(
          auth: _AuthStub(),
          headers: (req) async => {'Authorization': 'Bearer test-jwt', ...req.headers},
          transport: (req) async {
            if (failure is int) return http.Response('error', failure);
            throw failure;
          },
        );
        final tracker = DevicePairingStateTracker(
          fetcher: ({required deviceKey, firmwareVersion, required markPaired}) => checkOrMarkDevicePairingState(
            deviceKey: deviceKey,
            firmwareVersion: firmwareVersion,
            markPaired: markPaired,
            execution: seams,
            fallback: (_) {},
          ),
        );
        final local = _TestLocalSync();
        final wal = makeRingWal(ring);
        final sync = RingStorageSyncImpl(
          _TestListener(),
          pairingState: tracker,
          clock: () => DateTime.fromMillisecondsSinceEpoch(1796100000000),
        )
          ..testConnection = ring
          ..testCustody = newCustody()
          ..testLiveMarkSettle = Duration.zero;
        sync.setLocalSync(local);
        sync.setDevice(ring.device);
        sync.testWals = [wal];

        await sync.syncAll();

        expect(ring.clearCalls, 0);
        expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
        expect(ring.readSeq, 6);
      }
    });

    // CV1 sends 0, never the uptime flag, for audio it recorded before a phone set
    // its clock and cannot date. Even where the pre-pairing skip applies, it is kept.
    for (final factory in [0, 4]) {
      test('timestamp 0 records are downloaded on a brand-new account behind $factory factory records', () async {
        const nowSeconds = 1796100060;
        final ring = _PendantRingDevice(
          readSeq: 0,
          writeSeq: factory + 6,
          rtcValidAtConnectValue: false,
          recordTimestamp: (seq) => seq < factory ? RingProtocol.recordTimestampUptimeFlag | (seq + 1) : 0,
        );
        final local = _TestLocalSync();
        final sync = RingStorageSyncImpl(
          _TestListener(),
          pairingState: DevicePairingStateTracker(
            fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async =>
                DevicePairingState(previouslyPaired: markPaired, isFirstTimeBuyer: true),
          ),
          clock: () => DateTime.fromMillisecondsSinceEpoch(nowSeconds * 1000),
        )
          ..testConnection = ring
          ..testCustody = newCustody()
          ..testLiveMarkSettle = Duration.zero;
        sync.setLocalSync(local);
        sync.setDevice(ring.device);
        sync.testWals = [makeRingWal(ring)];

        await sync.syncAll();

        expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
        expect(local.persistedEmptyMarkers, isEmpty);
        expect(ring.readSeq, factory + 6);
        expect(ring.clearCalls, 0);
      });
    }

    test('Scenario 5: legacy 3.0.21 (rawTs==0 without 0x80000000) and valid-RTC records are unaffected', () async {
      var pairingRequests = 0;
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          pairingRequests++;
          return const DevicePairingState(previouslyPaired: false);
        },
      );

      // 5a: Legacy 3.0.21 with rawTs == 0 and caps == 0 (no ringId)
      final legacyRing = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 4,
        firmware: '3.0.21',
        caps: 0,
        rtcValidAtConnectValue: false,
        rtcValidNow: false,
        recordTimestamp: (_) => 0,
      );
      final localLegacy = _TestLocalSync();
      final legacyWal = makeRingWal(legacyRing);
      final legacySync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(1796100000000),
      )
        ..testConnection = legacyRing
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      legacySync.setLocalSync(localLegacy);
      legacySync.setDevice(legacyRing.device);
      legacySync.testWals = [legacyWal];

      await legacySync.syncAll();
      expect(pairingRequests, 0);
      expect(localLegacy.added.fold<int>(0, (s, w) => s + w.totalFrames), 40);
      expect(legacyRing.readSeq, 4);

      // 5b: Custody 3.0.24 with valid-UTC records only (rtcValidAtConnect == false, previously_paired == false)
      // Preserves all valid-UTC records and calls mark_paired: true right away.
      const validTsBase = 1796100000;
      final calls = <bool>[];
      final validUtcTracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(previouslyPaired: markPaired);
        },
      );
      final validRing = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 4,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) => validTsBase + seq * 10,
      );
      final localValid = _TestLocalSync();
      final validWal = makeRingWal(validRing);
      final validSync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: validUtcTracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000),
      )
        ..testConnection = validRing
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      validSync.setLocalSync(localValid);
      validSync.setDevice(validRing.device);
      validSync.testWals = [validWal];

      await validSync.syncAll();
      expect(localValid.added.fold<int>(0, (s, w) => s + w.totalFrames), 40);
      expect(validRing.readSeq, 4);
      expect(calls, [false, true]);
    });

    test(
        'Guard 1: legacy server (isFirstTimeBuyer==null) with previously_paired==false, first_device_paired_at==null, and >24h (or null) account_created_at preserves all records and marks paired promptly',
        () async {
      const nowMs = 1796100060000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(nowMs, isUtc: true);
      final cases = <String?>[
        nowUtc.subtract(const Duration(hours: 25)).toIso8601String(),
        null,
      ];
      for (var idx = 0; idx < cases.length; idx++) {
        final createdAt = cases[idx];
        final calls = <bool>[];
        final ring = _PendantRingDevice(
          readSeq: 0,
          writeSeq: 6,
          ringId: 0x2233445566778800 + idx,
          rtcValidAtConnectValue: false,
          rtcValidNow: false,
          recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq + 1),
        );
        final tracker = DevicePairingStateTracker(
          fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
            calls.add(markPaired);
            return DevicePairingState(
              previouslyPaired: markPaired,
              firstDevicePairedAt: null,
              accountCreatedAt: createdAt,
            );
          },
        );
        final local = _TestLocalSync();
        final wal = makeRingWal(ring);
        final sync = RingStorageSyncImpl(
          _TestListener(),
          pairingState: tracker,
          clock: () => nowUtc,
        )
          ..testConnection = ring
          ..testCustody = newCustody()
          ..testLiveMarkSettle = Duration.zero;
        sync.setLocalSync(local);
        sync.setDevice(ring.device);
        sync.testWals = [wal];

        await sync.syncAll();

        expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
        expect(ring.readSeq, 6);
        expect(ring.advances.any((a) => a.$1 == 6), isTrue);
        // pairingState was received from server, so mark_paired: true is called promptly after pass completion.
        expect(calls, [false, true]);
      }
    });

    test(
        'Guard 2: previously_paired==false with first_device_paired_at!=null (replacement pendant on existing account) skips & ADVANCE_IDs leading 0x80000000 prefix and marks paired',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 8,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) =>
            seq < 4 ? (RingProtocol.recordTimestampUptimeFlag | (seq + 1)) : (validTsBase + (seq - 4) * 10),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            firstDevicePairedAt: '2026-10-01T00:00:00Z',
            accountCreatedAt: '2025-01-01T00:00:00Z',
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(ring.advances.any((a) => a.$1 == 4 && a.$2 == ring.ringId), isTrue);
      expect(ring.readSeq, 8);
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 40);
      expect(local.added.first.downloadSeqStart, 4);
      expect(calls, [false, true]);
    });

    test(
        'Guard 3: wasLocallyPairedBeforeConnect==true with previously_paired==false preserves all 0x80000000 records and marks paired promptly when pairingState is known',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        rtcValidAtConnectValue: false,
        wasLocallyPairedBeforeConnectValue: true,
        rtcValidNow: false,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq + 1),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            firstDevicePairedAt: '2026-10-01T00:00:00Z',
            accountCreatedAt: nowUtc.subtract(const Duration(hours: 1)).toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      // Zero skip: all 60 frames preserved, and mark_paired: true is sent promptly because pairingState != null.
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
      expect(ring.readSeq, 6);
      expect(calls, [false, true]);

      // Subsequent clean valid-UTC pass uses cached previously_paired==true without extra HTTP calls.
      final cleanRing = _PendantRingDevice(
        readSeq: 6,
        writeSeq: 10,
        rtcValidAtConnectValue: true,
        wasLocallyPairedBeforeConnectValue: true,
        recordTimestamp: (seq) => validTsBase + seq * 10,
      );
      sync.testConnection = cleanRing;
      sync.testWals = [makeRingWal(cleanRing)];
      await sync.syncAll();
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 100);
      expect(cleanRing.readSeq, 10);
      expect(calls, [false, true]);
    });

    test('Guard 4: missing serialNumber (ephemeral UUID fallback only) fails safe without skipping or marking paired',
        () async {
      var calls = 0;
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        serialNumber: null,
        rtcValidAtConnectValue: false,
        rtcValidNow: false,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq + 1),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls++;
          return const DevicePairingState(
            previouslyPaired: false,
            firstDevicePairedAt: '2026-10-01T00:00:00Z',
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => DateTime.fromMillisecondsSinceEpoch(1796100060000),
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(calls, 0);
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
      expect(ring.readSeq, 6);
    });

    test(
        'Guard 5: mixed 0x80000000 prefix -> valid UTC -> trailing 0x80000000 skips ONLY leading prefix and preserves valid UTC + trailing 0x80000000',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 100,
        writeSeq: 112,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) {
          if (seq < 104) return RingProtocol.recordTimestampUptimeFlag | (seq - 100 + 1);
          if (seq < 108) return validTsBase + (seq - 104) * 10;
          return RingProtocol.recordTimestampUptimeFlag | (seq - 108 + 50);
        },
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            accountCreatedAt: nowUtc.subtract(const Duration(hours: 1)).toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      // Only [100, 104) skipped; [104, 108) valid-UTC and [108, 112) trailing 0x80000000 preserved (80 frames).
      expect(ring.advances.any((a) => a.$1 == 104 && a.$2 == ring.ringId), isTrue);
      expect(ring.advances.any((a) => a.$1 == 112 && a.$2 == ring.ringId), isTrue);
      expect(ring.readSeq, 112);
      expect(local.added.length, 2);
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 80);
      expect(local.added[0].downloadSeqStart, 104);
      expect(local.added[0].downloadSeqEnd, 108);
      expect(local.added[1].downloadSeqStart, 108);
      expect(local.added[1].downloadSeqEnd, 112);
      expect(calls, [false, true]);
    });

    test('Guard 6: normal valid-UTC pass and <10s ring discovery mark device paired once per session', () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return const DevicePairingState(previouslyPaired: true);
        },
      );

      // 6a: Normal valid-UTC pass with rtcValidAtConnect == true marks paired once and caches across reconnects.
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 4,
        rtcValidAtConnectValue: true,
        recordTimestamp: (seq) => validTsBase + seq * 10,
      );
      final local = _TestLocalSync();
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [makeRingWal(ring)];

      await sync.syncAll();
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 40);
      expect(calls, [true]);

      // Second pass in same session uses cache (0 additional HTTP calls).
      ring.writeSeq = 8;
      sync.testWals = [makeRingWal(ring)];
      await sync.syncAll();
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 80);
      expect(calls, [true]);

      // 6b: <10s ring in refreshWalsFromDevice() with rtcValidAtConnect == true marks paired for new session.
      tracker.clearCache();
      final smallCalls = <bool>[];
      final smallTracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          smallCalls.add(markPaired);
          return DevicePairingState(previouslyPaired: markPaired);
        },
      );
      final smallRing = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 5, // ~2.5s (<10s)
        rtcValidAtConnectValue: true,
        recordTimestamp: (seq) => validTsBase + seq * 10,
      );
      final smallSync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: smallTracker,
        clock: () => nowUtc,
      )
        ..testConnection = smallRing
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      smallSync.setLocalSync(_TestLocalSync());
      smallSync.setDevice(smallRing.device);

      await smallSync.refreshWalsFromDevice();
      expect(smallCalls, [false, true]);
    });

    test(
        'Guard 7: pre-order first-time buyer (8-day-old account, isFirstTimeBuyer==true) skips leading 0x80000000 prefix, preserves real-RTC records, and marks paired promptly',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 8,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) =>
            seq < 4 ? (RingProtocol.recordTimestampUptimeFlag | (seq + 1)) : (validTsBase + (seq - 4) * 10),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            firstDevicePairedAt: null,
            accountCreatedAt: nowUtc.subtract(const Duration(days: 8)).toIso8601String(),
            isFirstTimeBuyer: true,
            firstPairingSeenAt: nowUtc.toIso8601String(),
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(ring.advances.any((a) => a.$1 == 4 && a.$2 == ring.ringId), isTrue);
      expect(ring.readSeq, 8);
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 40);
      expect(local.added.first.downloadSeqStart, 4);
      expect(local.added.first.downloadSeqEnd, 8);
      expect(local.added.first.timerStart, validTsBase);
      expect(calls, [false, true]);
    });

    test(
        'Guard 8: existing pre-Dec-16 user (60-day-old account, isFirstTimeBuyer==false) preserves leading 0x80000000 uptime records and calls mark_paired: true without deferring',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        rtcValidAtConnectValue: false,
        rtcValidNow: false,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq + 1),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            firstDevicePairedAt: null,
            accountCreatedAt: nowUtc.subtract(const Duration(days: 60)).toIso8601String(),
            isFirstTimeBuyer: false,
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
      expect(ring.readSeq, 6);
      expect(calls, [false, true]);
    });

    test('Guard 9: legacy server compatibility (isFirstTimeBuyer==null) preserves 24h account_created_at fallback',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);

      // <= 24h skips leading 0x80000000 records and marks paired
      final recentCalls = <bool>[];
      final recentRing = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        ringId: 0x3344556677889901,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) =>
            seq < 3 ? (RingProtocol.recordTimestampUptimeFlag | (seq + 1)) : (validTsBase + (seq - 3) * 10),
      );
      final recentTracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          recentCalls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            firstDevicePairedAt: null,
            accountCreatedAt: nowUtc.subtract(const Duration(hours: 23)).toIso8601String(),
            isFirstTimeBuyer: null,
          );
        },
      );
      final recentLocal = _TestLocalSync();
      final recentSync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: recentTracker,
        clock: () => nowUtc,
      )
        ..testConnection = recentRing
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      recentSync.setLocalSync(recentLocal);
      recentSync.setDevice(recentRing.device);
      recentSync.testWals = [makeRingWal(recentRing)];
      await recentSync.syncAll();

      expect(recentLocal.added.fold<int>(0, (s, w) => s + w.totalFrames), 30);
      expect(recentLocal.added.first.downloadSeqStart, 3);
      expect(recentCalls, [false, true]);

      // > 24h does NOT skip leading 0x80000000 records and marks paired promptly
      final olderCalls = <bool>[];
      final olderRing = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        ringId: 0x3344556677889902,
        rtcValidAtConnectValue: false,
        recordTimestamp: (seq) =>
            seq < 3 ? (RingProtocol.recordTimestampUptimeFlag | (seq + 1)) : (validTsBase + (seq - 3) * 10),
      );
      final olderTracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          olderCalls.add(markPaired);
          return DevicePairingState(
            previouslyPaired: markPaired,
            firstDevicePairedAt: null,
            accountCreatedAt: nowUtc.subtract(const Duration(hours: 25)).toIso8601String(),
            isFirstTimeBuyer: null,
          );
        },
      );
      final olderLocal = _TestLocalSync();
      final olderSync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: olderTracker,
        clock: () => nowUtc,
      )
        ..testConnection = olderRing
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      olderSync.setLocalSync(olderLocal);
      olderSync.setDevice(olderRing.device);
      olderSync.testWals = [makeRingWal(olderRing)];
      await olderSync.syncAll();

      expect(olderLocal.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
      expect(olderCalls, [false, true]);
    });

    test(
        'Guard 10: offline pairing check (pairingState==null) with non-skipped uptime records still defers mark_paired: true',
        () async {
      const validTsBase = 1796100000;
      final nowUtc = DateTime.fromMillisecondsSinceEpoch(validTsBase * 1000 + 60000, isUtc: true);
      final calls = <bool>[];
      var serverOnline = false;
      final ring = _PendantRingDevice(
        readSeq: 0,
        writeSeq: 6,
        rtcValidAtConnectValue: false,
        rtcValidNow: false,
        recordTimestamp: (seq) => RingProtocol.recordTimestampUptimeFlag | (seq + 1),
      );
      final tracker = DevicePairingStateTracker(
        fetcher: ({required deviceKey, firmwareVersion, required markPaired}) async {
          calls.add(markPaired);
          if (!serverOnline) {
            // Simulate transient offline outage during initial pairing-state check,
            // with connectivity restored before the end of the pass.
            serverOnline = true;
            return null;
          }
          return DevicePairingState(
            previouslyPaired: markPaired,
            accountCreatedAt: nowUtc.subtract(const Duration(days: 8)).toIso8601String(),
            isFirstTimeBuyer: true,
          );
        },
      );
      final local = _TestLocalSync();
      final wal = makeRingWal(ring);
      final sync = RingStorageSyncImpl(
        _TestListener(),
        pairingState: tracker,
        clock: () => nowUtc,
      )
        ..testConnection = ring
        ..testCustody = newCustody()
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(ring.device);
      sync.testWals = [wal];

      await sync.syncAll();

      // Offline pairing check saw non-skipped 0x80000000 records -> preserved all 60 frames and deferred mark_paired.
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 60);
      expect(ring.readSeq, 6);
      expect(calls, [false]);

      // On the next online pass with no unverified uptime records, mark_paired: true proceeds safely.
      final cleanRing = _PendantRingDevice(
        readSeq: 6,
        writeSeq: 10,
        rtcValidAtConnectValue: true,
        recordTimestamp: (seq) => validTsBase + seq * 10,
      );
      sync.testConnection = cleanRing;
      sync.testWals = [makeRingWal(cleanRing)];
      await sync.syncAll();
      expect(local.added.fold<int>(0, (s, w) => s + w.totalFrames), 100);
      expect(calls, [false, true]);
    });
  });
}
