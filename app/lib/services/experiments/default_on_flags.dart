import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Released behaviour with a remote off switch (`ops_kill`, `fail: open`): on unless the Omi flag
/// store says an explicit `false`. A missing rule, a failed request and the time before the first
/// answer are on.
///
/// One `GET /v1/flags` request per signed-in session and [refreshEvery] answers every key, whatever
/// the analytics choice. Older released clients read the same keys as enable flags.
abstract final class DefaultOnFlags {
  static const refreshEvery = Duration(minutes: 15);

  static final Map<String, bool> _overrides = {};

  /// The store's explicit answers, and the session they, the last ask and the request in flight belong to.
  static Map<String, bool> _answers = const {};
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
  static bool? Function(String key) _cached = _analyticsAnswer;

  /// Never waits, throws or notifies, so a build may call it.
  static bool enabled(String key) {
    final override = _overrides[key];
    if (override != null) return override;
    final session = _answeredFor;
    // The store's own answer is final, so a key it leaves out is on whatever analytics cached earlier.
    if (session != null && _isCurrent(session)) return _answers[key] ?? true;
    try {
      return _cached(key) ?? true;
    } catch (_) {
      return true;
    }
  }

  /// Asks the store for the signed-in session at most once per [refreshEvery]. Call when Home opens
  /// and on foreground capture start or app resume, so a locked phone never wakes the radio to poll.
  static void refreshIfDue() {
    if (_overrides.isNotEmpty) return;
    final session = _capture();
    if (session == null) {
      _retire();
      return;
    }
    _sessionEvents ??= _sessionChanges().listen((_) => _retire());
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
      _answeredFor = session;
      _answers = {
        for (final flag in data)
          if (flag.variant == null) flag.key: flag.enabled,
      };
    }
  }

  static void _retire() {
    _answeredFor = null;
    _askedFor = null;
    _askedAt = null;
    _inFlightFor = null;
    _answers = const {};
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

  static bool? _analyticsAnswer(String key) => AnalyticsManager().resolvedCachedBoolean(key);

  static Stream<int> _authSessionChanges() {
    if (Firebase.apps.isEmpty) return const Stream.empty();
    try {
      return AuthService.instance.sessionGenerationEvents;
    } catch (_) {
      return const Stream.empty();
    }
  }

  // The members below are for tests only; [LockedUplinkParkGate] forwards to them.

  static bool? debugOverride(String key) => _overrides[key];

  /// Pins one key in a test; `null` unpins it. While any key is pinned nothing is requested.
  static void overrideForTesting(String key, bool? value) {
    if (value == null) {
      _overrides.remove(key);
    } else {
      _overrides[key] = value;
    }
  }

  static void debugConfigure({
    required AuthSessionSnapshot? Function() session,
    required bool Function(AuthSessionSnapshot session) isCurrent,
    required Future<ApiResult<List<GeneratedClientFlag>>> Function() fetch,
    Stream<int> Function()? sessionChanges,
    DateTime Function()? now,
    bool? Function(String key)? cached,
  }) {
    debugReset();
    _capture = session;
    _isCurrent = isCurrent;
    _fetch = fetch;
    _sessionChanges = sessionChanges ?? () => const Stream.empty();
    _now = now ?? DateTime.now;
    _cached = cached ?? _analyticsAnswer;
  }

  static void debugReset() {
    unawaited(_sessionEvents?.cancel());
    _sessionEvents = null;
    _overrides.clear();
    _capture = _authSession;
    _isCurrent = _authSessionCurrent;
    _fetch = _fetchFlags;
    _sessionChanges = _authSessionChanges;
    _now = DateTime.now;
    _cached = _analyticsAnswer;
    _retire();
  }
}

// One class per key: the flag registry check reads `enabledFlag` literals in this folder. Each off
// branch stays as the rollback an explicit `false` selects.

/// Every End seals the speech file still being written and sends its moment (X-Omi-Ended-At); an End
/// the server stored before its conversation exists is "result to come". Off: neither.
abstract final class EndOpenConversation {
  static const enabledFlag = 'end_open_conversation';
  static bool get enabled => DefaultOnFlags.enabled(enabledFlag);
}

/// End Conversation also shows when the server says the open conversation's latest speech came from
/// this app install. Off: only the listening session's own recording or lines decide.
abstract final class EndButtonByDevice {
  static const enabledFlag = 'end_button_by_device';
  static bool get enabled => DefaultOnFlags.enabled(enabledFlag);
}

/// The phone's own recognised lines show on the open conversation it feeds, Home's Listening row
/// returns on words spoken after an End, and the open conversation's page reports its transcript as
/// on screen so a batch-only session streams. Off: none of the three.
abstract final class InstantLiveText {
  static const enabledFlag = 'instant_live_text';
  static bool get enabled => DefaultOnFlags.enabled(enabledFlag);
}

/// An ended conversation shows its title and emoji on Home once the server has fixed them, before
/// its summary. Off: "Processing…" stays until the summary is stored.
abstract final class EarlyTitleIcon {
  static const enabledFlag = 'early_title_icon';
  static bool get enabled => DefaultOnFlags.enabled(enabledFlag);
}

/// The page of a conversation still in progress has no audio player. Off: the Transcript tab shows
/// the player over the audio saved so far.
abstract final class NoLivePlayer {
  static const enabledFlag = 'no_live_player';
  static bool get enabled => DefaultOnFlags.enabled(enabledFlag);
}
