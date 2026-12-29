import 'dart:async';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/devices/device_last_seen_store.dart';

/// Keeps [DeviceLastSeenStore] current as links come and go. The time and battery are written at once; the
/// location follows when the phone answers. It never asks for location access and runs no timer.
class DeviceLastSeenTracker {
  DeviceLastSeenTracker({
    required this.onChanged,
    required DateTime Function() clock,
    ConversationLocationCapture? location,
    DeviceLastSeenStore? store,
  })  : _clock = clock,
        _location = location ?? ConversationLocationCapture(lastKnownMaxAge: const Duration(minutes: 2)),
        _store = store ?? DeviceLastSeenStore();

  /// While connected, a saved location this recent is not refreshed.
  static const connectedRefreshInterval = Duration(minutes: 15);

  /// A stored record changed after the call that started the change had returned.
  final void Function() onChanged;
  final DateTime Function() _clock;
  final ConversationLocationCapture _location;
  final DeviceLastSeenStore _store;

  /// Set at Sign Out, whose link stays up: nothing is recorded for it until a device connects again.
  bool _retired = false;

  /// Normalized IDs whose link already dropped while the disconnect debounce is still settling.
  final Set<String> _downDevices = {};

  static String _key(String deviceId) => deviceId.trim().toUpperCase();

  void retire() {
    _retired = true;
    _downDevices.clear();
  }

  void linkUp(String deviceId) {
    _retired = false;
    _downDevices.remove(_key(deviceId));
    _store.recordConnected(deviceId, _clock());
  }

  /// Saves where the phone is while the link is up, so a record exists even if the app is closed before the drop.
  Future<void> refreshWhileConnected(String deviceId) async {
    if (_retired || _downDevices.contains(_key(deviceId))) return;
    final now = _clock();
    if (!_store.recordConnected(deviceId, now)) return;
    final savedAt = _store.read(deviceId)?.locationCapturedAt;
    if (savedAt != null && now.difference(savedAt) < connectedRefreshInterval) return;
    await _attachLocation(deviceId, now);
  }

  Future<void> linkLost(String deviceId, {required int batteryLevel}) async {
    if (_retired) return;
    _downDevices.add(_key(deviceId));
    final now = _clock();
    if (!_store.recordDisconnected(deviceId, now, batteryLevel: batteryLevel)) return;
    await _attachLocation(deviceId, now);
  }

  Future<void> _attachLocation(String deviceId, DateTime seenAt) async {
    final location = await _location.capture(promptIfDenied: false);
    if (location != null && _store.attachLocation(deviceId, location, seenAt: seenAt)) onChanged();
  }

  /// Takes the drop time from native's history when the app was closed while the link was up.
  Future<void> recoverMissedDrop(
      String deviceId, Future<BleDeviceDiagnostics> Function(String deviceId) loadDiagnostics) async {
    final connectedAt = _openSince(deviceId);
    if (connectedAt == null) return;
    final List<BleDisconnectEvent> history;
    try {
      history = (await loadDiagnostics(deviceId)).disconnectHistory;
    } catch (_) {
      return; // Best effort: the page then shows the last time the link was known to be up.
    }
    // A link or drop recorded meanwhile knows better.
    if (_openSince(deviceId) != connectedAt) return;
    for (final event in history.reversed) {
      if (event.eventType != 'disconnect') continue;
      if (event.timestamp > connectedAt.millisecondsSinceEpoch &&
          _store.recordDisconnected(deviceId, DateTime.fromMillisecondsSinceEpoch(event.timestamp, isUtc: true))) {
        onChanged();
      }
      return;
    }
  }

  DateTime? _openSince(String deviceId) {
    final record = _store.read(deviceId);
    return record?.disconnectedAt == null ? record?.lastConnectedAt : null;
  }
}
