import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/notifications/fcm_token_registration.dart' show fcmRegistrationOrderKey;
import 'package:omi/ui/ui.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/utils/l10n_extensions.dart';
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
  'doubleTapAction',
  'omiButtonActionsEnabled',
  'companionAssociationPrompted',
  'autoSyncOfflineRecordings',
  'batchAudioDir',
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
  // A sign-out's ownerless-row stamp the next launch must finish with the outgoing uid
  WalFileManager.ownerStampPendingKey,
};

/// What tells whose audio is still on this phone, and who connected its devices. "Use a Different Account"
/// resets the phone's settings too, but never these.
const Set<String> kRecordingMarkers = {
  'localRecordingJobs',
  'localRecordingJobsCorrupt',
  deletedAccountUidsKey,
  SharedPreferencesUtil.pairedDeviceReceiptsKey,
};

/// "Use a Different Account" during onboarding: clears the preferences store except [kRecordingMarkers].
Future<void> clearPreferencesForDifferentAccount() async {
  await SharedPreferencesUtil().keepPairedDeviceReceipts();
  await SharedPreferencesUtil().clear(keep: kRecordingMarkers);
}

/// Clears the preferences store except [kPreferencesKeptOnSignOut] (see there).
Future<void> clearPreferencesForSignOut() async {
  await SharedPreferencesUtil().keepPairedDeviceReceipts();
  await SharedPreferencesUtil().clear(keep: kPreferencesKeptOnSignOut);
}

/// Asks "Sign Out?" (destructive, confirmed every time) and, on confirm, signs out and returns to
/// the auth screen. The message says what happens: sign in again; the paired device and app
/// preferences stay on the phone.
Future<void> confirmAndSignOut(BuildContext context, {VoidCallback? onSignedOut}) async {
  final confirmed = await showOmiConfirm(
    context,
    title: context.l10n.signOutQuestion,
    message: context.l10n.signOutConfirmation,
    confirmLabel: context.l10n.signOut,
    destructive: true,
  );
  if (!confirmed) return;
  // The caller's context (often the Settings sheet) may be gone after this; route through the
  // root navigator so we always land back on the auth screen.
  final rootCtx = globalNavigatorKey.currentContext;
  await AuthenticationProvider.signOutWith(() async {
    if (rootCtx != null && rootCtx.mounted) await rootCtx.read<AuthenticationProvider>().retireUserState(rootCtx);
    await clearPreferencesForSignOut();
    await AuthService.instance.signOut();
  });
  onSignedOut?.call();
  if (rootCtx != null && rootCtx.mounted) routeToPage(rootCtx, const AppShell(), replace: true);
}
