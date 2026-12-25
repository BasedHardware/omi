/// The last cutover answer that allowed this account, kept on the phone so the next launch can open
/// Home while it asks again.
///
/// LIFECYCLE: permanent
library;

import 'dart:convert';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/account_cutover/account_cutover_control.dart';

const _key = 'accountCutoverLastAllow';

void rememberCutoverAllow(String uid, AccountCutoverControl? allow) {
  final prefs = SharedPreferencesUtil();
  final value = allow == null ? '' : jsonEncode({'uid': uid, 'control': allow.toJson()});
  // Every resume asks again and nearly always gets the same answer.
  if (prefs.getString(_key) != value) prefs.saveString(_key, value);
}

/// Null when nothing usable is saved for [uid]; launch then waits for the server.
AccountCutoverControl? readCutoverAllow(String uid) {
  final raw = SharedPreferencesUtil().getString(_key);
  if (raw.isEmpty) return null;
  try {
    final saved = jsonDecode(raw) as Map<String, dynamic>;
    if (saved['uid'] != uid) return null;
    return AccountCutoverControl.fromJson(saved['control'] as Map<String, dynamic>);
  } catch (_) {
    return null;
  }
}
