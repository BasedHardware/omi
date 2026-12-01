// State machine for pairing through Apple's AccessorySetupKit picker (iOS 18+): the phases the
// onboarding and Add Device screens show while the system sheet runs and the device connects.
import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_setup.dart';

enum AccessoryPairingPhase {
  /// Nothing started yet (Home's "Add Device" waits for a tap).
  idle,

  /// Apple's picker is up.
  picking,

  /// A device was picked; the app is connecting it by its identifier.
  connecting,

  /// Connected and saved.
  connected,

  /// The person closed the picker without choosing.
  cancelled,

  /// The picker could not finish, or the picked device did not connect.
  failed,
}

/// What went wrong in [AccessoryPairingPhase.failed]; the screen words it and offers a way forward.
enum AccessoryPairingFailure {
  /// The picker could not be shown (session not ready, another sheet up).
  pickerUnavailable,

  /// The picker showed but could not set up the chosen device.
  setupFailed,

  /// Picked, but the connection did not complete (out of range, switched off, a failed setup).
  connectFailed,
}

/// iOS 18+ pairing: Apple's accessory picker, then a direct connect by the returned identifier. There
/// is no scan list behind it: AccessorySetupKit is the only way the app may find a new device, so
/// every outcome ends on a way forward (or the screen's own Not now / Having trouble).
///
/// A device picked in this flow that does not connect is never handed back on its own: it is
/// skipped, and [release] gives up the app's access to it (disconnect, remove the authorization), so
/// a wrong pick in a room full of pendants cannot trap the reader on one device. [chooseDifferent]
/// opens the picker again (mid-connect it stops the current attempt first); [retrySame] tries the
/// same device again without the picker.
///
/// [pick] receives the identifiers to skip when handing back an already-set-up device.
class AccessoryPairingFlow extends ChangeNotifier {
  AccessoryPairingFlow({
    required Future<AccessoryPick> Function(List<String> skipKnown) pick,
    required Future<bool> Function(BtDevice device) connect,
    Future<void> Function(BtDevice device)? release,
    List<String> skipKnown = const [],
    this.onPick,
    this.slowAfter = const Duration(seconds: 20),
  })  : _pick = pick,
        _connect = connect,
        _release = release,
        _skipKnown = {...skipKnown.map((id) => id.toUpperCase())};

  final Future<AccessoryPick> Function(List<String> skipKnown) _pick;
  final Future<bool> Function(BtDevice device) _connect;
  final Future<void> Function(BtDevice device)? _release;
  final Set<String> _skipKnown;

  /// Analytics hook: every picker result.
  final void Function(AccessoryPick pick)? onPick;

  /// How long a connect runs before [slow] turns on and the screen offers another device.
  final Duration slowAfter;

  AccessoryPairingPhase _phase = AccessoryPairingPhase.idle;
  AccessoryPairingFailure? _failure;
  BtDevice? _device;
  bool _deviceFresh = false;
  bool _disposed = false;
  bool _slow = false;
  bool _switching = false;
  Timer? _slowTimer;
  int _attempt = 0;

  AccessoryPairingPhase get phase => _phase;
  AccessoryPairingFailure? get failure => _failure;

  /// The device being connected or connected.
  BtDevice? get device => _device;

  bool get isBusy => _phase == AccessoryPairingPhase.picking || _phase == AccessoryPairingPhase.connecting;

  /// The connect has run past [slowAfter].
  bool get slow => _slow;

  /// [chooseDifferent] was asked mid-connect; the picker opens once that attempt ends.
  bool get switching => _switching;

  /// A picked device did not connect: it can be tried again without the picker.
  bool get canRetrySame => _phase == AccessoryPairingPhase.failed && _device != null;

  /// Picks and connects. Ignored while a pick or connect is already running.
  Future<void> start() async {
    if (_disposed || isBusy || _phase == AccessoryPairingPhase.connected) return;
    final attempt = ++_attempt;
    _set(AccessoryPairingPhase.picking);
    final pick = await _pick(_skipKnown.toList());
    if (_disposed || attempt != _attempt) return;
    onPick?.call(pick);
    switch (pick.outcome) {
      case AccessoryPickOutcome.cancelled:
        _set(AccessoryPairingPhase.cancelled);
        return;
      case AccessoryPickOutcome.unavailable:
        _set(AccessoryPairingPhase.failed, failure: AccessoryPairingFailure.pickerUnavailable);
        return;
      case AccessoryPickOutcome.failed:
        _set(AccessoryPairingPhase.failed, failure: AccessoryPairingFailure.setupFailed);
        return;
      case AccessoryPickOutcome.picked:
        break;
    }
    _device = pick.device!;
    _deviceFresh = !pick.known;
    await _connectDevice(attempt);
  }

  /// Tries the device that just failed again, without the picker.
  Future<void> retrySame() async {
    if (_disposed || !canRetrySame) return;
    await _connectDevice(++_attempt);
  }

  /// Drops the current device and opens the picker. Mid-connect, the attempt is stopped first and
  /// the picker opens when it ends.
  Future<void> chooseDifferent() async {
    if (_disposed || _phase == AccessoryPairingPhase.connected || _phase == AccessoryPairingPhase.picking) return;
    if (_phase == AccessoryPairingPhase.connecting) {
      if (_switching) return;
      _switching = true;
      notifyListeners();
      final device = _device;
      if (device != null) await _forget(device);
      return; // _connectDevice continues with the picker when the attempt returns.
    }
    final device = _device;
    if (device != null) await _forget(device);
    _device = null;
    await start();
  }

  Future<void> _connectDevice(int attempt) async {
    final device = _device!;
    _slow = false;
    _set(AccessoryPairingPhase.connecting);
    _slowTimer?.cancel();
    _slowTimer = Timer(slowAfter, () {
      if (_disposed || attempt != _attempt || _phase != AccessoryPairingPhase.connecting) return;
      _slow = true;
      notifyListeners();
    });
    bool connected;
    try {
      connected = await _connect(device);
    } catch (_) {
      connected = false;
    }
    _slowTimer?.cancel();
    if (_disposed || attempt != _attempt) return;
    if (_switching) {
      _switching = false;
      if (!connected) {
        _device = null;
        _phase = AccessoryPairingPhase.idle;
        await start();
        return;
      }
    }
    if (connected) {
      _set(AccessoryPairingPhase.connected);
      return;
    }
    // Never hand this device back on its own: the next pick shows the picker.
    _skipKnown.add(device.id.toUpperCase());
    _set(AccessoryPairingPhase.failed, failure: AccessoryPairingFailure.connectFailed);
  }

  /// Skips [device] from now on; a device picked in this flow also loses the app's access to it.
  Future<void> _forget(BtDevice device) async {
    _skipKnown.add(device.id.toUpperCase());
    if (!_deviceFresh) return;
    _deviceFresh = false;
    try {
      await _release?.call(device);
    } catch (_) {
      // Best effort: the picker still skips it.
    }
  }

  void _set(AccessoryPairingPhase phase, {AccessoryPairingFailure? failure}) {
    _phase = phase;
    _failure = failure;
    if (phase != AccessoryPairingPhase.connecting) _slow = false;
    if (!_disposed) notifyListeners();
  }

  /// Leaving the screen with a picked device that never connected gives up the app's access to it,
  /// so the next visit shows the picker instead of that device.
  @override
  void dispose() {
    _disposed = true;
    _slowTimer?.cancel();
    final device = _device;
    final release = _release;
    if (device != null && release != null && _deviceFresh && _phase != AccessoryPairingPhase.connected) {
      _deviceFresh = false;
      unawaited(release(device).catchError((Object _) {}));
    }
    super.dispose();
  }
}
