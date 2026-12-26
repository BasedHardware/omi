/// Settles an old deletion on this phone by the server's word on the signed-in account. A restored account's
/// recordings must not be erased or refused, and only the server can say that it was restored.
library;

import 'package:flutter/foundation.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/logger.dart';

/// The account whose accepted deletion runs on this phone right now. A status asked for before it is out of date.
@visibleForTesting
String? finishingDeletionUid;

/// Runs [finish] while no older answer can end [uid]'s deletion.
Future<void> whileFinishingDeletion(String uid, Future<void> Function() finish) async {
  finishingDeletionUid = uid;
  try {
    await finish();
  } finally {
    finishingDeletionUid = null;
  }
}

/// An active account was restored, here or elsewhere: nothing erases or refuses its recordings any more. A deletion
/// that stands is finished, as it is at launch for an account that is not signed in.
/// [AccountStanding.billingFailed] erases nothing and keeps the account listed. [AccountStanding.unknown] changes
/// nothing.
Future<void> settleDeletedAccount(String uid, AccountStanding standing,
    {@visibleForTesting LocalWalSync? phone, @visibleForTesting PendantJournal? journal}) async {
  if (standing == AccountStanding.unknown || uid == finishingDeletionUid) return;
  LocalWalSync audio() => phone ?? ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
  final frames = journal ?? PendantJournal.instance;
  try {
    final listed = (await readDeletedAccountUids()).contains(uid);
    if (standing == AccountStanding.billingFailed) {
      // The account works again: an erase that failed earlier must not take what it records from now on.
      if (listed) await endUnfinishedDeletion(uid);
    } else if (standing == AccountStanding.active) {
      try {
        if (listed) await endUnfinishedDeletion(uid); // Opening the journal erases an unfinished account's rows.
        audio().accountRestored(uid);
        final root = globalNavigatorKey.currentContext;
        if (root != null && root.mounted) root.read<CaptureProvider>().accountRestored(uid);
        if (listed) await frames.accountRestored(uid);
      } finally {
        // Last, so an app closed before this settles the account again. A step that failed must not keep it listed:
        // the list erases audio, and without the journal audio still takes the ordinary path.
        if (listed) await forgetDeletedAccountUid(uid);
      }
    } else if (listed) {
      await beginErase(uid); // First, so the next launch erases what a step that failed left behind.
      await audio().purgeAccountWals(uid);
      await frames.erase(uid, pendingOnly: false, authorized: () => SharedPreferencesUtil().uid == uid);
      await endUnfinishedDeletion(uid);
    }
  } catch (error) {
    Logger.debug('Deleted account not settled: ${error.runtimeType}');
  }
}
