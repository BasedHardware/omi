import 'dart:async';

import 'package:flutter/material.dart';

import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/notifications.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/services/chat_location_service.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/notifications/fcm_token_registration.dart' show fcmRegistrationOrderKey;
import 'package:omi/ui/ui.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// Local preferences that belong to this phone and its paired device, not to the account, so they
/// survive Sign Out (chat-apps-settings #9). Everything else — tokens, the user id, profile,
/// caches, onboarding progress and account-scoped toggles — is cleared, as before.
///
/// Keep this list to device pairing, device behaviour and display preferences. Never add
/// credentials (auth tokens, OTA Wi-Fi password) or account data. The local
/// pendant question receipts are opaque digests that prevent repeat prompts; the
/// paired device receipts are digests that tell an owner's return from the next account.
const Set<String> kPreferencesKeptOnSignOut = {
  // Paired device
  'btDevice',
  'btDevices',
  SharedPreferencesUtil.pairedDeviceReceiptsKey,
  'deviceName',
  'deviceIsV2',
  'deviceSupportsMultiFileSync',
  'deviceOnboardingCompleted',
  'lastKnownFirmwareVersion',
  FirmwareUpdateHold.storageKey,
  'singleTapAction',
  'doubleTapAction',
  'omiButtonActionsEnabled',
  'companionAssociationPrompted',
  'autoSyncOfflineRecordings',
  ...SharedPreferencesUtil.phoneAudioRetentionKeys,
  SharedPreferencesUtil.recordingBoundaryKey,
  SharedPreferencesUtil.pendingRecordingBoundaryKey,
  // Disk migration receipts survive with their owner-stamped source recordings.
  'localRecordingJobs',
  'localRecordingJobsCorrupt',
  // Display and phone behaviour
  fcmRegistrationOrderKey,
  SharedPreferencesUtil.appearanceDefaultMigrationKey,
  SharedPreferencesUtil.appearanceModeKey,
  'showShortConversations',
  'showDiscardedMemories',
  'voiceResponseMode',
  'devLogsToFileEnabled',
  // So announcements already seen on this phone do not come back
  'lastKnownAppVersion',
  'lastAnnouncementCheckTime',
  PendantAbsence.lastSurfaceDayKey,
  PendantAbsence.questionReceiptsKey,
  // Audio of accounts deleted from this phone is purged by the WAL index on load
  deletedAccountUidsKey,
  // Except of those that came back and wait for the server's answer
  returnedAccountUidsKey,
  // A sign-out's ownerless-row stamp the next launch must finish with the outgoing uid
  WalFileManager.ownerStampPendingKey,
};

/// Clears the preferences store except [kPreferencesKeptOnSignOut] (see there).
Future<void> clearPreferencesForSignOut() async {
  await SharedPreferencesUtil().keepPairedDeviceReceipts();
  await SharedPreferencesUtil().clear(keep: kPreferencesKeptOnSignOut);
}

/// Asks "Sign Out?" (destructive, confirmed every time). The message says what happens: sign in
/// again; the paired device and app preferences stay on the phone.
Future<bool> confirmSignOut(BuildContext context) => showOmiConfirm(
      context,
      title: context.l10n.signOutQuestion,
      message: context.l10n.signOutConfirmation,
      confirmLabel: context.l10n.signOut,
      destructive: true,
    );

/// Asks ([confirmSignOut]) and, on confirm, signs out ([signOutToAuthScreen]).
Future<void> confirmAndSignOut(BuildContext context, {VoidCallback? onSignedOut}) async {
  if (!await confirmSignOut(context)) return;
  await signOutToAuthScreen(onSignedOut: onSignedOut);
}

/// Stops this phone receiving the outgoing account's pushes. Call while that account is still signed
/// in. Best effort: read + server unregister share one bounded deadline and local token rotation
/// runs concurrently so an offline sign-out completes promptly.
Future<void> unregisterPushTokenForSignOut({
  void Function()? stopRegistration,
  Future<String?> Function()? readToken,
  Future<bool> Function(String token) deleteOnServer = deleteFcmTokenServer,
  Future<void> Function()? deleteOnDevice,
  Duration timeout = const Duration(seconds: 2),
}) async {
  // First, synchronously, or the refresh that deleteToken raises would register a new token to the
  // outgoing account.
  try {
    (stopRegistration ?? NotificationService.instance.stopTokenRegistration)();
  } catch (error) /* omi-ux-allow: silent-catch -- best effort; sign-out must finish offline */ {
    Logger.debug('Push registration stop on sign-out skipped: ${error.runtimeType}');
  }

  var deviceDeleteStarted = false;
  void startDeviceDelete() {
    if (deviceDeleteStarted) return;
    deviceDeleteStarted = true;
    unawaited(Future<void>.sync(deleteOnDevice ?? FirebaseMessaging.instance.deleteToken).catchError((Object error) {
      Logger.debug('Push device token delete on sign-out skipped: ${error.runtimeType}');
    }));
  }

  var finished = false;
  try {
    await (() async {
      final token = await (readToken ?? FirebaseMessaging.instance.getToken)();
      if (finished) return;
      final serverDelete = token != null && token.isNotEmpty ? deleteOnServer(token) : null;
      startDeviceDelete();
      if (serverDelete != null) await serverDelete;
    })()
        .timeout(timeout);
  } catch (error) /* omi-ux-allow: silent-catch -- best effort; sign-out must finish offline */ {
    Logger.debug('Push unregister on sign-out skipped: ${error.runtimeType}');
    startDeviceDelete();
  } finally {
    finished = true;
  }
}

/// Signs out and returns to the auth screen.
Future<void> signOutToAuthScreen({VoidCallback? onSignedOut}) async {
  // The caller's context (often the Settings sheet) may be gone after this; route through the
  // root navigator so we always land back on the auth screen.
  final rootCtx = globalNavigatorKey.currentContext;
  if (rootCtx != null && rootCtx.mounted) await rootCtx.read<AuthenticationProvider>().retireUserState(rootCtx);
  await ChatLocationService.instance.clearForSignOut();
  await unregisterPushTokenForSignOut();
  await clearPreferencesForSignOut();
  await AuthService.instance.signOut();
  onSignedOut?.call();
  reopenApp();
}

/// Replaces every page with the app as a launch opens it: the auth screen when nobody is signed in.
void reopenApp() {
  final root = globalNavigatorKey.currentContext;
  if (root != null && root.mounted) routeToPage(root, const AppShell(), replace: true);
}
