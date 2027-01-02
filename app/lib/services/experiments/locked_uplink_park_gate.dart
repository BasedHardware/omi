import 'package:flutter/foundation.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/default_on_flags.dart';

/// Default-on remote switch for parking the live pendant uplink while locked (SCA-7154, SCA-9092).
/// Only an explicit `false` from the Omi flag store disables parking; see [DefaultOnFlags].
abstract final class LockedUplinkParkGate {
  static const enabledFlag = 'locked_uplink_park';

  @visibleForTesting
  static bool? get overrideForTesting => DefaultOnFlags.debugOverride(enabledFlag);

  @visibleForTesting
  static set overrideForTesting(bool? value) => DefaultOnFlags.overrideForTesting(enabledFlag, value);

  static bool enabled({bool? Function(String key)? readFlag}) {
    if (readFlag == null || overrideForTesting != null) return DefaultOnFlags.enabled(enabledFlag);
    try {
      return readFlag(enabledFlag) ?? true;
    } catch (_) {
      return true;
    }
  }

  static void refreshIfDue() => DefaultOnFlags.refreshIfDue();

  @visibleForTesting
  static void debugConfigure({
    required AuthSessionSnapshot? Function() session,
    required bool Function(AuthSessionSnapshot session) isCurrent,
    required Future<ApiResult<List<GeneratedClientFlag>>> Function() fetch,
    Stream<int> Function()? sessionChanges,
    DateTime Function()? now,
  }) =>
      DefaultOnFlags.debugConfigure(
          session: session, isCurrent: isCurrent, fetch: fetch, sessionChanges: sessionChanges, now: now);

  @visibleForTesting
  static void debugReset() => DefaultOnFlags.debugReset();
}
