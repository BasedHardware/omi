import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/pendant_journal/runtime.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications/fcm_token_registration.dart' show fcmRegistrationOrderKey;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/auth/clear_user_state.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';

/// Local preferences that belong to this phone and its paired device, not to the account, so they
/// survive Sign Out (chat-apps-settings #9). Everything else — tokens, the user id, profile,
/// caches, onboarding progress and account-scoped toggles — is cleared, as before.
///
/// Keep this list to device pairing, device behaviour and display preferences. Never add
/// credentials (auth tokens, OTA Wi-Fi password) or anything derived from the account.
const Set<String> kPreferencesKeptOnSignOut = {
  // Paired device
  'btDevice',
  'btDevices',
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
  // Audio of accounts deleted from this phone is purged by the WAL index on load
  deletedAccountUidsKey,
};

/// Clears the preferences store except [kPreferencesKeptOnSignOut] (see there).
Future<void> clearPreferencesForSignOut() async {
  final prefs = await SharedPreferences.getInstance();
  final kept = <String, Object>{};
  for (final key in kPreferencesKeptOnSignOut) {
    final value = prefs.get(key);
    if (value != null) kept[key] = value;
  }
  await SharedPreferencesUtil().clear();
  for (final entry in kept.entries) {
    final value = entry.value;
    if (value is String) {
      await prefs.setString(entry.key, value);
    } else if (value is bool) {
      await prefs.setBool(entry.key, value);
    } else if (value is int) {
      await prefs.setInt(entry.key, value);
    } else if (value is double) {
      await prefs.setDouble(entry.key, value);
    } else if (value is List && value.every((e) => e is String)) {
      await prefs.setStringList(entry.key, List<String>.from(value)); // untyped after a cold start
    }
  }
}

enum JournalSignOutChoice { upload, delete, keep }

Future<JournalSignOutChoice?> showJournalSignOutPrompt(BuildContext context, int minutes, {bool allowUpload = true}) {
  final l10n = context.l10n;
  return showDialog<JournalSignOutChoice>(
    context: context,
    builder: (dialog) => OmiAlertDialog(
      title: l10n.signOutQuestion,
      message: minutes == 0 ? l10n.signOutPartialAudio : l10n.signOutJournalPending(minutes),
      actions: [
        if (minutes > 0 && allowUpload)
          OmiDialogAction(
              label: l10n.signOutUploadFirst, onPressed: () => Navigator.pop(dialog, JournalSignOutChoice.upload)),
        OmiDialogAction(
            label: l10n.signOutKeepAudio, onPressed: () => Navigator.pop(dialog, JournalSignOutChoice.keep)),
        OmiDialogAction(
            label: l10n.delete,
            isDestructive: true,
            onPressed: () => Navigator.pop(dialog, JournalSignOutChoice.delete)),
        OmiDialogAction(label: l10n.cancel, isDefault: true, onPressed: () => Navigator.pop(dialog)),
      ],
    ),
  );
}

/// Each pass is bounded. Keep uploading while receipts make progress, and
/// remain signed in if the owner changes or the receiver cannot advance.
Future<bool> uploadBeforeSignOut({
  required bool Function() current,
  required Future<int> Function() pending,
  required Future<void> Function() upload,
}) async {
  var remaining = await pending();
  while (current() && remaining > 0) {
    await upload();
    if (!current()) return false;
    final next = await pending();
    if (next >= remaining) return false;
    remaining = next;
  }
  return current() && remaining == 0;
}

Future<void> confirmAndSignOut(BuildContext context, {AuthService? authService, PendantJournal? pendantJournal}) async {
  final auth = authService ?? AuthService.instance;
  final owner = auth.localSignOutOwner;
  final journal = pendantJournal ?? PendantJournal.instance;
  final current = auth.captureSignOutFence();
  final l10n = context.l10n;
  Future<int?> knownFrames() async {
    if (owner == null) return 0;
    try {
      return await journal.pendingFrames(owner);
    } catch (_) {
      return null;
    }
  }

  Future<bool> confirmEmpty(int? frames) => showOmiConfirm(context,
      title: l10n.signOutQuestion,
      message: l10n.signOutConfirmation,
      confirmLabel: frames == null ? l10n.signOutKeepAudio : l10n.signOut,
      destructive: true);
  int? frames;
  JournalSignOutHold? hold;
  try {
    frames = await knownFrames();
    if (!context.mounted || !current()) return;
    final askedEmpty = frames == null || frames == 0;
    if (askedEmpty && (!await confirmEmpty(frames) || !current() || !context.mounted)) return;
    if (owner != null) {
      hold = journal.holdForSignOut(owner);
      await hold.settled;
      if (!current() || !context.mounted) return;
      frames = await knownFrames();
      if (!current() || !context.mounted) return;
      if (!askedEmpty &&
          (frames == null || frames == 0) &&
          (!await confirmEmpty(frames) || !current() || !context.mounted)) return;
      while (frames != null && frames > 0) {
        final sendable = await journal.drainableFrames(owner);
        if (!context.mounted || !current()) return;
        final choice = await showJournalSignOutPrompt(context, (sendable + 2999) ~/ 3000,
            allowUpload: auth.captureSessionSnapshot(expectedUid: owner) != null);
        if (choice == null || !current() || !context.mounted) return;
        if (choice == JournalSignOutChoice.delete) {
          await journal.erase(owner, pendingOnly: true, authorized: current);
          break;
        }
        if (choice == JournalSignOutChoice.keep) break;
        final user = context.read<UserProvider>();
        final upload = hold.upload;
        final complete = await uploadBeforeSignOut(
            current: current,
            pending: () => journal.drainableFrames(owner),
            upload: () => upload(() => current() && user.privateCloudSyncKnown && user.privateCloudSyncEnabled));
        if (!complete) {
          if (context.mounted && current()) {
            await showOmiAlert(context, title: l10n.signOutQuestion, message: l10n.signOutUploadIncomplete);
          }
          return;
        }
        frames = await knownFrames();
        if (frames == null || !current()) return;
      }
    }
    if (!current()) return;
    final root = globalNavigatorKey.currentContext;
    Future<void> clear() async {
      if (root != null && root.mounted) clearAllUserState(root);
      await clearPreferencesForSignOut();
    }

    if (!await auth.signOutIfCurrent(current, clear)) return;
    if (root != null && root.mounted) routeToPage(root, const AppShell(), replace: true);
  } catch (_) {
    if (context.mounted && current()) {
      await showOmiAlert(context, title: l10n.signOutQuestion, message: l10n.signOutCouldNotFinish);
    }
  } finally {
    hold?.release();
  }
}
