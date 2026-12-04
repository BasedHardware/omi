// Saves captured ownership before live audio reaches disk. A receipt proves
// local bytes for index replay only. It is never a server or pendant receipt.
import 'dart:collection';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:path/path.dart' as path;
import 'package:uuid/uuid.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_row.dart';
import 'wal.dart';

typedef LiveWalBinding = ({String id, String owner, String digest});
typedef RetirementBindings = Map<String, LiveWalBinding?>;
typedef RetirementCandidate = ({String name, LiveWalBinding? binding, bool readable});

enum LiveWalWithheld { invalid, deletedOwner, missingAudio, contentMismatch }

typedef LiveWalReplay = ({List<Wal> rows, Map<LiveWalWithheld, int> withheld, bool budgetExhausted, String? nextAfter});

class LiveWalReceipt {
  static const directoryName = '.wal-live-receipts';
  static const writeEnabled = !bool.fromEnvironment('OMI_LIVE_WAL_RECEIPT_OFF');
  static const purgeEnabled = !bool.fromEnvironment('OMI_LIVE_WAL_RECEIPT_PURGE_OFF');
  static const _pending = '.json';
  static const _stagingDirectory = 'staging';
  static const _retiredDirectory = 'retired';
  static const _retirementCursorName = '.retire-cursor';
  static const _maxEntries = 128;
  static const _maxReceiptBytes = 16 * 1024;
  static const _maxReplayBytes = 32 * 1024 * 1024;
  static final _idPattern = RegExp(r'^[a-f0-9]{32}$');
  static final _managedNamePattern =
      RegExp(r'_wr([a-f0-9]{32})(?:_clke[0-9a-z]{1,32})?_[^_]+\.bin$', caseSensitive: false);
  static final _clockSuffix = RegExp(r'_clke[0-9a-z]{1,32}$');
  static final _digestPattern = RegExp(r'^[a-f0-9]{64}$');

  static Directory directory(Directory documents) => Directory(path.join(documents.path, directoryName));

  static bool _safeName(String name) =>
      name.startsWith('audio_') && name.endsWith('.bin') && !name.contains(RegExp(r'[/\\\x00]'));

  /// A receipt-managed filename must never fall through to heuristic owner
  /// inference, even if the directory or both indexes disappear.
  static bool isManagedBasename(String name) => _managedNamePattern.hasMatch(name);

  /// Staging files and retired receipts never count toward replay work.
  static String? _receiptBasename(String entryPath) {
    final entryName = path.basename(entryPath);
    if (!entryName.endsWith(_pending)) return null;
    final name = entryName.substring(0, entryName.length - _pending.length);
    return _safeName(name) && isManagedBasename(name) ? name : null;
  }

  static String newId() => const Uuid().v4().replaceAll('-', '');

  /// Keep the existing field positions for record-WAL handoff and the
  /// trailing timestamp for sync admission. Both timestamps come from the
  /// same original name, including fractional capture evidence.
  static String uniqueName(String basename, String id) {
    if (!_safeName(basename) || !_idPattern.hasMatch(id)) throw const FormatException('invalid live WAL name');
    final timestampStart = basename.lastIndexOf('_');
    final timestamp = basename.substring(timestampStart + 1, basename.length - 4);
    final originalFields = basename.substring(0, timestampStart);
    final clock = _clockSuffix.firstMatch(originalFields);
    final fields = originalFields.substring(0, clock?.start ?? originalFields.length);
    // Both Opus variants use the same codec on the wire. Its packet duration
    // is already carried by the explicit fs field.
    final wireFields = fields.replaceFirst('_opus_fs320_', '_opus_');
    return '${wireFields}_${timestamp}_wr$id${clock?.group(0) ?? ''}_$timestamp.bin';
  }

  static File _receipt(Directory documents, String name) => File(path.join(directory(documents).path, name + _pending));

  static Future<Directory> _checkedDirectory(Directory directory) async {
    await directory.create(recursive: true);
    if (await FileSystemEntity.type(directory.path, followLinks: false) != FileSystemEntityType.directory) {
      throw const FileSystemException('invalid live WAL receipt directory');
    }
    return directory;
  }

  static Future<String> _digest(List<int> bytes) => offUiIsolate(() => sha256.convert(bytes).toString(),
      size: bytes.length, threshold: 64 * 1024, debugName: 'live_wal_receipt_digest');

  static Future<String> prepare(File audio, Wal wal, String id, List<int> bytes) async {
    final name = path.basename(audio.path);
    final digest = await _digest(bytes);
    final pending = _receipt(audio.parent, name);
    await _checkedDirectory(pending.parent);
    final staging = await _checkedDirectory(Directory(path.join(pending.parent.path, _stagingDirectory)));
    final temporary = File(path.join(staging.path, name + _pending));
    // Freeze the policy after the digest finishes. Any pending live file is
    // replayed held because later policy tightening may have been interrupted.
    final fields = wal.toJson()
      ..['storage'] = 'disk'
      ..['file_path'] = name
      ..['live_file_write_id'] = id
      ..['file_sha256'] = digest
      ..['captured_on_device_only'] = wal.capturedOnDeviceOnly ?? wal.onDeviceOnly;
    final body = jsonEncode({'version': 1, 'length': bytes.length, 'wal': fields});
    if (utf8.encode(body).length > _maxReceiptBytes) throw const FormatException('live WAL receipt too large');
    if (await pending.exists()) throw const FileSystemException('live WAL receipt already exists');
    await temporary.writeAsString(body, flush: true);
    await temporary.rename(pending.path);
    return digest;
  }

  static LiveWalBinding? _binding(String name, Object? row) {
    if (row is! Map || row['storage'] != 'disk' || row['file_path'] != name) return null;
    final id = row['live_file_write_id'], owner = row['owner_uid'], digest = row['file_sha256'];
    if (id is! String ||
        !_idPattern.hasMatch(id) ||
        !name.contains('_wr${id}_') ||
        owner is! String ||
        owner.isEmpty ||
        owner == 'legacy' ||
        digest is! String ||
        !_digestPattern.hasMatch(digest)) {
      return null;
    }
    return (id: id, owner: owner, digest: digest);
  }

  static Future<({Wal wal, int length, LiveWalBinding binding})?> _read(File entry, String name) async {
    if (await FileSystemEntity.type(entry.path, followLinks: false) != FileSystemEntityType.file ||
        await entry.length() > _maxReceiptBytes) {
      return null;
    }
    final decoded = jsonDecode(await entry.readAsString());
    if (decoded is! Map || decoded['version'] != 1 || decoded['length'] is! int) return null;
    final length = decoded['length'] as int;
    final fields = decoded['wal'];
    final binding = _binding(name, fields);
    if (binding == null || fields is! Map<String, dynamic> || length <= 0 || length > _maxReplayBytes) return null;
    final codec = fields['codec'];
    if (fields['total_frames'] is! int ||
        (fields['total_frames'] as int) <= 0 ||
        fields['on_device_only'] is! bool ||
        fields['captured_on_device_only'] is! bool ||
        fields['hold_for_user'] is! bool ||
        (fields['status'] != 'miss' && fields['status'] != 'synced') ||
        codec is! String ||
        mapCodecToName(mapNameToCodec(codec)) != codec ||
        fields['timer_start'] is! int) {
      return null;
    }
    return (wal: decodeWalIndexRow(fields), length: length, binding: binding);
  }

  static Future<bool> _matchesAudio(File audio, int length, String expectedDigest) async {
    final handle = await audio.open();
    final List<int> bytes;
    try {
      bytes = await handle.read(length);
    } finally {
      await handle.close();
    }
    return bytes.length == length && await _digest(bytes) == expectedDigest && await audio.length() == length;
  }

  static Future<bool> _matchesPurgeAudio(File audio, int length, String digest) async {
    if (await FileSystemEntity.type(audio.path, followLinks: false) != FileSystemEntityType.file) return false;
    final before = await audio.stat();
    if (before.size != length || !await _matchesAudio(audio, length, digest)) return false;
    final after = await audio.stat();
    return after.size == before.size &&
        after.changed == before.changed &&
        after.modified == before.modified &&
        await FileSystemEntity.type(audio.path, followLinks: false) == FileSystemEntityType.file;
  }

  /// A failed index commit can leave a disk WAL in memory. A memory row does
  /// not waive the receipt proof needed to purge that still-unindexed file.
  static Future<bool> matchesPendingPurge(File audio, Wal wal, File primary, File backup) async {
    if (!purgeEnabled || audio.parent.path != primary.parent.path) return false;
    final name = path.basename(audio.path);
    final expected = _binding(name, wal.toJson());
    if (expected == null) return false;
    final pending = _receipt(audio.parent, name);
    if (await FileSystemEntity.type(pending.parent.path, followLinks: false) != FileSystemEntityType.directory) {
      return false;
    }
    final record = await _read(pending, name);
    return record != null &&
        record.binding == expected &&
        !(await indexedBasenames(primary, backup)).contains(name.toLowerCase()) &&
        await _matchesPurgeAudio(audio, record.length, record.binding.digest);
  }

  static Future<Set<String>> indexedBasenames(File primary, File backup, {Set<String> exceptOwners = const {}}) async {
    final names = <String>{};
    // Read the journal first so a checkpoint between reads can only advance
    // the snapshot. A torn tail can still name audio, so withhold deletion.
    final journal = File(walIndexJournalPath(primary.path));
    final journalType = await FileSystemEntity.type(journal.path, followLinks: false);
    WalJournalScan? scan;
    if (journalType != FileSystemEntityType.notFound) {
      if (journalType != FileSystemEntityType.file) throw const FileSystemException('invalid WAL index journal path');
      final bytes = await journal.readAsBytes();
      scan = await offUiIsolate<WalJournalScan>(() => scanWalJournal(bytes),
          size: bytes.length, threshold: 0, debugName: 'live_wal_purge_journal');
      if (scan.snapshotId == null || scan.torn) throw const FileSystemException('incomplete WAL index journal');
    }
    var hasSnapshot = false;
    final indexes = [primary, backup];
    // Index repair can discard a malformed row while retaining its file
    // reference in the quarantine copy. Missing canonical files alone do
    // not establish that the basename was unreferenced.
    final quarantinePrefixes = indexes.map((index) => walIndexQuarantinePrefix(index.path)).toList();
    await for (final entry in primary.parent.list(followLinks: false)) {
      if (quarantinePrefixes.any((prefix) => entry.path.startsWith(prefix))) {
        if (entry is! File) throw const FileSystemException('invalid quarantined WAL index path');
        indexes.add(entry);
      }
    }
    for (final index in indexes) {
      final type = await FileSystemEntity.type(index.path, followLinks: false);
      if (type == FileSystemEntityType.notFound && (index == primary || index == backup)) continue;
      if (type != FileSystemEntityType.file) throw const FileSystemException('invalid WAL index path');
      final bytes = await index.readAsBytes();
      final canonical = index == primary || index == backup;
      hasSnapshot = hasSnapshot || canonical;
      final journalScan = canonical ? scan : null;
      names.addAll(await offUiIsolate(() {
        final envelope = jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>;
        final basenames = <String>{};
        void include(Iterable<dynamic> rows) {
          for (final row in rows) {
            // A purge for deleted accounts must not let their own rows protect their files.
            if (exceptOwners.contains((row as Map)['owner_uid'])) continue;
            final filePath = row['file_path'];
            if (filePath != null) basenames.add(path.basename(filePath as String).toLowerCase());
          }
        }

        // Older builds and backup recovery can still reference raw rows.
        include(envelope['wals'] as List);
        if (journalScan != null) {
          final effective =
              overlayWalJournal(envelope, bytes.length, journalScan, fingerprint: walSnapshotFingerprint(bytes));
          if (effective.journalApplies) include(effective.entries);
        }
        return basenames;
      }, size: bytes.length, threshold: 0, debugName: 'live_wal_purge_index'));
    }
    if (scan != null && !hasSnapshot) throw const FileSystemException('missing WAL journal snapshot');
    return names;
  }

  /// Delete only pending receipt audio that has no live or durable index
  /// reference. The caller holds the index writer lock during validation.
  static Future<int> purgeUnindexed(
    File primary,
    File backup, {
    required Set<String> owners,
    required Set<String> reservedNames,
    required bool Function(String) mayDelete,
  }) async {
    if (!purgeEnabled || owners.isEmpty) return 0;
    final documents = primary.parent;
    final pending = directory(documents);
    var removed = 0;
    try {
      if (await FileSystemEntity.type(pending.path, followLinks: false) != FileSystemEntityType.directory) return 0;
      Set<String>? indexedNames;
      await for (final entry in pending.list(followLinks: false)) {
        final name = _receiptBasename(entry.path);
        if (entry is! File || name == null || reservedNames.contains(name.toLowerCase())) continue;
        final ({Wal wal, int length, LiveWalBinding binding})? record;
        try {
          record = await _read(entry, name);
        } catch (_) {
          continue;
        }
        if (record == null || !owners.contains(record.binding.owner) || !mayDelete(name)) continue;
        indexedNames ??= await indexedBasenames(primary, backup);
        if (indexedNames.contains(name.toLowerCase())) continue;
        try {
          final audio = File(path.join(documents.path, name));
          if (!await _matchesPurgeAudio(audio, record.length, record.binding.digest) || !mayDelete(name)) continue;
          await audio.delete();
          removed++;
          await retireAfterFileDeletion(audio, record.wal);
        } catch (_) {/* Keep uncertain files and leave failed cleanup for a later purge. */}
      }
    } catch (_) {/* An unreadable index or receipt directory gives no deletion authority. */}
    return removed;
  }

  static Future<LiveWalReplay> recover(
    Directory documents, {
    required Set<String> knownBasenames,
    required Set<String> deletedOwners,
    String? after,
  }) async {
    final rows = <Wal>[];
    final withheld = <LiveWalWithheld, int>{};
    void reject(LiveWalWithheld reason) => withheld.update(reason, (count) => count + 1, ifAbsent: () => 1);

    final pending = directory(documents);
    final type = await FileSystemEntity.type(pending.path, followLinks: false);
    if (type == FileSystemEntityType.notFound) {
      return (rows: rows, withheld: withheld, budgetExhausted: false, nextAfter: null);
    }
    if (type != FileSystemEntityType.directory) throw const FileSystemException('invalid live WAL receipt directory');

    // Directory order is unspecified. Select a bounded page ordered by the
    // random transaction ID, starting after the last attempted entry and
    // wrapping once. Invalid and missing entries cannot starve future launches.
    final candidates = SplayTreeMap<String, ({File file, String name})>((a, b) {
      if (after != null) {
        final aBefore = a.compareTo(after) <= 0, bBefore = b.compareTo(after) <= 0;
        if (aBefore != bBefore) return aBefore ? 1 : -1;
      }
      return a.compareTo(b);
    });
    await for (final entry in pending.list(followLinks: false)) {
      final name = _receiptBasename(entry.path);
      if (entry is! File || name == null || knownBasenames.contains(name.toLowerCase())) continue;
      final id = _managedNamePattern.firstMatch(name)!.group(1)!;
      candidates[id] = (file: entry, name: name);
      if (candidates.length > _maxEntries + 1) candidates.remove(candidates.lastKey());
    }

    var bytesRemaining = _maxReplayBytes;
    var exhausted = candidates.length > _maxEntries;
    String? lastAttempted;
    for (final candidate in candidates.entries.take(_maxEntries)) {
      final previous = lastAttempted;
      lastAttempted = candidate.key;
      final (file: entry, :name) = candidate.value;
      try {
        final record = await _read(entry, name);
        if (record == null) {
          reject(LiveWalWithheld.invalid);
          continue;
        }
        if (deletedOwners.contains(record.binding.owner)) {
          reject(LiveWalWithheld.deletedOwner);
          continue;
        }
        final audio = File(path.join(documents.path, name));
        if (await FileSystemEntity.type(audio.path, followLinks: false) != FileSystemEntityType.file) {
          reject(LiveWalWithheld.missingAudio);
          continue;
        }
        if (await audio.length() != record.length) {
          reject(LiveWalWithheld.contentMismatch);
          continue;
        }
        if (record.length > bytesRemaining) {
          exhausted = true;
          lastAttempted = previous;
          break;
        }
        bytesRemaining -= record.length;
        if (!await _matchesAudio(audio, record.length, record.binding.digest)) {
          reject(LiveWalWithheld.contentMismatch);
          continue;
        }
        final wal = record.wal
          ..holdForUser = true
          ..status = WalStatus.miss
          ..syncedAt = 0
          ..liveRingId = null
          ..liveOrdinalStart = null
          ..liveOrdinalEnd = null
          ..liveConnectionEpoch = null
          ..liveDeviceId = null;
        knownBasenames.add(name.toLowerCase());
        rows.add(wal);
      } catch (_) {
        reject(LiveWalWithheld.invalid);
      }
    }
    return (rows: rows, withheld: withheld, budgetExhausted: exhausted, nextAfter: exhausted ? lastAttempted : null);
  }

  static RetirementCandidate? retirementCandidate(Object? row, {bool? readable}) {
    if (row is! Map || row['file_path'] is! String) return null;
    final name = row['file_path'] as String;
    if (!name.contains('_wr') || !_safeName(name)) return null;
    final binding = _binding(name, row);
    if (readable == null && binding != null) {
      try {
        decodeWalIndexRow(row);
        readable = true;
      } catch (_) {
        readable = false;
      }
    }
    return (name: name, binding: binding, readable: readable ?? false);
  }

  static RetirementBindings retirementBindings(Iterable<RetirementCandidate?> candidates) {
    final result = <String, LiveWalBinding?>{};
    final collisions = <String>{};
    for (final candidate in candidates.nonNulls) {
      if (candidate.binding == null || result.containsKey(candidate.name)) {
        collisions.add(candidate.name);
      } else {
        // An unreadable bound row still counts for cursor progression.
        result[candidate.name] = candidate.readable ? candidate.binding : null;
      }
    }
    collisions.forEach(result.remove);
    return result;
  }

  static int indexBindingReadsForTesting = 0;
  static Future<RetirementBindings> readIndexBindings(File file) {
    indexBindingReadsForTesting++;
    final filename = file.path;
    return offUiIsolate(() {
      // omi-perf-allow: sync-file-io -- dedicated receipt index isolate.
      final envelope = jsonDecode(File(filename).readAsStringSync());
      final rows = envelope is Map ? envelope['wals'] : null;
      return rows is List ? retirementBindings(rows.map(retirementCandidate)) : <String, LiveWalBinding?>{};
    }, size: 1, threshold: 0, debugName: 'live_wal_receipt_index');
  }

  static Future<void> _flushBackupCopy(File file) async {
    final handle = await file.open(mode: FileMode.append);
    try {
      await handle.flush();
    } finally {
      await handle.close();
    }
  }

  static Future<({String? after, bool wrapping})> _readRetirementCursor(Directory pending) async {
    try {
      final raw = (await File(path.join(pending.path, _retirementCursorName)).readAsString()).trim();
      if (raw.startsWith('{')) {
        final decoded = jsonDecode(raw);
        if (decoded is Map && decoded['version'] == 1 && decoded['wrapping'] is bool) {
          final after = decoded['after'];
          if (after != null && (after is! String || !_safeName(after) || !isManagedBasename(after))) {
            return (after: null, wrapping: false);
          }
          return (after: after as String?, wrapping: decoded['wrapping'] as bool);
        }
      }
      // Older builds persisted the cursor as a plain basename.
      return _safeName(raw) && isManagedBasename(raw) ? (after: raw, wrapping: false) : (after: null, wrapping: false);
    } catch (_) {
      return (after: null, wrapping: false);
    }
  }

  static Future<bool> _writeRetirementCursor(Directory pending,
      {required String? after, required bool wrapping}) async {
    final file = File(path.join(pending.path, _retirementCursorName));
    try {
      if (after == null && !wrapping) {
        if (await file.exists()) await file.delete();
        return true;
      }
      if (after != null && (!_safeName(after) || !isManagedBasename(after))) return false;
      final temporary = File('${file.path}.tmp');
      await temporary.writeAsString(jsonEncode({'version': 1, 'after': after, 'wrapping': wrapping}), flush: true);
      await temporary.rename(file.path);
      return true;
    } catch (_) {
      // Losing the cursor only repeats a safe page; it cannot retire audio.
      return false;
    }
  }

  /// Run after both restart index generations have durably committed the
  /// matching record. One bounded page is processed per call. The cursor is
  /// durable so repeated calls and app launches eventually visit the full set.
  /// Completing a cursor range starts one persisted wrap pass, so receipts
  /// that became eligible behind the cursor are revisited after a restart.
  static Future<bool> retireCommitted(File primaryFile, File backupFile,
      {Future<RetirementBindings> Function(File) loadBindings = readIndexBindings}) async {
    try {
      final pending = directory(backupFile.parent);
      if (await FileSystemEntity.type(pending.path, followLinks: false) != FileSystemEntityType.directory ||
          !await primaryFile.exists() ||
          !await backupFile.exists()) {
        return false;
      }
      final cursor = await _readRetirementCursor(pending);
      final after = cursor.after;
      final candidates = SplayTreeMap<String, ({File file, String name})>();
      await for (final entry in pending.list(followLinks: false)) {
        final name = _receiptBasename(entry.path);
        if (entry is! File || name == null || (after != null && name.compareTo(after) <= 0)) continue;
        candidates[name] = (file: entry, name: name);
        if (candidates.length > _maxEntries + 1) candidates.remove(candidates.lastKey());
      }

      final hasMore = candidates.length > _maxEntries;
      final page = candidates.entries.take(_maxEntries).toList();
      // No cursor file and nothing pending: there is nothing to retire or reset,
      // so neither index is read. Every other path reads both first, as before,
      // so unusable indexes still leave any cursor file (even a malformed one) as is.
      if (page.isEmpty && !await File(path.join(pending.path, _retirementCursorName)).exists()) return false;
      final main = await loadBindings(primaryFile);
      final backup = await loadBindings(backupFile);
      if (main.isEmpty || backup.isEmpty) return false;
      if (page.isEmpty) {
        if (cursor.wrapping) {
          await _writeRetirementCursor(pending, after: null, wrapping: false);
          return false;
        }
        if (after != null) return _writeRetirementCursor(pending, after: null, wrapping: true);
        await _writeRetirementCursor(pending, after: null, wrapping: false);
        return false;
      }
      var backupFlushed = false;
      for (final candidate in page) {
        final entry = candidate.value.file;
        final name = candidate.value.name;
        final primary = main[name], previous = backup[name];
        if (primary == null || previous == null || primary != previous) continue;
        try {
          if ((await _read(entry, name))?.binding != primary) continue;
          if (!backupFlushed) {
            // The existing writer copies its backup without a durability
            // barrier. Pay a sync only when a receipt can actually retire.
            await _flushBackupCopy(backupFile);
            backupFlushed = true;
          }
          await entry.delete();
        } catch (_) {/* Keep uncertain receipts for a later retry. */}
      }
      if (hasMore) {
        return _writeRetirementCursor(pending, after: page.last.key, wrapping: cursor.wrapping);
      }
      if (cursor.wrapping) {
        await _writeRetirementCursor(pending, after: null, wrapping: false);
        return false;
      }
      if (after != null) return _writeRetirementCursor(pending, after: null, wrapping: true);
      await _writeRetirementCursor(pending, after: null, wrapping: false);
      return false;
    } catch (_) {/* Receipt maintenance never invalidates an index commit. */}
    return false;
  }

  /// A shared file remains on disk after a row is deleted. First retire the
  /// matching receipt's replay authority so it cannot recreate that row.
  static Future<bool> retireForSharedDeletion(File audio, Wal wal) async {
    final name = path.basename(audio.path);
    final pending = _receipt(audio.parent, name);
    if (wal.liveFileWriteId == null || !await pending.exists()) return true;
    final expected = _binding(name, wal.toJson());
    if (expected == null || (await _read(pending, name))?.binding != expected) return false;
    final retired = await _checkedDirectory(Directory(path.join(pending.parent.path, _retiredDirectory)));
    await pending.rename(path.join(retired.path, name + _pending));
    return true;
  }

  /// Physical bytes have already been deleted. Never remove a mismatched
  /// receipt: a different transaction may still need that reservation.
  static Future<void> retireAfterFileDeletion(File audio, Wal wal) async {
    final name = path.basename(audio.path);
    final expected = _binding(name, wal.toJson());
    if (expected == null) return;
    final pending = _receipt(audio.parent, name);
    try {
      if ((await _read(pending, name))?.binding == expected) await pending.delete();
    } catch (_) {/* Missing audio cannot be replayed. */}
  }
}
