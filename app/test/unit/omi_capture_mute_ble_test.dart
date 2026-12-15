import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';

class _MuteTransport extends DeviceTransport {
  _MuteTransport({this.features = OmiFeatures.captureMute, this.muteValue = const [1], this.hasTaps = false});

  final int features;
  final bool hasTaps;
  int streamRequests = 0;
  List<int> muteValue;
  Object? writeError;
  Object? featureReadError;
  bool acceptWrite = true;
  bool malformedFeatures = false;
  int featureReadFailures = 0;
  int featureReads = 0;
  final List<(String, String, List<int>)> writes = [];

  @override
  String get deviceId => 'omi-mute';

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) {
    streamRequests++;
    return const Stream.empty();
  }

  @override
  bool hasCharacteristic(String serviceUuid, String characteristicUuid) =>
      hasTaps && serviceUuid == buttonServiceUuid && characteristicUuid == buttonTapsCharacteristicUuid;

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (characteristicUuid == OmiDeviceConnection.featuresCharacteristicUuid) {
      featureReads++;
      if (featureReadFailures > 0) {
        featureReadFailures--;
        return [];
      }
      if (featureReadError != null) throw featureReadError!;
      if (malformedFeatures) return [];
      return [
        features & 0xff,
        (features >> 8) & 0xff,
        (features >> 16) & 0xff,
        (features >> 24) & 0xff,
      ];
    }
    if (characteristicUuid == OmiDeviceConnection.settingsMuteCharacteristicUuid) {
      return muteValue;
    }
    return [];
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (writeError != null) throw writeError!;
    writes.add((serviceUuid, characteristicUuid, List<int>.from(data)));
    if (acceptWrite) muteValue = List<int>.from(data);
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();

  @override
  Future<void> dispose() async {}
}

/// Answers CMD_RING_INFO with a 31-byte (3.0.20/3.0.21) or 41-byte INFO.
class _InfoTransport extends _MuteTransport {
  _InfoTransport({super.features});

  int infoBytes = 31;
  final _notify = StreamController<List<int>>.broadcast();

  List<int> get _info {
    final bd = ByteData(infoBytes)
      ..setUint8(0, RingProtocol.notifyInfo)
      ..setUint64(9, 100, Endian.big)
      ..setUint32(17, 4096, Endian.big)
      ..setUint16(29, 444, Endian.big);
    if (infoBytes >= 41) {
      bd
        ..setUint8(31, 0x0F)
        ..setUint8(32, 1)
        ..setUint64(33, 42, Endian.big);
    }
    return bd.buffer.asUint8List();
  }

  int get muteWrites => writes.where((w) => w.$2 == OmiDeviceConnection.settingsMuteCharacteristicUuid).length;

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => _notify.stream;

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (data.length == 1 && data.single == RingProtocol.cmdInfo) {
      scheduleMicrotask(() => _notify.add(_info));
      return;
    }
    await super.writeCharacteristic(serviceUuid, characteristicUuid, data);
  }
}

class _HostApi extends BleHostApi {
  int reads = 0;
  final writes = <String>[];

  @override
  Future<Uint8List> readCharacteristic(String peripheralUuid, String serviceUuid, String characteristicUuid) async {
    reads++;
    return Uint8List(0);
  }

  @override
  Future<void> writeCharacteristic(
      String peripheralUuid, String serviceUuid, String characteristicUuid, Uint8List value) async {
    writes.add(characteristicUuid);
  }

  @override
  Future<void> unsubscribeCharacteristic(String peripheralUuid, String serviceUuid, String characteristicUuid) async {}
}

OmiDeviceConnection _connection(DeviceTransport transport) {
  return OmiDeviceConnection(
    BtDevice(id: transport.deviceId, name: 'Omi', type: DeviceType.omi, rssi: -40),
    transport,
  );
}

void main() {
  setUp(() => OmiDeviceConnection.captureMuteRetryDelay = Duration.zero);

  test('progressive taps use bit 12, distinct from device name, mute and power', () {
    expect(OmiFeatures.buttonTaps, 1 << 12);
    expect(OmiFeatures.buttonTaps & ((1 << 9) | OmiFeatures.captureMute | (1 << 11)), 0);
  });

  test('legacy firmware without taps does not create a phantom subscription', () async {
    final transport = _MuteTransport(features: 1 << 9);
    final subscription = await _connection(transport).getBleButtonTapsListener(onTapsReceived: (_) {});
    expect(subscription, isNull);
    expect(transport.streamRequests, 0);
  });

  test('DevKit taps discovery works without a features characteristic', () async {
    final transport = _MuteTransport(features: 0, hasTaps: true);
    final subscription = await _connection(transport).getBleButtonTapsListener(onTapsReceived: (_) {});
    expect(subscription, isNotNull);
    expect(transport.streamRequests, 1);
    await subscription?.cancel();
  });

  test('capture mute owns 19B10015 / feature bit 10, not the device-name slot', () {
    // #13704 allocated 19B10014 / bit 9 for device name first. Mute must not
    // collide (BasedHardware/omi#14293 vs #13704).
    expect(
      OmiDeviceConnection.settingsMuteCharacteristicUuid,
      '19b10015-e8f2-537e-4f6c-d104768a1214',
    );
    expect(OmiDeviceConnection.settingsMuteCharacteristicUuid, isNot('19b10014-e8f2-537e-4f6c-d104768a1214'));
    expect(OmiFeatures.captureMute, 1 << 10);
    expect(OmiFeatures.captureMute, isNot(1 << 9));
  });

  test('writes capture mute to the pendant settings characteristic', () async {
    final transport = _MuteTransport();
    final connection = _connection(transport);

    await connection.setCaptureMuted(true);

    expect(transport.writes, hasLength(1));
    expect(transport.writes.single.$1, OmiDeviceConnection.settingsServiceUuid);
    expect(transport.writes.single.$2, OmiDeviceConnection.settingsMuteCharacteristicUuid);
    expect(transport.writes.single.$3, [1]);
  });

  test('reads paused state from the pendant after reconnect', () async {
    final transport = _MuteTransport(muteValue: [1]);
    final connection = _connection(transport);

    expect(await connection.getCaptureMuted(), isTrue);
  });

  test('a refused mute write reaches the caller', () async {
    final transport = _MuteTransport()..writeError = StateError('ATT persistence failure');
    await expectLater(_connection(transport).setCaptureMuted(true), throwsStateError);
  });

  test('unmute is acknowledged only when the device confirms the new state', () async {
    final transport = _MuteTransport()..acceptWrite = false;
    await expectLater(_connection(transport).setCaptureMuted(false), throwsStateError);
    transport.acceptWrite = true;
    await _connection(transport).setCaptureMuted(false);
    expect(transport.muteValue, [0]);
  });

  test('device diagnostics distinguish a mute readback mismatch from an acknowledgement', () async {
    final transport = _MuteTransport(muteValue: [0])..acceptWrite = false;
    final connection = _connection(transport);
    await expectLater(connection.setCaptureMuted(true), throwsStateError);
    transport.acceptWrite = true;
    await connection.setCaptureMuted(true);

    final diagnostic = RingCustodyDiagnostics.shared.build(transport.deviceId, device: {});
    final events = (diagnostic['events']! as List).cast<Map<String, Object?>>();
    final readbacks = events.where((event) => event['event'] == 'captureMuteReadback').toList();
    expect(readbacks, hasLength(greaterThanOrEqualTo(2)));
    expect(readbacks[readbacks.length - 2], containsPair('requested_muted', true));
    expect(readbacks[readbacks.length - 2], containsPair('observed_muted', false));
    expect(readbacks.last, containsPair('requested_muted', true));
    expect(readbacks.last, containsPair('observed_muted', true));
    expect(readbacks.last['at_ms'], isA<int>());
  });

  test('failed or malformed feature reads are not mistaken for legacy firmware', () async {
    final transport = _MuteTransport()..featureReadError = StateError('disconnected');
    await expectLater(_connection(transport).setCaptureMuted(true), throwsStateError);
    transport.featureReadError = null;
    transport.malformedFeatures = true;
    await expectLater(_connection(transport).setCaptureMuted(true), throwsStateError);
    expect(transport.writes, isEmpty);
  });

  test('legacy firmware without the mute feature does not write and reports unknown', () async {
    final transport = _MuteTransport(features: OmiFeatures.micGain);
    final connection = _connection(transport);

    await connection.setCaptureMuted(true);
    expect(transport.writes, isEmpty);
    expect(await connection.getCaptureMuted(), isNull);
  });

  test('a features read that fails once is retried before the pause is written', () async {
    final transport = _MuteTransport()..featureReadFailures = 1;

    await _connection(transport).setCaptureMuted(true);

    expect(transport.featureReads, 2);
    expect(transport.writes.single.$3, [1]);
  });

  test('a features read that fails twice still reaches the caller', () async {
    final transport = _MuteTransport()..featureReadFailures = 2;

    await expectLater(_connection(transport).setCaptureMuted(true), throwsStateError);
    expect(transport.featureReads, 2);
    expect(transport.writes, isEmpty);
  });

  group('native transport', () {
    const uuid = 'AA:BB:CC:DD:EE:01';
    late _HostApi host;
    late NativeBleTransport transport;

    setUp(() {
      host = _HostApi();
      transport = NativeBleTransport(uuid, hostApi: host);
    });
    tearDown(() => transport.dispose());

    test('a discovered pendant without the features characteristic is legacy: no write, no error', () async {
      BleBridge.instance.onDeviceReady(uuid, [
        BleService(
          uuid: OmiDeviceConnection.settingsServiceUuid,
          characteristicUuids: [OmiDeviceConnection.settingsMuteCharacteristicUuid],
        ),
      ]);

      await _connection(transport).setCaptureMuted(true);

      expect(host.reads, 0);
      expect(host.writes, isEmpty);
    });

    test('before discovery a missing characteristic is not mistaken for legacy firmware', () async {
      await expectLater(_connection(transport).setCaptureMuted(true), throwsStateError);
      expect(host.writes, isEmpty);
    });
  });

  group('connection-scoped legacy evidence', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });

    test('evidence from this connection needs no feature read, even on a busy link', () async {
      final transport = _InfoTransport(features: OmiFeatures.micGain);
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      await connection.setCaptureMuted(true);
      transport
        ..featureReads = 0
        ..featureReadFailures = 2;

      await connection.setCaptureMuted(false);

      expect(transport.featureReads, 0);
      expect(transport.muteWrites, 0);
    });

    test('no cache, a 31-byte INFO and a known-legacy pendant survive two failed feature reads', () async {
      final transport = _InfoTransport()..featureReadFailures = 2;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      await LegacyPauseWindowStore.recordKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, transport.deviceId,
          isLegacy: true);
      expect((await connection.performGetRingInfo())?.infoBytes, 31);

      await connection.setCaptureMuted(true);

      expect(transport.muteWrites, 0);
    });

    test('a 31-byte INFO alone is not enough: an unknown pendant still fails closed', () async {
      final transport = _InfoTransport()..featureReadFailures = 2;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect((await connection.performGetRingInfo())?.infoBytes, 31);

      await expectLater(connection.setCaptureMuted(true), throwsStateError);
      expect(transport.featureReads, 2);
    });

    test('a stale false and a 41-byte INFO after reconnect read live; a failed read throws', () async {
      final transport = _InfoTransport(features: OmiFeatures.micGain);
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect(await connection.supportsCaptureMute(), isFalse);

      // Updated to capture-mute firmware; the connection object survives the reconnect.
      connection
        ..onPhysicalConnectionLost()
        ..onPhysicalConnectionEstablished();
      transport
        ..infoBytes = 41
        ..featureReads = 0
        ..featureReadFailures = 2;
      expect((await connection.performGetRingInfo())?.infoBytes, 41);

      await expectLater(connection.setCaptureMuted(true), throwsStateError);
      expect(transport.featureReads, 2);
      expect(transport.muteWrites, 0);
    });

    test('supportsCaptureMute ignores a cached false once this connection reports a non-legacy INFO', () async {
      final transport = _InfoTransport(features: OmiFeatures.micGain);
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect(await connection.supportsCaptureMute(), isFalse);
      connection
        ..onPhysicalConnectionLost()
        ..onPhysicalConnectionEstablished();
      transport.infoBytes = 41;
      await connection.performGetRingInfo();
      transport.featureReads = 0;

      await connection.supportsCaptureMute();

      expect(transport.featureReads, 1, reason: 'the cached false from the old connection is re-read');
    });

    test('charging state is connection-scoped', () async {
      final transport = _InfoTransport();
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      connection.lastChargingStatus = true;
      connection.onPhysicalConnectionLost();
      expect(connection.lastChargingStatus, isNull);
    });
  });
}
