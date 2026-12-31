import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/logger.dart';
import 'device_discoverer.dart';

typedef ScanDiagnosis = ({DeviceScanEmptyDiagnosisScanOutcome outcome, int peripheralsSeen});

/// BLE discoverer backed by native platform APIs via Pigeon.
/// iOS: CoreBluetooth. Android: BluetoothLeScanner + CompanionDeviceManager.
class NativeBluetoothDiscoverer extends DeviceDiscoverer {
  final BleHostApi _hostApi = BleHostApi();
  Timer? _timeoutTimer;
  Completer<void>? _scanCompleter;

  /// Increments when a scan starts, so a diagnosis can ignore scans from before it was armed.
  static int scanSequence = 0;

  /// Outcome of the latest scan; distinct advertisers are counted only once it completes.
  static final _progress = ValueNotifier<ScanDiagnosis>(
    (outcome: DeviceScanEmptyDiagnosisScanOutcome.notStarted, peripheralsSeen: 0),
  );
  static ValueListenable<ScanDiagnosis> get progress => _progress;
  static ScanDiagnosis get lastScan => _progress.value;

  /// Marks the start of a diagnosis window; a scan already in flight belongs to it.
  static ({int sequence, bool inFlight}) markScanWindow() =>
      (sequence: scanSequence, inFlight: lastScan.outcome == DeviceScanEmptyDiagnosisScanOutcome.unfinished);

  /// The latest scan in the window, or not_started when only scans finished before it exist.
  static ScanDiagnosis scanSince(({int sequence, bool inFlight}) mark) => scanSequence != mark.sequence || mark.inFlight
      ? lastScan
      : (outcome: DeviceScanEmptyDiagnosisScanOutcome.notStarted, peripheralsSeen: 0);

  @override
  String get name => 'NativeBluetooth';

  @override
  bool get isSupported => true;

  @override
  Future<DeviceDiscoveryResult> discover({int timeout = 5}) async {
    scanSequence++;
    _progress.value = (outcome: DeviceScanEmptyDiagnosisScanOutcome.notStarted, peripheralsSeen: 0);
    if (!await BluetoothReadiness.instance.ensureReady(BluetoothUse.discovery)) {
      _progress.value = (outcome: DeviceScanEmptyDiagnosisScanOutcome.blocked, peripheralsSeen: 0);
      return const DeviceDiscoveryResult(devices: [], isBlocked: true);
    }
    final List<BlePeripheral> results = [];
    final heard = <String>{}; // Every advertiser, named or not, for the empty-scan diagnosis.
    final completer = Completer<void>();
    _scanCompleter = completer;

    final previousCallback = BleBridge.instance.peripheralDiscoveredCallback;
    final previousFailure = BleBridge.instance.scanFailedCallback;
    int? failureCode;
    BleBridge.instance.scanFailedCallback = (code) {
      if (completer.isCompleted) return;
      failureCode = code;
      completer.complete();
    };

    BleBridge.instance.peripheralDiscoveredCallback = (BlePeripheral peripheral) {
      heard.add(peripheral.uuid);
      // A reset Bee advertises its service (128-bit or the 16-bit d5c4 form) with
      // no local name, so a name-only gate drops it before _isSupportedPeripheral
      // runs. The original Myna app surfaces the Bee by service, not name, so admit
      // a supported-service match even when the advertisement is nameless.
      if (peripheral.name.isNotEmpty || _isSupportedPeripheral(peripheral)) {
        // Deduplicate by UUID
        results.removeWhere((p) => p.uuid == peripheral.uuid);
        results.add(peripheral);
      }
    };

    try {
      await _hostApi.startScan(timeout, []);

      if (!completer.isCompleted) {
        // Android has accepted the request. Registration can still fail asynchronously.
        _progress.value = (outcome: DeviceScanEmptyDiagnosisScanOutcome.unfinished, peripheralsSeen: 0);
        _timeoutTimer = Timer(Duration(seconds: timeout), completer.complete);
      }
      await completer.future;
      if (failureCode != null) {
        throw PlatformException(code: 'scan_failed', details: failureCode);
      }

      _hostApi.stopScan();

      final devices = results.where(_isSupportedPeripheral).map(_peripheralToDevice).toList()
        ..sort((a, b) => b.rssi.compareTo(a.rssi));

      _progress.value = (outcome: DeviceScanEmptyDiagnosisScanOutcome.completed, peripheralsSeen: heard.length);
      return DeviceDiscoveryResult(devices: devices);
    } catch (error) {
      if (error is PlatformException && error.code == 'scan_blocked') {
        _progress.value = (outcome: DeviceScanEmptyDiagnosisScanOutcome.blocked, peripheralsSeen: 0);
        return const DeviceDiscoveryResult(devices: [], isBlocked: true);
      }
      final outcome = error is PlatformException && error.code == 'scan_failed'
          ? DeviceScanEmptyDiagnosisScanOutcome.scanFailed
          : DeviceScanEmptyDiagnosisScanOutcome.failed;
      _progress.value = (outcome: outcome, peripheralsSeen: 0);
      rethrow;
    } finally {
      _timeoutTimer?.cancel();
      _timeoutTimer = null;
      if (identical(_scanCompleter, completer)) {
        _scanCompleter = null;
      }
      BleBridge.instance.peripheralDiscoveredCallback = previousCallback;
      BleBridge.instance.scanFailedCallback = previousFailure;
    }
  }

  @override
  Future<void> stop() async {
    _timeoutTimer?.cancel();
    _timeoutTimer = null;
    final completer = _scanCompleter;
    if (completer != null && !completer.isCompleted) {
      completer.complete();
    }
    try {
      await _hostApi.stopScan();
    } catch (e) {
      Logger.debug('NativeBluetoothDiscoverer: stop scan error: $e');
    }
  }

  // MARK: - Device type detection (mirrors BtDevice.isSupportedDevice without ScanResult)

  @visibleForTesting
  static bool isSupportedPeripheral(BlePeripheral p) => _isSupportedPeripheral(p);

  @visibleForTesting
  static bool isPlaud(BlePeripheral p) => _isPlaud(p);

  @visibleForTesting
  static BtDevice peripheralToDevice(BlePeripheral p) => _peripheralToDevice(p);

  static bool _isSupportedPeripheral(BlePeripheral p) {
    return _isBee(p) || _isPlaud(p) || _isFieldy(p) || _isFriendPendant(p) || _isLimitless(p) || _isOmi(p);
  }

  static bool _isBee(BlePeripheral p) {
    // A Bee may advertise its service in the 128-bit or the 16-bit (D5C4) form.
    return p.name.toLowerCase().contains('bee') ||
        _hasService(p, beeServiceUuid) ||
        _hasService(p, 'd5c4') ||
        _hasService(p, '0000d5c4-0000-1000-8000-00805f9b34fb');
  }

  static bool _isPlaud(BlePeripheral p) {
    final name = p.name.toLowerCase();
    return name.startsWith('plaud') || name.contains('notepin') || _hasService(p, plaudServiceUuid);
  }

  static bool _isFieldy(BlePeripheral p) {
    final name = p.name.toLowerCase();
    return name == 'compass' || name == 'fieldy' || _hasService(p, fieldyServiceUuid);
  }

  static bool _isFriendPendant(BlePeripheral p) {
    return p.name.toLowerCase().startsWith('friend_') || _hasService(p, friendPendantServiceUuid);
  }

  static bool _isLimitless(BlePeripheral p) {
    final name = p.name.toLowerCase();
    return name.contains('limitless') || name.contains('pendant') || _hasService(p, limitlessServiceUuid);
  }

  static bool _isOmi(BlePeripheral p) {
    return _hasService(p, omiServiceUuid);
  }

  static bool _hasService(BlePeripheral p, String serviceUuid) {
    final target = serviceUuid.toLowerCase();
    return p.serviceUuids.any((uuid) => uuid.toLowerCase() == target);
  }

  static BtDevice _peripheralToDevice(BlePeripheral p) {
    DeviceType type;
    // The Omi service identifies the device even when the name contains
    // another brand (for example, the short hardware ID in "Omi BEEF").
    if (_isOmi(p)) {
      type = DeviceType.omi;
    } else if (_isBee(p)) {
      type = DeviceType.bee;
    } else if (_isPlaud(p)) {
      type = DeviceType.plaud;
    } else if (_isFieldy(p)) {
      type = DeviceType.fieldy;
    } else if (_isFriendPendant(p)) {
      type = DeviceType.friendPendant;
    } else if (_isLimitless(p)) {
      type = DeviceType.limitless;
    } else {
      type = DeviceType.omi;
    }

    // A reset Bee advertises its service with no local name, so it is admitted
    // by service above but would otherwise show a blank row. Give it a plain
    // fallback name; every other device keeps whatever it advertised.
    final name = p.name.isEmpty && type == DeviceType.bee ? 'Bee' : p.name;

    return BtDevice(
      name: name,
      id: p.uuid,
      type: type,
      rssi: p.rssi,
      locator: DeviceLocator.bluetooth(deviceId: p.uuid),
    );
  }
}
