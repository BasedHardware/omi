// Erase legacy audio after accepted account deletion or recording revocation.
// The retired database can contain recordings from several accounts on one phone.
import 'dart:io';
import 'dart:isolate';

import 'package:path_provider/path_provider.dart';
import 'package:sqlite3/sqlite3.dart';

Future<void> eraseLegacyPendantRecordings(String owner) async {
  if (owner.isEmpty) return;
  final support = await getApplicationSupportDirectory();
  final directory = Platform.isIOS ? '${support.path}/pendant-journal' : support.path;
  final file = File('$directory/omi-pendant-v1.sqlite');
  if (!await file.exists()) return;
  await Isolate.run(() => _erase(file, owner));
}

Future<void> _erase(File file, String owner) async {
  // Never recreate the retired database if another erasure already removed it.
  final db = sqlite3.open(file.path, mode: OpenMode.readWrite);
  try {
    db.execute('PRAGMA secure_delete=ON');
    db.execute('BEGIN IMMEDIATE');
    final tables = db
        .select("SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence'")
        .map((row) => row['name'] as String)
        .toSet();
    if (tables.contains('sources')) {
      if (tables.contains('frames')) {
        db.execute('DELETE FROM frames WHERE source IN (SELECT id FROM sources WHERE owner = ?)', [owner]);
      }
      db.execute('DELETE FROM sources WHERE owner = ?', [owner]);
    }
    if (tables.contains('erased')) db.execute('DELETE FROM erased WHERE owner = ?', [owner]);
    db.execute('COMMIT');

    // No writer remains in this build. Preserve unfamiliar schemas and any surviving rows.
    for (final table in tables) {
      if (!const {'sources', 'frames', 'erased'}.contains(table) ||
          db.select('SELECT 1 FROM $table LIMIT 1').isNotEmpty) {
        return;
      }
    }
  } finally {
    db.dispose();
  }
  for (final suffix in ['-wal', '-shm', '']) {
    final target = File('${file.path}$suffix');
    if (await target.exists()) await target.delete();
  }
}
