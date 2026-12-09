import 'dart:async';
import 'package:flutter/foundation.dart' show TargetPlatform;
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

/// Closed reasons `OmiBleManager.startScan` reports before it scans.
/// `no_adapter` and `scanner_unavailable` stay distinct from radio-off so the
/// funnel can see those quiet returns. The user-facing copy can still match
/// Bluetooth off.
DevicePairingBlockedReason? pairingBlockFromNativeScan(String reason) {
  return switch (reason) {
    'nearby_devices_denied' => DevicePairingBlockedReason.nearbyDevicesDenied,
    'bluetooth_off' => DevicePairingBlockedReason.bluetoothOff,
    'no_adapter' => DevicePairingBlockedReason.noAdapter,
    'scanner_unavailable' => DevicePairingBlockedReason.scannerUnavailable,
    _ => null,
  };
}

/// Block that stops a Connect scan before native discovery starts.
/// Android 12+ runtime Bluetooth denial is the Nearby devices prompt.
/// Android 11 and older still need location. iOS denial is Bluetooth.
DevicePairingBlockedReason? pairingBlockBeforeScan({
  required bool isAndroid,
  required int androidSdk,
  required bool bluetoothGranted,
  required bool locationGranted,
  required bool adapterOff,
}) {
  if (!bluetoothGranted) {
    if (isAndroid && androidSdk >= 31) return DevicePairingBlockedReason.nearbyDevicesDenied;
    return DevicePairingBlockedReason.bluetoothPermissionDenied;
  }
  if (isAndroid && androidSdk > 0 && androidSdk <= 30 && !locationGranted) {
    return DevicePairingBlockedReason.locationPermissionMissing;
  }
  if (adapterOff) return DevicePairingBlockedReason.bluetoothOff;
  return null;
}

/// Android: shows the system prompt to turn Bluetooth on (the request the shared guidance dialog
/// makes) and resolves true once the radio is on. An adapter still turning on gets [settle] to
/// finish; a refusal or a missing prompt resolves false.
Future<bool> turnOnBluetoothForPairing(BluetoothReadiness readiness,
    {Duration settle = const Duration(seconds: 3)}) async {
  if (await readiness.requestEnable(BluetoothUse.discovery)) return true;
  if (readiness.state != BluetoothAdapterState.resetting) return false;
  final on = Completer<bool>();
  void listener() {
    if (readiness.state == BluetoothAdapterState.on && !on.isCompleted) on.complete(true);
  }

  readiness.addListener(listener);
  try {
    return await on.future.timeout(settle, onTimeout: () => readiness.state == BluetoothAdapterState.on);
  } finally {
    readiness.removeListener(listener);
  }
}

/// Major iOS version from `systemVersion` (`"18.1.2"` → 18). Unparseable is 0.
int iosMajorVersion(String systemVersion) {
  final major = int.tryParse(systemVersion.split('.').first.trim());
  if (major == null || major < 0) return 0;
  return major;
}

const int deviceScanEmptyAfterSeconds = 10;

bool shouldReportEmptyDeviceScan({required int deviceCount}) => deviceCount == 0;

DeviceConnectFailedErrorClass classifyDeviceConnectError(Object error) {
  if (error is StateError) return DeviceConnectFailedErrorClass.initializationFailed;
  final text = error.toString().toLowerCase();
  if (text.contains('timeout')) return DeviceConnectFailedErrorClass.timeout;
  if (text.contains('bluetooth') &&
      (text.contains('off') || text.contains('unavailable') || text.contains('adapter'))) {
    return DeviceConnectFailedErrorClass.bluetoothOff;
  }
  if (text.contains('permission') || text.contains('unauthorized')) {
    return DeviceConnectFailedErrorClass.permissionDenied;
  }
  if (text.contains('not found') || text.contains('notfound')) return DeviceConnectFailedErrorClass.notFound;
  return DeviceConnectFailedErrorClass.unknown;
}

DeviceConnectFailureShownFailureReason blockedFailureReason(DevicePairingBlockedReason reason,
    {BluetoothAdapterState? adapterState}) {
  // Historical blocked telemetry groups unsupported/resetting/unknown with off.
  // Only the actual off state warrants turn-on guidance in the new UI.
  if (reason == DevicePairingBlockedReason.bluetoothOff &&
      adapterState != null &&
      adapterState != BluetoothAdapterState.off) {
    return DeviceConnectFailureShownFailureReason.unknown;
  }
  return switch (reason) {
    DevicePairingBlockedReason.bluetoothOff => DeviceConnectFailureShownFailureReason.bluetoothOff,
    DevicePairingBlockedReason.bluetoothPermissionDenied =>
      DeviceConnectFailureShownFailureReason.bluetoothPermissionDenied,
    DevicePairingBlockedReason.nearbyDevicesDenied => DeviceConnectFailureShownFailureReason.nearbyDevicesDenied,
    DevicePairingBlockedReason.locationPermissionMissing =>
      DeviceConnectFailureShownFailureReason.locationPermissionMissing,
    _ => DeviceConnectFailureShownFailureReason.unknown,
  };
}

/// The service's null/incomplete connection result cannot distinguish a
/// timeout, missing device or dropped link. Keep one reachability bucket and
/// use the existing stale-bond latch for the distinct Bluetooth-settings action.
DeviceConnectFailureShownFailureReason connectFailureReason(Object error, {bool staleBond = false}) {
  if (error is BluetoothAdapterUnavailableException) {
    return switch (error.state) {
      BluetoothAdapterState.off => DeviceConnectFailureShownFailureReason.bluetoothOff,
      BluetoothAdapterState.unauthorized => DeviceConnectFailureShownFailureReason.bluetoothPermissionDenied,
      _ => DeviceConnectFailureShownFailureReason.unknown,
    };
  }
  if (staleBond) return DeviceConnectFailureShownFailureReason.staleBond;
  if (error is TimeoutException || (error is StateError && error.message == 'Device initialization did not complete')) {
    return DeviceConnectFailureShownFailureReason.notFoundOrDropped;
  }
  return DeviceConnectFailureShownFailureReason.unknown;
}

/// Android only, and only while the adapter is not on: an "on" adapter has nothing to turn on.
bool offerBluetoothTurnOn(TargetPlatform platform, BluetoothAdapterState state) =>
    platform == TargetPlatform.android && state != BluetoothAdapterState.on;
