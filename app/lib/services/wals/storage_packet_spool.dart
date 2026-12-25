import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/wal.dart';

/// The packets of one LittleFS transfer on disk, beside what is needed to finish
/// saving them. The pendant deletes a file as soon as it has sent it, so when the
/// app dies or the disk fills up here, these can be the only copy.
class StorageSpoolFile {
  StorageSpoolFile._(this.file, this.wal, this.owner, this.start, this.nowSeconds);

  static const _suffix = '.spool';
  static const _recordSuffix = '$_suffix.json';

  final File file;
  final Wal wal;
  final String owner;
  final StorageDownloadPosition start;
  final int nowSeconds;

  File get _record => File('${file.path}.json');

  /// Where saving got to when the recording has no checkpoint of its own.
  File get cursor => File('${file.path}.at');

  /// Writes the record first: packets without it could not be saved later.
  static Future<StorageSpoolFile> create(Wal wal,
      {required String owner, required StorageDownloadPosition? resume, required int nowSeconds}) async {
    final directory = await StorageDownloadCheckpoint.directory();
    final file = File('${directory.path}/${StorageDownloadCheckpoint.keyFor(owner, wal)}$_suffix');
    final start = resume ?? (offset: 0, skipFrames: 0, frames: 0, packetDigest: '');
    final spool = StorageSpoolFile._(file, wal, owner, start, nowSeconds);
    await StorageDownloadCheckpoint.replaceFile(spool._record, {
      'owner': owner,
      'wal': wal.toJson(),
      'start': [start.offset, start.skipFrames, start.frames],
      'now': nowSeconds,
    });
    return spool;
  }

  static Future<StorageSpoolFile?> _read(File record) async {
    try {
      if (jsonDecode(await record.readAsString())
          case {
            'owner': String owner,
            'wal': Map<String, dynamic> wal,
            'start': [int offset, int skipFrames, int frames],
            'now': int now,
          }) {
        final file = File(record.path.substring(0, record.path.length - '.json'.length));
        final start = (offset: offset, skipFrames: skipFrames, frames: frames, packetDigest: '');
        return StorageSpoolFile._(file, Wal.fromJson(wal), owner, start, now);
      }
    } on FormatException {
      // Only a power cut can leave this: the packets have no owner or date left.
    }
    return null;
  }

  static Future<List<StorageSpoolFile>> _all() async {
    final directory = await StorageDownloadCheckpoint.directory();
    if (!await directory.exists()) return [];
    return [
      await for (final entry in directory.list(followLinks: false))
        if (entry is File && entry.path.endsWith(_recordSuffix))
          if (await _read(entry) case final spool?) spool,
    ];
  }

  /// What earlier transfers of [owner] received and never finished saving.
  static Future<List<StorageSpoolFile>> leftBy(String owner) async => [
        for (final spool in await _all())
          if (spool.owner == owner) spool
      ];

  /// Received audio belongs to the account, so it goes when the account does.
  static Future<void> purge(Set<String> owners) async {
    if (owners.isEmpty) return;
    for (final spool in await _all()) {
      if (owners.contains(spool.owner)) await spool.delete();
    }
  }

  Future<void> delete() async {
    if (await file.exists()) await file.delete();
    await StorageDownloadCheckpoint.remove(cursor);
    if (await _record.exists()) await _record.delete();
  }
}

/// Disk-backed FIFO for a BLE producer that cannot be paused. A paused
/// broadcast subscription would queue notifications in Dart while the WAL
/// writer waits for disk admission or an index commit.
class StoragePacketSpool {
  StoragePacketSpool._(this._writer, this._reader, this._cursor, this._capacity);

  static Future<StoragePacketSpool> open(File file,
      {required int offset, required int skipFrames, required int capacity}) async {
    final writer = await file.open(mode: FileMode.write);
    try {
      final reader = await file.open();
      return StoragePacketSpool._(writer, reader, (readPosition: 0, offset: offset, skipFrames: skipFrames), capacity);
    } catch (_) {
      await writer.close();
      rethrow;
    }
  }

  /// Opens the packets an earlier transfer left behind at the last saved frame.
  /// [saved] counts only when its packet is found; otherwise all are read again.
  static Future<({StoragePacketSpool spool, int savedFrames, int frames})> reopen(StorageSpoolFile left,
      {StorageDownloadPosition? saved}) async {
    final start = left.start;
    var cursor = (readPosition: 0, offset: start.offset, skipFrames: start.skipFrames);
    var savedFrames = start.frames, frames = start.frames - start.skipFrames;
    final reader = await left.file.open();
    try {
      final end = await reader.length();
      var readPosition = 0, offset = start.offset;
      while (readPosition + 2 < end) {
        final header = await reader.read(2);
        final length = header[0] << 8 | header[1];
        // Cut short when the app died.
        if (length == 0 || readPosition + 2 + length > end) break;
        final packet = await reader.read(length);
        if (saved != null && saved.offset == offset && saved.packetDigest == digestPacket(packet)) {
          cursor = (readPosition: readPosition, offset: offset, skipFrames: saved.skipFrames);
          savedFrames = saved.frames;
        }
        frames += _frames(packet, 0).length;
        offset += length;
        readPosition += 2 + length;
      }
      return (spool: StoragePacketSpool._(null, reader, cursor, 0), savedFrames: savedFrames, frames: frames);
    } catch (_) {
      await reader.close();
      rethrow;
    }
  }

  final RandomAccessFile? _writer;
  final RandomAccessFile _reader;
  _PacketCursor _cursor;
  String packetDigest = '';

  /// Set when a transfer ends before all it received is saved.
  bool holdsUnsaved = false;

  int get offset => _cursor.offset;
  int get skipFrames => _cursor.skipFrames;
  final int _capacity;
  int _stagedBytes = 0;
  int _chunkBytes = 0;

  int peakRetainedFrameBytes = 0;

  static String digestPacket(List<int> payload) => sha256.convert(payload).toString();

  static Iterable<({int start, int end})> _frames(List<int> bytes, int start) sync* {
    while (start < bytes.length - 1) {
      final size = bytes[start++];
      if (size == 0) continue;
      final end = start + size;
      // Keep the legacy packet parser's treatment of a boundary size byte.
      if (end >= bytes.length) break;
      yield (start: start, end: end);
      start = end;
    }
  }

  int addPacket(List<int> packet) {
    _observePacket(packet.length);
    final length = packet.length - 4;
    final recordBytes = 2 + length;
    if (_stagedBytes + recordBytes > _capacity) throw StateError('Storage spool capacity exhausted');
    _stagedBytes += recordBytes;
    final writer = _writer!
      ..writeByteSync(length >> 8)
      ..writeByteSync(length & 0xff);
    // omi-perf-allow: sync-file-io -- One BLE packet per write. Async writes would queue packets in memory.
    writer.writeFromSync(packet, 4);
    return _frames(packet, 4).length;
  }

  void _observePacket(int length) {
    final retained = _chunkBytes + length;
    if (retained > peakRetainedFrameBytes) peakRetainedFrameBytes = retained;
  }

  // The encoder iterates twice, once to size its output and once to fill it.
  // Replay from the same cursor each time so it holds only the encoded chunk
  // and one packet, with frame views that point into that packet.
  Iterable<Uint8List> readChunk(int count) => _StorageChunk(this, _cursor, count);

  Iterable<Uint8List> _readFrames(_PacketCursor start, int count) sync* {
    var (readPosition: readPosition, offset: offset, skipFrames: skipFrames) = start;
    var payloadBytes = 0;
    while (true) {
      _reader.setPositionSync(readPosition);
      final length = (_reader.readByteSync() << 8) | _reader.readByteSync();
      if (length <= 0) throw StateError('Incomplete storage spool packet');
      final packet = _reader.readSync(length);
      if (packet.length != length) throw StateError('Incomplete storage spool packet');
      _observePacket(length);

      for (final frame in _frames(packet, 0).skip(skipFrames)) {
        payloadBytes += frame.end - frame.start;
        if (payloadBytes > _chunkBytes) _chunkBytes = payloadBytes;
        _observePacket(length);
        yield Uint8List.sublistView(packet, frame.start, frame.end);
        skipFrames++;
        if (--count == 0) {
          // If the chunk boundary splits this packet, restart at the packet
          // boundary and skip only the frames its WAL already holds.
          _cursor = (readPosition: readPosition, offset: offset, skipFrames: skipFrames);
          packetDigest = digestPacket(packet);
          return;
        }
      }
      offset += length;
      readPosition += 2 + length;
      skipFrames = 0;
    }
  }

  void releaseChunk() => _chunkBytes = 0;

  Future<void> close() async {
    try {
      await _writer?.close();
    } finally {
      await _reader.close();
    }
  }
}

typedef _PacketCursor = ({int readPosition, int offset, int skipFrames});

class _StorageChunk extends Iterable<Uint8List> {
  _StorageChunk(this.spool, this.start, this.length);

  final StoragePacketSpool spool;
  final _PacketCursor start;

  @override
  final int length;

  @override
  Iterator<Uint8List> get iterator => spool._readFrames(start, length).iterator;
}
