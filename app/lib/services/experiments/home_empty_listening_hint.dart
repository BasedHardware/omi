import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/session_flag_request.dart';

/// Home with nothing listed under a live Omi: say when the conversation shows up.
///
/// Omi flag [enabledFlag], read by Home's own session-bound request ([SessionFlagRequest]). Home asks
/// only while it could show the hint, at most once per [refreshEvery] for one session.
abstract final class HomeEmptyListeningHint {
  static const enabledFlag = 'home-empty-listening-hint';
  static const refreshEvery = SessionFlagRequest.refreshEvery;

  static final _request = SessionFlagRequest(enabledFlag);

  /// Rebuild on this; [enabled] is its current value.
  static ValueListenable<bool> get listenable => _request.listenable;

  static bool get enabled => _request.enabled;

  /// Home could show the hint now.
  static void refreshIfDue() => _request.refreshIfDue();

  @visibleForTesting
  static void debugSetFlag(bool flag) => _request.debugSetFlag(flag);

  @visibleForTesting
  static void debugConfigure({
    required AuthSessionSnapshot? Function() session,
    required bool Function(AuthSessionSnapshot session) isCurrent,
    required Future<ApiResult<List<GeneratedClientFlag>>> Function() fetch,
    Stream<int> Function()? sessionChanges,
    DateTime Function()? now,
  }) =>
      _request.debugConfigure(
          session: session, isCurrent: isCurrent, fetch: fetch, sessionChanges: sessionChanges, now: now);

  @visibleForTesting
  static void debugReset() => _request.debugReset();
}
