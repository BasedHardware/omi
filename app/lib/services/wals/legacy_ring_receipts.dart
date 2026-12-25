// Content-fingerprinted dedup receipts for CV1 3.0.20/3.0.21 legacy ring reads.
//
// Legacy firmware has no ring id, so a record the phone already stored cannot
// be proven by position alone. A receipt binds one contiguous seq run to the
// WAL file that holds it and to a fingerprint of each raw 444-byte record. A
// re-read record is skipped only when the same owner, device, seq and
// fingerprint match a receipt whose WAL is still indexed, on disk and
// byte-identical (validated on every use). See PENDANT_RING_CUSTODY.md §9.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/wals/ring_metadata.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// One contiguous seq run stored in one WAL file.
class LegacyRingReceipt {
  LegacyRingReceipt({
    required this.file,
    required this.bytes,
    required this.frames,
    required this.sha256,
    required this.created,
    required this.start,
    required this.fps,
  });

  final String file;
  final int bytes;
  final int frames;
  final String sha256;

  /// Seconds since the epoch.
  final int created;
  final int start;

  /// [count] × [LegacyRingReceipts.fingerprintBytes] bytes, in seq order.
  final Uint8List fps;

  int get count => fps.length ~/ LegacyRingReceipts.fingerprintBytes;
  int get end => start + count;

  Uint8List fingerprintAt(int seq) {
    const n = LegacyRingReceipts.fingerprintBytes;
    return Uint8List.sublistView(fps, (seq - start) * n, (seq - start + 1) * n);
  }

  Map<String, Object> toJson() => {
        'file': file,
        'bytes': bytes,
        'frames': frames,
        'sha256': sha256,
        'created': created,
        'start': start,
        'count': count,
        'fps': base64Encode(fps),
      };

  static LegacyRingReceipt? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final file = raw['file'], bytes = raw['bytes'], frames = raw['frames'], digest = raw['sha256'];
    final created = raw['created'], start = raw['start'], count = raw['count'], fps = raw['fps'];
    if (file is! String || file.isEmpty || file.contains('/') || bytes is! int || frames is! int || frames <= 0) {
      return null;
    }
    if (digest is! String || !_sha256Hex.hasMatch(digest) || created is! int || start is! int || start < 0) {
      return null;
    }
    if (count is! int || count <= 0 || fps is! String) return null;
    try {
      final decoded = base64Decode(fps);
      if (decoded.length != count * LegacyRingReceipts.fingerprintBytes) return null;
      return LegacyRingReceipt(
          file: file, bytes: bytes, frames: frames, sha256: digest, created: created, start: start, fps: decoded);
    } on FormatException {
      return null;
    }
  }
}

final _sha256Hex = RegExp(r'^[a-f0-9]{64}$');

/// Per-device receipt store: `<docs>/pendant_ring_custody/legacy_receipts_<device>.json`,
/// written tmp + flush + rename on a serialized queue. Owner-scoped, 14-day
/// time to live, at most [maxRecords] records (oldest receipts dropped first).
class LegacyRingReceipts {
  static const fileVersion = 1;
  static const fingerprintBytes = 16;
  static const maxRecords = 4096;
  static const ttl = Duration(days: 14);

  LegacyRingReceipts({
    Future<Directory> Function()? directory,
    Future<({int revision, CustodyIndex index})> Function()? loadIndex,
    int Function()? indexRevision,
    Future<String?> Function(String name)? walPath,
    Future<String> Function(File)? fileDigest,
    String Function()? uid,
    DateTime Function()? clock,
  })  : _directory = directory ?? _defaultDirectory,
        _loadIndex = loadIndex ?? WalFileManager.loadCustodyIndex,
        _indexRevision = indexRevision ?? (() => WalFileManager.indexRevision),
        _walPath = walPath ?? Wal.getFilePath,
        _fileDigest = fileDigest ?? _digest,
        _uid = uid ?? (() => SharedPreferencesUtil().uid),
        _clock = clock ?? DateTime.now;

  /// Tests replace the store the ring reader opens for each pass.
  @visibleForTesting
  static LegacyRingReceipts Function()? testFactory;

  factory LegacyRingReceipts.forPass() => testFactory?.call() ?? LegacyRingReceipts();

  final Future<Directory> Function() _directory;
  final Future<({int revision, CustodyIndex index})> Function() _loadIndex;
  final int Function() _indexRevision;
  final Future<String?> Function(String name) _walPath;
  final Future<String> Function(File) _fileDigest;
  final String Function() _uid;
  final DateTime Function() _clock;

  String? _device;
  String? _owner;
  List<LegacyRingReceipt> _receipts = [];
  Future<void> _io = Future.value();

  static Future<Directory> _defaultDirectory() async =>
      Directory('${(await getApplicationDocumentsDirectory()).path}/pendant_ring_custody');

  static Future<String> _digest(File file) async => (await sha256.bind(file.openRead()).first).toString();

  /// First [fingerprintBytes] bytes of SHA-256 over the raw record, as drained.
  static Uint8List fingerprint(List<int> record) =>
      Uint8List.fromList(sha256.convert(record).bytes.sublist(0, fingerprintBytes));

  static bool sameFingerprint(List<int> a, List<int> b) {
    if (a.length != b.length) return false;
    for (var i = 0; i < a.length; i++) {
      if (a[i] != b[i]) return false;
    }
    return true;
  }

  @visibleForTesting
  List<LegacyRingReceipt> get receipts => List.unmodifiable(_receipts);

  /// Opened for a signed-in owner who is still the current account.
  bool get active => _device != null && _owner != null && _uid() == _owner;

  Future<File> _file(String deviceId) async {
    final dir = await _directory();
    return File('${dir.path}/legacy_receipts_${deviceId.replaceAll(RegExp(r'[^a-zA-Z0-9_-]'), '_')}.json');
  }

  /// Load this device's receipts for the current owner. A file from another
  /// owner, device or version is dropped; receipts past [ttl] are dropped.
  Future<void> open(String deviceId) async {
    _device = deviceId;
    _receipts = [];
    final uid = _uid();
    _owner = uid.isEmpty || uid == 'legacy' ? null : uid;
    if (_owner == null) return;
    await _io;
    final file = await _file(deviceId);
    if (!await file.exists()) return;
    var changed = false;
    try {
      final json = await readRingMetadata(
        file,
        () => {'version': fileVersion, 'device': deviceId, 'owner': _owner, 'receipts': []},
      );
      if (json is Map &&
          json['version'] == fileVersion &&
          json['device'] == deviceId &&
          json['owner'] == _owner &&
          json['receipts'] is List) {
        final oldest = _nowSeconds() - ttl.inSeconds;
        for (final raw in json['receipts'] as List) {
          final receipt = LegacyRingReceipt.fromJson(raw);
          if (receipt != null && receipt.created >= oldest && receipt.created <= _nowSeconds() + 3600) {
            _receipts.add(receipt);
          } else {
            changed = true;
          }
        }
      } else {
        changed = true;
      }
    } catch (error) {
      Logger.debug('LegacyRingReceipts: unreadable receipts: $error');
      return;
    }
    if (changed) await _persist();
  }

  /// Align receipts with the ring the pendant reports at pass start. A write
  /// head below any receipt means the ring was cleared or reset: every seq
  /// label is reused, so all receipts go. Runs the pendant already released
  /// can never be read again and are dropped.
  Future<void> reconcile(RingInfo info) async {
    if (!active || _receipts.isEmpty) return;
    if (_receipts.any((r) => r.end > info.writeSeq)) return purge('seq_regression');
    final before = _receipts.length;
    _receipts.removeWhere((r) => r.end <= info.readSeq);
    if (_receipts.length != before) await _persist();
  }

  /// seq → fingerprint for [startSeq, endSeq), from receipts validated now.
  /// No I/O when no receipt overlaps. Memoized only within this call.
  Future<Map<int, Uint8List>> validated(int startSeq, int endSeq) async {
    if (!active || endSeq <= startSeq) return const {};
    final overlapping = _receipts.where((r) => r.start < endSeq && startSeq < r.end).toList();
    if (overlapping.isEmpty) return const {};
    final revision = _indexRevision();
    final snapshot = await _loadIndex();
    if (snapshot.revision != revision || revision != _indexRevision()) return const {};
    final result = <int, Uint8List>{};
    final dead = <LegacyRingReceipt>[];
    for (final receipt in overlapping) {
      if (!await _valid(receipt, snapshot.index)) {
        dead.add(receipt);
        continue;
      }
      for (var seq = math.max(startSeq, receipt.start); seq < math.min(endSeq, receipt.end); seq++) {
        result[seq] = receipt.fingerprintAt(seq);
      }
    }
    // A concurrent index write makes the whole answer unproven; keep receipts.
    if (revision != _indexRevision() || !active) return const {};
    if (dead.isNotEmpty) {
      _receipts.removeWhere(dead.contains);
      await _persist();
    }
    return result;
  }

  /// True when every seq in [ranges] is still covered by a receipt that
  /// validates now. Called before an ADVANCE that relies on skipped records.
  Future<bool> revalidate(Iterable<(int, int)> ranges) async {
    for (final (start, end) in ranges) {
      final proven = await validated(start, end);
      for (var seq = start; seq < end; seq++) {
        if (!proven.containsKey(seq)) return false;
      }
    }
    return true;
  }

  /// Record [fps] (one per seq from [startSeq]) as stored in [wal]. Only after
  /// the WAL file is flushed and its index row is durable.
  Future<void> add({
    required Wal wal,
    required String fileName,
    required int bytes,
    required int startSeq,
    required List<Uint8List> fps,
  }) async {
    final digest = wal.fileSha256;
    if (!active || fps.isEmpty || digest == null || !_sha256Hex.hasMatch(digest) || wal.ownerUid != _owner) return;
    if (wal.downloadRingId != null || wal.liveRingId != null || wal.device != _device || wal.totalFrames <= 0) return;
    final packed = BytesBuilder(copy: false);
    for (final fp in fps) {
      if (fp.length != fingerprintBytes) return;
      packed.add(fp);
    }
    _receipts.removeWhere((r) => r.start < startSeq + fps.length && startSeq < r.end);
    _receipts.add(LegacyRingReceipt(
        file: fileName,
        bytes: bytes,
        frames: wal.totalFrames,
        sha256: digest,
        created: _nowSeconds(),
        start: startSeq,
        fps: packed.takeBytes()));
    _receipts.sort((a, b) => a.created.compareTo(b.created));
    var total = _receipts.fold<int>(0, (sum, r) => sum + r.count);
    while (total > maxRecords && _receipts.isNotEmpty) {
      total -= _receipts.removeAt(0).count;
    }
    await _persist();
  }

  /// The pendant released everything below [seq]; those receipts are spent.
  Future<void> releasedBelow(int seq) async {
    final before = _receipts.length;
    _receipts.removeWhere((r) => r.end <= seq);
    if (_receipts.length != before) await _persist();
  }

  Future<void> purge(String reason) async {
    final device = _device;
    final dropped = _receipts.fold<int>(0, (sum, r) => sum + r.count);
    _receipts = [];
    if (device == null) return;
    DebugLogManager.logEvent('pendant_custody', {
      'action': 'legacy_receipts_purged',
      'device': device,
      'reason': reason,
      'records': dropped,
    });
    final task = _io.then((_) async {
      final file = await _file(device);
      if (await file.exists()) await file.delete();
    });
    _io = task.catchError((_) {});
    await _io;
  }

  Future<void> _persist() {
    final device = _device;
    final owner = _owner;
    if (device == null || owner == null) return Future.value();
    final payload = jsonEncode({
      'version': fileVersion,
      'device': device,
      'owner': owner,
      'receipts': [for (final r in _receipts) r.toJson()],
    });
    final task = _io.then((_) async {
      final target = await _file(device);
      await target.parent.create(recursive: true);
      final tmp = File('${target.path}.tmp');
      await tmp.writeAsString(payload, flush: true);
      await tmp.rename(target.path);
    });
    _io = task.catchError((Object error) {
      Logger.debug('LegacyRingReceipts: write failed: $error');
    });
    return task;
  }

  Future<bool> _valid(LegacyRingReceipt receipt, CustodyIndex index) async {
    try {
      final row = index.first(receipt.file);
      final owner = _owner;
      if (row == null || row.status == WalStatus.corrupted || row.storage != WalStorage.disk) return false;
      if (owner == null || row.ownerUid != owner || _uid() != owner) return false;
      if (row.device != _device || row.totalFrames != receipt.frames || row.fileSha256 != receipt.sha256) return false;
      if (row.downloadRingId != null || row.liveRingId != null) return false;
      final path = await _walPath(receipt.file);
      if (path == null) return false;
      final file = File(path);
      if (!await file.exists() || await file.length() != receipt.bytes) return false;
      return await _fileDigest(file) == receipt.sha256;
    } catch (error) {
      Logger.debug('LegacyRingReceipts: validation failed for ${receipt.file}: $error');
      return false;
    }
  }

  int _nowSeconds() => _clock().millisecondsSinceEpoch ~/ 1000;
}

/// The receipts view of one legacy READ window: matches records against the
/// batch's validated receipts, tracks what was skipped so the proven
/// sequence can cross it, and records what this read stored.
class LegacyReceiptRead {
  LegacyReceiptRead(this.receipts);

  final LegacyRingReceipts receipts;

  /// Seq ranges skipped as already stored, in arrival order.
  final deduped = <(int, int)>[];
  Map<int, Uint8List> _batch = const {};
  bool _stopped = false;

  Future<void> beginBatch(int startSeq, int endSeq) async {
    _batch = _stopped ? const {} : await receipts.validated(startSeq, endSeq);
  }

  /// The record's fingerprint, or null once a resync has made seq labels
  /// untrustworthy for the rest of this read (no matching, no recording).
  Uint8List? fingerprint(List<int> record, {required bool clean}) {
    if (!clean) _stopped = true;
    return _stopped ? null : LegacyRingReceipts.fingerprint(record);
  }

  /// True when [seq] is a byte-identical record the phone already holds. The
  /// same seq with different content means the ring was reset: every receipt
  /// is purged and the record is stored normally.
  Future<bool> isDuplicate(int seq, Uint8List? fp) async {
    final known = fp == null ? null : _batch[seq];
    if (known == null) return false;
    if (LegacyRingReceipts.sameFingerprint(known, fp!)) {
      final last = deduped.isEmpty ? null : deduped.last;
      if (last != null && last.$2 == seq) {
        deduped[deduped.length - 1] = (last.$1, seq + 1);
      } else {
        deduped.add((seq, seq + 1));
      }
      return true;
    }
    _batch = const {};
    await receipts.purge('content_mismatch');
    return false;
  }

  /// Advance a proven frontier across skipped ranges it has reached.
  int advanceProven(int provenSeq) {
    var proven = provenSeq;
    var moved = true;
    while (moved) {
      moved = false;
      for (final (start, end) in deduped) {
        if (start <= proven && proven < end) {
          proven = end;
          moved = true;
        }
      }
    }
    return proven;
  }

  /// Record the contiguous fingerprinted prefix of a stored chunk. A failed
  /// receipt write costs only a later duplicate, never the chunk.
  Future<void> recordChunk(Wal wal, String fileName, int bytes, List<int> seqs, List<Uint8List?> fps) async {
    final prefix = <Uint8List>[];
    for (var i = 0; i < seqs.length && i < fps.length; i++) {
      final fp = fps[i];
      if (fp == null || seqs[i] != seqs.first + i) break;
      prefix.add(fp);
    }
    if (prefix.isEmpty) return;
    try {
      await receipts.add(wal: wal, fileName: fileName, bytes: bytes, startSeq: seqs.first, fps: prefix);
    } catch (error) {
      Logger.debug('LegacyRingReceipts: receipt write failed: $error');
    }
  }

  /// Skipped records count toward ADVANCE only while their WALs still validate.
  Future<bool> mayAdvance() async => deduped.isEmpty || await receipts.revalidate(deduped);

  Future<void> released(int seq) async {
    try {
      await receipts.releasedBelow(seq);
    } catch (error) {
      Logger.debug('LegacyRingReceipts: release failed: $error');
    }
  }
}
