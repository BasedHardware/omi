import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('Pigeon expands an audio batch before the disconnect callback', () async {
    final bridge = BleBridge.instance;
    final events = <Object>[];
    final release = bridge.registerPeripheral(
      peripheralUuid: 'DEVICE',
      onCharacteristicValue: (service, characteristic, bytes) {
        expect(service, 'service');
        expect(characteristic, 'audio');
        events.add(bytes.toList());
      },
      onConnectionState: (connected, error) => events.add('disconnect'),
    );
    addTearDown(release);
    BleFlutterApi.setUp(bridge);
    addTearDown(() => BleFlutterApi.setUp(null));

    Future<void> send(String method, List<Object?> arguments) async {
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final ByteData? data = BleFlutterApi.pigeonChannelCodec.encodeMessage(arguments);
      await messenger.handlePlatformMessage('dev.flutter.pigeon.omi_pigeon.BleFlutterApi.$method', data, null);
    }

    final batch = send('onCharacteristicValuesBatched', [
      'device',
      'service',
      'audio',
      [
        Uint8List.fromList([1, 2]),
        Uint8List(0),
        Uint8List.fromList([3])
      ],
    ]);
    final disconnect = send('onPeripheralDisconnected', ['device', 'remote_device_terminated']);
    await Future.wait([batch, disconnect]);
    expect(events, [
      [1, 2],
      <int>[],
      [3],
      'disconnect',
    ]);
  });

  test('prepares one normalized route and delivers its values before control', () {
    final bridge = BleBridge.instance;
    final events = <Object>[];
    final release = bridge.registerPeripheral(
      peripheralUuid: 'DEVICE',
      prepareCharacteristicBatch: (service, characteristic) {
        events.add((service, characteristic));
        return (value) => events.add(value.toList());
      },
      onCharacteristicValue: (_, characteristic, value) => events.add((characteristic, value.single)),
    );
    addTearDown(release);

    bridge.onCharacteristicValuesBatched('device', 'SeRViCe', 'AuDiO', [
      Uint8List.fromList([1, 2]),
      Uint8List(0),
      Uint8List.fromList([3]),
    ]);
    bridge.onCharacteristicValueUpdated('device', 'SeRViCe', 'Button', Uint8List.fromList([4]));

    expect(events, [
      ('service', 'audio'),
      [1, 2],
      <int>[],
      [3],
      ('Button', 4),
    ]);
  });

  test('a disposed batch route stops receiving values immediately', () {
    final bridge = BleBridge.instance;
    final received = <int>[];
    final replacement = <int>[];
    late void Function() release;
    release = bridge.registerPeripheral(
      peripheralUuid: 'device',
      prepareCharacteristicBatch: (_, __) => (value) {
        received.add(value.single);
        bridge.registerPeripheral(
          peripheralUuid: 'DEVICE',
          onCharacteristicValue: (_, __, value) => replacement.add(value.single),
        );
        release();
      },
    );
    addTearDown(() => bridge.clearPeripheralForTesting('device'));

    bridge.onCharacteristicValuesBatched('device', 'service', 'audio', [
      Uint8List.fromList([1]),
      Uint8List.fromList([2]),
    ]);
    bridge.onCharacteristicValueUpdated('DEVICE', 'service', 'audio', Uint8List.fromList([3]));

    expect(received, [1]);
    expect(replacement, [3]);
  });

  test('an owner replaced during a batch does not receive its trailing frames', () {
    final bridge = BleBridge.instance;
    final received = <int>[];
    addTearDown(() => bridge.clearPeripheralForTesting('device'));
    bridge.registerPeripheral(
      peripheralUuid: 'device',
      onCharacteristicValue: (service, characteristic, bytes) {
        received.add(bytes.single);
        bridge.registerPeripheral(
          peripheralUuid: 'device',
          onCharacteristicValue: (service, characteristic, bytes) => received.add(bytes.single),
        );
      },
    );
    bridge.onCharacteristicValuesBatched('device', 'service', 'audio', [
      Uint8List.fromList([1]),
      Uint8List.fromList([2]),
    ]);
    bridge.onCharacteristicValueUpdated('device', 'service', 'audio', Uint8List.fromList([3]));
    expect(received, [1, 3]);
  });

  test('recording reconnect classification is exact, device scoped and cleared on readiness', () {
    final bridge = BleBridge.instance;
    addTearDown(() => bridge.clearPeripheralForTesting('device'));
    for (final reason in [
      'connection_timeout',
      'remote_device_terminated',
      'gatt_status_8',
      'gatt_status_19',
      'gatt_status_34'
    ]) {
      bridge.onPeripheralDisconnected('device', reason);
      expect(bridge.allowsRecordingReconnect('DEVICE'), isTrue);
      expect(bridge.allowsRecordingReconnect('other'), isFalse);
      bridge.onDeviceReady('device', []);
      expect(bridge.allowsRecordingReconnect('device'), isFalse);
    }
    for (final reason in [
      'manual',
      'pairing_lost',
      'bluetooth_off',
      'gatt_status_133',
      'capture_recovery',
      'clean_disconnect',
      null
    ]) {
      bridge.onPeripheralDisconnected('device', reason);
      expect(bridge.allowsRecordingReconnect('device'), isFalse);
    }
  });

  test('notifies the pairing-lost callback only for the stable native token', () {
    final bridge = BleBridge.instance;
    var notifications = 0;
    bridge.pairingLostCallback = (_, __) => notifications++;
    addTearDown(() => bridge.pairingLostCallback = null);

    bridge.onPeripheralDisconnected('device', 'gatt_status_133');
    bridge.onPeripheralDisconnected('device', 'pairing_lost');

    expect(notifications, 1);
  });
}
