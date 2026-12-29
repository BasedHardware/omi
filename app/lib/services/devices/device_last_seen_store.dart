// Owns the on-device per-account last-seen snapshot for each remembered Omi device.
// Records stay local to SharedPreferences (single overwritten entry per device) and are cleared on Forget Device, Sign Out, and account deletion.

import 'dart:convert';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/geolocation.dart';

/// Where and when this phone last had a link to a device.
class DeviceLastSeen {
  const DeviceLastSeen({
    this.latitude,
    this.longitude,
    this.accuracyMeters,
    this.locationCapturedAt,
    this.lastConnectedAt,
    this.disconnectedAt,
    this.batteryLevel,
  });

  final double? latitude;
  final double? longitude;
  final double? accuracyMeters;

  /// When the fix was taken: it can be much older than [disconnectedAt].
  final DateTime? locationCapturedAt;

  /// The last moment the link was known to be up, for an app that was closed before it saw the link drop.
  final DateTime? lastConnectedAt;

  /// Null while connected, and after a drop this app did not see.
  final DateTime? disconnectedAt;

  /// Null when it was unknown or withheld from the UI.
  final int? batteryLevel;

  bool get hasLocation => latitude != null && longitude != null;

  DateTime? get seenAt => disconnectedAt ?? lastConnectedAt;

  factory DeviceLastSeen.fromJson(Map<String, dynamic> json) {
    DateTime? time(String key) =>
        json[key] is int ? DateTime.fromMillisecondsSinceEpoch(json[key] as int, isUtc: true) : null;
    return DeviceLastSeen(
      latitude: (json['latitude'] as num?)?.toDouble(),
      longitude: (json['longitude'] as num?)?.toDouble(),
      accuracyMeters: (json['accuracyMeters'] as num?)?.toDouble(),
      locationCapturedAt: time('locationCapturedAt'),
      lastConnectedAt: time('lastConnectedAt'),
      disconnectedAt: time('disconnectedAt'),
      batteryLevel: json['batteryLevel'] as int?,
    );
  }

  Map<String, dynamic> toJson() => {
        'latitude': latitude,
        'longitude': longitude,
        'accuracyMeters': accuracyMeters,
        'locationCapturedAt': locationCapturedAt?.millisecondsSinceEpoch,
        'lastConnectedAt': lastConnectedAt?.millisecondsSinceEpoch,
        'disconnectedAt': disconnectedAt?.millisecondsSinceEpoch,
        'batteryLevel': batteryLevel,
      };
}

/// The one last-seen record per device and account, on this phone only. Each write replaces the one before.
///
/// Written only for a device the signed-in account still has saved, so a disconnect that arrives after Forget Device cannot
/// bring its record back. Sign Out and account deletion clear it with the other account preferences: its key
/// is deliberately not in `kPreferencesKeptOnSignOut`.
class DeviceLastSeenStore {
  static const _prefix = 'deviceLastSeen:';

  /// A fix taken later than this after the link was last seen says where the phone went, not where the device is.
  static const locationGrace = Duration(minutes: 1);

  static String _normalize(String deviceId) => deviceId.trim().toUpperCase();

  static String _key(String deviceId) => '$_prefix${SharedPreferencesUtil().uid}:${_normalize(deviceId)}';

  DeviceLastSeen? read(String deviceId) {
    if (SharedPreferencesUtil().uid.isEmpty || _normalize(deviceId).isEmpty) return null;
    final encoded = SharedPreferencesUtil().getString(_key(deviceId));
    if (encoded.isEmpty) return null;
    try {
      return DeviceLastSeen.fromJson(jsonDecode(encoded) as Map<String, dynamic>);
    } catch (_) {
      return null;
    }
  }

  /// The link is up at [at]. The last location stays until a newer one replaces it.
  bool recordConnected(String deviceId, DateTime at) {
    final previous = read(deviceId);
    return _write(
      deviceId,
      DeviceLastSeen(
        latitude: previous?.latitude,
        longitude: previous?.longitude,
        accuracyMeters: previous?.accuracyMeters,
        locationCapturedAt: previous?.locationCapturedAt,
        lastConnectedAt: at,
      ),
    );
  }

  /// The link was lost at [at]. A link already recorded as lost keeps its first time and battery: one drop
  /// reaches the app several times, and the later calls no longer know the battery.
  bool recordDisconnected(String deviceId, DateTime at, {int batteryLevel = -1}) {
    final previous = read(deviceId);
    if (previous?.disconnectedAt != null) return false;
    return _write(
      deviceId,
      DeviceLastSeen(
        latitude: previous?.latitude,
        longitude: previous?.longitude,
        accuracyMeters: previous?.accuracyMeters,
        locationCapturedAt: previous?.locationCapturedAt,
        lastConnectedAt: previous?.lastConnectedAt,
        disconnectedAt: at,
        batteryLevel: batteryLevel >= 0 && batteryLevel <= 100 ? batteryLevel : null,
      ),
    );
  }

  /// Adds a fix that was requested when the record read [seenAt]. Dropped when the record has since moved on
  /// (a newer link or drop, Forget Device, Sign Out), or when the fix is too late or older than the saved one.
  bool attachLocation(String deviceId, Geolocation location, {required DateTime seenAt}) {
    final current = read(deviceId);
    final capturedAt = location.time;
    if (current == null ||
        current.seenAt?.millisecondsSinceEpoch != seenAt.millisecondsSinceEpoch ||
        location.latitude == null ||
        location.longitude == null ||
        capturedAt == null ||
        capturedAt.isAfter(seenAt.add(locationGrace)) ||
        (current.locationCapturedAt?.isAfter(capturedAt) ?? false)) {
      return false;
    }
    return _write(
      deviceId,
      DeviceLastSeen(
        latitude: location.latitude,
        longitude: location.longitude,
        accuracyMeters: location.accuracy,
        locationCapturedAt: capturedAt,
        lastConnectedAt: current.lastConnectedAt,
        disconnectedAt: current.disconnectedAt,
        batteryLevel: current.batteryLevel,
      ),
    );
  }

  bool _write(String deviceId, DeviceLastSeen record) {
    final preferences = SharedPreferencesUtil();
    final id = _normalize(deviceId);
    // Empty when nobody is signed in.
    if (!preferences.accountSavedDevices.any((device) => _normalize(device.id) == id)) return false;
    preferences.saveString(_key(deviceId), jsonEncode(record.toJson()));
    return true;
  }

  /// Erases [deviceId]'s record for every account on this phone.
  static Future<void> forget(String deviceId) async {
    final suffix = ':${_normalize(deviceId)}';
    final keys = SharedPreferencesUtil.rawPreferences?.getKeys() ?? const <String>{};
    for (final key in keys.where((key) => key.startsWith(_prefix) && key.endsWith(suffix)).toList()) {
      await SharedPreferencesUtil().remove(key);
    }
  }
}
