import 'dart:async';

import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

/// How long account deletion waits for the paired-device cleanup before wiping preferences anyway.
const deletedAccountPairingCleanupTimeout = Duration(seconds: 5);

Future<void> clearDeletedAccountSession({
  required AuthService authService,
  required FutureOr<void> Function() clearUserState,
  required Future<void> Function() clearWal,
  required Future<void> Function() clearPreferences,
  Future<void> Function()? purgeAccountAudio,
  Future<void> Function()? rememberDeletedAccount,
  Future<void> Function(bool Function() isCancelled)? forgetPairedDevices,
  Duration pairingCleanupTimeout = deletedAccountPairingCleanupTimeout,
}) async {
  // The deleted account's local recordings go first, while the WAL session
  // still belongs to that account: clearUserState retires them otherwise and
  // the next sign-in parks them as another account's audio forever.
  if (purgeAccountAudio != null) {
    try {
      await purgeAccountAudio();
    } catch (_) {
      // Best effort; the load-time purge keyed on rememberDeletedAccount
      // removes anything left behind.
    }
  }
  await clearUserState();
  await authService.expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.accountDeleted));
  try {
    await clearWal();
  } catch (_) {
    // Preferences still contain the primary identity/auth material and must
    // be cleared even when local audio cleanup fails.
  } finally {
    // Unlike Sign Out, deletion gives the phone's paired devices up: the next account on this phone
    // must not inherit native reconnect targets or AccessorySetupKit authorizations its preferences
    // no longer list (Apple's picker hides authorized devices, so it would never find them). Before
    // the preferences wipe, which holds the saved device ids; bounded, so a slow or missing native
    // side never holds up or fails a deletion the server already accepted.
    if (forgetPairedDevices != null) {
      var cancelled = false;
      try {
        await forgetPairedDevices(() => cancelled).timeout(
          pairingCleanupTimeout,
          onTimeout: () {
            cancelled = true;
          },
        );
      } catch (_) {
        cancelled = true;
      }
    }
    try {
      await clearPreferences();
    } catch (_) {
      // Best-effort cleanup: do not turn a completed server deletion into a
      // misleading failure screen because local storage is already degraded.
    }
    // After the wipe so the record survives it.
    if (rememberDeletedAccount != null) {
      try {
        await rememberDeletedAccount();
      } catch (_) {}
    }
  }
}
