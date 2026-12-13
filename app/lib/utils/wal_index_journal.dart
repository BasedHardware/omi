// Append-only journal beside the WAL index snapshot (reliability experiment `wal_index_journal`).
//
// `wals.json` stays the snapshot, in the format every build reads. `wals.journal` holds the row changes
// committed since that snapshot: a header frame naming the snapshot, then one frame per commit. A frame is
// [length u32][crc32 u32][UTF-8 JSON]; a reader replays frames in order and stops at the first one whose
// length, checksum, JSON or sequence number does not hold. The whole snapshot is written only at a checkpoint.
//
// Pure dart:io so the index worker isolate, the loader isolate and tests share one reader.
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:path/path.dart' as path;

const walIndexJournalName = 'wals.journal';

String walIndexJournalPath(String indexPath) => path.join(path.dirname(indexPath), walIndexJournalName);

/// Detects a main index changed by another writer (accidental, not adversarial)
/// in ~1% of the time a SHA-256 of the same tens of megabytes takes.
int _chunkHash(Uint8List bytes) {
  var h = 0xcbf29ce484222325 ^ bytes.length;
  final aligned = bytes.length & ~7;
  if (Endian.host == Endian.little && (bytes.offsetInBytes & 7) == 0) {
    final words = Uint64List.view(bytes.buffer, bytes.offsetInBytes, aligned >> 3);
    for (var i = 0; i < words.length; i++) {
      h = (h ^ words[i]) * 0x100000001b3;
      h ^= h >>> 29;
    }
  } else {
    final words = ByteData.sublistView(bytes);
    for (var i = 0; i < aligned; i += 8) {
      h = (h ^ words.getUint64(i, Endian.little)) * 0x100000001b3;
      h ^= h >>> 29;
    }
  }
  for (var i = aligned; i < bytes.length; i++) {
    h = (h ^ bytes[i]) * 0x100000001b3;
  }
  return h;
}

const walSnapshotChunkBytes = 256 * 1024;

int walSnapshotChunkHash(Uint8List bytes) => _chunkHash(bytes);

int combineWalSnapshotChunkHash(int previous, int chunkHash) => (previous ^ chunkHash) * 0x100000001b3;

int addWalSnapshotChunk(int previous, Uint8List bytes) => combineWalSnapshotChunkHash(previous, _chunkHash(bytes));

int walSnapshotFingerprint(Uint8List bytes, [int hash = 0]) {
  for (var at = 0; at < bytes.length; at += walSnapshotChunkBytes) {
    hash = addWalSnapshotChunk(hash, Uint8List.sublistView(bytes, at, min(at + walSnapshotChunkBytes, bytes.length)));
  }
  return hash;
}

final Uint32List _crcTable = () {
  final table = Uint32List(256);
  for (var n = 0; n < 256; n++) {
    var c = n;
    for (var k = 0; k < 8; k++) {
      c = (c & 1) != 0 ? 0xEDB88320 ^ (c >> 1) : c >> 1;
    }
    table[n] = c;
  }
  return table;
}();

/// CRC-32 (IEEE 802.3), the checksum of zip and PNG.
int walJournalCrc32(List<int> bytes, [int start = 0, int? end]) {
  var crc = 0xFFFFFFFF;
  final stop = end ?? bytes.length;
  for (var i = start; i < stop; i++) {
    crc = _crcTable[(crc ^ bytes[i]) & 0xFF] ^ (crc >> 8);
  }
  return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF;
}

const _frameHeaderBytes = 8;

Uint8List walJournalFrame(String body) {
  final payload = utf8.encode(body);
  final frame = Uint8List(_frameHeaderBytes + payload.length);
  final view = ByteData.sublistView(frame);
  view.setUint32(0, payload.length);
  view.setUint32(4, walJournalCrc32(payload));
  frame.setRange(_frameHeaderBytes, frame.length, payload);
  return frame;
}

/// Names a snapshot by what it already stores: its `timestamp`, its byte length and its row count. Nothing is
/// added to `wals.json`, so a snapshot written by any build can be adopted without rewriting it, and a byte
/// copy (the backup) carries the same name. Every writer stamps the time of the write.
String walSnapshotId(Object? envelope, int byteLength) {
  final timestamp = envelope is Map ? envelope['timestamp'] : null;
  final rows = envelope is Map ? envelope['wals'] : null;
  return '${timestamp is int ? timestamp : '-'}:$byteLength:${rows is List ? rows.length : '-'}';
}

/// [tokens] is null when the snapshot's rows carry their array positions as tokens.
String walJournalHeaderBody(String snapshotId, List<int>? tokens, {int? fingerprint}) =>
    '{"journal":1,"snapshot":${jsonEncode(snapshotId)}${fingerprint == null ? '' : ',"fingerprint":"$fingerprint"'},"tokens":${tokens == null ? 'null' : '[${tokens.join(',')}]'}}';

/// [changed] maps a token to the row's encoded JSON.
String walJournalRecordBody(int seq, Map<int, String> changed, Iterable<int> removed) {
  final body = StringBuffer('{"seq":$seq,"changed":{');
  var first = true;
  for (final entry in changed.entries) {
    if (!first) body.write(',');
    first = false;
    body
      ..write('"${entry.key}":')
      ..write(entry.value);
  }
  body.write('},"removed":[${removed.join(',')}]}');
  return body.toString();
}

typedef WalJournalRecord = ({Map<int, Object?> changed, List<int> removed});

class WalJournalScan {
  WalJournalScan(this.snapshotId, this.tokens, this.records, this.validLength, this.fileLength, {this.fingerprint});
  final String? fingerprint;

  /// Null when the header frame itself does not hold: the file is not a usable journal.
  final String? snapshotId;
  final List<int>? tokens;
  final List<WalJournalRecord> records;

  /// Bytes up to the end of the last frame that holds; the journal is cut here before it is appended to.
  final int validLength;
  final int fileLength;
  bool get torn => validLength != fileLength;
}

WalJournalScan scanWalJournal(Uint8List bytes) {
  final view = ByteData.sublistView(bytes);
  var offset = 0;
  Object? next() {
    if (bytes.length - offset < _frameHeaderBytes) return null;
    final length = view.getUint32(offset);
    final end = offset + _frameHeaderBytes + length;
    if (length == 0 || end > bytes.length) return null;
    if (walJournalCrc32(bytes, offset + _frameHeaderBytes, end) != view.getUint32(offset + 4)) return null;
    final Object? decoded;
    try {
      decoded = jsonDecode(utf8.decode(Uint8List.sublistView(bytes, offset + _frameHeaderBytes, end)));
    } on FormatException {
      return null;
    }
    offset = end;
    return decoded;
  }

  final header = next();
  if (header is! Map ||
      header['journal'] != 1 ||
      header['snapshot'] is! String ||
      (header.containsKey('fingerprint') && header['fingerprint'] is! String)) {
    return WalJournalScan(null, null, const [], 0, bytes.length);
  }
  final rawTokens = header['tokens'];
  List<int>? tokens;
  if (rawTokens != null) {
    if (rawTokens is! List || rawTokens.any((token) => token is! int)) {
      return WalJournalScan(null, null, const [], 0, bytes.length);
    }
    tokens = List<int>.from(rawTokens);
  }
  final records = <WalJournalRecord>[];
  var validLength = offset;
  while (true) {
    final frame = next();
    if (frame is! Map || frame['seq'] != records.length + 1) break;
    final changed = frame['changed'], removed = frame['removed'];
    if (changed is! Map || removed is! List || removed.any((token) => token is! int)) break;
    final rows = <int, Object?>{};
    var valid = true;
    for (final entry in changed.entries) {
      final token = int.tryParse(entry.key as String);
      if (token == null) {
        valid = false;
        break;
      }
      rows[token] = entry.value;
    }
    if (!valid) break;
    records.add((changed: rows, removed: List<int>.from(removed)));
    validLength = offset;
  }
  return WalJournalScan(header['snapshot'] as String, tokens, records, validLength, bytes.length,
      fingerprint: header['fingerprint'] as String?);
}

/// The index as a restart sees it: the snapshot's rows with the journal's commits applied when the journal
/// names this snapshot. [tokens] is null when [entries] carry their positions.
class WalIndexImage {
  WalIndexImage(this.entries, this.tokens, this.snapshotId, this.journal, this.journalApplies);
  final List<Object?> entries;
  final List<int>? tokens;
  final String snapshotId;

  /// Null when no journal file exists.
  final WalJournalScan? journal;

  /// False for a journal that names another snapshot or cannot be read: it is ignored.
  final bool journalApplies;

  int get appliedRecords => journalApplies ? journal!.records.length : 0;
}

/// Names what a reader saw: the snapshot, and how much of a journal applied to it. The loader hands it to the
/// index worker, which seeds itself from the same files later: if another writer changed them in between, the
/// two can give rows different tokens. The worker then reconciles edits by recording identity.
String walIndexImageStamp(WalIndexImage image, int fingerprint) =>
    '${image.snapshotId}:$fingerprint|${image.journalApplies ? image.journal!.validLength : '-'}';

/// Reads the journal beside an index. Null when there is none.
///
/// Read the journal BEFORE the snapshot. A writer replaces the snapshot first and the journal second, so a reader
/// that goes the other way round can meet a checkpoint in between, hold the old snapshot with the new journal,
/// and take the journal for one that names another snapshot: the commits of the old journal would be missing.
/// Journal first, the pair is always whole: old journal with old snapshot, old journal with a new snapshot that
/// already holds its commits (the journal is then ignored), or new with new.
/// Runs synchronously: call it inside an isolate that may block.
WalJournalScan? readWalJournalSync(String journalPath) {
  final file = File(journalPath);
  try {
    // omi-perf-allow: sync-file-io -- callers are the index worker and the index decode isolate.
    if (!file.existsSync()) return null;
    // omi-perf-allow: sync-file-io -- callers are the index worker and the index decode isolate.
    return scanWalJournal(file.readAsBytesSync());
  } on FileSystemException {
    // Present but unreadable: a journal that cannot be used.
    return WalJournalScan(null, null, const [], 0, 0);
  }
}

/// [envelope] is the decoded snapshot (a map with a `wals` list) read from a file of [byteLength] bytes, and
/// [scan] the journal read before it with [readWalJournalSync].
WalIndexImage overlayWalJournal(Map<String, dynamic> envelope, int byteLength, WalJournalScan? scan,
    {required int fingerprint}) {
  final entries = envelope['wals'] as List;
  final snapshotId = walSnapshotId(envelope, byteLength);
  if (scan == null) return WalIndexImage(entries, null, snapshotId, null, false);
  final tokens = scan.tokens;
  // Older journal headers have the original three-part binding. Every new
  // header also binds the exact bytes, including legacy snapshots we adopt.
  var applies =
      scan.snapshotId == snapshotId && (scan.fingerprint == null || scan.fingerprint == fingerprint.toString());
  if (applies && tokens != null) {
    applies = tokens.length == entries.length;
    for (var i = 1; applies && i < tokens.length; i++) {
      applies = tokens[i] > tokens[i - 1];
    }
    if (applies && tokens.isNotEmpty) applies = tokens.first >= 0;
  }
  if (!applies) return WalIndexImage(entries, null, snapshotId, scan, false);
  if (scan.records.isEmpty) return WalIndexImage(entries, tokens, snapshotId, scan, true);
  final rows = <int, Object?>{};
  for (var i = 0; i < entries.length; i++) {
    rows[tokens == null ? i : tokens[i]] = entries[i];
  }
  for (final record in scan.records) {
    rows.addAll(record.changed);
    record.removed.forEach(rows.remove);
  }
  final ordered = rows.keys.toList()..sort();
  return WalIndexImage([for (final token in ordered) rows[token]], ordered, snapshotId, scan, true);
}
