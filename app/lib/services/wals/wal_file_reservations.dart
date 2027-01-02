// A corrupt payload can still own bytes. Resolve aliases from the indexed
// paths before admitting any page, including when the other row is cold.
part of 'wal_sqlite_store.dart';

class _WalFileReservations {
  (int, int, bool)? _version;
  Set<String> _blocked = const {};

  Set<String> read(WalSqliteStore store) {
    final folded = walStorageFoldsCase;
    final version = (store.generation, store.dataVersion, folded);
    if (_version == version) return _blocked;

    // The file index covers this scan. Only duplicate paths and paths from
    // old containers need a payload lookup. An absolute path can alias a
    // bare basename or a second container's path.
    final paths = <String>{};
    final group = folded ? 'lower(file_path)' : 'file_path';
    store._eachRow(
        "SELECT $group AS name FROM wals INDEXED BY wals_file_path WHERE file_path IS NOT NULL "
        "AND file_path <> '' GROUP BY $group HAVING count(*) > 1 OR instr($group, '/') > 0",
        const [], (row) {
      final path = row['name'] as String;
      paths.add(path);
      paths.add(path.split('/').last);
    });

    final seen = <String>{}, shared = <String>{}, suspect = <String>{};
    if (paths.isNotEmpty) {
      store._eachRow(
          'SELECT file_path, owner_uid, timer_start, payload_json FROM wals '
          'WHERE $group IN (SELECT value FROM json_each(?))',
          [jsonEncode(paths.toList())], (row) {
        final path = row['file_path'] as String;
        final name = walStoredFileKey(path.split('/').last);
        if (!seen.add(name)) shared.add(name);
        try {
          final wal = decodeWalIndexRow(WalSqliteStore._decode(row['payload_json']));
          final owner = wal.ownerUid;
          if (owner == null ||
              owner.trim().isEmpty ||
              owner == 'legacy' ||
              owner != row['owner_uid'] ||
              wal.timerStart <= 0 ||
              wal.timerStart != row['timer_start'] ||
              wal.filePath != path) {
            suspect.add(name);
          }
        } catch (_) {
          suspect.add(name);
        }
      });
    }
    _blocked = suspect.intersection(shared);
    _version = version;
    return _blocked;
  }
}

extension WalFileReservations on WalSqliteStore {
  /// File references, never playback, upload or deletion authority. Recompute
  /// after local commits and external writes (even a damaged unversioned row).
  Set<String> get reservedFiles => _reservations.read(this);

  static bool reserved(Set<String> names, Object? path) =>
      names.isNotEmpty && path is String && names.contains(walStoredFileKey(path.split('/').last));
}
