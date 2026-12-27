import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/plaud_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

/// A transport that, like NativeBleTransport across a link drop, hands out the
/// same characteristic stream on every call and counts its live listeners. Like
/// NativeBleTransport it reports the link up when connect() succeeds.
class _ListenerCountingTransport extends DeviceTransport {
  final Map<String, int> liveListeners = {};
  final StreamController<DeviceTransportState> _state = StreamController<DeviceTransportState>.broadcast();

  /// The link drops, as it does before a saved device's forced reconnect.
  void dropLink() => _state.add(DeviceTransportState.disconnected);

  int get totalLiveListeners => liveListeners.values.fold(0, (a, b) => a + b);

  @override
  String get deviceId => 'reconnect-test-device';

  @override
  Future<void> connect() async => _state.add(DeviceTransportState.connected);

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) {
    final key = '$s:$c';
    late final StreamController<List<int>> controller;
    controller = StreamController<List<int>>(
      onListen: () => liveListeners[key] = (liveListeners[key] ?? 0) + 1,
      onCancel: () => liveListeners[key] = liveListeners[key]! - 1,
    );
    return controller.stream;
  }

  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];

  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {}

  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;

  @override
  Future<void> dispose() async => _state.close();
}

/// The saved-pendant reconnect path (DeviceService.ensureConnection with force)
/// calls connect() again on the existing connection after the link dropped.
Future<void> _reconnect(DeviceConnection connection, _ListenerCountingTransport transport) async {
  await connection.connect();
  transport.dropLink();
  await pumpEventQueue();
  await connection.connect();
  await pumpEventQueue();
}

void main() {
  test('Bee reconnect keeps one control and one audio listener', () async {
    final transport = _ListenerCountingTransport();
    final connection = BeeDeviceConnection(
      BtDevice(id: 'bee', name: 'Bee', type: DeviceType.bee, rssi: -40),
      transport,
    );

    await _reconnect(connection, transport);

    expect(transport.liveListeners.length, 2, reason: 'control and audio characteristics');
    expect(transport.liveListeners.values, everyElement(1));
    // This transport never answers, so each connect() waits out the firmware
    // query and every secure-ID ask before it gives up and subscribes to audio.
  }, timeout: const Timeout(Duration(seconds: 90)));

  test('Plaud reconnect keeps one notification listener', () async {
    final transport = _ListenerCountingTransport();
    final connection = PlaudDeviceConnection(
      BtDevice(id: 'plaud', name: 'Plaud', type: DeviceType.plaud, rssi: -40),
      transport,
    );

    await _reconnect(connection, transport);

    expect(transport.totalLiveListeners, 1);
  }, timeout: const Timeout(Duration(seconds: 30)));
}
