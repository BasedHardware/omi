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
/// that stands is finished, as it is at launch for an account that is not signed in. [AccountStanding.unknown]
/// changes nothing.
Future<void> settleDeletedAccount(String uid, AccountStanding standing, {LocalWalSync? phone}) async {
  if (standing == AccountStanding.unknown || uid == finishingDeletionUid) return;
  try {
    final listed = (await readDeletedAccountUids()).contains(uid);
    LocalWalSync audio() => phone ?? ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
    if (standing == AccountStanding.active) {
      if (listed) await forgetDeletedAccountUid(uid);
      audio().accountRestored(uid);
      final root = globalNavigatorKey.currentContext;
      if (root != null && root.mounted) root.read<CaptureProvider>().accountRestored(uid);
      if (listed) await PendantJournal.instance.accountRestored(uid);
    } else if (listed) {
      await audio().purgeAccountWals(uid);
      await PendantJournal.instance
          .erase(uid, pendingOnly: false, authorized: () => SharedPreferencesUtil().uid == uid);
      await endUnfinishedDeletion(uid);
    }
  } catch (error) {
    // What is left of the old deletion is settled by the next answer.
    Logger.debug('Deleted account not settled: ${error.runtimeType}');
  }
}
