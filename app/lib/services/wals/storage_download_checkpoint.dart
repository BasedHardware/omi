// Keeps LittleFS download positions and the pending proof for each WAL commit.
// Each position is scoped to the signed-in owner and a firmware file identity.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/logger.dart';

typedef StorageDownloadPosition = ({int offset, int skipFrames, int frames, String packetDigest});

/// LittleFS uses the recording timestamp as its filename. The list position
/// changes when another file is deleted, so it cannot be a restart key.
class StorageDownloadCheckpoint {
  static const _pendingSuffix = '.pending';
  static Future<Directory> directory() async =>
      Directory('${(await getApplicationDocumentsDirectory()).path}/littlefs_checkpoints');

  static Future<File?> forWal(Wal wal) async {
    final owner = SharedPreferencesUtil().uid;
    // Multiple unsynchronized firmware filenames can be listed as timestamp 0.
    if (owner.isEmpty || wal.timerStart <= 0) return null;
    return fileFor(owner, wal);
  }

  static Future<File> fileFor(String owner, Wal wal) async =>
      File('${(await directory()).path}/${keyFor(owner, wal)}.json');

  /// Where this phone and account got to on the card of firmware before 3.0.17,
  /// which holds one file. The packet digest tells a card cleared since then.
  static Future<File> forCard(String deviceId) async {
    final key = sha256.convert(utf8.encode(jsonEncode([SharedPreferencesUtil().uid, deviceId, 'card'])));
    return File('${(await directory()).path}/$key.json');
  }

  static String keyFor(String owner, Wal wal) =>
      sha256.convert(utf8.encode(jsonEncode([owner, wal.device, wal.timerStart, wal.storageTotalBytes]))).toString();

  static Future<StorageDownloadPosition?> read(File? file, int totalBytes) async {
    if (file == null) return null;
    final position = _decodePosition(await _readJson(file));
    return position != null && position.offset < totalBytes ? position : null;
  }

  /// Before version 2 a position could lie inside a block, with the digest of a part of it.
  static const _version = 2;

  static StorageDownloadPosition? _decodePosition(Object? data) {
    if (data case [_version, int offset, int skipFrames, int frames, String packetDigest]
        when offset >= 0 && skipFrames > 0 && frames >= skipFrames) {
      return (offset: offset, skipFrames: skipFrames, frames: frames, packetDigest: packetDigest);
    }
    return null;
  }

  static List<Object> _encodePosition(StorageDownloadPosition position) =>
      [_version, position.offset, position.skipFrames, position.frames, position.packetDigest];

  static Future<Object?> _readJson(File file) async {
    if (!await file.exists()) return null;
    try {
      return jsonDecode(await file.readAsString());
    } on FormatException {
      // An unreadable record cannot justify skipping device bytes.
      return null;
    }
  }

  /// Record the exact target before the custody index can reference it.
  static Future<void> prepare(File file, StorageDownloadPosition position, Wal chunk, String owner) => replaceFile(
      File('${file.path}$_pendingSuffix'), [owner, chunk.filePath!, chunk.fileSha256!, _encodePosition(position)]);

  static Future<void> commit(File file, StorageDownloadPosition position) async {
    await replaceFile(file, _encodePosition(position));
    await _deleteIfPresent(File('${file.path}$_pendingSuffix'));
  }

  static Future<void> remove(File file) async {
    await _deleteIfPresent(File('${file.path}$_pendingSuffix'));
    await _deleteIfPresent(file);
  }

  static Future<void> _deleteIfPresent(File file) async {
    if (await file.exists()) await file.delete();
  }

  static Future<void> replaceFile(File file, Object payload) async {
    await file.parent.create(recursive: true);
    final temp = File('${file.path}.tmp');
    await temp.writeAsString(jsonEncode(payload), flush: true);
    await temp.rename(file.path);
  }

  /// Reconcile before the startup index is published and can be drained.
  static Future<void> recoverAtStartup(List<Wal> loaded) async {
    try {
      final dir = await directory();
      if (!await dir.exists()) return;
      Map<String?, Wal>? byName;
      await for (final entry in dir.list(followLinks: false)) {
        if (entry is! File || !entry.path.endsWith(_pendingSuffix)) continue;
        final checkpoint = File(entry.path.substring(0, entry.path.length - _pendingSuffix.length));
        final rows = byName ??= {for (final wal in loaded) wal.filePath: wal};
        await recover(checkpoint, (name) async => rows[name]);
      }
    } catch (e) {
      Logger.debug('StorageSync: could not recover startup checkpoints: $e');
    }
  }

  /// A prepared cursor is committed only when the custody ledger and bytes
  /// agree on the owner, path, and digest. A loose file alone proves nothing.
  static Future<void> recover(File file, Future<Wal?> Function(String name) findDurableWal) async {
    final pending = File('${file.path}$_pendingSuffix');
    final data = await _readJson(pending);
    if (data case [String owner, String name, String digest, Object coordinates]) {
      final position = _decodePosition(coordinates);
      if (position == null || name.contains('/') || name.contains('\\')) return;
      final wal = await findDurableWal(name);
      if (wal == null || wal.storage != WalStorage.disk || wal.ownerUid != owner || wal.fileSha256 != digest) return;
      final bytes = File('${file.parent.parent.path}/$name');
      if (await bytes.exists() && (await sha256.bind(bytes.openRead()).first).toString() == digest) {
        await commit(file, position);
      }
    }
  }
}
