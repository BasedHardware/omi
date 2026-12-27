// The note that a deletion is accepted while the server has not confirmed yet that it still stands. Nothing of the
// account is erased meanwhile (see utils/auth/deletion_answer.dart).

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/id_token_claims.dart';

const _putOffKey = 'putOffAccountDeletion';
const _pendingDeletionUidsKey = 'pendingDeletionOwnerUids'; // Of the sign-in check: not let in without an answer.

/// The request to delete [uid] is accepted and nothing is erased yet. [wipeAt] is the date the request was answered with.
/// Holds for the sign-in of [token]: an account that signs in again decides anew.
Future<void> putOffDeletion(String uid, String token, DateTime? wipeAt) async {
  final prefs = SharedPreferencesUtil();
  await prefs.saveStringList(_putOffKey, [uid, '${idTokenSignInTime(token)}', wipeAt?.toUtc().toIso8601String() ?? '']);
  await prefs.saveStringList(_pendingDeletionUidsKey, {...prefs.getStringList(_pendingDeletionUidsKey), uid}.toList());
}

/// The person asked for the account back. Whatever comes of that, the deletion doesn't finish by itself any more, only
/// when they ask for it again. It goes on waiting for the server's word.
Future<void> chooseToRestore() async {
  final prefs = SharedPreferencesUtil();
  final saved = prefs.getStringList(_putOffKey);
  if (deletionPutOff && !_restoreChosen(saved)) await prefs.saveStringList(_putOffKey, [...saved, 'restore']);
}

bool _restoreChosen(List<String> saved) => saved.length > 3;

/// Whether a deletion of the account that is signed in waits for the server. Without a network the token of the sign-in
/// can be gone for hours; the next one tells whether it is still the same sign-in.
bool get deletionPutOff {
  final prefs = SharedPreferencesUtil();
  final saved = prefs.getStringList(_putOffKey);
  if (saved.length < 3 || saved[0] != prefs.uid) return false;
  if (prefs.authToken.isEmpty) return true;
  final signedIn = idTokenSignInTime(prefs.authToken);
  return signedIn != null && saved[1] == '$signedIn';
}

/// The date the request that waits was answered with.
DateTime? get putOffDeletionDate =>
    DateTime.tryParse(SharedPreferencesUtil().getStringList(_putOffKey).elementAtOrNull(2) ?? '');

/// Whether [status] is the word the deletion waits for to finish by itself.
bool confirmsPutOffDeletion(AccountDeletionStatus status) =>
    deletionPutOff &&
    !_restoreChosen(SharedPreferencesUtil().getStringList(_putOffKey)) &&
    status.confirmsDeletion(putOffDeletionDate);

/// Whether the app opens for an account with [status]. While a deletion waits here, only the server's word that the
/// account works opens it: a deletion that can't be undone any more and an unclear answer have no `pendingDeletion` either.
bool opensAccount(AccountDeletionStatus status) =>
    !status.pendingDeletion && (!deletionPutOff || _works.contains(status.standing));

const _works = {AccountStanding.active, AccountStanding.billingFailed};

/// The server says that [uid] is not being deleted.
Future<void> dropPutOffDeletion(String uid) async {
  final prefs = SharedPreferencesUtil();
  if (prefs.getStringList(_putOffKey).firstOrNull == uid) await prefs.remove(_putOffKey);
}
