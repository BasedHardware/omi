import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/experiments.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/experiments_wire.g.dart' show GeneratedExperimentAssignment;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/auth_service.dart';

/// One assigned arm: its name and the values the server sent with it (empty when it sent none).
/// Read through [ServerExperiments.arm] and [ServerExperiments.value].
typedef ServerArm = ({String arm, Map<String, dynamic> payload});

abstract final class ListenSilenceExperiment {
  static const enabledFlag = 'mobile-listen-silence';
}

/// Experiments whose arm the server assigns (`backend/utils/flag_experiments.py`,
/// `product/experiments/README.md`). The split, the audience and each arm's payload live in the
/// experiment's rule in the Omi flag store and change without an app build. The server stores the arm
/// and records the exposure when it first answers, so a reader here never records one.
///
/// A reader passes its built-in default: it applies while signed out, before the first answer, when
/// the account is outside the experiment and when the server sends an arm or value this build does
/// not know. The last answer is kept on the phone, so a cold start shows the same arm.
final class ServerExperiments {
  ServerExperiments._();

  static final ServerExperiments instance = ServerExperiments._();

  /// The experiments this build can show. The server assigns only the keys asked for, so a build that
  /// cannot show an experiment never joins it. Add the key in the change that adds its reader.
  static const List<String> shown = [ListenSilenceExperiment.enabledFlag];

  static const refreshEvery = Duration(minutes: 15);
  static const _storeKey = 'server_experiments.v1';
  static const _debugKeys = String.fromEnvironment('OMI_DEBUG_EXPERIMENT_KEYS');

  final ValueNotifier<Map<String, ServerArm>> _arms = ValueNotifier(const {});
  StreamSubscription<int>? _sessionEvents;
  String? _owner;
  AuthSessionSnapshot? _askedFor;
  DateTime? _askedAt;
  AuthSessionSnapshot? _inFlightFor;

  List<String> _keys = [
    ...shown,
    // Development builds only: `--dart-define=OMI_DEBUG_EXPERIMENT_KEYS=a,b` asks for test keys.
    if (!kReleaseMode && _debugKeys.isNotEmpty) ..._debugKeys.split(','),
  ];
  AuthSessionSnapshot? Function() _capture = _authSession;
  bool Function(AuthSessionSnapshot session) _isCurrent = _authSessionCurrent;
  Future<ApiResult<List<GeneratedExperimentAssignment>>> Function(List<String> keys) _fetch = _fetchArms;
  Stream<int> Function() _sessionChanges = _authSessionChanges;
  DateTime Function() _now = DateTime.now;

  /// Rebuild on this when a screen should follow an arm that arrives after it was built.
  ValueListenable<Map<String, ServerArm>> get listenable => _arms;

  /// The account's arm of [key] when it is one of [known], else [fallback].
  String arm(String key, {required String fallback, required Set<String> known}) {
    refreshIfDue();
    final arm = _arms.value[key]?.arm;
    return arm != null && known.contains(arm) ? arm : fallback;
  }

  /// One value of the arm's payload, or [fallback] when it is absent or not a [T].
  T value<T>(String key, String field, {required T fallback}) {
    refreshIfDue();
    final value = _arms.value[key]?.payload[field];
    return value is T ? value : fallback;
  }

  /// Ask for this session's arms unless they were asked for within [refreshEvery] or a request is
  /// running. Called when the app starts, when it returns to the foreground, on sign-in and by
  /// every read, so an account joins when it opens the app, not when one screen is drawn.
  void refreshIfDue() {
    if (_keys.isEmpty) return;
    _sessionEvents ??= _sessionChanges().listen((_) {
      _retire();
      refreshIfDue();
    });
    final session = _capture();
    if (session == null) return _retire();
    if (_owner != null && _owner != session.ownerUid) _retire();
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
    if (_owner != session.ownerUid) {
      final kept = await _readKept(session.ownerUid);
      if (!_same(_inFlightFor, session)) return;
      _owner = session.ownerUid;
      _arms.value = kept;
    }
    ApiResult<List<GeneratedExperimentAssignment>>? result;
    try {
      result = await _fetch(_keys);
    } catch (_) {}
    // Retired or replaced while waiting, or the session ended: the answer is not this session's.
    if (!_same(_inFlightFor, session)) return;
    _inFlightFor = null;
    if (!_isCurrent(session)) return _retire();
    // A failed request keeps the last answer; a later read asks again after [refreshEvery].
    if (result case ApiSuccess(:final data)) {
      final arms = <String, ServerArm>{
        for (final row in data)
          if (_keys.contains(row.key)) row.key: (arm: row.arm, payload: _payload(row.payloadJson)),
      };
      _arms.value = Map.unmodifiable(arms);
      await _keep(session.ownerUid, arms);
    }
  }

  /// The session ended or changed: drop its arms, its throttle and any request still running.
  void _retire() {
    _owner = null;
    _askedFor = null;
    _askedAt = null;
    _inFlightFor = null;
    _arms.value = const {};
  }

  static Map<String, dynamic> _payload(String? json) {
    if (json == null) return const {};
    try {
      final value = jsonDecode(json);
      return value is Map<String, dynamic> ? value : const {};
    } catch (_) {
      return const {};
    }
  }

  /// The last answer kept for [uid]; another account's answer is never read.
  Future<Map<String, ServerArm>> _readKept(String uid) async {
    try {
      final kept = jsonDecode((await SharedPreferences.getInstance()).getString(_storeKey) ?? '');
      if (kept is! Map || kept['uid'] != uid || kept['arms'] is! Map) return const {};
      return Map.unmodifiable({
        for (final MapEntry(:key, :value) in (kept['arms'] as Map).entries)
          if (key is String && _keys.contains(key) && value is Map && value['arm'] is String)
            key: (arm: value['arm'] as String, payload: _payload(value['payload'] as String?)),
      });
    } catch (_) {
      return const {};
    }
  }

  Future<void> _keep(String uid, Map<String, ServerArm> arms) async {
    try {
      final kept = {
        'uid': uid,
        'arms': {
          for (final MapEntry(:key, :value) in arms.entries)
            key: {'arm': value.arm, 'payload': jsonEncode(value.payload)},
        },
      };
      await (await SharedPreferences.getInstance()).setString(_storeKey, jsonEncode(kept));
    } catch (_) {}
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

  static Future<ApiResult<List<GeneratedExperimentAssignment>>> _fetchArms(List<String> keys) =>
      const ExperimentsApi().getAssignments(keys);

  static Stream<int> _authSessionChanges() {
    try {
      return AuthService.instance.sessionGenerationEvents;
    } catch (_) {
      return const Stream.empty();
    }
  }

  /// Test seam: replaces the keys, the auth session, the request, the session-change stream and the clock.
  @visibleForTesting
  void debugConfigure({
    required List<String> keys,
    required AuthSessionSnapshot? Function() session,
    required Future<ApiResult<List<GeneratedExperimentAssignment>>> Function(List<String> keys) fetch,
    bool Function(AuthSessionSnapshot session)? isCurrent,
    Stream<int> Function()? sessionChanges,
    DateTime Function()? now,
  }) {
    unawaited(_sessionEvents?.cancel());
    _sessionEvents = null;
    _retire();
    _keys = keys;
    _capture = session;
    _isCurrent = isCurrent ?? (_) => true;
    _fetch = fetch;
    _sessionChanges = sessionChanges ?? () => const Stream.empty();
    _now = now ?? DateTime.now;
  }
}
