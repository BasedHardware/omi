import 'package:flutter/foundation.dart' show TargetPlatform;
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/services/devices/pairing_failure.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

void main() {
  test('Turn On Bluetooth is offered on Android only while the adapter is not on', () {
    expect(offerBluetoothTurnOn(TargetPlatform.android, BluetoothAdapterState.off), isTrue);
    expect(offerBluetoothTurnOn(TargetPlatform.android, BluetoothAdapterState.unknown), isTrue);
    // Accepted the shared dialog or flipped Quick Settings while the card was up.
    expect(offerBluetoothTurnOn(TargetPlatform.android, BluetoothAdapterState.on), isFalse);
    expect(offerBluetoothTurnOn(TargetPlatform.iOS, BluetoothAdapterState.off), isFalse);
  });

  test('pairing blocks split Android location, Nearby devices, Bluetooth, and radio-off', () {
    expect(
      pairingBlockBeforeScan(
        isAndroid: true,
        androidSdk: 30,
        bluetoothGranted: true,
        locationGranted: false,
        adapterOff: false,
      ),
      DevicePairingBlockedReason.locationPermissionMissing,
    );
    expect(
      pairingBlockBeforeScan(
        isAndroid: true,
        androidSdk: 31,
        bluetoothGranted: false,
        locationGranted: true,
        adapterOff: false,
      ),
      DevicePairingBlockedReason.nearbyDevicesDenied,
    );
    expect(
      pairingBlockBeforeScan(
        isAndroid: false,
        androidSdk: 0,
        bluetoothGranted: false,
        locationGranted: true,
        adapterOff: false,
      ),
      DevicePairingBlockedReason.bluetoothPermissionDenied,
    );
    expect(
      pairingBlockBeforeScan(
        isAndroid: true,
        androidSdk: 30,
        bluetoothGranted: true,
        locationGranted: true,
        adapterOff: true,
      ),
      DevicePairingBlockedReason.bluetoothOff,
    );
    expect(
      pairingBlockBeforeScan(
        isAndroid: false,
        androidSdk: 0,
        bluetoothGranted: true,
        locationGranted: true,
        adapterOff: false,
      ),
      isNull,
    );
  });

  test('native quiet scan returns stay distinct from radio-off', () {
    expect(pairingBlockFromNativeScan('nearby_devices_denied'), DevicePairingBlockedReason.nearbyDevicesDenied);
    expect(pairingBlockFromNativeScan('bluetooth_off'), DevicePairingBlockedReason.bluetoothOff);
    expect(pairingBlockFromNativeScan('no_adapter'), DevicePairingBlockedReason.noAdapter);
    expect(pairingBlockFromNativeScan('scanner_unavailable'), DevicePairingBlockedReason.scannerUnavailable);
    expect(pairingBlockFromNativeScan('something_else'), isNull);
  });

  test('ios major version and empty-scan timing are closed integers', () {
    expect(iosMajorVersion('18.1.2'), 18);
    expect(iosMajorVersion(''), 0);
    expect(deviceScanEmptyAfterSeconds, 10);
    expect(shouldReportEmptyDeviceScan(deviceCount: 0), isTrue);
    expect(shouldReportEmptyDeviceScan(deviceCount: 1), isFalse);
  });

  test('connect failures use a closed error class', () {
    expect(classifyDeviceConnectError(StateError('init')), DeviceConnectFailedErrorClass.initializationFailed);
    expect(classifyDeviceConnectError(Exception('connection timeout')), DeviceConnectFailedErrorClass.timeout);
    expect(classifyDeviceConnectError(Exception('bluetooth adapter off')), DeviceConnectFailedErrorClass.bluetoothOff);
    expect(classifyDeviceConnectError(Exception('permission denied')), DeviceConnectFailedErrorClass.permissionDenied);
    expect(classifyDeviceConnectError(Exception('device not found')), DeviceConnectFailedErrorClass.notFound);
    expect(classifyDeviceConnectError(Exception('boom')), DeviceConnectFailedErrorClass.unknown);
  });

  test('BleBridge delivers Android scan-blocked reasons and drops removed listeners', () {
    final reasons = <String>[];
    final remove = BleBridge.instance.addScanBlockedListener(reasons.add);
    BleBridge.instance.onScanBlocked('bluetooth_off');
    remove();
    BleBridge.instance.onScanBlocked('no_adapter');
    expect(reasons, ['bluetooth_off']);
  });

  group('turnOnBluetoothForPairing', () {
    BluetoothReadiness readiness(List<String> states, {void Function()? onRequest}) {
      var i = 0;
      return BluetoothReadiness(
        readState: () async => states[i < states.length - 1 ? i++ : i],
        requestEnable: () async {
          onRequest?.call();
          return true;
        },
        observeBridge: false,
      );
    }

    test('asks the system once and resolves true when Bluetooth reads on', () async {
      var requests = 0;
      final r = readiness(['on'], onRequest: () => requests++);
      expect(await turnOnBluetoothForPairing(r), isTrue);
      expect(requests, 1);
      expect(r.state, BluetoothAdapterState.on);
    });

    test('a declined prompt resolves false and leaves no guidance to reopen', () async {
      final r = readiness(['off']);
      expect(await turnOnBluetoothForPairing(r), isFalse);
      expect(r.guidance, isNull);
    });

    test('an adapter still turning on counts once the native state reports on', () async {
      final r = readiness(['resetting']);
      final result = turnOnBluetoothForPairing(r, settle: const Duration(seconds: 5));
      await Future<void>.delayed(Duration.zero);
      r.onNativeStateChangedForTesting('on');
      expect(await result, isTrue);
    });

    test('an adapter that never finishes turning on resolves false after the settle window', () async {
      final r = readiness(['resetting']);
      expect(await turnOnBluetoothForPairing(r, settle: const Duration(milliseconds: 20)), isFalse);
    });

    test('a failing native call resolves false', () async {
      final r = BluetoothReadiness(
        readState: () async => 'off',
        requestEnable: () async => throw Exception('no activity'),
        observeBridge: false,
      );
      expect(await turnOnBluetoothForPairing(r), isFalse);
    });
  });
}
