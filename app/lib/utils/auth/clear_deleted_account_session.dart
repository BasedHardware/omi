import 'dart:async';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

/// How long account deletion waits for the paired-device cleanup before wiping preferences anyway.
const deletedAccountPairingCleanupTimeout = Duration(seconds: 5);

/// Whether somebody else than [uid] is signed in, by Firebase or by what the app has saved.
bool accountReplaced(AuthService authService, String uid) =>
    uid.isNotEmpty &&
    {authService.firebaseUid ?? '', SharedPreferencesUtil().uid}.any((other) => other.isNotEmpty && other != uid);

/// [uid] is the deleted account. Everything after [purgeAccountAudio] belongs to whoever is signed in, so it stops as
/// soon as [isReplaced]: that is somebody else, or the account again in a new sign-in.
Future<void> clearDeletedAccountSession({
  required AuthService authService,
  required FutureOr<void> Function() clearUserState,
  required Future<void> Function() clearWal,
  required Future<void> Function() clearPreferences,
  String? uid,
  bool Function()? isReplaced,
  Future<void> Function()? purgeAccountAudio,
  Future<void> Function()? rememberDeletedAccount,
  Future<void> Function(bool Function() isCancelled)? forgetPairedDevices,
  Duration pairingCleanupTimeout = deletedAccountPairingCleanupTimeout,
}) async {
  final deleted = uid ?? authService.firebaseUid ?? '';
  bool replaced() => isReplaced?.call() ?? accountReplaced(authService, deleted);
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
  if (!replaced()) await clearUserState();
  if (!replaced()) {
    await authService.expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.accountDeleted));
  }
  try {
    if (!replaced()) await clearWal();
  } catch (_) {
    // Preferences still contain the primary identity/auth material and must
    // be cleared even when local audio cleanup fails.
  } finally {
    // Unlike Sign Out, deletion gives the phone's paired devices up: the next account on this phone
    // must not inherit native reconnect targets or AccessorySetupKit authorizations its preferences
    // no longer list (Apple's picker hides authorized devices, so it would never find them). Before
    // the preferences wipe, which holds the saved device ids; bounded, so a slow or missing native
    // side never holds up or fails a deletion the server already accepted.
    if (forgetPairedDevices != null && !replaced()) {
      var cancelled = false;
      try {
        await forgetPairedDevices(() => cancelled || replaced()).timeout(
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
      if (!replaced()) await clearPreferences();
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
