import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/auth_service.dart';

/// One Omi flag, read by its own request to the authenticated flag store (`GET /v1/flags`) for the
/// signed-in session, not from the shared analytics flag map (empty on a cold start until something
/// else loads it).
///
/// On only after a request made for the current session answered with the rule on. Signed out,
/// anonymous, a new session (even for the same account), a failed request and no rule are off. The
/// caller asks only while it could show what the flag gates, at most once per [refreshEvery] for one
/// session, so a rule change reaches an open eligible screen within that time.
final class SessionFlagRequest {
  SessionFlagRequest(this.key);

  final String key;
  static const refreshEvery = Duration(minutes: 15);

  final ValueNotifier<bool> _on = ValueNotifier(false);
  bool _listed = false;
  bool _pinned = false;
  StreamSubscription<int>? _sessionEvents;

  /// The session the current answer, the last ask and the request in flight belong to.
  AuthSessionSnapshot? _answeredFor;
  AuthSessionSnapshot? _askedFor;
  DateTime? _askedAt;
  AuthSessionSnapshot? _inFlightFor;

  AuthSessionSnapshot? Function() _capture = _authSession;
  bool Function(AuthSessionSnapshot session) _isCurrent = _authSessionCurrent;
  Future<ApiResult<List<GeneratedClientFlag>>> Function() _fetch = _fetchFlags;
  Stream<int> Function() _sessionChanges = _authSessionChanges;
  DateTime Function() _now = DateTime.now;

  /// Rebuild on this; [enabled] is its current value.
  ValueListenable<bool> get listenable => _on;

  bool get enabled => _on.value;

  /// The current session's answer named this flag (its rule exists, on or off): an experiment can
  /// tell its control group (listed, off) from readers the rule does not reach (not listed).
  bool get listed => _listed;

  /// The caller could show the gated thing now: ask for this session's answer unless one was asked
  /// within [refreshEvery] or is in flight.
  void refreshIfDue() {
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

  Future<void> _ask(AuthSessionSnapshot session) async {
    ApiResult<List<GeneratedClientFlag>>? result;
    try {
      result = await _fetch();
    } catch (_) {}
    // Retired or replaced while waiting, or the session ended: the answer is not this session's.
    if (!_same(_inFlightFor, session)) return;
    _inFlightFor = null;
    if (!_isCurrent(session)) return _retire();
    var on = false;
    var listed = false;
    if (result case ApiSuccess(:final data)) {
      for (final flag in data) {
        if (flag.key == key && flag.variant == null) {
          on = flag.enabled;
          listed = true;
        }
      }
    }
    _answeredFor = session;
    _listed = listed;
    _on.value = on;
  }

  /// A session ended or changed: drop its answer, its throttle and any request still running.
  void _retire() {
    _answeredFor = null;
    _askedFor = null;
    _askedAt = null;
    _inFlightFor = null;
    _listed = false;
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

  // Test seams, reached only through each gate's @visibleForTesting statics.

  /// Pins the answer; no request follows until [debugReset].
  void debugSetFlag(bool flag, {bool listed = true}) {
    _pinned = true;
    _listed = listed;
    _on.value = flag;
  }

  /// Replaces the auth session, flag request, session-change stream and clock.
  void debugConfigure({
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

  void debugReset() {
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
