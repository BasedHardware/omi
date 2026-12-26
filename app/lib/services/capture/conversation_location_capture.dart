import 'dart:async';

import 'package:geolocator/geolocator.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/utils/logger.dart';

typedef LocationServiceEnabled = Future<bool> Function();
typedef LocationPermissionReader = Future<LocationPermission> Function();
typedef LocationPermissionRequester = Future<LocationPermission> Function();
typedef CurrentPositionReader = Future<Position> Function();
typedef LastPositionReader = Future<Position?> Function();
typedef GeolocationUploader = Future<bool> Function(Geolocation geolocation);
typedef LocationGrantHandler = Future<void> Function();
typedef LocationClock = DateTime Function();

/// Captures the location that belongs to a recording before the backend can
/// finalize its conversation.
///
/// Foreground recording only needs while-in-use / ACCESS_FINE_LOCATION (or
/// coarse). Android does **not** need ACCESS_BACKGROUND_LOCATION for this
/// path. The recording snapshot starts with a cached position and can request
/// one bounded fix when a fresh cache entry is unavailable.
class ConversationLocationCapture {
  ConversationLocationCapture({
    LocationServiceEnabled? isLocationServiceEnabled,
    LocationPermissionReader? checkPermission,
    LocationPermissionRequester? requestPermission,
    CurrentPositionReader? getCurrentPosition,
    LastPositionReader? getLastKnownPosition,
    GeolocationUploader? upload,
    LocationGrantHandler? onNewlyGranted,
    LocationClock? now,
    Stopwatch Function() newStopwatch = Stopwatch.new,
    this.currentPositionTimeout = const Duration(seconds: 2),
    this.totalTimeout = const Duration(seconds: 3),
    this.lastKnownMaxAge = const Duration(minutes: 5),
    this.permissionRequestTimeout = const Duration(minutes: 2),
  })  : _isLocationServiceEnabled = isLocationServiceEnabled ?? Geolocator.isLocationServiceEnabled,
        _checkPermission = checkPermission ?? Geolocator.checkPermission,
        _requestPermission = requestPermission ?? Geolocator.requestPermission,
        _getCurrentPosition = getCurrentPosition,
        _getLastKnownPosition = getLastKnownPosition ?? _defaultLastKnownPosition,
        _upload = upload ?? ((geolocation) => updateUserGeolocation(geolocation: geolocation)),
        _onNewlyGranted = onNewlyGranted,
        _newStopwatch = newStopwatch,
        _now = now ?? DateTime.now;

  final LocationServiceEnabled _isLocationServiceEnabled;
  final LocationPermissionReader _checkPermission;
  final LocationPermissionRequester _requestPermission;
  final CurrentPositionReader? _getCurrentPosition;
  final LastPositionReader _getLastKnownPosition;
  final GeolocationUploader _upload;
  final LocationGrantHandler? _onNewlyGranted;
  final Stopwatch Function() _newStopwatch;
  final LocationClock _now;
  final Duration currentPositionTimeout;
  final Duration totalTimeout;
  final Duration lastKnownMaxAge;
  final Duration permissionRequestTimeout;

  // Future.timeout does not cancel the underlying HTTP request. Keep
  // compatibility writes ordered so an older timed-out request cannot finish
  // after a newer session and put the user's cache back in the past.
  Future<void> _uploadTail = Future<void>.value();

  /// Medium accuracy maps to Android PRIORITY_BALANCED_POWER_ACCURACY so a
  /// while-in-use / approximate grant can still return a fix.
  static Future<Position> _defaultCurrentPosition(Duration budget) => Geolocator.getCurrentPosition(
        locationSettings: LocationSettings(accuracy: LocationAccuracy.medium, timeLimit: budget),
      );

  static Future<Position?> _defaultLastKnownPosition() async {
    return await Geolocator.getLastKnownPosition() ??
        await Geolocator.getLastKnownPosition(forceAndroidLocationManager: true);
  }

  bool _isFresh(Position position) {
    final age = _now().toUtc().difference(position.timestamp.toUtc());
    return !age.isNegative && age <= lastKnownMaxAge;
  }

  // Android reports even permanent refusals as denied on later checks.
  // The OS grant belongs to this app installation, across accounts and sessions.
  static const _refusalKey = 'conversationLocationPermissionRefused';
  static Future<bool>? _pendingRequest;

  static bool _granted(LocationPermission permission) =>
      permission == LocationPermission.whileInUse || permission == LocationPermission.always;

  Future<bool> _requestOnce() async {
    final permission = await _requestPermission().timeout(permissionRequestTimeout);
    if (permission == LocationPermission.denied || permission == LocationPermission.deniedForever) {
      await SharedPreferencesUtil().saveBool(_refusalKey, true);
    }
    if (!_granted(permission)) return false;
    try {
      await _onNewlyGranted?.call();
    } catch (e) {
      Logger.log('Post-grant location hook failed: $e');
    }
    return true;
  }

  /// Returns the recording-owned snapshot without writing the compatibility
  /// user cache. Permission prompting is outside the capture deadline so a
  /// human response cannot consume the location-fix budget.
  Future<Geolocation?> capture({bool promptIfDenied = true}) async {
    try {
      if (!await _isLocationServiceEnabled()) {
        Logger.log('Location service is not enabled, skipping conversation location');
        return null;
      }

      final permission = await _checkPermission();
      final refused = SharedPreferencesUtil().getBool(_refusalKey);
      if (_granted(permission)) {
        if (refused) await SharedPreferencesUtil().saveBool(_refusalKey, false);
      } else {
        if (permission != LocationPermission.denied || !promptIfDenied || refused) return null;
        var request = _pendingRequest;
        if (request == null) {
          late final Future<bool> created;
          created = _requestOnce().whenComplete(() {
            if (identical(_pendingRequest, created)) _pendingRequest = null;
          });
          _pendingRequest = request = created;
        }
        if (!await request) return null;
      }

      return await _capturePosition();
    } on TimeoutException {
      Logger.log('Conversation location capture timed out; recording will continue');
      return null;
    } catch (e) {
      Logger.error('Error capturing conversation location: $e');
      return null;
    }
  }

  /// Best-effort compatibility write for the backend user-location cache.
  Future<void> uploadCompatibilitySnapshot(Geolocation geolocation) async {
    try {
      await _enqueueUpload(geolocation).timeout(totalTimeout);
    } catch (e) {
      Logger.log('Conversation location compatibility upload failed; preserving recording snapshot');
    }
  }

  /// Returns the recording-owned snapshot even when the compatibility write
  /// fails. Capture has its own post-permission deadline; the compatibility
  /// write only uses time left in the overall best-effort call budget.
  Future<Geolocation?> captureAndUpload({bool promptIfDenied = true}) async {
    final stopwatch = _newStopwatch()..start();
    final geolocation = await capture(promptIfDenied: promptIfDenied);
    if (geolocation == null) return null;
    try {
      final remaining = totalTimeout - stopwatch.elapsed;
      if (remaining <= Duration.zero) {
        Logger.log('Conversation location capture deadline elapsed before compatibility upload');
        return geolocation;
      }
      await _enqueueUpload(geolocation).timeout(remaining);
    } catch (e) {
      Logger.log('Conversation location compatibility upload failed; preserving recording snapshot');
    }
    return geolocation;
  }

  Future<void> _enqueueUpload(Geolocation geolocation) {
    final upload = _uploadTail.then<void>((_) async {
      await _upload(geolocation);
    });
    _uploadTail = upload.catchError((_) {});
    return upload;
  }

  Future<Geolocation?> _capturePosition() async {
    final stopwatch = _newStopwatch()..start();
    Position? lastKnown;
    try {
      lastKnown = await _getLastKnownPosition().timeout(totalTimeout);
    } on TimeoutException {
      rethrow;
    } catch (e) {
      Logger.log('Last-known conversation location failed: $e');
    }

    Position? position;
    var captureSource = 'current_position';
    if (lastKnown != null && _isFresh(lastKnown)) {
      position = lastKnown;
      captureSource = 'last_known_position';
    } else {
      final remaining = totalTimeout - stopwatch.elapsed;
      if (remaining <= Duration.zero) return null;
      final budget = remaining < currentPositionTimeout ? remaining : currentPositionTimeout;
      try {
        final readCurrent = _getCurrentPosition;
        position = await (readCurrent == null ? _defaultCurrentPosition(budget) : readCurrent()).timeout(budget);
      } catch (e) {
        Logger.log('Fresh conversation location fix failed: $e');
      }
    }
    if (position == null) return null;

    return Geolocation(
      latitude: position.latitude,
      longitude: position.longitude,
      altitude: position.altitude,
      accuracy: position.accuracy,
      time: position.timestamp.toUtc(),
      captureSource: captureSource,
    );
  }
}
