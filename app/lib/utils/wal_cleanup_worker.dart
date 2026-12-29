// Bounded, synchronous file operations for the wal_sqlite writer. The ordinary
// ledger delta remains the sole writer of index rows and custody projections.
import 'dart:io';
import 'dart:isolate';
import 'dart:convert';
import 'package:crypto/crypto.dart';

import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/retention_permit.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';

typedef WalCleanupPlan = ({int generation, Map<String, int> counts, int visits});
typedef WalCleanupResult = ({List<int> removed, Map<String, int> remaining, List<int> receipts});

/// Count every in-memory reference (including writers without an index row)
/// and every stored reference outside the snapshot, including peer commits.
/// Return only names needed by this pass.
WalCleanupPlan planWalCleanup(
        String path, List<String> warm, List<String> shadow, List<String> targets, bool foldCase) =>
    withWalSqliteStore(
        path,
        (store) => store.snapshot(() {
              if (!store.authoritative) throw WalSqliteNotAuthoritative();
              final counts = {for (final name in targets) name: 0};
              void count(String name) {
                final key = walStoredFileKey(name, foldCase: foldCase);
                if (counts.containsKey(key)) counts[key] = counts[key]! + 1;
              }

              warm.forEach(count);
              var visits = warm.length;
              for (final name in store.unloadedFilePaths(shadow)) {
                visits++;
                count(name.split('/').last);
              }
              return (generation: store.generation, counts: counts, visits: visits);
            }));

/// A generation change means a peer may now own one of the files. Never
/// interpret a stale or missing count as permission to unlink. BEGIN IMMEDIATE
/// keeps SQLite writers out between this check and the last unlink.
/// Each row carries the resolved path, name key, live write ID and (for
/// removals) authorization. The ledger keeps the identity for acknowledgement.
WalCleanupResult? runWalCleanup(
        String path, int generation, List<List<Object?>> rows, Map<String, int> counts, bool reclaim,
        {SendPort? permit}) =>
    withWalSqliteStore(
        path,
        (store) => store.transaction(() {
              if (!store.authoritative || store.generation != generation) return null;
              final removed = <int>[], receipts = <int>[];
              for (final (i, row) in rows.indexed) {
                if (permit != null && !RetentionPermit.active(permit)) break;
                final fullPath = row[0] as String?;
                final writeId = row[2] as String?;
                // Retention rows carry the wall time of submission after the digest.
                // A queued batch can outlive a clock correction on the phone.
                final submitted = row.length > (reclaim ? 4 : 5) ? row.last as int : 0;
                if (submitted > DateTime.now().microsecondsSinceEpoch) break;
                if (reclaim) {
                  final stamp = _verifiedBytes(fullPath!, row.length > 3 ? row[3] : null);
                  if (stamp != null && reclaimConfirmedCopy(fullPath, writeId, stamp, permit: permit)) {
                    removed.add(i);
                  }
                  continue;
                }
                final key = row[1] as String;
                final refs = counts[key];
                if (refs == null || refs <= 0) continue;
                if (fullPath == null) {
                  // A row without a path still reserved its generated basename.
                  counts[key] = refs - 1;
                  removed.add(i);
                  continue;
                }
                try {
                  var type = FileSystemEntity.typeSync(fullPath, followLinks: false);
                  if (type != FileSystemEntityType.file && type != FileSystemEntityType.notFound) continue;
                  // A journal or pending receipt whose proof failed authorizes only
                  // forgetting an already absent file.
                  if (type == FileSystemEntityType.file && row[3] != true) continue;
                  final requiresProof = row.length > 4; // Purge and playback copies have no digest field.
                  if (refs == 1 && requiresProof && type == FileSystemEntityType.file) {
                    final stamp = _verifiedBytes(fullPath, row[4]);
                    if (stamp == null) continue;
                    type = stamp.type;
                  }
                  if (refs == 1 && (!requiresProof || type == FileSystemEntityType.file)) {
                    final file = File(fullPath);
                    final sidecar = nativeBatchGeolocationSidecarPath(fullPath);
                    final companion = FileSystemEntity.typeSync(sidecar, followLinks: false);
                    if (companion == FileSystemEntityType.file) {
                      if (permit != null && !RetentionPermit.active(permit)) break;
                      // omi-perf-allow: sync-file-io -- SQLite writer only, remove the companion before the audio.
                      File(sidecar).deleteSync();
                    } else if (companion != FileSystemEntityType.notFound) {
                      continue;
                    }
                    if (permit != null && !RetentionPermit.active(permit)) break;
                    // omi-perf-allow: sync-file-io -- SQLite writer only, under the generation check.
                    if (type == FileSystemEntityType.file) file.deleteSync();
                    if (writeId != null) {
                      final receipt =
                          File('${LiveWalReceipt.directory(file.parent).path}/${file.uri.pathSegments.last}.json');
                      // omi-perf-allow: sync-file-io -- SQLite writer checks for a pending receipt before retirement.
                      if (receipt.existsSync()) receipts.add(i);
                    }
                  }
                  counts[key] = refs - 1;
                  removed.add(i);
                } on FileSystemException {
                  // Leave the row and its reference in place for the next trigger.
                }
              }
              return (removed: removed, remaining: counts, receipts: receipts);
            }));

/// Existing-install policy. The rollback path calls this same bounded
/// operation under its original synchronous playback and export fence.
bool reclaimConfirmedCopy(String fullPath, String? writeId, FileStat stamp, {SendPort? permit}) {
  try {
    final file = File(fullPath);
    final name = file.uri.pathSegments.last;
    if (LiveWalReceipt.managedId(name) != writeId) return false;
    if (writeId != null) {
      final receipt = '${LiveWalReceipt.directory(file.parent).path}/$name.json';
      if (FileSystemEntity.typeSync(receipt, followLinks: false) != FileSystemEntityType.notFound) return false;
    }
    final type = FileSystemEntity.typeSync(fullPath, followLinks: false);
    if (type == FileSystemEntityType.notFound) return true;
    // omi-perf-allow: sync-file-io -- Worker or rollback's bounded playback fence, recheck metadata without yielding before removal.
    if (type != FileSystemEntityType.file || !sameWalFile(stamp, file.statSync())) return false;
    if (name.startsWith('audio_omibatch')) {
      final sidecar = nativeBatchGeolocationSidecarPath(fullPath);
      final companion = FileSystemEntity.typeSync(sidecar, followLinks: false);
      if (companion == FileSystemEntityType.file) {
        if (permit != null && !RetentionPermit.active(permit)) return false;
        // omi-perf-allow: sync-file-io -- Worker or rollback's original bounded export and playback fence.
        File(sidecar).deleteSync();
      } else if (companion != FileSystemEntityType.notFound) {
        return false;
      }
    }
    if (permit != null && !RetentionPermit.active(permit)) return false;
    // omi-perf-allow: sync-file-io -- Worker or rollback's original bounded export and playback fence.
    file.deleteSync();
    if (name.startsWith('audio_omibatch') &&
        FileSystemEntity.typeSync('$fullPath.owner.json', followLinks: false) == FileSystemEntityType.file) {
      // omi-perf-allow: sync-file-io -- same bounded worker pass as the audio and location.
      File('$fullPath.owner.json').deleteSync();
    }
    return true;
  } on FileSystemException {
    return false;
  }
}

List<int?> walCleanupLengths(List<String?> paths, bool existenceOnly) => [
      for (final path in paths) _length(path, existenceOnly),
    ];

int? _length(String? path, bool existenceOnly) {
  if (path == null) return null;
  try {
    // omi-perf-allow: sync-file-io -- SQLite worker checks up to 100 cache paths.
    if (existenceOnly) return File(path).existsSync() ? 1 : null;
    // omi-perf-allow: sync-file-io -- SQLite worker probes up to 100 pressure candidates.
    return File(path).lengthSync();
  } on FileSystemException {
    return null;
  }
}

/// Enumeration can be long on old phones. It runs on the SQLite reader so
/// live commits do not queue behind it. Only journal candidates cross back.
List<String> walBatchJournals(String documents) => [
      // omi-perf-allow: sync-file-io -- SQLite reader only, never block the writer on a directory walk.
      for (final entry in Directory(documents).listSync(followLinks: false))
        if (entry is File && entry.path.endsWith('.batch-journal')) entry.path,
    ];

// SQLite writer only, inside the generation fence. A replaced file is never a confirmed copy.
FileStat? _verifiedBytes(String path, Object? expected) {
  if (expected is! String || expected.length != 64) return null;
  final started = DateTime.now();
  try {
    final type = FileSystemEntity.typeSync(path, followLinks: false);
    // omi-perf-allow: sync-file-io -- SQLite writer only, snapshot before reading under the generation fence.
    final before = FileStat.statSync(path);
    if (type == FileSystemEntityType.notFound) return before.type == type ? before : null;
    if (type != FileSystemEntityType.file) return null;
    // omi-perf-allow: sync-file-io -- SQLite writer only, stream in bounded blocks under the generation fence.
    final reader = File(path).openSync();
    try {
      Digest? actual;
      final sink = sha256.startChunkedConversion(ChunkedConversionSink<Digest>.withCallback((d) => actual = d.single));
      while (true) {
        final chunk = reader.readSync(65536);
        if (chunk.isEmpty) break;
        sink.add(chunk);
      }
      sink.close();
      // omi-perf-allow: sync-file-io -- SQLite writer only, detect file replacement while streaming the digest.
      final after = FileStat.statSync(path);
      if (DateTime.now().isBefore(started)) return null;
      return actual?.toString() == expected && sameWalFile(before, after) ? after : null;
    } finally {
      reader.closeSync();
    }
  } on FileSystemException {
    return null;
  }
}

bool sameWalFile(FileStat before, FileStat after) =>
    before.type == FileSystemEntityType.file &&
    after.type == before.type &&
    before.size == after.size &&
    before.changed == after.changed &&
    before.modified == after.modified;
