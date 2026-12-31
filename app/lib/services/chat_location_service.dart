// Owns per-account client chat location state, non-blocking GPS refresh, and
// spatial-hysteresis native reverse geocoding. Constraint: sending a chat or
// voice message never awaits GPS or geocoding, and disabling or revoking
// location clears cached coordinates before the next turn.

import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:geolocator/geolocator.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/logger.dart';

enum ChatLocationStatus {
  available('available'),
  off('off'),
  permissionNeeded('permission_needed'),
  unavailable('unavailable');

  const ChatLocationStatus(this.wireValue);
  final String wireValue;
}

class ChatLocationSnapshot {
  const ChatLocationSnapshot._({
    required this.status,
    this.latitude,
    this.longitude,
    this.label,
    this.observedAt,
  });

  factory ChatLocationSnapshot.available({
    required double latitude,
    required double longitude,
    String? label,
    DateTime? observedAt,
  }) {
    final cleanedLabel = label?.trim();
    return ChatLocationSnapshot._(
      status: ChatLocationStatus.available,
      latitude: _quantize(latitude),
      longitude: _quantize(longitude),
      label: cleanedLabel != null && cleanedLabel.isNotEmpty ? cleanedLabel : null,
      observedAt: observedAt?.toUtc(),
    );
  }

  const ChatLocationSnapshot.off() : this._(status: ChatLocationStatus.off);
  const ChatLocationSnapshot.permissionNeeded() : this._(status: ChatLocationStatus.permissionNeeded);
  const ChatLocationSnapshot.unavailable() : this._(status: ChatLocationStatus.unavailable);

  final ChatLocationStatus status;
  final double? latitude;
  final double? longitude;
  final String? label;
  final DateTime? observedAt;

  static double _quantize(double value) => double.parse(value.toStringAsFixed(4));

  Map<String, dynamic> toJson() {
    if (status == ChatLocationStatus.available && latitude != null && longitude != null) {
      return <String, dynamic>{
        'status': status.wireValue,
        'latitude': latitude,
        'longitude': longitude,
        if (label != null) 'label': label,
        if (observedAt != null) 'observed_at': observedAt!.toUtc().toIso8601String(),
      };
    }
    return <String, dynamic>{'status': status.wireValue};
  }
}

class _CachedFix {
  const _CachedFix({
    required this.latitude,
    required this.longitude,
    required this.observedAt,
    this.label,
    this.geocodedLatitude,
    this.geocodedLongitude,
  });

  final double latitude;
  final double longitude;
  final DateTime observedAt;
  final String? label;
  final double? geocodedLatitude;
  final double? geocodedLongitude;

  Map<String, dynamic> toJson() => <String, dynamic>{
        'latitude': latitude,
        'longitude': longitude,
        'observed_at': observedAt.toUtc().toIso8601String(),
        if (label != null) 'label': label,
        if (geocodedLatitude != null) 'geocoded_latitude': geocodedLatitude,
        if (geocodedLongitude != null) 'geocoded_longitude': geocodedLongitude,
      };

  static _CachedFix? tryFromJson(String raw) {
    if (raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map<String, dynamic>) return null;
      final lat = (decoded['latitude'] as num?)?.toDouble();
      final lon = (decoded['longitude'] as num?)?.toDouble();
      final observedRaw = decoded['observed_at'] as String?;
      if (lat == null || lon == null || observedRaw == null) return null;
      final observed = DateTime.tryParse(observedRaw)?.toUtc();
      if (observed == null) return null;
      return _CachedFix(
        latitude: lat,
        longitude: lon,
        observedAt: observed,
        label: decoded['label'] as String?,
        geocodedLatitude: (decoded['geocoded_latitude'] as num?)?.toDouble(),
        geocodedLongitude: (decoded['geocoded_longitude'] as num?)?.toDouble(),
      );
    } catch (_) {
      return null;
    }
  }
}

typedef ChatLocationPermissionReader = Future<LocationPermission> Function();
typedef ChatLocationServiceEnabledReader = Future<bool> Function();
typedef ChatLocationPositionReader = Future<Position?> Function();
typedef ChatLocationCurrentPositionReader = Future<Position> Function(Duration timeout);
typedef ChatLocationReverseGeocoder = Future<String?> Function(double latitude, double longitude);
typedef ChatLocationClock = DateTime Function();

/// Single mobile owner for per-request chat location context.
///
/// Cache-efficient by design:
/// - Never blocks sending a typed or voice chat message on GPS or geocoding.
/// - Quantizes coordinates to 4 decimals (~11m) and only re-runs on-device
///   reverse geocoding when the user moves >200m (or has no label yet).
/// - Skips GPS refreshes while the cached fix is fresher than 5 minutes.
/// - Auto-enabled when OS location permission is granted, with a per-account
///   local toggle in Settings and full cleanup on toggle-off, revocation, or sign-out.
class ChatLocationService {
  ChatLocationService({
    ChatLocationServiceEnabledReader? isLocationServiceEnabled,
    ChatLocationPermissionReader? checkPermission,
    ChatLocationPositionReader? getLastKnownPosition,
    ChatLocationCurrentPositionReader? getCurrentPosition,
    ChatLocationReverseGeocoder? reverseGeocode,
    ChatLocationClock? now,
    String Function()? currentUid,
    bool Function(String key, {required bool defaultValue})? readBool,
    Future<void> Function(String key, bool value)? writeBool,
    String Function(String key)? readString,
    Future<void> Function(String key, String value)? writeString,
    Future<void> Function(String key)? removeKey,
    this.freshnessWindow = const Duration(minutes: 5),
    this.currentPositionTimeout = const Duration(seconds: 4),
    this.geocodeHysteresisMeters = 200.0,
  })  : _isLocationServiceEnabled = isLocationServiceEnabled ?? Geolocator.isLocationServiceEnabled,
        _checkPermission = checkPermission ?? Geolocator.checkPermission,
        _getLastKnownPosition = getLastKnownPosition ?? _defaultLastKnownPosition,
        _getCurrentPosition = getCurrentPosition ?? _defaultCurrentPosition,
        _reverseGeocode = reverseGeocode ?? _defaultReverseGeocode,
        _now = now ?? _defaultNow,
        _currentUid = currentUid ?? (() => SharedPreferencesUtil().uid),
        _readBool = readBool ?? _defaultReadBool,
        _writeBool = writeBool ?? ((k, v) => SharedPreferencesUtil().saveBool(k, v)),
        _readString = readString ?? ((k) => SharedPreferencesUtil().getString(k)),
        _writeString = writeString ?? ((k, v) => SharedPreferencesUtil().saveString(k, v)),
        _removeKey = removeKey ?? ((k) => SharedPreferencesUtil().remove(k));

  static ChatLocationService instance = ChatLocationService();

  static const _geocoderChannel = MethodChannel('com.omi/geocoder');
  static const _enabledKeyPrefix = 'chatLocationEnabled_';
  static const _cacheKeyPrefix = 'chatLocationCache_';

  final ChatLocationServiceEnabledReader _isLocationServiceEnabled;
  final ChatLocationPermissionReader _checkPermission;
  final ChatLocationPositionReader _getLastKnownPosition;
  final ChatLocationCurrentPositionReader _getCurrentPosition;
  final ChatLocationReverseGeocoder _reverseGeocode;
  final ChatLocationClock _now;
  final String Function() _currentUid;
  final bool Function(String key, {required bool defaultValue}) _readBool;
  final Future<void> Function(String key, bool value) _writeBool;
  final String Function(String key) _readString;
  final Future<void> Function(String key, String value) _writeString;
  final Future<void> Function(String key) _removeKey;

  final Duration freshnessWindow;
  final Duration currentPositionTimeout;
  final double geocodeHysteresisMeters;

  String? _cachedUid;
  _CachedFix? _cachedFix;
  Future<void>? _inFlightRefresh;

  static DateTime _defaultNow() => DateTime.now().toUtc();

  static bool _defaultReadBool(String key, {required bool defaultValue}) {
    final prefs = SharedPreferencesUtil();
    final stored = prefs.getBool(key, defaultValue: defaultValue);
    return stored;
  }

  static Future<Position?> _defaultLastKnownPosition() async {
    try {
      return await Geolocator.getLastKnownPosition() ??
          await Geolocator.getLastKnownPosition(forceAndroidLocationManager: true);
    } catch (_) {
      return null;
    }
  }

  static Future<Position> _defaultCurrentPosition(Duration timeout) => Geolocator.getCurrentPosition(
        locationSettings: LocationSettings(accuracy: LocationAccuracy.medium, timeLimit: timeout),
      );

  static Future<String?> _defaultReverseGeocode(double latitude, double longitude) async {
    try {
      final result = await _geocoderChannel.invokeMethod<String>(
        'reverseGeocode',
        <String, dynamic>{'latitude': latitude, 'longitude': longitude},
      );
      final trimmed = result?.trim();
      return trimmed != null && trimmed.isNotEmpty ? trimmed : null;
    } catch (error) {
      Logger.debug('ChatLocationService: native reverse geocode skipped: $error');
      return null;
    }
  }

  static bool _isGranted(LocationPermission permission) =>
      permission == LocationPermission.whileInUse || permission == LocationPermission.always;

  String _enabledKey(String uid) => '$_enabledKeyPrefix$uid';
  String _cacheKey(String uid) => '$_cacheKeyPrefix$uid';

  bool get isEnabled {
    final uid = _currentUid();
    if (uid.isEmpty) return true;
    return _readBool(_enabledKey(uid), defaultValue: true);
  }

  Future<void> setEnabled(bool enabled) async {
    final uid = _currentUid();
    if (uid.isNotEmpty) {
      await _writeBool(_enabledKey(uid), enabled);
    }
    if (!enabled) {
      await _clearCacheForUid(uid);
    } else {
      unawaited(refreshIfNeeded(force: true));
    }
  }

  Future<void> clearForSignOut() async {
    final uid = _currentUid();
    final previousUid = _cachedUid;
    _cachedFix = null;
    _cachedUid = null;
    if (uid.isNotEmpty) {
      await _removeKey(_cacheKey(uid));
    }
    if (previousUid != null && previousUid.isNotEmpty && previousUid != uid) {
      await _removeKey(_cacheKey(previousUid));
    }
  }

  Future<void> _clearCacheForUid(String uid) async {
    if (_cachedUid == uid || uid.isEmpty) {
      _cachedFix = null;
      _cachedUid = null;
    }
    if (uid.isNotEmpty) {
      await _removeKey(_cacheKey(uid));
    }
  }

  _CachedFix? _loadCache(String uid) {
    if (uid.isEmpty) return null;
    if (_cachedUid == uid && _cachedFix != null) {
      return _cachedFix;
    }
    final parsed = _CachedFix.tryFromJson(_readString(_cacheKey(uid)));
    _cachedUid = uid;
    _cachedFix = parsed;
    return parsed;
  }

  Future<void> _saveCache(String uid, _CachedFix fix) async {
    if (uid.isEmpty) return;
    _cachedUid = uid;
    _cachedFix = fix;
    await _writeString(_cacheKey(uid), jsonEncode(fix.toJson()));
  }

  bool _isFresh(_CachedFix fix) {
    final age = _now().toUtc().difference(fix.observedAt.toUtc());
    return !age.isNegative && age <= freshnessWindow;
  }

  static double _distanceMeters(double lat1, double lon1, double lat2, double lon2) {
    const earthRadiusM = 6371000.0;
    final dLat = (lat2 - lat1) * math.pi / 180.0;
    final dLon = (lon2 - lon1) * math.pi / 180.0;
    final a = math.sin(dLat / 2) * math.sin(dLat / 2) +
        math.cos(lat1 * math.pi / 180.0) * math.cos(lat2 * math.pi / 180.0) * math.sin(dLon / 2) * math.sin(dLon / 2);
    final c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a));
    return earthRadiusM * c;
  }

  /// Refreshes the cached fix in the background when stale or forced.
  /// Never throws; safe to call with `unawaited(...)`.
  Future<void> refreshIfNeeded({bool force = false}) {
    final existing = _inFlightRefresh;
    if (existing != null && !force) return existing;
    final future = _refreshInternal(force: force);
    _inFlightRefresh = future;
    return future.whenComplete(() {
      if (identical(_inFlightRefresh, future)) {
        _inFlightRefresh = null;
      }
    });
  }

  Future<void> _refreshInternal({required bool force}) async {
    final uid = _currentUid();
    if (uid.isEmpty) return;
    if (!isEnabled) {
      await _clearCacheForUid(uid);
      return;
    }
    try {
      final serviceEnabled = await _isLocationServiceEnabled();
      final permission = await _checkPermission();
      if (!serviceEnabled || !_isGranted(permission)) {
        await _clearCacheForUid(uid);
        return;
      }
      final existing = _loadCache(uid);
      if (!force && existing != null && _isFresh(existing)) {
        return;
      }

      Position? position = await _getLastKnownPosition();
      final now = _now().toUtc();
      final lastKnownFresh = position != null &&
          !now.difference(position.timestamp.toUtc()).isNegative &&
          now.difference(position.timestamp.toUtc()) <= freshnessWindow;
      if (position == null || !lastKnownFresh) {
        try {
          position = await _getCurrentPosition(currentPositionTimeout);
        } catch (error) {
          Logger.debug('ChatLocationService: current position unavailable: $error');
        }
      }
      if (position == null) return;
      if (!_isValidCoordinate(position.latitude, position.longitude)) return;

      final lat = double.parse(position.latitude.toStringAsFixed(4));
      final lon = double.parse(position.longitude.toStringAsFixed(4));
      final observedAt = position.timestamp.toUtc();

      String? label = existing?.label;
      double? geocodedLat = existing?.geocodedLatitude;
      double? geocodedLon = existing?.geocodedLongitude;

      final needsGeocode = label == null ||
          geocodedLat == null ||
          geocodedLon == null ||
          _distanceMeters(geocodedLat, geocodedLon, lat, lon) > geocodeHysteresisMeters;
      if (needsGeocode) {
        final resolved = await _reverseGeocode(lat, lon);
        if (resolved != null && resolved.trim().isNotEmpty) {
          label = resolved.trim();
          geocodedLat = lat;
          geocodedLon = lon;
        } else {
          // Do not pair a stale label from a previous location (>200m away) with new
          // coordinates; fail open to coordinates-only and retry geocoding next refresh.
          label = null;
          geocodedLat = null;
          geocodedLon = null;
        }
      }

      // Re-check toggle and account before persisting in case user turned it off or signed out mid-flight.
      if (_currentUid() != uid || !isEnabled) return;
      await _saveCache(
        uid,
        _CachedFix(
          latitude: lat,
          longitude: lon,
          observedAt: observedAt,
          label: label,
          geocodedLatitude: geocodedLat,
          geocodedLongitude: geocodedLon,
        ),
      );
    } catch (error) {
      Logger.debug('ChatLocationService: refresh skipped: $error');
    }
  }

  static bool _isValidCoordinate(double lat, double lon) =>
      lat.isFinite && lon.isFinite && lat >= -90.0 && lat <= 90.0 && lon >= -180.0 && lon <= 180.0;

  /// Returns the current location context for a chat or voice turn without blocking on GPS.
  Future<ChatLocationSnapshot?> snapshotForSend() async {
    final uid = _currentUid();
    if (uid.isEmpty) return null;
    if (!isEnabled) {
      await _clearCacheForUid(uid);
      return const ChatLocationSnapshot.off();
    }
    try {
      final serviceEnabled = await _isLocationServiceEnabled();
      final permission = await _checkPermission();
      if (!serviceEnabled || !_isGranted(permission)) {
        await _clearCacheForUid(uid);
        return const ChatLocationSnapshot.permissionNeeded();
      }

      final cached = _loadCache(uid);
      if (cached != null) {
        if (!_isFresh(cached)) {
          unawaited(refreshIfNeeded());
        }
        return ChatLocationSnapshot.available(
          latitude: cached.latitude,
          longitude: cached.longitude,
          label: cached.label,
          observedAt: cached.observedAt,
        );
      }

      // Cold cache: check OS last-known position immediately without waiting for GPS,
      // and kick off an async refresh + reverse-geocode for subsequent turns.
      unawaited(refreshIfNeeded(force: true));
      final lastKnown = await _getLastKnownPosition();
      if (lastKnown != null && _isValidCoordinate(lastKnown.latitude, lastKnown.longitude)) {
        return ChatLocationSnapshot.available(
          latitude: lastKnown.latitude,
          longitude: lastKnown.longitude,
          observedAt: lastKnown.timestamp.toUtc(),
        );
      }
      return const ChatLocationSnapshot.unavailable();
    } catch (error) {
      Logger.debug('ChatLocationService: snapshotForSend degraded: $error');
      return const ChatLocationSnapshot.unavailable();
    }
  }

  @visibleForTesting
  void resetMemoryCache() {
    _cachedUid = null;
    _cachedFix = null;
    _inFlightRefresh = null;
  }
}
