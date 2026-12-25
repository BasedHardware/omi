import 'dart:async';

// ignore: depend_on_referenced_packages, the fake platform below needs the message types flutter_blue_plus keeps private.
import 'package:flutter_blue_plus_platform_interface/flutter_blue_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi_device/omi_device.dart';

const _id = DeviceIdentifier('00:11:22:33:44:55');

/// Bluetooth with one pendant.
final class _FakeBluetooth extends FlutterBluePlusPlatform {
  final connections = StreamController<BmConnectionStateResponse>.broadcast();
  final discoveries = StreamController<BmDiscoverServicesResult>.broadcast();
  final values = StreamController<BmCharacteristicData>.broadcast();
  final descriptors = StreamController<BmDescriptorData>.broadcast();
  bool connected = false;
  bool discoveryWorks = true;
  int subscriptions = 0;

  @override
  Stream<BmConnectionStateResponse> get onConnectionStateChanged => connections.stream;

  @override
  Stream<BmDiscoverServicesResult> get onDiscoveredServices => discoveries.stream;

  @override
  Stream<BmCharacteristicData> get onCharacteristicReceived => values.stream;

  @override
  Stream<BmDescriptorData> get onDescriptorWritten => descriptors.stream;

  @override
  Future<BmBluetoothAdapterState> getAdapterState(BmBluetoothAdapterStateRequest request) async =>
      BmBluetoothAdapterState(adapterState: BmAdapterStateEnum.on);

  @override
  Future<bool> connect(BmConnectRequest request) async => _setConnected(true);

  @override
  Future<bool> disconnect(BmDisconnectRequest request) async => _setConnected(false);

  bool _setConnected(bool value) {
    if (connected == value) return false;
    connected = value;
    connections.add(
      BmConnectionStateResponse(
        remoteId: _id,
        connectionState: value ? BmConnectionStateEnum.connected : BmConnectionStateEnum.disconnected,
        disconnectReasonCode: null,
        disconnectReasonString: null,
      ),
    );
    return true;
  }

  @override
  Future<bool> discoverServices(BmDiscoverServicesRequest request) async {
    discoveries.add(
      BmDiscoverServicesResult(
        remoteId: _id,
        services: [
          BmBluetoothService(
            remoteId: _id,
            primaryServiceUuid: null,
            serviceUuid: Guid(omiServiceUuid),
            characteristics: [
              BmBluetoothCharacteristic(
                remoteId: _id,
                primaryServiceUuid: null,
                serviceUuid: Guid(omiServiceUuid),
                characteristicUuid: Guid(audioDataStreamCharacteristicUuid),
                instanceId: 0,
                descriptors: [],
                properties: BmCharacteristicProperties(
                  broadcast: false,
                  read: false,
                  writeWithoutResponse: false,
                  write: false,
                  notify: true,
                  indicate: false,
                  authenticatedSignedWrites: false,
                  extendedProperties: false,
                  notifyEncryptionRequired: false,
                  indicateEncryptionRequired: false,
                ),
              ),
            ],
          ),
        ],
        success: discoveryWorks,
        errorCode: 0,
        errorString: '',
      ),
    );
    return true;
  }

  @override
  Future<bool> setNotifyValue(BmSetNotifyValueRequest request) async {
    subscriptions += 1;
    return false; // No descriptor to wait for.
  }

  void sendAudio(List<int> value) => values.add(
    BmCharacteristicData(
      remoteId: _id,
      primaryServiceUuid: null,
      serviceUuid: Guid(omiServiceUuid),
      characteristicUuid: Guid(audioDataStreamCharacteristicUuid),
      instanceId: 0,
      value: value,
      success: true,
      errorCode: 0,
      errorString: '',
    ),
  );
}

void main() {
  // flutter_blue_plus listens to the first platform it sees, so all tests share one.
  final bluetooth = _FakeBluetooth();
  FlutterBluePlusPlatform.instance = bluetooth;

  setUp(() {
    bluetooth.discoveryWorks = true;
    bluetooth.subscriptions = 0;
  });

  test('two early listeners share one audio subscription, also after reconnecting', () async {
    final client = FlutterBluePlusOmiBle();
    for (var connection = 1; connection <= 2; connection++) {
      await client.connect(_id.str);
      final packets = <List<int>>[];
      final payloads = <List<int>>[];
      final subs = [client.audioPackets().listen(packets.add), client.audioPayloads().listen(payloads.add)];
      await pumpEventQueue();
      expect(bluetooth.subscriptions, connection);

      bluetooth.sendAudio([1, 0, 0, 7]);
      await pumpEventQueue();
      expect(packets, [
        [1, 0, 0, 7],
      ]);
      expect(payloads, [
        [7],
      ]);
      for (final sub in subs) {
        await sub.cancel();
      }
      await client.disconnect();
    }
  });

  test('a failed service discovery does not leave the pendant connected', () async {
    final client = FlutterBluePlusOmiBle();
    bluetooth.discoveryWorks = false;
    await expectLater(client.connect(_id.str), throwsA(anything));
    expect(bluetooth.connected, isFalse);
    expect(await client.isConnected(), isFalse);
  });
}
