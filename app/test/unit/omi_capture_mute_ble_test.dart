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
import 'package:omi/services/devices/models.dart';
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
  Completer<List<int>>? pendingFeatures;
  Completer<List<int>>? pendingMute;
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
      if (pendingFeatures != null) return pendingFeatures!.future;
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
      if (pendingMute != null) return pendingMute!.future;
      return muteValue;
    }
    return [];
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (writeError != null) throw writeError!;
    writes.add((serviceUuid, characteristicUuid, List<int>.from(data)));
    if (acceptWrite && characteristicUuid == OmiDeviceConnection.settingsMuteCharacteristicUuid) {
      muteValue = List<int>.from(data);
    }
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
  int infoWrites = 0;
  int streamRequests = 0;
  int connectionChecks = 0;
  int? blockCheck;
  final pendingCheck = Completer<bool>();
  final _states = StreamController<DeviceTransportState>.broadcast(sync: true);
  Completer<void>? pendingInfo;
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
  Stream<DeviceTransportState> get connectionStateStream => _states.stream;

  @override
  Future<bool> isConnected() => ++connectionChecks == blockCheck ? pendingCheck.future : Future.value(true);

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) {
    streamRequests++;
    return _notify.stream;
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (data.length == 1 && data.single == RingProtocol.cmdInfo) {
      infoWrites++;
      final reply = _info;
      if (pendingInfo != null) await pendingInfo!.future;
      scheduleMicrotask(() => _notify.add(reply));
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

    for (final probe in [false, true]) {
      test('a stale ${probe ? "probe" : "pause"} cannot mark a reconnected pendant as legacy', () async {
        final reply = Completer<List<int>>();
        final transport = _InfoTransport()..pendingFeatures = reply;
        final connection = _connection(transport)..onPhysicalConnectionEstablished();
        final pending = probe ? connection.supportsCaptureMute() : connection.setCaptureMuted(true);
        expect(transport.featureReads, 1);
        connection
          ..onPhysicalConnectionLost()
          ..onPhysicalConnectionEstablished();
        transport.pendingFeatures = null;
        reply.complete([0, 0, 0, 0]);
        await expectLater(pending, throwsStateError);
        expect(LegacyPauseWindowStore.isKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, transport.deviceId),
            isFalse);
        await connection.setCaptureMuted(true);
        expect(transport.muteWrites, 1);
      });
    }

    test('a stale feature reply cannot send resume to a new connection', () async {
      final reply = Completer<List<int>>();
      final transport = _InfoTransport()..pendingFeatures = reply;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      final pending = connection.setCaptureMuted(false);
      connection
        ..onPhysicalConnectionLost()
        ..onPhysicalConnectionEstablished();
      reply.complete([0, 4, 0, 0]);
      await expectLater(pending, throwsStateError);
      expect(transport.muteWrites, 0);
    });

    test('losing the connection during readback cannot confirm a pause', () async {
      final reply = Completer<List<int>>();
      final transport = _InfoTransport()..pendingMute = reply;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      final pending = connection.setCaptureMuted(true);
      await Future<void>.delayed(Duration.zero);
      expect(transport.muteWrites, 1);
      connection.onPhysicalConnectionLost();
      reply.complete([1]);
      await expectLater(pending, throwsStateError);
    });

    test('a stale unmuted read cannot override the local pause on reconnect', () async {
      final reply = Completer<List<int>>();
      final transport = _InfoTransport()..pendingMute = reply;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      final pending = connection.getCaptureMuted();
      await Future<void>.delayed(Duration.zero);
      connection
        ..onPhysicalConnectionLost()
        ..onPhysicalConnectionEstablished();
      reply.complete([0]);
      expect(await pending, isNull);
    });

    test('a mute reading is a pendant answer, proven old firmware, or unknown', () async {
      final transport = _InfoTransport();
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect(await connection.readCaptureMute(), CaptureMuteReading.muted);
      transport.muteValue = [0];
      expect(await connection.readCaptureMute(), CaptureMuteReading.recording);
      for (final malformed in [
        <int>[],
        <int>[2],
        <int>[1, 0]
      ]) {
        transport.muteValue = malformed;
        expect(await connection.readCaptureMute(), CaptureMuteReading.unknown);
      }
      final old = _connection(_InfoTransport(features: OmiFeatures.micGain))..onPhysicalConnectionEstablished();
      expect(await old.readCaptureMute(), CaptureMuteReading.unsupported);
    });

    test('a pendant known as old firmware from an earlier link is unknown until this link says so', () async {
      final transport = _InfoTransport()
        ..featureReadFailures = 2
        ..infoBytes = 41;
      await LegacyPauseWindowStore.recordKnownLegacyDevice(SharedPreferencesUtil.rawPreferences, transport.deviceId,
          isLegacy: true);
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect(await connection.readCaptureMute(), CaptureMuteReading.unknown);
    });

    test('a reading belongs to one physical link', () async {
      final connection = _connection(_InfoTransport())..onPhysicalConnectionEstablished();
      final link = connection.physicalLink;
      expect(connection.physicalLink, link);
      connection.onPhysicalConnectionLost();
      final away = connection.physicalLink;
      expect(away, isNot(link));
      connection.onPhysicalConnectionEstablished();
      expect(connection.physicalLink, isNot(link));
      expect(connection.physicalLink, isNot(away));
    });

    test('a request withdrawn while the features were read is not written', () async {
      final reply = Completer<List<int>>();
      final transport = _InfoTransport()..pendingFeatures = reply;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      var wanted = true;
      final pending = connection.setCaptureMuted(true, stillWanted: () => wanted);
      await Future<void>.delayed(Duration.zero);
      wanted = false;
      reply.complete([0, 4, 0, 0]);
      await expectLater(pending, throwsStateError);
      expect(transport.muteWrites, 0);
    });

    test('an established link that drops cannot resume even if the transport still answers', () async {
      final transport = _InfoTransport();
      final connection = _connection(transport)
        ..onPhysicalConnectionEstablished()
        ..onPhysicalConnectionLost();
      await expectLater(connection.setCaptureMuted(false), throwsStateError);
      expect(transport.muteWrites, 0);
      connection.onPhysicalConnectionEstablished();
      await connection.setCaptureMuted(false);
      expect(transport.muteWrites, 1);
      expect(transport.muteValue, [0]);
    });

    test('a queued legacy pause cannot be acknowledged after reconnect', () async {
      final transport = _InfoTransport(features: OmiFeatures.micGain);
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect(await connection.supportsCaptureMute(), isFalse);
      final pending = connection.setCaptureMuted(true);
      connection
        ..onPhysicalConnectionLost()
        ..onPhysicalConnectionEstablished();
      await expectLater(pending, throwsStateError);
      expect(transport.muteWrites, 0);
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

    test('a delayed 31-byte INFO cannot revive stale legacy evidence after reconnect', () async {
      final reply = Completer<void>();
      final transport = _InfoTransport(features: OmiFeatures.micGain)..pendingInfo = reply;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      expect(await connection.supportsCaptureMute(), isFalse);

      final pending = connection.performGetRingInfo();
      await Future<void>.delayed(Duration.zero);
      expect(transport.infoWrites, 1);
      final queued = connection.performGetRingInfo();
      connection
        ..onPhysicalConnectionLost()
        ..onPhysicalConnectionEstablished();
      transport
        ..infoBytes = 41
        ..featureReads = 0
        ..featureReadFailures = 2;
      reply.complete();

      expect(await pending, isNull);
      expect(await queued, isNull);
      expect(transport.infoWrites, 1);
      expect(connection.lastRingInfo, isNull);
      await expectLater(connection.setCaptureMuted(true), throwsStateError);
      expect(transport.featureReads, 2);
      expect(transport.muteWrites, 0);
      expect((await connection.performGetRingInfo())?.infoBytes, 41);
    });

    test('a new custody listener cannot treat a delayed INFO from the prior link as legacy evidence', () async {
      final oldReply = Completer<void>();
      final freshReply = Completer<void>();
      final transport = _InfoTransport(features: OmiFeatures.micGain)..pendingInfo = oldReply;
      final connection = _connection(transport)..device.firmwareRevision = '3.0.20';
      transport._states.add(DeviceTransportState.connected);
      final firstProbe = connection.ringCustodyReady;
      expect(await connection.supportsCaptureMute(), isFalse);
      await Future<void>.delayed(Duration.zero);
      expect(transport.infoWrites, 1);

      transport._states.add(DeviceTransportState.disconnected);
      transport
        ..pendingInfo = freshReply
        ..infoBytes = 41
        ..featureReads = 0
        ..featureReadFailures = 2;
      transport._states.add(DeviceTransportState.connected);
      await Future<void>.delayed(Duration.zero);
      expect(transport.streamRequests, 3, reason: 'the new listener is on the same stream as the old request');
      oldReply.complete();
      await firstProbe;
      await Future<void>.delayed(Duration.zero);
      try {
        expect(transport.infoWrites, 2);
        expect(connection.lastRingInfo, isNull);
        await expectLater(connection.setCaptureMuted(true), throwsStateError);
        expect(transport.featureReads, 2);
        expect(transport.muteWrites, 0);
      } finally {
        final freshProbe = connection.ringCustodyReady;
        await connection.disconnect();
        freshReply.complete();
        await freshProbe;
      }
    });

    for (final (check, operation) in [(1, 'listener'), (2, 'INFO'), (3, 'status')]) {
      test('reconnect during the $operation connection check cancels the old probe', () async {
        final transport = _InfoTransport()
          ..blockCheck = check
          ..infoBytes = 41;
        final connection = _connection(transport)..device.firmwareRevision = '3.0.20';
        transport._states.add(DeviceTransportState.connected);
        final oldProbe = connection.ringCustodyReady;
        await Future<void>.delayed(Duration.zero);
        expect(transport.connectionChecks, check);
        final sentBeforeReconnect = check == 3 ? 1 : 0;
        expect(transport.infoWrites, sentBeforeReconnect);

        transport._states.add(DeviceTransportState.disconnected);
        transport.infoBytes = 31;
        transport._states.add(DeviceTransportState.connected);
        await connection.ringCustodyReady;
        expect(connection.lastRingInfo?.infoBytes, 31);
        transport.pendingCheck.complete(true);
        await oldProbe;
        expect(connection.ringEffectiveCaps, 0);
        await connection.disconnect();

        expect(transport.infoWrites, sentBeforeReconnect + 1, reason: 'only the new probe may send INFO');
        expect(transport._notify.hasListener, isFalse);
      });
    }

    test('a delayed INFO is discarded when the link drops without reconnecting', () async {
      final reply = Completer<void>();
      final transport = _InfoTransport()..pendingInfo = reply;
      final connection = _connection(transport)..onPhysicalConnectionEstablished();
      final pending = connection.performGetRingInfo();
      await Future<void>.delayed(Duration.zero);
      expect(transport.infoWrites, 1);
      connection.onPhysicalConnectionLost();
      reply.complete();

      expect(await pending, isNull);
      expect(await connection.performGetRingInfo(), isNull);
      expect(transport.infoWrites, 1);
      expect(connection.lastRingInfo, isNull);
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

  test('a failed features read is asked again, and a reconnect asks anew', () async {
    final transport = _InfoTransport(features: OmiFeatures.captureMute | OmiFeatures.ledDimming);
    final connection = _connection(transport);
    transport.featureReadFailures = 100;
    transport._states.add(DeviceTransportState.connected);
    await Future<void>.delayed(Duration.zero);
    expect(await connection.getFeatures(), 0);
    expect(await connection.getCaptureMuted(), isNull);

    transport.featureReadFailures = 0;
    expect((await connection.getFeatures()) & OmiFeatures.ledDimming, isNot(0));
    expect(await connection.getCaptureMuted(), isTrue);

    final cached = transport.featureReads;
    await connection.getFeatures();
    expect(transport.featureReads, cached, reason: 'a real answer is kept while connected');

    transport._states.add(DeviceTransportState.disconnected);
    transport._states.add(DeviceTransportState.connected);
    await Future<void>.delayed(Duration.zero);
    final beforeReread = transport.featureReads;
    await connection.getFeatures();
    expect(transport.featureReads, greaterThan(beforeReread));
  });
}
