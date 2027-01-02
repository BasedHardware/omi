import 'dart:async';
import 'dart:io';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter/foundation.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/utils/logger.dart';

enum BluetoothAdapterState { on, off, unauthorized, unsupported, resetting, unknown }

enum BluetoothUse { discovery, connection }

/// A user-actionable adapter problem. Permissions and radio power are distinct:
/// a granted Bluetooth permission does not mean the adapter is switched on.
class BluetoothGuidance {
  final int id;
  final BluetoothAdapterState state;
  final BluetoothUse use;

  const BluetoothGuidance({required this.id, required this.state, required this.use});
}

/// Thrown after guidance has been published so callers cannot mistake a blocked
/// connection attempt for a successfully created transport.
class BluetoothAdapterUnavailableException implements Exception {
  final BluetoothAdapterState state;

  const BluetoothAdapterUnavailableException(this.state);

  @override
  String toString() => 'Bluetooth adapter is unavailable: $state';
}

/// Shared adapter readiness boundary for BLE discovery and connection attempts.
///
/// Native callbacks are treated as updates, while every user-visible operation
/// queries the authoritative native state immediately before it starts. This
/// avoids relying on a startup callback that can arrive before Dart is ready.
class BluetoothReadiness extends ChangeNotifier {
  BluetoothReadiness({
    Future<String> Function()? readState,
    Future<bool> Function()? requestEnable,
    Future<BluetoothAdapterState?> Function(BluetoothUse use)? permissionState,
    Future<bool> Function()? accessorySetupActive,
    Duration accessoryCentralWait = const Duration(seconds: 8),
    Duration accessoryCentralPoll = const Duration(milliseconds: 250),
    bool observeBridge = true,
  })  : _accessoryCentralWait = accessoryCentralWait,
        _accessoryCentralPoll = accessoryCentralPoll,
        _readState = readState ?? (() => BleHostApi().getBluetoothState()),
        _requestEnable = requestEnable ?? (() => BleHostApi().enableBluetooth()),
        _permissionState = permissionState,
        _accessorySetupActive = accessorySetupActive ?? (() => AccessorySetup.instance.isActive()) {
    if (observeBridge) {
      _removeBridgeListener = BleBridge.instance.addBluetoothStateListener(_onNativeStateChanged);
    }
  }

  static final BluetoothReadiness instance = BluetoothReadiness();

  final Future<String> Function() _readState;
  final Future<bool> Function() _requestEnable;
  final Future<BluetoothAdapterState?> Function(BluetoothUse use)? _permissionState;
  final Future<bool> Function() _accessorySetupActive;

  /// How long a check under AccessorySetupKit waits for a central that does not exist yet. At launch
  /// the native central is created only once the accessory session activated or migration ended
  /// (up to its 5 s activation timeout); until then the state reads `unknown`, and failing at once
  /// sent the launch reconnect of a saved pendant into its retry backoff (SCA-6563).
  final Duration _accessoryCentralWait;
  final Duration _accessoryCentralPoll;
  VoidCallback? _removeBridgeListener;

  BluetoothAdapterState _state = BluetoothAdapterState.unknown;
  BluetoothGuidance? _guidance;
  BluetoothAdapterState? _dismissedBlockedState;
  int _nextGuidanceId = 0;

  BluetoothAdapterState get state => _state;
  BluetoothGuidance? get guidance => _guidance;

  static BluetoothAdapterState parse(String value) => switch (value) {
        'on' => BluetoothAdapterState.on,
        'off' => BluetoothAdapterState.off,
        'unauthorized' => BluetoothAdapterState.unauthorized,
        'unsupported' => BluetoothAdapterState.unsupported,
        // Android's bridge reports both power transitions as resetting.
        'turning_on' || 'turning_off' || 'resetting' => BluetoothAdapterState.resetting,
        'unavailable' => BluetoothAdapterState.unknown,
        _ => BluetoothAdapterState.unknown,
      };

  /// Returns false and publishes one deduplicated guidance event when BLE is
  /// unavailable. Call this directly before beginning a BLE operation.
  ///
  /// iOS 18+ with AccessorySetupKit ([AccessorySetup.isActive]): the app has no Bluetooth permission
  /// (iOS lists its devices under Settings → the app → Accessories, and asking returns denied without
  /// a prompt), so readiness is the native central's own state. Unauthorized or not-yet-known there
  /// means "no device authorized yet", which only the accessory picker fixes: it publishes no
  /// "Open Settings" guidance. Bluetooth switched off still does. A central still being created reads
  /// `unknown`: the check waits up to [_accessoryCentralWait] for its first state before giving up.
  Future<bool> ensureReady(BluetoothUse use, {bool showGuidance = true}) async {
    // Android pairing owns its inline recovery. A global prompt would cover the card.
    final guidanceUse = showGuidance ? use : null;
    try {
      final accessorySetup = await _accessorySetupActive();
      if (!accessorySetup) {
        final permissionState = await (_permissionState?.call(use) ?? _currentPermissionState(use));
        if (permissionState != null) {
          _applyState(permissionState, use: guidanceUse);
          return false;
        }
      }
      var next = parse(await _readState());
      if (accessorySetup && next == BluetoothAdapterState.unknown) next = await _awaitAccessoryCentral();
      if (accessorySetup && (next == BluetoothAdapterState.unauthorized || next == BluetoothAdapterState.unknown)) {
        _applyState(next);
        return false;
      }
      _applyState(next, use: guidanceUse);
      return _state == BluetoothAdapterState.on;
    } catch (error, stackTrace) {
      Logger.warning('Bluetooth readiness check failed: $error');
      Logger.debug('$stackTrace');
      _applyState(BluetoothAdapterState.unknown, use: guidanceUse);
      return false;
    }
  }

  /// Re-reads the native state until it is known, at most [_accessoryCentralWait]. Counted in polls,
  /// not wall time, so a suspended app cannot stretch or skip the bound.
  Future<BluetoothAdapterState> _awaitAccessoryCentral() async {
    final polls = _accessoryCentralPoll <= Duration.zero
        ? 0
        : _accessoryCentralWait.inMicroseconds ~/ _accessoryCentralPoll.inMicroseconds;
    var next = BluetoothAdapterState.unknown;
    for (var i = 0; i < polls && next == BluetoothAdapterState.unknown; i++) {
      await Future<void>.delayed(_accessoryCentralPoll);
      next = parse(await _readState());
    }
    return next;
  }

  Future<BluetoothAdapterState?> _currentPermissionState(BluetoothUse use) async {
    if (Platform.isIOS) {
      return await Permission.bluetooth.isGranted ? null : BluetoothAdapterState.unauthorized;
    }
    if (!Platform.isAndroid) return null;

    final sdk = (await DeviceInfoPlugin().androidInfo).version.sdkInt;
    if (sdk < 31) {
      return use == BluetoothUse.discovery && !await Permission.locationWhenInUse.isGranted
          ? BluetoothAdapterState.unauthorized
          : null;
    }
    final connectGranted = await Permission.bluetoothConnect.isGranted;
    final scanGranted = use == BluetoothUse.discovery ? await Permission.bluetoothScan.isGranted : true;
    return connectGranted && scanGranted ? null : BluetoothAdapterState.unauthorized;
  }

  /// An explicit tap may always request again, even after dismissing automatic guidance.
  /// Android opens the platform enable prompt. iOS reports false; its dialog
  /// explains that the user must switch Bluetooth on outside the app.
  Future<bool> requestEnable(BluetoothUse use) async {
    try {
      await _requestEnable();
    } catch (error, stackTrace) {
      Logger.warning('Bluetooth enable request failed: $error');
      Logger.debug('$stackTrace');
    }

    try {
      final next = parse(await _readState());
      if (next == BluetoothAdapterState.on) {
        _applyState(next, use: use);
      } else {
        // The system prompt was cancelled or declined. Suppress the same
        // guidance until the adapter changes state so it cannot immediately
        // reopen after the user dismisses the platform prompt.
        _dismissedBlockedState = next;
        _guidance = null;
        _applyState(next);
        notifyListeners();
      }
    } catch (error, stackTrace) {
      Logger.warning('Bluetooth state refresh after enable failed: $error');
      Logger.debug('$stackTrace');
      _dismissedBlockedState = _state;
      _guidance = null;
      notifyListeners();
    }
    return _state == BluetoothAdapterState.on;
  }

  void dismissGuidance(int id) {
    if (_guidance?.id != id) return;
    _dismissedBlockedState = _guidance!.state;
    _guidance = null;
    notifyListeners();
  }

  @visibleForTesting
  void onNativeStateChangedForTesting(String value) => _onNativeStateChanged(value);

  void _onNativeStateChanged(String value) {
    _applyState(parse(value));
  }

  void _applyState(BluetoothAdapterState next, {BluetoothUse? use}) {
    final previous = _state;
    _state = next;
    if (next == BluetoothAdapterState.on) {
      _dismissedBlockedState = null;
      if (_guidance != null || previous != next) {
        _guidance = null;
        notifyListeners();
      }
      return;
    }

    if (use != null && _guidance == null && _dismissedBlockedState != next) {
      _guidance = BluetoothGuidance(id: ++_nextGuidanceId, state: next, use: use);
      notifyListeners();
      return;
    }
    if (previous != next) notifyListeners();
  }

  @override
  void dispose() {
    _removeBridgeListener?.call();
    _removeBridgeListener = null;
    super.dispose();
  }
}
