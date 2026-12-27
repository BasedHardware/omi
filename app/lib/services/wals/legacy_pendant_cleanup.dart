// Erase legacy audio after accepted account deletion or recording revocation.
// The retired database can contain recordings from several accounts on one phone.
import 'dart:io';

import 'package:flutter/foundation.dart' show compute;
import 'package:omi/services/wals/wal_sqlite_store.dart' show eraseLegacyPendantInIsolate;
import 'package:path_provider/path_provider.dart';

Future<void> eraseLegacyPendantRecordings(String owner) async {
  if (owner.isEmpty) return;
  final support = await getApplicationSupportDirectory();
  final directory = Platform.isIOS ? '${support.path}/pendant-journal' : support.path;
  final file = File('$directory/omi-pendant-v1.sqlite');
  if (!await file.exists()) return;
  await compute(eraseLegacyPendantInIsolate, (file.path, owner));
}
