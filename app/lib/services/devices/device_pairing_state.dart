// Owns device pairing-key normalization and session-scoped caching of server-backed
// device pairing state so pre-pairing 0x80000000 factory ring audio is skipped
// fail-safe without risking data loss on app reinstalls or cross-phone switches.
import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';

typedef DevicePairingStateFetcher = Future<DevicePairingState?> Function({
  required String deviceKey,
  String? firmwareVersion,
  required bool markPaired,
});

/// Resolved pairing key together with whether it comes from the stable
/// hardware serial number (DIS `0x2A25`) rather than an ephemeral local ID.
class ResolvedDevicePairingKey {
  const ResolvedDevicePairingKey({
    required this.deviceKey,
    required this.isStableHardwareSerial,
  });

  final String deviceKey;
  final bool isStableHardwareSerial;
}

/// Resolves the canonical pairing key for a device, distinguishing stable
/// hardware serial numbers from ephemeral fallback identifiers (e.g. iOS BLE UUIDs).
ResolvedDevicePairingKey? resolveDevicePairingKeyInfo(
  BtDevice? primary, {
  BtDevice? secondary,
  String? fallbackId,
}) {
  final stable = normalizeDevicePairingKey(primary?.serialNumber) ?? normalizeDevicePairingKey(secondary?.serialNumber);
  if (stable != null) {
    return ResolvedDevicePairingKey(deviceKey: stable, isStableHardwareSerial: true);
  }
  final fallback = normalizeDevicePairingKey(primary?.id) ??
      normalizeDevicePairingKey(secondary?.id) ??
      normalizeDevicePairingKey(fallbackId);
  if (fallback != null) {
    return ResolvedDevicePairingKey(deviceKey: fallback, isStableHardwareSerial: false);
  }
  return null;
}

/// Resolves the canonical pairing key for a device, preferring the hardware
/// serial number when available so reinstalls and cross-phone switches match.
String? resolveDevicePairingKey(
  BtDevice? primary, {
  BtDevice? secondary,
  String? fallbackId,
}) =>
    resolveDevicePairingKeyInfo(primary, secondary: secondary, fallbackId: fallbackId)?.deviceKey;

/// Session-scoped in-memory cache around [checkOrMarkDevicePairingState].
///
/// Only confirmed `previously_paired == true` states (and successful
/// `mark_paired: true` transitions) are cached per `(uid, deviceKey)` so
/// reconnects avoid redundant HTTP calls while failures/unknowns fail safe and
/// retry on the next pass.
class DevicePairingStateTracker {
  DevicePairingStateTracker({
    DevicePairingStateFetcher? fetcher,
    String Function()? currentUid,
  })  : _fetcher = fetcher ?? _defaultFetcher,
        _currentUid = currentUid ?? _defaultCurrentUid;

  static final DevicePairingStateTracker shared = DevicePairingStateTracker();

  final DevicePairingStateFetcher _fetcher;
  final String Function() _currentUid;

  final Map<({String uid, String deviceKey}), DevicePairingState> _pairedCache = {};
  final Map<({String uid, String deviceKey}), Future<DevicePairingState?>> _inFlight = {};
  final Set<({String uid, String deviceId})> _locallyPairedBeforeConnect = {};

  void noteLocallyPairedBeforeConnect({required String uid, required String deviceId}) {
    final normalizedId = normalizeDevicePairingKey(deviceId);
    if (uid.isEmpty || normalizedId == null) return;
    _locallyPairedBeforeConnect.add((uid: uid, deviceId: normalizedId));
  }

  bool wasLocallyPairedBeforeConnect(String deviceId) {
    final normalizedId = normalizeDevicePairingKey(deviceId);
    final uid = _currentUid();
    if (uid.isEmpty || normalizedId == null) return false;
    return _locallyPairedBeforeConnect.contains((uid: uid, deviceId: normalizedId));
  }

  static Future<DevicePairingState?> _defaultFetcher({
    required String deviceKey,
    String? firmwareVersion,
    required bool markPaired,
  }) =>
      checkOrMarkDevicePairingState(
        deviceKey: deviceKey,
        firmwareVersion: firmwareVersion,
        markPaired: markPaired,
      );

  static String _defaultCurrentUid() {
    try {
      return SharedPreferencesUtil().uid;
    } catch (_) {
      return '';
    }
  }

  /// Queries or marks pairing state for [deviceKey].
  ///
  /// Returns `null` when unknown / unreachable (fail-safe: callers must keep
  /// all ring records untouched).
  Future<DevicePairingState?> getOrMark({
    required String deviceKey,
    String? firmwareVersion,
    required bool markPaired,
  }) async {
    final normalizedKey = normalizeDevicePairingKey(deviceKey);
    if (normalizedKey == null) return null;

    final uid = _currentUid();
    final cacheKey = (uid: uid, deviceKey: normalizedKey);
    if (uid.isNotEmpty) {
      final cached = _pairedCache[cacheKey];
      if (cached != null) return cached;
    }

    if (!markPaired) {
      final existing = _inFlight[cacheKey];
      if (existing != null) return existing;
    }

    final future = _fetcher(
      deviceKey: normalizedKey,
      firmwareVersion: firmwareVersion,
      markPaired: markPaired,
    );
    if (!markPaired) _inFlight[cacheKey] = future;

    try {
      final result = await future;
      if (result == null) return null;
      if (uid.isNotEmpty && (result.previouslyPaired || markPaired)) {
        _pairedCache[cacheKey] = DevicePairingState(
          previouslyPaired: true,
          firstPairedAt: result.firstPairedAt,
          firstDevicePairedAt: result.firstDevicePairedAt,
          accountCreatedAt: result.accountCreatedAt,
          isFirstTimeBuyer: result.isFirstTimeBuyer,
          firstPairingSeenAt: result.firstPairingSeenAt,
        );
      }
      return result;
    } finally {
      if (!markPaired && identical(_inFlight[cacheKey], future)) {
        _inFlight.remove(cacheKey);
      }
    }
  }

  @visibleForTesting
  void clearCache() {
    _pairedCache.clear();
    _inFlight.clear();
    _locallyPairedBeforeConnect.clear();
  }
}
