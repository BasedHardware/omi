import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/foundation.dart';
import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Default-on remote switch for parking the live pendant uplink while locked (SCA-7154, SCA-9092).
///
/// Missing, unloaded, or unreadable flag state keeps parking enabled (`ops_kill`, `fail: open`).
/// Reads the authenticated Omi flag store (`GET /v1/flags`) directly on foreground/capture entry
/// so an explicit `false` disables parking even when analytics consent is turned off, while
/// sharing the same `locked_uplink_park` key with older released clients.
abstract final class LockedUplinkParkGate {
  static const enabledFlag = 'locked_uplink_park';
  static const refreshEvery = Duration(minutes: 15);

  @visibleForTesting
  static bool? overrideForTesting;

  static bool? _resolved;
  static AuthSessionSnapshot? _answeredFor;
  static AuthSessionSnapshot? _askedFor;
  static DateTime? _askedAt;
  static AuthSessionSnapshot? _inFlightFor;
  static StreamSubscription<int>? _sessionEvents;

  static AuthSessionSnapshot? Function() _capture = _authSession;
  static bool Function(AuthSessionSnapshot session) _isCurrent = _authSessionCurrent;
  static Future<ApiResult<List<GeneratedClientFlag>>> Function() _fetch = _fetchFlags;
  static Stream<int> Function() _sessionChanges = _authSessionChanges;
  static DateTime Function() _now = DateTime.now;

  static bool enabled({bool? Function(String key)? readFlag}) {
    final override = overrideForTesting;
    if (override != null) return override;
    if (readFlag != null) {
      try {
        return readFlag(enabledFlag) ?? true;
      } catch (_) {
        return true;
      }
    }
    final session = _capture();
    if (_answeredFor != null && !_same(_answeredFor, session)) _retire();
    if (_resolved != null) return _resolved!;
    try {
      return AnalyticsManager().resolvedCachedBoolean(enabledFlag) ?? true;
    } catch (_) {
      return true;
    }
  }

  /// Refreshes `locked_uplink_park` directly from `GET /v1/flags` for the signed-in session
  /// at most once per [refreshEvery], independent of analytics consent. Call on foreground
  /// capture start or app resume so background locked sessions never wake the radio to poll.
  static void refreshIfDue() {
    if (overrideForTesting != null) return;
    _sessionEvents ??= _sessionChanges().listen((_) => _retire());
    final session = _capture();
    if (session == null) {
      _retire();
      return;
    }
    if (_answeredFor != null && !_same(_answeredFor, session)) _retire();
    if (_same(_inFlightFor, session)) return;
    final now = _now();
    final askedAt = _askedAt;
    if (_same(_askedFor, session) && askedAt != null && now.difference(askedAt) < refreshEvery) return;
    _askedFor = session;
    _askedAt = now;
    _inFlightFor = session;
    unawaited(_ask(session));
  }

  static Future<void> _ask(AuthSessionSnapshot session) async {
    ApiResult<List<GeneratedClientFlag>>? result;
    try {
      result = await _fetch();
    } catch (_) {}
    if (!_same(_inFlightFor, session)) return;
    _inFlightFor = null;
    if (!_isCurrent(session)) {
      _retire();
      return;
    }
    if (result case ApiSuccess(:final data)) {
      bool? answer;
      for (final flag in data) {
        if (flag.key == enabledFlag && flag.variant == null) {
          answer = flag.enabled;
          break;
        }
      }
      _answeredFor = session;
      _resolved = answer;
    }
  }

  static void _retire() {
    _answeredFor = null;
    _askedFor = null;
    _askedAt = null;
    _inFlightFor = null;
    _resolved = null;
  }

  static bool _same(AuthSessionSnapshot? a, AuthSessionSnapshot? b) =>
      a != null && b != null && a.ownerUid == b.ownerUid && a.generation == b.generation;

  static AuthSessionSnapshot? _authSession() {
    if (Firebase.apps.isEmpty) return null;
    try {
      return AuthService.instance.captureSessionSnapshot();
    } catch (_) {
      return null;
    }
  }

  static bool _authSessionCurrent(AuthSessionSnapshot session) {
    if (Firebase.apps.isEmpty) return false;
    try {
      return AuthService.instance.isSessionSnapshotCurrent(session);
    } catch (_) {
      return false;
    }
  }

  static Future<ApiResult<List<GeneratedClientFlag>>> _fetchFlags() => const OmiFlagsApi().getClientFlags();

  static Stream<int> _authSessionChanges() {
    if (Firebase.apps.isEmpty) return const Stream.empty();
    try {
      return AuthService.instance.sessionGenerationEvents;
    } catch (_) {
      return const Stream.empty();
    }
  }

  @visibleForTesting
  static void debugConfigure({
    required AuthSessionSnapshot? Function() session,
    required bool Function(AuthSessionSnapshot session) isCurrent,
    required Future<ApiResult<List<GeneratedClientFlag>>> Function() fetch,
    Stream<int> Function()? sessionChanges,
    DateTime Function()? now,
  }) {
    debugReset();
    _capture = session;
    _isCurrent = isCurrent;
    _fetch = fetch;
    _sessionChanges = sessionChanges ?? () => const Stream.empty();
    _now = now ?? DateTime.now;
  }

  @visibleForTesting
  static void debugReset() {
    unawaited(_sessionEvents?.cancel());
    _sessionEvents = null;
    overrideForTesting = null;
    _capture = _authSession;
    _isCurrent = _authSessionCurrent;
    _fetch = _fetchFlags;
    _sessionChanges = _authSessionChanges;
    _now = DateTime.now;
    _retire();
  }
}
