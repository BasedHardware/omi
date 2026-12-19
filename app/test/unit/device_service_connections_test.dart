import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

/// Transport connects for these device ids wait here until the test completes them.
final _holds = <String, Completer<void>>{};

class _FakeTransport implements DeviceTransport {
  _FakeTransport(this.deviceId);

  @override
  final String deviceId;
  bool disposed = false;
  bool physicallyConnected = true;
  int connects = 0;
  Object? failNextConnect;
  @override
  Future<bool> isConnected() async => physicallyConnected;
  @override
  Future<void> connect() async {
    connects++;
    final hold = _holds[deviceId];
    if (hold != null) await hold.future;
    if (failNextConnect != null) {
      final error = failNextConnect;
      failNextConnect = null;
      throw error!;
    }
    physicallyConnected = true;
  }

  Future<void>? disposeHold;
  @override
  Future<void> dispose() async {
    if (disposeHold != null) await disposeHold;
    disposed = true;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeConnection implements DeviceConnection {
  _FakeConnection(this.device) : transport = _FakeTransport(device.id);

  @override
  final BtDevice device;
  @override
  final _FakeTransport transport;

  DeviceConnectionState _state = DeviceConnectionState.disconnected;
  bool disconnectCalled = false;
  int connects = 0;
  int syncTimeCalls = 0;
  void Function(String deviceId, DeviceConnectionState state)? stateCallback;

  @override
  DeviceConnectionState get status => _state;

  /// Production pushes this through the transport's connectionStateStream
  /// (NativeBleTransport emits disconnected when the link drops); the fake
  /// models that notification explicitly.
  void transportDidDisconnect() {
    _state = DeviceConnectionState.disconnected;
    stateCallback?.call(device.id, _state);
  }

  /// Mirrors [DeviceConnection.connect]: guard, transport connect, then
  /// device-specific setup (time sync on Omi pendants) — never the bare
  /// transport alone.
  @override
  Future<void> connect({void Function(String deviceId, DeviceConnectionState state)? onConnectionStateChanged}) async {
    if (_state == DeviceConnectionState.connected) {
      throw DeviceConnectionException('Connection already established, please disconnect before start new connection');
    }
    stateCallback = onConnectionStateChanged ?? stateCallback;
    connects++;
    try {
      await transport.connect();
    } catch (e) {
      // Mirror DeviceConnection.connect: transport failures surface as
      // DeviceConnectionException so service-level handling stays uniform.
      throw DeviceConnectionException('Transport connection failed: $e');
    }
    syncTimeCalls++; // Omi pendant: device-specific reconnect setup
    _state = DeviceConnectionState.connected;
    stateCallback?.call(device.id, _state);
  }

  @override
  Future<void> disconnect() async {
    disconnectCalled = true;
    _state = DeviceConnectionState.disconnected;
    stateCallback?.call(device.id, _state);
    stateCallback = null;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

BtDevice _device(String id, {DeviceType type = DeviceType.omi}) =>
    BtDevice(id: id, name: id, type: type, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const audioId = 'AA:BB:CC:DD:EE:FF';
  const glassId = '11:22:33:44:55:66';

  late Map<String, _FakeConnection> built;
  late DeviceService service;

  final mockedChannels = <String>{};
  final reconnectConfigurations = <Object?>[];

  void mockBleHostApi(String method) {
    final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
    mockedChannels.add(channel);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(
      channel,
      (ByteData? message) async {
        if (method == 'configureSavedReconnect') {
          reconnectConfigurations.add(BleHostApi.pigeonChannelCodec.decodeMessage(message));
        }
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[null]);
      },
    );
  }

  tearDown(() {
    for (final channel in mockedChannels) {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(channel, null);
    }
    mockedChannels.clear();
    BleBridge.instance.clearPeripheralForTesting(audioId);
  });

  setUp(() async {
    reconnectConfigurations.clear();
    mockBleHostApi('stopScan');
    mockBleHostApi('startScan');
    mockBleHostApi('configureSavedReconnect');
    final audio = _device(audioId);
    final glass = _device(glassId, type: DeviceType.openglass);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().btDeviceAdd(audio);
    await SharedPreferencesUtil().btDeviceAdd(glass);

    built = {};
    service = DeviceService(connectionBuilder: (device) {
      final connection = _FakeConnection(device);
      built[device.id] = connection;
      return connection;
    });
  });

  test('connecting a second device leaves the first connected', () async {
    await service.ensureConnection(audioId, force: true);
    await service.ensureConnection(glassId, force: true);

    expect(service.connectionFor(audioId)?.status, DeviceConnectionState.connected);
    expect(service.connectionFor(glassId)?.status, DeviceConnectionState.connected);
    expect(built[audioId]!.disconnectCalled, isFalse);
    expect(built[audioId]!.transport.disposed, isFalse);
    expect(service.connections.length, 2);
  });

  test('a connect that hangs on one device does not hold up another', () async {
    final hold = _holds[audioId] = Completer<void>();
    addTearDown(_holds.clear);
    final stuck = service.ensureConnection(audioId, force: true);
    await Future<void>.delayed(Duration.zero);

    final other = await service.ensureConnection(glassId, force: true).timeout(const Duration(seconds: 2));
    expect(other?.status, DeviceConnectionState.connected);

    hold.complete();
    expect((await stuck)?.status, DeviceConnectionState.connected);
  });

  test('a cancelled connect that waited for the device lock connects nothing', () async {
    final hold = _holds[audioId] = Completer<void>();
    addTearDown(_holds.clear);
    final first = service.ensureConnection(audioId, force: true);
    await Future<void>.delayed(Duration.zero);
    var cancelled = false;
    final second = service.ensureConnection(audioId, force: true, cancelled: () => cancelled);
    cancelled = true;
    hold.complete();
    await first;
    expect(await second, isNull);
  });

  test('an already connected device is reused rather than reconnected', () async {
    final first = await service.ensureConnection(audioId, force: true);
    final second = await service.ensureConnection(audioId, force: true);

    expect(identical(first, second), isTrue);
    expect(service.connections.length, 1);
  });

  test('resume checks native link and reconnects the existing source', () async {
    final connection = await service.ensureConnection(audioId, force: true);
    final fake = built[audioId]!;
    fake.transport.physicallyConnected = false;
    BleBridge.instance.onPeripheralDisconnected(audioId, 'capture_recovery');
    fake.transportDidDisconnect();
    expect(await service.ensureConnection(audioId), isNull);
    final connectsBefore = fake.connects;
    expect(await service.ensureConnection(audioId, force: true), same(connection));
    expect(fake.connects - connectsBefore, 1);
    expect(fake.transport.disposed, isFalse);
    expect(fake.disconnectCalled, isFalse);
  });

  test('recovery resume runs device reconnect setup (time sync), not a bare transport connect', () async {
    final connection = await service.ensureConnection(audioId, force: true);
    final fake = built[audioId]!;
    fake.transport.physicallyConnected = false;
    BleBridge.instance.onPeripheralDisconnected(audioId, 'capture_recovery');
    fake.transportDidDisconnect();
    expect(fake.status, DeviceConnectionState.disconnected);

    final syncBefore = fake.syncTimeCalls;
    final resumed = await service.ensureConnection(audioId, force: true);

    expect(resumed, same(connection));
    expect(fake.syncTimeCalls - syncBefore, 1, reason: 'the pendant clock must be resynced after a recovery reconnect');
    expect(fake.transport.disposed, isFalse);
    expect(fake.disconnectCalled, isFalse);
  });

  test('recovery resume surfaces a transport failure as null instead of throwing', () async {
    await service.ensureConnection(audioId, force: true);
    final fake = built[audioId]!;
    fake.transport.physicallyConnected = false;
    BleBridge.instance.onPeripheralDisconnected(audioId, 'capture_recovery');
    fake.transportDidDisconnect();

    fake.transport.failNextConnect = StateError('radio died during recovery reconnect');
    final resumed = await service.ensureConnection(audioId, force: true);

    expect(resumed, isNull, reason: 'a failed recovery reconnect must not escape ensureConnection');
    expect(fake.status, DeviceConnectionState.disconnected);
    expect(fake.syncTimeCalls, 1, reason: 'only the initial connect synced; the failed resume never reached setup');
  });

  test('disconnecting one device leaves the other alone', () async {
    await service.ensureConnection(audioId, force: true);
    await service.ensureConnection(glassId, force: true);

    await service.disconnectDevice(audioId);

    expect(service.connectionFor(audioId), isNull);
    expect(service.connectionFor(glassId)?.status, DeviceConnectionState.connected);
    expect(built[glassId]!.disconnectCalled, isFalse);
  });

  test('forgetting one device does not tear down another', () async {
    await service.ensureConnection(audioId, force: true);
    await service.ensureConnection(glassId, force: true);

    await service.forgetDevice(audioId);

    expect(reconnectConfigurations, <Object?>[
      <Object?>[audioId, false],
    ]);
    expect(service.connectionFor(audioId), isNull);
    expect(built[audioId]!.transport.disposed, isTrue);
    expect(service.connectionFor(glassId)?.status, DeviceConnectionState.connected);
    expect(built[glassId]!.transport.disposed, isFalse);
  });

  test('a failed saved-reconnect disarm never strands forgetDevice', () async {
    await service.ensureConnection(audioId, force: true);

    // The native saved-reconnect disarm throws (e.g. the host API is unreachable
    // while the link is dropping). Forget must still tear the band down, not bail
    // on the error and leave it armed for the native layer to keep retrying.
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(
      'dev.flutter.pigeon.omi_pigeon.BleHostApi.configureSavedReconnect',
      (ByteData? message) async =>
          BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>['disarm_error', 'host api unreachable', null]),
    );

    await service.forgetDevice(audioId); // must not throw

    expect(service.connectionFor(audioId), isNull);
    expect(built[audioId]!.transport.disposed, isTrue);
  });

  test('a device the accessory picker authorized connects without a scan or a saved entry', () async {
    const pickedId = 'A1B2C3D4-0000-4000-8000-0000000000AA';
    expect(await service.ensureConnection(pickedId, force: true), isNull, reason: 'unknown ids still do nothing');

    service.addAuthorizedDevice(_device(pickedId, type: DeviceType.limitless));
    final connection = await service.ensureConnection(pickedId, force: true);

    expect(connection?.status, DeviceConnectionState.connected);
    expect(built[pickedId]!.device.type, DeviceType.limitless);
  });

  test('forgetting a device also gives it back to the accessory setup', () async {
    final removed = <String>[];
    final accessoryService = DeviceService(
      connectionBuilder: (device) => built[device.id] = _FakeConnection(device),
      removeAccessory: (id) async {
        removed.add(id);
        return true;
      },
    );
    await accessoryService.ensureConnection(audioId, force: true);
    await accessoryService.forgetDevice(audioId);
    expect(removed, [audioId]);

    mockBleHostApi('unmanageDevice');
    final failing = DeviceService(
      connectionBuilder: (device) => _FakeConnection(device),
      removeAccessory: (_) async => throw StateError('session gone'),
    );
    await failing.forgetDevice(glassId); // a failed removal never strands the forget
  });

  test('forgetDevice honors removeAccessory: false and bails out when cancelled mid-flight', () async {
    final removed = <String>[];
    final disposeGate = Completer<void>();
    var cancelled = false;
    final fencedService = DeviceService(
      connectionBuilder: (device) {
        final conn = _FakeConnection(device);
        conn.transport.disposeHold = disposeGate.future;
        return built[device.id] = conn;
      },
      removeAccessory: (id) async {
        removed.add(id);
        return true;
      },
    );
    await fencedService.ensureConnection(audioId, force: true);
    final inFlight = fencedService.forgetDevice(audioId, isCancelled: () => cancelled);
    await Future<void>.delayed(Duration.zero);
    cancelled = true;
    disposeGate.complete();
    await inFlight;
    expect(removed, isEmpty, reason: 'cancelled forgetDevice must not remove a subsequently paired accessory');

    final skipAccessoryService = DeviceService(
      connectionBuilder: (device) => built[device.id] = _FakeConnection(device),
      removeAccessory: (id) async {
        removed.add(id);
        return true;
      },
    );
    await skipAccessoryService.ensureConnection(audioId, force: true);
    await skipAccessoryService.forgetDevice(audioId, removeAccessory: false);
    expect(removed, isEmpty);
    expect(skipAccessoryService.connections, isEmpty);
  });

  test('stopping the service tears down every connection', () async {
    await service.ensureConnection(audioId, force: true);
    await service.ensureConnection(glassId, force: true);

    await service.stop();

    expect(service.connections, isEmpty);
    expect(built[audioId]!.transport.disposed, isTrue);
    expect(built[glassId]!.transport.disposed, isTrue);
  });

  test('without force a device that has never connected is not connected', () async {
    final connection = await service.ensureConnection(audioId);

    expect(connection, isNull);
    expect(service.connections, isEmpty);
  });
}
