import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/services/devices/saved_pendant_reconnect.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/secure_link.dart';

/// Callback signature for characteristic value updates.
typedef CharacteristicValueCallback = void Function(String serviceUuid, String characteristicUuid, Uint8List value);

/// Resolves a normalized characteristic route once for one native batch.
typedef CharacteristicBatchRouter = ValueChanged<Uint8List> Function(String serviceUuid, String characteristicUuid);

/// Callback signature for connection state changes
typedef ConnectionStateCallback = void Function(bool connected, String? error);

/// Callback signature for device ready (connected + services + bonded + MTU done).
typedef DeviceReadyCallback = void Function(List<BleService> services);

/// Callback signature for RSSI updates (diagnostics).
typedef RssiUpdateCallback = void Function(int rssi);

/// Singleton bridge that implements BleFlutterApi (Pigeon) and dispatches
/// native BLE events to registered listeners (NativeBleTransport instances).
class BleBridge implements BleFlutterApi {
  static final BleBridge instance = BleBridge._();

  BleBridge._();

  @override
  void onSavedReconnect(String peripheralUuid, int attempt, String result, int disconnectedMs) {
    recordSavedReconnect('native_retry', attempt, result, disconnectedMs);
  }

  final Map<String, CharacteristicValueCallback> _characteristicCallbacks = {};
  final Map<String, CharacteristicBatchRouter> _characteristicBatchRouters = {};
  final Map<String, ConnectionStateCallback> _disconnectCallbacks = {};
  final Map<String, DeviceReadyCallback> _deviceReadyCallbacks = {};
  final Map<String, Object> _peripheralOwners = {};
  final Map<String, RssiUpdateCallback> _rssiCallbacks = {};
  final Map<String, CaptureIngressHealth> _ingressHealth = {};
  final Set<String> _nativeIngressOwners = {};
  final Set<String> _recoveryDisconnects = {};
  final Set<String> _unexpectedDisconnects = {};
  final Map<String, int> _connectionRevisions = {};

  bool nativeOwnsIngress(String deviceId) => _nativeIngressOwners.contains(deviceId.toUpperCase());
  bool preservesCaptureIntent(String deviceId) => _recoveryDisconnects.contains(deviceId.toUpperCase());
  bool allowsRecordingReconnect(String deviceId) => _unexpectedDisconnects.contains(deviceId.toUpperCase());

  void setNativeIngressOwner(String deviceId, bool authorized) {
    final key = deviceId.toUpperCase();
    authorized ? _nativeIngressOwners.add(key) : _nativeIngressOwners.remove(key);
    _notifyIngressListeners();
  }

  final Set<VoidCallback> _ingressListeners = {};
  final Map<String, Timer> _ingressExpiryTimers = {};

  void _invalidateIngress(String key) {
    _ingressExpiryTimers.remove(key)?.cancel();
    _ingressHealth.remove(key);
    _notifyIngressListeners();
  }

  void _notifyIngressListeners() {
    for (final listener in List.of(_ingressListeners)) {
      listener();
    }
  }

  CaptureIngressHealth? ingressHealth(String deviceId) => _ingressHealth[deviceId.toUpperCase()];

  /// Support export is an allowlist, never the native raw snapshot. There is no
  /// capture-health history ring; absence is unknown, not an empty health claim.
  Map<String, dynamic>? diagnosticsCaptureHealth(String deviceId, {DateTime? observedAt}) {
    final health = ingressHealth(deviceId);
    if (health == null) return null;
    final now = observedAt ?? DateTime.now();
    return {
      'observed_at_ms': now.millisecondsSinceEpoch,
      'phase': health.phase,
      'generation': health.generation,
      'reason': health.reason,
      'valid_until_ms': health.validUntilMs,
      'subscription_confirmed': health.subscriptionConfirmed,
      'unverified_since_ms': health.unverifiedSinceMs,
      'last_audio_at_ms': health.lastAudioAtMs,
      'recovery_outcome': health.recoveryOutcome,
      'recovery_spent': health.recoverySpent,
      'reconnect_spent': health.reconnectSpent,
      'verified': health.verifiedAt(now),
      'audio_lease_valid': health.audioLeaseValid(now),
    };
  }

  void addIngressListener(VoidCallback listener) => _ingressListeners.add(listener);
  void removeIngressListener(VoidCallback listener) => _ingressListeners.remove(listener);

  @override
  void onCaptureHealth(String peripheralUuid, String snapshot) {
    final key = peripheralUuid.toUpperCase();
    final health = CaptureIngressHealth.parse(snapshot);
    _ingressExpiryTimers.remove(key)?.cancel();
    if (health == null) {
      _ingressHealth.remove(key);
    } else {
      _ingressHealth[key] = health;
      if (health.verifiedAt(DateTime.now())) {
        // Presentation lease only. Native owns all recovery radio effects.
        _ingressExpiryTimers[key] = Timer(
          Duration(milliseconds: health.validUntilMs - DateTime.now().millisecondsSinceEpoch),
          _notifyIngressListeners,
        );
      }
    }
    _notifyIngressListeners();
  }

  final Set<void Function(String state)> _bluetoothStateListeners = {};
  final Set<void Function(String reason)> _scanBlockedListeners = {};
  void Function(BlePeripheral peripheral)? peripheralDiscoveredCallback;
  void Function(List<String> peripheralUuids)? stateRestoredCallback;

  /// A pairing failed on [peripheralUuid] (uppercased). Only that device's
  /// recovery is affected.
  void Function(String peripheralUuid, PairingLoss loss)? pairingLostCallback;

  /// Pendants whose firmware requires a bonded, encrypted link. Persisted, so
  /// a native pairing failure on a cold launch selects the pendant guidance
  /// before Dart has read the pendant's features.
  static const _bondedLinkPendantsKey = 'bondedLinkPendants';
  Set<String>? _bondedLinkPendantsCache;
  Set<String> get _bondedLinkPendants => _bondedLinkPendantsCache ??=
      SharedPreferencesUtil().getStringList(_bondedLinkPendantsKey).map((id) => id.toUpperCase()).toSet();

  void markBondedLinkPendant(String peripheralUuid) {
    if (_bondedLinkPendants.add(peripheralUuid.toUpperCase())) {
      unawaited(SharedPreferencesUtil().saveStringList(_bondedLinkPendantsKey, _bondedLinkPendants.toList()));
    }
  }

  bool isBondedLinkPendant(String peripheralUuid) => _bondedLinkPendants.contains(peripheralUuid.toUpperCase());

  @visibleForTesting
  void resetBondedLinkPendantsForTest() => _bondedLinkPendantsCache = null;

  /// A pairing failure that Dart observed on its secure-link gate.
  void reportPairingLoss(String peripheralUuid, PairingLoss loss) =>
      pairingLostCallback?.call(peripheralUuid.toUpperCase(), loss);

  final List<void Function(String fileName)> _batchRecordingFinalizedListeners = [];

  void addBatchRecordingFinalizedListener(void Function(String fileName) cb) =>
      _batchRecordingFinalizedListeners.add(cb);

  void removeBatchRecordingFinalizedListener(void Function(String fileName) cb) =>
      _batchRecordingFinalizedListeners.remove(cb);

  /// Registers a listener for adapter-state changes without taking ownership of
  /// the bridge's other BLE callbacks. Returns a disposer so short-lived UI and
  /// service consumers cannot leave stale listeners behind.
  VoidCallback addBluetoothStateListener(void Function(String state) listener) {
    _bluetoothStateListeners.add(listener);
    return () => _bluetoothStateListeners.remove(listener);
  }

  /// Android scan attempts that returned before discovery started.
  VoidCallback addScanBlockedListener(void Function(String reason) listener) {
    _scanBlockedListeners.add(listener);
    return () => _scanBlockedListeners.remove(listener);
  }

  /// Routes this peripheral's native events to the caller, replacing any
  /// previous owner. Returns a disposer that unregisters only while the caller
  /// still owns the peripheral: a retired transport disposed after its
  /// replacement registered must not silence the replacement's device-ready.
  VoidCallback registerPeripheral({
    required String peripheralUuid,
    CharacteristicValueCallback? onCharacteristicValue,
    CharacteristicBatchRouter? prepareCharacteristicBatch,
    ConnectionStateCallback? onConnectionState,
    DeviceReadyCallback? onDeviceReady,
  }) {
    final key = peripheralUuid.toUpperCase();
    final owner = Object();
    _peripheralOwners[key] = owner;
    _characteristicCallbacks.remove(key);
    _characteristicBatchRouters.remove(key);
    _disconnectCallbacks.remove(key);
    _deviceReadyCallbacks.remove(key);
    if (onCharacteristicValue != null) _characteristicCallbacks[key] = onCharacteristicValue;
    if (prepareCharacteristicBatch != null) _characteristicBatchRouters[key] = prepareCharacteristicBatch;
    if (onConnectionState != null) _disconnectCallbacks[key] = onConnectionState;
    if (onDeviceReady != null) _deviceReadyCallbacks[key] = onDeviceReady;
    return () {
      if (identical(_peripheralOwners[key], owner)) _unregisterPeripheral(key);
    };
  }

  void registerRssiCallback(String peripheralUuid, RssiUpdateCallback callback) {
    _rssiCallbacks[peripheralUuid.toUpperCase()] = callback;
  }

  void unregisterRssiCallback(String peripheralUuid) {
    _rssiCallbacks.remove(peripheralUuid.toUpperCase());
  }

  @visibleForTesting
  void clearPeripheralForTesting(String peripheralUuid) => _unregisterPeripheral(peripheralUuid.toUpperCase());

  void _unregisterPeripheral(String key) {
    _peripheralOwners.remove(key);
    _connectionRevisions[key] = (_connectionRevisions[key] ?? 0) + 1;
    _characteristicCallbacks.remove(key);
    _characteristicBatchRouters.remove(key);
    _disconnectCallbacks.remove(key);
    _deviceReadyCallbacks.remove(key);
    _nativeIngressOwners.remove(key);
    _recoveryDisconnects.remove(key);
    _unexpectedDisconnects.remove(key);
    _invalidateIngress(key);
  }

  @override
  void onBluetoothStateChanged(String state) {
    for (final listener in List.of(_bluetoothStateListeners)) {
      listener(state);
    }
  }

  @override
  void onScanBlocked(String reason) {
    for (final listener in List.of(_scanBlockedListeners)) {
      listener(reason);
    }
  }

  @override
  void onPeripheralDiscovered(BlePeripheral peripheral) {
    peripheralDiscoveredCallback?.call(peripheral);
  }

  @override
  void onDeviceReady(String peripheralUuid, List<BleService> services) {
    final key = peripheralUuid.toUpperCase();
    _connectionRevisions[key] = (_connectionRevisions[key] ?? 0) + 1;
    _recoveryDisconnects.remove(key);
    _unexpectedDisconnects.remove(key);
    if (_ingressHealth[key]?.reason != CaptureIngressHealth.cccdRecoveryReason) _invalidateIngress(key);
    _deviceReadyCallbacks[key]?.call(services);
  }

  @override
  Future<void> onPeripheralDisconnected(String peripheralUuid, String? error) async {
    final key = peripheralUuid.toUpperCase();
    final cccdRecovery = error == 'cccd_timeout' || error == 'cccd_timeout_exhausted';
    // Native supplies stable iOS reasons; Android carries the HCI status.
    // Unknown, manual, adapter-off and pairing failures never retain identity.
    const reconnectReasons = {
      'connection_timeout',
      'remote_device_terminated',
      'gatt_status_8',
      'gatt_status_34',
      'gatt_status_19',
    };
    if (reconnectReasons.contains(error)) {
      _unexpectedDisconnects.add(key);
    } else {
      _unexpectedDisconnects.remove(key);
    }
    if (error == 'capture_recovery' || cccdRecovery) {
      _recoveryDisconnects.add(key);
    } else {
      _recoveryDisconnects.remove(key);
    }
    final revision = (_connectionRevisions[key] ?? 0) + 1;
    _connectionRevisions[key] = revision;
    // Disconnect notification must not wait for optional telemetry storage.
    if (!cccdRecovery) _invalidateIngress(key);
    _disconnectCallbacks[key]?.call(false, error);
    final loss = pairingLossFromDisconnectReason(error);
    if (loss != null) {
      // Only the CV1 secure-link flow refuses or cancels a pairing natively.
      if (loss != PairingLoss.staleKey) markBondedLinkPendant(key);
      pairingLostCallback?.call(key, loss);
    }
    try {
      // Without a binding, no native diagnostics channel exists. Fail here
      // synchronously so disconnect listeners keep their original ordering.
      ServicesBinding.instance;
      final raw = await BleHostApi().getExtendedDeviceDiagnostics(peripheralUuid);
      if (_connectionRevisions[key] != revision) return;
      final start = (jsonDecode(raw) as Map)['audio_outage_started_at'] as num?;
      if (start != null && start > 0) {
        await DeviceHealthTelemetry.recordOutage(peripheralUuid,
            at: DateTime.fromMillisecondsSinceEpoch(start.toInt()));
      }
    } catch (_) {
      // Native has already durably recorded the start; import it on emission.
    }
  }

  @override
  void onCharacteristicValueUpdated(
    String peripheralUuid,
    String serviceUuid,
    String characteristicUuid,
    Uint8List value,
  ) {
    final key = peripheralUuid.toUpperCase();
    if (characteristicUuid.toLowerCase() == audioDataStreamCharacteristicUuid && value.length >= 3) {
      unawaited(DeviceHealthTelemetry.recordRecovery(peripheralUuid));
    }
    _characteristicCallbacks[key]?.call(serviceUuid, characteristicUuid, value);
  }

  @override
  void onRssiUpdate(String peripheralUuid, int rssi) {
    _rssiCallbacks[peripheralUuid.toUpperCase()]?.call(rssi);
  }

  @override
  void onCharacteristicValuesBatched(
    String peripheralUuid,
    String serviceUuid,
    String characteristicUuid,
    List<Uint8List> values,
  ) {
    if (values.isEmpty) return;
    final key = peripheralUuid.toUpperCase();
    final owner = _peripheralOwners[key];
    final characteristicKey = characteristicUuid.toLowerCase();
    final receiveBatchValue = _characteristicBatchRouters[key]?.call(serviceUuid.toLowerCase(), characteristicKey);
    final receiveValue = _characteristicCallbacks[key];
    var shouldRecordRecovery = characteristicKey == audioDataStreamCharacteristicUuid;
    for (final value in values) {
      if (!identical(_peripheralOwners[key], owner)) return;
      if (shouldRecordRecovery && value.length >= 3) {
        shouldRecordRecovery = false;
        unawaited(DeviceHealthTelemetry.recordRecovery(peripheralUuid));
      }
      if (receiveBatchValue != null) {
        receiveBatchValue(value);
      } else {
        receiveValue?.call(serviceUuid, characteristicUuid, value);
      }
    }
  }

  @override
  void onStateRestored(List<String> peripheralUuids) {
    Logger.debug('BleBridge: State restored for ${peripheralUuids.length} peripherals');
    stateRestoredCallback?.call(peripheralUuids);
  }

  @override
  void onBatchRecordingFinalized(String fileName) {
    debugPrint(
      'BleBridge: batch recording finalized: $fileName (${_batchRecordingFinalizedListeners.length} listeners)',
    );
    for (final cb in List.of(_batchRecordingFinalizedListeners)) {
      cb(fileName);
    }
  }
}
