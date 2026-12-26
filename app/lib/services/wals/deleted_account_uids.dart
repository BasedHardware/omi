import 'package:omi/backend/preferences.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Accounts deleted from this phone, newest last, bounded to [maxDeletedAccountUids].
/// The list survives sign-out and the preference wipe of a later deletion, so the WAL
/// index can purge the audio those accounts left on disk.
const String deletedAccountUidsKey = 'deletedAccountUids';
const int maxDeletedAccountUids = 20;

/// The account whose deletion this phone has begun and not finished. The preference wipe that ends a
/// deletion clears it, so a process killed before that finds it at the next launch.
const String _unfinishedDeletionKey = 'unfinishedAccountDeletionUid';

/// Read through the plugin's typed getter, which needs no `SharedPreferencesUtil.init` and
/// converts the list that comes back from disk untyped (`List<Object?>`) after a cold start.
Future<List<String>> readDeletedAccountUids() async {
  try {
    return (await SharedPreferences.getInstance()).getStringList(deletedAccountUidsKey) ?? const [];
  } catch (_) {
    return const [];
  }
}

/// The listed accounts whose audio is erased and refused now. A signed-in account whose deletion was
/// finished signed in again afterwards, so it can be restored: here, on another phone or by support.
/// Its recordings wait for the server's answer (`settleDeletedAccount`).
Future<Set<String>> readErasableAccountUids() async {
  final listed = await readDeletedAccountUids();
  if (listed.isEmpty) return const {};
  final prefs = await SharedPreferences.getInstance();
  final signedIn = prefs.getString('uid') ?? '';
  final unfinished = prefs.getString(_unfinishedDeletionKey);
  return {...listed.where((uid) => uid != signedIn || uid == unfinished)};
}

/// Returns [previous] plus [uid] (deduplicated, newest last, bounded).
List<String> withDeletedAccountUid(List<String> previous, String uid) {
  final next = [...previous.where((u) => u != uid), uid];
  return next.length > maxDeletedAccountUids ? next.sublist(next.length - maxDeletedAccountUids) : next;
}

Future<bool> saveDeletedAccountUids(List<String> uids) async {
  final prefs = SharedPreferencesUtil();
  if (uids.isNotEmpty && uids.last == prefs.uid) await prefs.saveString(_unfinishedDeletionKey, prefs.uid);
  return prefs.saveStringList(deletedAccountUidsKey, uids);
}

/// The interrupted deletion of [uid] is finished now. What the account records later waits for the server again.
Future<void> endUnfinishedDeletion(String uid) async {
  final prefs = await SharedPreferences.getInstance();
  if (prefs.getString(_unfinishedDeletionKey) == uid) await prefs.remove(_unfinishedDeletionKey);
}

/// Takes a restored account off the list.
Future<void> forgetDeletedAccountUid(String uid) async {
  final listed = await readDeletedAccountUids();
  if (!listed.contains(uid)) return;
  await SharedPreferencesUtil().saveStringList(deletedAccountUidsKey, listed.where((u) => u != uid).toList());
}
