// State machine for pairing through Apple's AccessorySetupKit picker (iOS 18+): the phases the
// onboarding and Add Device screens show while the system sheet runs and the device connects.
import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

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

/// A device already set up for this app, offered by the Connect page's list instead of guessing which
/// one the person holds.
@immutable
class AccessoryChoice {
  const AccessoryChoice(this.device, {this.saved = false, this.rssi});

  final BtDevice device;

  /// The device the app uses now (it reconnects by itself; tapping it connects now).
  final bool saved;

  /// Signal strength when near the phone (0: the phone already holds a link to it); null when it was
  /// not seen, or before [AccessoryPairingFlow.loadChoices] finished checking.
  final int? rssi;

  bool get nearby => rssi != null;

  AccessoryChoice withRssi(int? value) => AccessoryChoice(device, saved: saved, rssi: value);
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
    String? current,
    this.onPick,
    this.onListedConnect,
    this.slowAfter = const Duration(seconds: 20),
    this.connectTimeout = const Duration(seconds: 75),
    Future<List<BtDevice>> Function()? devices,
    Future<Map<String, int>> Function(List<String> ids)? nearby,
    Future<AccessoryPick> Function()? pickNew,
    Future<bool> Function(BtDevice device)? remove,
    Future<void> Function(BtDevice device)? stop,
  })  : _pick = pick,
        _connect = connect,
        _release = release,
        _devices = devices,
        _nearby = nearby,
        _pickNew = pickNew,
        _remove = remove,
        _stop = stop,
        // Marked "Current device": the one the app uses now, when given; else every saved one.
        _saved = current != null
            ? {if (current.isNotEmpty) current.toUpperCase()}
            : {...skipKnown.map((id) => id.toUpperCase())},
        _skipKnown = {...skipKnown.map((id) => id.toUpperCase())};

  final Future<AccessoryPick> Function(List<String> skipKnown) _pick;
  final Future<bool> Function(BtDevice device) _connect;
  final Future<void> Function(BtDevice device)? _release;

  /// Stops a connect to a listed device without giving up the app's access to it.
  final Future<void> Function(BtDevice device)? _stop;
  final Future<List<BtDevice>> Function()? _devices;
  final Future<Map<String, int>> Function(List<String> ids)? _nearby;
  final Future<AccessoryPick> Function()? _pickNew;
  final Future<bool> Function(BtDevice device)? _remove;
  final Set<String> _saved;
  final Set<String> _skipKnown;

  List<AccessoryChoice> _choices = const [];
  bool _checkingNearby = false;
  int _loadGeneration = 0;

  /// Devices already set up for this app, nearby ones first ([loadChoices]). With any, the screen
  /// lists them rather than handing one back unseen: with several set up (old pendants, a house of
  /// them), the one handed back was often not the one in hand, and its connect hung.
  List<AccessoryChoice> get choices => _choices;

  /// The nearby check behind [choices] is still running.
  bool get checkingNearby => _checkingNearby;

  /// Whether this flow lists set-up devices ([devices] was given).
  bool get listsDevices => _devices != null;

  /// Analytics hook: every picker result.
  final void Function(AccessoryPick pick)? onPick;
  final void Function(ConnectAccessoryListedDeviceOutcome outcome)? onListedConnect;

  /// How long a connect runs before [slow] turns on and the screen offers another device.
  final Duration slowAfter;

  /// How long a connect may run before it is stopped and reported as failed. Every step under it has
  /// its own limit except waiting for the device service's lock, so without this a tap could spin
  /// forever (seen 2026-12-02: the pendant's light went blue, the row never left "Connecting…").
  final Duration connectTimeout;

  /// How long a connect past [connectTimeout] waits for its stop before the row says it failed.
  static const stopWait = Duration(seconds: 3);

  AccessoryPairingPhase _phase = AccessoryPairingPhase.idle;
  AccessoryPairingFailure? _failure;
  BtDevice? _device;
  bool _deviceFresh = false;
  bool _listedSelection = false;
  bool _listedConnectPending = false;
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

  /// The set-up devices have been read at least once, so an empty [choices] means none are set up.
  bool get choicesLoaded => _choicesLoaded;
  bool _choicesLoaded = false;

  /// The last closed picker listed nothing (iOS 26.1+, where the app lists the sheet's finds). False
  /// when it listed a device or the sheet's finds are not observed (below 26.1).
  bool get nothingFound => _nothingFound;
  bool _nothingFound = false;

  /// A picked device did not connect: it can be tried again without the picker.
  bool get canRetrySame => _phase == AccessoryPairingPhase.failed && _device != null;

  /// The device being connected (or that just failed) is a row of [choices], so the row says how it
  /// is going and the screen needs no second status line or spinner.
  bool get onListedDevice {
    final id = _device?.id;
    return id != null && _choices.any((choice) => choice.device.id == id);
  }

  /// Loads [choices]: every device set up for this app, then which are near the phone. The list shows
  /// at once; nearby marks fill in when the check ends.
  Future<void> loadChoices() async {
    final devices = _devices;
    if (devices == null || _disposed) return;
    final generation = ++_loadGeneration;
    final found = await devices();
    if (_disposed || generation != _loadGeneration) return;
    _choicesLoaded = true;
    final wasListing = _choices.isNotEmpty;
    final previous = {for (final choice in _choices) choice.device.id: choice.rssi};
    _choices = [
      for (final device in found)
        AccessoryChoice(device, saved: _saved.contains(device.id.toUpperCase()), rssi: previous[device.id]),
    ];
    _sortChoices();
    // The last listed device went (removed in Settings): a sheet closed under the list is old news.
    if (wasListing) _leaveClosedIfUnlisted();
    final nearby = _nearby;
    _checkingNearby = nearby != null && _choices.isNotEmpty;
    notifyListeners();
    if (!_checkingNearby) return;
    final seen = await nearby!(_choices.map((choice) => choice.device.id).toList());
    if (_disposed || generation != _loadGeneration) return;
    _choices = [for (final choice in _choices) choice.withRssi(seen[choice.device.id.toUpperCase()])];
    _sortChoices();
    _checkingNearby = false;
    notifyListeners();
  }

  /// Nearby first, the app's current device first among them, then by signal and name; devices not
  /// near the phone last, current device first.
  void _sortChoices() {
    _choices = [..._choices]..sort((a, b) {
        if (a.nearby != b.nearby) return a.nearby ? -1 : 1;
        if (a.saved != b.saved) return a.saved ? -1 : 1;
        if (a.nearby && b.nearby && a.rssi != b.rssi) return _signal(b.rssi!).compareTo(_signal(a.rssi!));
        return a.device.name.toLowerCase().compareTo(b.device.name.toLowerCase());
      });
  }

  /// A held link (0) beats any advertisement.
  static int _signal(int rssi) => rssi == 0 ? 1 << 20 : rssi;

  /// Connects a device from [choices]. Ignored while a pick or connect is running.
  Future<void> connectChoice(BtDevice device) async {
    if (_disposed || isBusy || _phase == AccessoryPairingPhase.connected) return;
    _device = device;
    _deviceFresh = false;
    _listedSelection = true;
    await _connectDevice(++_attempt);
  }

  /// Apple's picker for a device not set up yet, never handing a set-up one back in its place.
  Future<void> pairNew() async {
    if (_disposed || isBusy || _phase == AccessoryPairingPhase.connected) return;
    // Without [pickNew], the plain picker (never back through [start], which would come here again).
    final pickNew = _pickNew ?? () => _pick(_skipKnown.toList());
    final attempt = ++_attempt;
    // A device picked here that never connected gives its access back before the next pick.
    final previous = _device;
    if (previous != null && _deviceFresh) await _forget(previous);
    if (_disposed || attempt != _attempt) return;
    _device = null;
    _set(AccessoryPairingPhase.picking);
    final pick = await pickNew();
    if (_disposed || attempt != _attempt) return;
    await _handlePick(pick, attempt);
  }

  /// Removes a set-up device from the app (Apple's Settings → the app → Accessories), so an old
  /// pendant stops being offered. False when the removal failed; the list reloads either way.
  Future<bool> removeChoice(BtDevice device) async {
    final remove = _remove;
    if (remove == null || _disposed || isBusy) return false;
    bool removed;
    try {
      removed = await remove(device);
    } catch (_) {
      removed = false;
    }
    if (_disposed) return removed;
    if (removed) {
      _choices = _choices.where((choice) => choice.device.id != device.id).toList();
      if (_device?.id == device.id) {
        _device = null;
        if (_phase == AccessoryPairingPhase.failed) _set(AccessoryPairingPhase.idle);
      }
      _leaveClosedIfUnlisted();
      notifyListeners();
    }
    unawaited(loadChoices());
    return removed;
  }

  /// Picks and connects. Ignored while a pick or connect is already running.
  ///
  /// When this flow lists devices ([listsDevices]) and any are set up, it loads them for the person to
  /// choose instead of handing one back unseen; with none, it opens the picker for a new device.
  Future<void> start() async {
    if (_disposed || isBusy || _phase == AccessoryPairingPhase.connected) return;
    if (listsDevices) {
      final attempt = _attempt;
      await loadChoices();
      // A row tapped while the list loaded started its own connect: leave that one alone.
      if (_disposed || attempt != _attempt || isBusy || _phase == AccessoryPairingPhase.connected) return;
      if (_choices.isNotEmpty) {
        if (_phase != AccessoryPairingPhase.idle && _phase != AccessoryPairingPhase.failed) {
          _set(AccessoryPairingPhase.idle);
        }
        return;
      }
      return pairNew();
    }
    final attempt = ++_attempt;
    _set(AccessoryPairingPhase.picking);
    final pick = await _pick(_skipKnown.toList());
    if (_disposed || attempt != _attempt) return;
    await _handlePick(pick, attempt);
  }

  Future<void> _handlePick(AccessoryPick pick, int attempt) async {
    onPick?.call(pick);
    switch (pick.outcome) {
      case AccessoryPickOutcome.cancelled:
        final discovery = pick.discovery;
        _nothingFound = discovery != null && discovery.filtered && discovery.rows == 0;
        _set(AccessoryPairingPhase.cancelled);
        // Apple's sheet hides every device already set up for this app, so a person looking for one of
        // those finds nothing there and closes it: check what is set up and nearby again at once, so a
        // device in hand shows up under "Your devices".
        if (listsDevices && _choices.isNotEmpty) unawaited(loadChoices());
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
    _listedSelection = false;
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
      final listed = _device;
      if (listed != null && !_deviceFresh && listsDevices) {
        // A listed device stays set up: stop its connect and go back to the list now, ignoring
        // whatever the stopped attempt reports later.
        ++_attempt;
        _reportListedConnect(ConnectAccessoryListedDeviceOutcome.stopped);
        _slowTimer?.cancel();
        _device = null;
        _set(AccessoryPairingPhase.idle);
        try {
          await _stop?.call(listed);
        } catch (_) {
          // Best effort: the attempt's result is already ignored.
        }
        if (!_disposed) await loadChoices();
        return;
      }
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
    _listedConnectPending = _listedSelection;
    _set(AccessoryPairingPhase.connecting);
    _slowTimer?.cancel();
    _slowTimer = Timer(slowAfter, () {
      if (_disposed || attempt != _attempt || _phase != AccessoryPairingPhase.connecting) return;
      _slow = true;
      notifyListeners();
    });
    bool connected;
    var timedOut = false;
    try {
      // A fresh Future<bool>: a connect typed narrower at runtime (Future<Never> from a throwing
      // closure) would make onTimeout's `false` a type error.
      Future<bool> connecting() async => await _connect(device);
      connected = await connecting().timeout(
        connectTimeout,
        onTimeout: () {
          timedOut = true;
          return false;
        },
      );
    } catch (_) {
      connected = false;
    }
    // A stopped attempt ends here: the timer may already belong to the next one.
    if (_disposed || attempt != _attempt) return;
    _slowTimer?.cancel();
    _reportListedConnect(switch ((connected, timedOut)) {
      (true, _) => ConnectAccessoryListedDeviceOutcome.connected,
      (false, true) => ConnectAccessoryListedDeviceOutcome.timeout,
      (false, false) => ConnectAccessoryListedDeviceOutcome.failed,
    });
    if (!connected) {
      // Any failure, ours ([connectTimeout]) or one underneath (the transport's own ready timeout):
      // stop the attempt still running natively, so it cannot connect this device later or keep the
      // next one waiting. A device set up before keeps its setup; a fresh pick is given back below
      // ([_forget] via the skip list and [pairNew]/[dispose]).
      // Bounded too: the row must not outlast its own deadline waiting on a native teardown.
      try {
        await _stop?.call(device).timeout(stopWait, onTimeout: () {});
      } catch (_) {
        // Best effort: the attempt's result is already ignored.
      }
      if (_disposed || attempt != _attempt) return;
    }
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

  void _reportListedConnect(ConnectAccessoryListedDeviceOutcome outcome) {
    if (!_listedConnectPending) return;
    _listedConnectPending = false;
    onListedConnect?.call(outcome);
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

  /// A sheet closed while devices were listed belongs to that list: once the list is empty, start
  /// over (Add Device) instead of showing that close as if it were the first.
  void _leaveClosedIfUnlisted() {
    if (_choices.isEmpty && _phase == AccessoryPairingPhase.cancelled) _set(AccessoryPairingPhase.idle);
  }

  void _set(AccessoryPairingPhase phase, {AccessoryPairingFailure? failure}) {
    _phase = phase;
    _failure = failure;
    if (phase != AccessoryPairingPhase.cancelled) _nothingFound = false;
    if (phase != AccessoryPairingPhase.connecting) _slow = false;
    if (!_disposed) notifyListeners();
  }

  /// Leaving the screen with a picked device that never connected gives up the app's access to it,
  /// so the next visit shows the picker instead of that device.
  @override
  void dispose() {
    _disposed = true;
    _reportListedConnect(ConnectAccessoryListedDeviceOutcome.stopped);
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
