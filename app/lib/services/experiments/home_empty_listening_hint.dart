import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/auth_service.dart';

/// Home with nothing listed under a live Omi: say when the conversation shows up.
///
/// Omi flag [enabledFlag], read by this gate's own request to the authenticated flag store
/// (`GET /v1/flags`). On only after a request made for the current signed-in session answered
/// with the rule on. Signed out, anonymous, a new session (even for the same account), a failed
/// request and no rule are off. Home asks only while it could show the hint, at most once per
/// [refreshEvery] for one session, so a rule change reaches an open eligible Home within that time.
abstract final class HomeEmptyListeningHint {
  static const enabledFlag = 'home-empty-listening-hint';
  static const refreshEvery = Duration(minutes: 15);

  static final ValueNotifier<bool> _on = ValueNotifier(false);
  static bool _pinned = false;
  static StreamSubscription<int>? _sessionEvents;

  /// The session the current answer, the last ask and the request in flight belong to.
  static AuthSessionSnapshot? _answeredFor;
  static AuthSessionSnapshot? _askedFor;
  static DateTime? _askedAt;
  static AuthSessionSnapshot? _inFlightFor;

  static AuthSessionSnapshot? Function() _capture = _authSession;
  static bool Function(AuthSessionSnapshot session) _isCurrent = _authSessionCurrent;
  static Future<ApiResult<List<GeneratedClientFlag>>> Function() _fetch = _fetchFlags;
  static Stream<int> Function() _sessionChanges = _authSessionChanges;
  static DateTime Function() _now = DateTime.now;

  /// Rebuild on this; [enabled] is its current value.
  static ValueListenable<bool> get listenable => _on;

  static bool get enabled => _on.value;

  /// Home could show the hint now: ask for this session's answer unless one was asked within
  /// [refreshEvery] or is in flight.
  static void refreshIfDue() {
    if (_pinned) return;
    _sessionEvents ??= _sessionChanges().listen((_) => _retire());
    final session = _capture();
    if (session == null) return _retire();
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
    // Retired or replaced while waiting, or the session ended: the answer is not this Home's.
    if (!_same(_inFlightFor, session)) return;
    _inFlightFor = null;
    if (!_isCurrent(session)) return _retire();
    var on = false;
    if (result case ApiSuccess(:final data)) {
      for (final flag in data) {
        if (flag.key == enabledFlag && flag.variant == null) on = flag.enabled;
      }
    }
    _answeredFor = session;
    _on.value = on;
  }

  /// A session ended or changed: drop its answer, its throttle and any request still running.
  static void _retire() {
    _answeredFor = null;
    _askedFor = null;
    _askedAt = null;
    _inFlightFor = null;
    _on.value = false;
  }

  static bool _same(AuthSessionSnapshot? a, AuthSessionSnapshot? b) =>
      a != null && b != null && a.ownerUid == b.ownerUid && a.generation == b.generation;

  static AuthSessionSnapshot? _authSession() {
    try {
      return AuthService.instance.captureSessionSnapshot();
    } catch (_) {
      return null;
    }
  }

  static bool _authSessionCurrent(AuthSessionSnapshot session) {
    try {
      return AuthService.instance.isSessionSnapshotCurrent(session);
    } catch (_) {
      return false;
    }
  }

  static Future<ApiResult<List<GeneratedClientFlag>>> _fetchFlags() => const OmiFlagsApi().getClientFlags();

  static Stream<int> _authSessionChanges() {
    try {
      return AuthService.instance.sessionGenerationEvents;
    } catch (_) {
      return const Stream.empty();
    }
  }

  /// Tests and debug harnesses: pins the answer; no request follows until [debugReset].
  @visibleForTesting
  static void debugSetFlag(bool flag) {
    _pinned = true;
    _on.value = flag;
  }

  /// Tests: replaces the auth session, flag request, session-change stream and clock.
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
    _pinned = false;
    _capture = _authSession;
    _isCurrent = _authSessionCurrent;
    _fetch = _fetchFlags;
    _sessionChanges = _authSessionChanges;
    _now = DateTime.now;
    _retire();
  }
}
