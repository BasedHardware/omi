// State machine for pairing through Apple's AccessorySetupKit picker (iOS 18+): the phases the
// onboarding and Add Device screens show while the system sheet runs and the device connects.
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

/// What went wrong in [AccessoryPairingPhase.failed]; the screen words it, every case offers Try Again.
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
/// every outcome ends on Try Again (or the screen's own Not now / Having trouble).
///
/// [pick] receives the identifiers to skip when handing back an already-set-up device: an attempt
/// that failed on a known device shows the picker next time instead of retrying the same one.
class AccessoryPairingFlow extends ChangeNotifier {
  AccessoryPairingFlow({
    required Future<AccessoryPick> Function(List<String> skipKnown) pick,
    required Future<bool> Function(BtDevice device) connect,
    List<String> skipKnown = const [],
    this.onPick,
  })  : _pick = pick,
        _connect = connect,
        _skipKnown = {...skipKnown.map((id) => id.toUpperCase())};

  final Future<AccessoryPick> Function(List<String> skipKnown) _pick;
  final Future<bool> Function(BtDevice device) _connect;
  final Set<String> _skipKnown;

  /// Analytics hook: every picker result.
  final void Function(AccessoryPick pick)? onPick;

  AccessoryPairingPhase _phase = AccessoryPairingPhase.idle;
  AccessoryPairingFailure? _failure;
  BtDevice? _device;
  bool _disposed = false;
  int _attempt = 0;

  AccessoryPairingPhase get phase => _phase;
  AccessoryPairingFailure? get failure => _failure;

  /// The device being connected or connected.
  BtDevice? get device => _device;

  bool get isBusy => _phase == AccessoryPairingPhase.picking || _phase == AccessoryPairingPhase.connecting;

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
    final device = pick.device!;
    _device = device;
    _set(AccessoryPairingPhase.connecting);
    bool connected;
    try {
      connected = await _connect(device);
    } catch (_) {
      connected = false;
    }
    if (_disposed || attempt != _attempt) return;
    if (connected) {
      _set(AccessoryPairingPhase.connected);
      return;
    }
    // A known device handed back without the picker may simply be elsewhere: show the picker next.
    if (pick.known) _skipKnown.add(device.id.toUpperCase());
    _set(AccessoryPairingPhase.failed, failure: AccessoryPairingFailure.connectFailed);
  }

  void _set(AccessoryPairingPhase phase, {AccessoryPairingFailure? failure}) {
    _phase = phase;
    _failure = failure;
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
