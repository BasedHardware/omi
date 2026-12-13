import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/session_flag_request.dart';

/// Gate for the guided first memory: onboarding's first-memory step as a guided first recording
/// and a "What Omi saved" screen, instead of today's open step. Pendant users only.
///
/// Omi flag [enabledFlag], read by onboarding's own session-bound request ([SessionFlagRequest]):
/// off until an answer for the signed-in session says on, so a missing rule, a failed request and
/// a new session all keep today's step. Separate from the onboarding paywall experiments.
abstract final class GuidedFirstMemoryGate {
  static const enabledFlag = 'onboarding-guided-first-memory';

  /// Debug builds only: `--dart-define=OMI_GUIDED_FIRST_MEMORY=1` turns the guided step on locally.
  static const _localOverride = String.fromEnvironment('OMI_GUIDED_FIRST_MEMORY');

  static final _request = SessionFlagRequest(enabledFlag);

  /// Rebuild on this; [enabled] is its current value.
  static ValueListenable<bool> get listenable => _request.listenable;

  /// The flag alone; [shouldShow] also needs a pendant.
  static bool get enabled => _request.enabled;

  /// The signed-in session's flag answer named this flag: the reader is in the test (guided when
  /// [enabled], control when not). False before any answer, and when no rule exists.
  static bool get inTest => _request.listed;

  /// Onboarding could show the guided step soon (the reader is pairing a pendant).
  static void refreshIfDue() => _request.refreshIfDue();

  /// The guided step shows only with a connected pendant and the flag on.
  static bool shouldShow({required bool pendantConnected}) =>
      resolve(flagOn: enabled, pendantConnected: pendantConnected, localOverride: kDebugMode && _localOverride == '1');

  @visibleForTesting
  static bool resolve({required bool flagOn, required bool pendantConnected, bool localOverride = false}) =>
      pendantConnected && (flagOn || localOverride);

  @visibleForTesting
  static void debugSetFlag(bool flag, {bool inTest = true}) => _request.debugSetFlag(flag, listed: inTest);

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
