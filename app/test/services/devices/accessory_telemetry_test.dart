import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

const _id = '9BC33C07-6BC5-4526-B72E-F50D026E38A0';

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();

  test('Dart is listening before requesting the buffered migration summary', () async {
    const channel = MethodChannel('test/accessory_setup');
    final messenger = binding.defaultBinaryMessenger;
    final setup = AccessorySetup(isIOS: true, channel: channel);
    var requests = 0;
    messenger.setMockMethodCallHandler(channel, (call) async {
      expect(call.method, 'listenForMigrationTelemetry');
      requests++;
      await messenger.handlePlatformMessage(
        channel.name,
        const StandardMethodCodec().encodeMethodCall(const MethodCall('onEvent', {
          'event': 'migrationTelemetry',
          'reason': 'migration_error',
          'migrated_count': 1,
          'remaining_count': 2,
          'attempts': 3,
          'picker_started': true,
          'bluetooth_permission': 'denied',
          'authorized_count': 4,
          'error': 550,
          'bluetoothId': _id,
          'migrated': [_id],
          'name': 'Private name',
        })),
        (_) {},
      );
      return null;
    });
    addTearDown(() {
      messenger.setMockMethodCallHandler(channel, null);
      channel.setMethodCallHandler(null);
    });
    final received = setup.events.first;
    setup.listen();
    setup.listen();

    expect((await received).migrationTelemetry!.properties, {
      'reason': 'migration_error',
      'migrated_count': 1,
      'remaining_count': 2,
      'attempts': 3,
      'picker_started': true,
      'bluetooth_permission': 'denied',
      'authorized_count': 4,
      'error': 550,
    });
    expect(requests, 1);
  });

  test('migration telemetry rejects unbounded values and ignores reconnect events', () {
    const event = AccessoryEvent('migrationTelemetry', {
      'reason': _id,
      'migrated_count': -1,
      'remaining_count': 101,
      'attempts': 4,
      'picker_started': 'true',
      'bluetooth_permission': 'Private name',
      'authorized_count': 2.5,
      'error': 'ASErrorDomain:550 Private name',
    });
    expect(event.migrationTelemetry!.properties, {
      'reason': 'unknown',
      'migrated_count': 0,
      'remaining_count': 0,
      'attempts': 0,
      'picker_started': false,
      'bluetooth_permission': 'unknown',
    });
    expect(
        const AccessoryEvent('migrationFinished', {
          'migrated': [_id]
        }).migrationTelemetry,
        isNull);
  });

  test('saved authorization uses the ASK state even for an unmappable descriptor', () async {
    var active = true;
    var state = 'authorized';
    var statusAvailable = true;
    final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [arguments]) async {
          if (method == 'isSupported') return true;
          if (!statusAvailable) throw PlatformException(code: 'unavailable');
          return {
            'active': active,
            'accessories': [
              {'bluetoothId': _id, 'state': state, 'name': 'Private name'},
            ],
          };
        });
    final reports = <Map<String, Object>>[];
    Future<List<BtDevice>> load(String id) => setup.authorizedDevices(
          savedBluetoothId: id,
          onSavedAuthorization: (authorized) =>
              reports.add(ConnectAccessorySavedDevice(savedDeviceAuthorized: authorized).properties),
        );
    expect(await load(_id.toLowerCase()), isEmpty);
    state = 'awaitingAuthorization';
    await load(_id);
    active = false;
    await load(_id);
    active = true;
    await load('');
    statusAvailable = false;
    await load(_id);
    expect(reports, [
      {'saved_device_authorized': true},
      {'saved_device_authorized': false},
    ]);
  });

  test('a listed connect emits one bounded outcome including timeout and stop', () async {
    final device = BtDevice(id: _id, name: 'Private name', type: DeviceType.omi, rssi: 0);
    final reports = <Map<String, Object>>[];
    var connect = Completer<bool>();
    final flow = AccessoryPairingFlow(
      pick: (_) async => AccessoryPick(AccessoryPickOutcome.picked, device: device),
      devices: () async => [device],
      connect: (_) => connect.future,
      connectTimeout: const Duration(milliseconds: 20),
      onListedConnect: (outcome) => reports.add(ConnectAccessoryListedDevice(outcome: outcome).properties),
    );
    addTearDown(flow.dispose);

    final failed = flow.connectChoice(device);
    connect.complete(false);
    await failed;

    connect = Completer<bool>();
    await flow.connectChoice(device);
    connect.complete(true); // A late result cannot change the timeout.

    connect = Completer<bool>();
    final stopped = flow.connectChoice(device);
    await flow.chooseDifferent();
    connect.complete(true);
    await stopped;

    connect = Completer<bool>();
    final picked = flow.pairNew();
    connect.complete(false);
    await picked;

    connect = Completer<bool>();
    final connected = flow.connectChoice(device);
    connect.complete(true);
    await connected;

    expect(reports, [
      {'outcome': 'failed'},
      {'outcome': 'timeout'},
      {'outcome': 'stopped'},
      {'outcome': 'connected'},
    ]);
  });
}
