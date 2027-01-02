import 'package:omi/backend/preferences.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Accounts deleted from this phone, newest last, bounded to [maxDeletedAccountUids].
/// The list survives sign-out and the preference wipe of a later deletion, so the WAL
/// index can purge the audio those accounts left on disk.
const String deletedAccountUidsKey = 'deletedAccountUids';
const int maxDeletedAccountUids = 20;

/// The account whose recordings this phone has begun to erase and not finished: it was deleted here, or the server
/// said that its deletion stands. The preference wipe that ends a deletion or a sign-out clears it, so a process
/// killed before that finds it at the next launch.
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

/// Listed accounts that signed in again on this phone after their deletion was finished. Each can be restored: here,
/// on another phone or by support. Only the server's clear answer erases their recordings (`settleDeletedAccount`),
/// also after a sign-out before it answered.
const String returnedAccountUidsKey = 'returnedAccountUids';

/// Records that [uid] is signed in, in case it is a listed account that came back.
Future<void> keepReturnedAccount(String uid) async {
  if (!(await readDeletedAccountUids()).contains(uid)) return;
  final prefs = await SharedPreferences.getInstance();
  final returned = prefs.getStringList(returnedAccountUidsKey) ?? const [];
  if (returned.contains(uid) || prefs.getString(_unfinishedDeletionKey) == uid) return;
  await prefs.setStringList(returnedAccountUidsKey, [...returned, uid]);
}

/// The account is deleted here, or the server has answered: the list decides about its recordings again.
Future<void> endReturnedAccount(String uid) async {
  final prefs = await SharedPreferences.getInstance();
  final returned = prefs.getStringList(returnedAccountUidsKey) ?? const [];
  if (!returned.contains(uid)) return;
  await prefs.setStringList(returnedAccountUidsKey, returned.where((u) => u != uid).toList());
}

/// The server said that the deletion of [uid] stands. Marked as unfinished before the note ends, because every reader
/// writes the note again for an account that is signed in and not marked.
Future<void> beginErase(String uid) async {
  await SharedPreferencesUtil().saveString(_unfinishedDeletionKey, uid);
  await endReturnedAccount(uid);
}

/// The listed accounts whose audio is erased and refused now.
Future<Set<String>> readErasableAccountUids() async {
  final listed = await readDeletedAccountUids();
  if (listed.isEmpty) return const {};
  final prefs = await SharedPreferences.getInstance();
  await keepReturnedAccount(prefs.getString('uid') ?? '');
  final returned = prefs.getStringList(returnedAccountUidsKey) ?? const [];
  return {...listed.where((uid) => !returned.contains(uid))};
}

/// Returns [previous] plus [uid] (deduplicated, newest last, bounded).
List<String> withDeletedAccountUid(List<String> previous, String uid) {
  final next = [...previous.where((u) => u != uid), uid];
  return next.length > maxDeletedAccountUids ? next.sublist(next.length - maxDeletedAccountUids) : next;
}

Future<bool> saveDeletedAccountUids(List<String> uids) async {
  final prefs = SharedPreferencesUtil();
  if (uids.isNotEmpty) {
    if (uids.last == prefs.uid) await prefs.saveString(_unfinishedDeletionKey, prefs.uid);
    await endReturnedAccount(uids.last);
  }
  return prefs.saveStringList(deletedAccountUidsKey, uids);
}

/// The erase of [uid] is finished, or the account works again. What it records later waits for the server.
Future<void> endUnfinishedDeletion(String uid) async {
  final prefs = await SharedPreferences.getInstance();
  if (prefs.getString(_unfinishedDeletionKey) == uid) await prefs.remove(_unfinishedDeletionKey);
}

/// Takes a restored account off the list.
Future<void> forgetDeletedAccountUid(String uid) async {
  final listed = await readDeletedAccountUids();
  if (!listed.contains(uid)) return;
  await SharedPreferencesUtil().saveStringList(deletedAccountUidsKey, listed.where((u) => u != uid).toList());
  await endReturnedAccount(uid);
}
