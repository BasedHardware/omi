/// Settles an old deletion on this phone by the server's word on the signed-in account. A restored account's
/// recordings must not be erased or refused, and only the server can say that it was restored.
library;

import 'package:flutter/foundation.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/legacy_pendant_cleanup.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/logger.dart';

/// The account whose accepted deletion runs on this phone right now. A status asked for before it is out of date.
@visibleForTesting
String? finishingDeletionUid;
int _finishingSignIn = 0;

/// Runs [finish] while no older answer can end [uid]'s deletion. Once the account has signed in again, its status is
/// about the new sign-in and counts at once.
Future<void> whileFinishingDeletion(String uid, Future<void> Function() finish) async {
  finishingDeletionUid = uid;
  _finishingSignIn = AuthService.instance.signInsOf(uid);
  try {
    await finish();
  } finally {
    finishingDeletionUid = null;
  }
}

/// An active account was restored, here or elsewhere: nothing erases or refuses its recordings any more. A deletion
/// that stands is finished, as it is at launch for an account that is not signed in.
/// [AccountStanding.billingFailed] erases nothing and keeps the account listed. [AccountStanding.unknown] and
/// [AccountStanding.onHold] change nothing.
Future<void> settleDeletedAccount(String uid, AccountStanding standing, {LocalWalSync? phone}) async {
  if (standing == AccountStanding.unknown || standing == AccountStanding.onHold) return;
  if (uid == finishingDeletionUid && AuthService.instance.signInsOf(uid) == _finishingSignIn) return;
  LocalWalSync audio() => phone ?? ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
  try {
    final listed = (await readDeletedAccountUids()).contains(uid);
    if (standing == AccountStanding.billingFailed) {
      // The account works again: an erase that failed earlier must not take what it records from now on.
      if (listed) await endUnfinishedDeletion(uid);
    } else if (standing == AccountStanding.active) {
      try {
        if (listed) await endUnfinishedDeletion(uid);
        audio().accountRestored(uid);
        final root = globalNavigatorKey.currentContext;
        if (root != null && root.mounted) root.read<CaptureProvider>().accountRestored(uid);
      } finally {
        // Last, so an app closed before this settles the account again. A step that failed must not keep it listed.
        if (listed) await forgetDeletedAccountUid(uid);
      }
    } else if (listed) {
      await beginErase(uid); // First, so the next launch erases what a step that failed left behind.
      await audio().purgeAccountWals(uid);
      await eraseLegacyPendantRecordings(uid);
      await endUnfinishedDeletion(uid);
    }
  } catch (error) {
    Logger.debug('Deleted account not settled: ${error.runtimeType}');
  }
}
