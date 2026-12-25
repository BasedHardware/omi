import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:path_provider/path_provider.dart';

import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/logger.dart';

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
    final spool = StorageSpoolFile._(await _fileFor(owner, wal), wal, owner, resume ?? _fromStart, nowSeconds);
    await spool._writeRecord();
    return spool;
  }

  static const _fromStart = (offset: 0, skipFrames: 0, frames: 0, packetDigest: '');

  static Future<File> _fileFor(String owner, Wal wal) async => File(
      '${(await StorageDownloadCheckpoint.directory()).path}/${StorageDownloadCheckpoint.keyFor(owner, wal)}$_suffix');

  Future<void> _writeRecord() => StorageDownloadCheckpoint.replaceFile(_record, {
        'owner': owner,
        'wal': wal.toJson(),
        'start': [start.offset, start.skipFrames, start.frames, start.packetDigest],
        'now': nowSeconds,
      });

  static Future<StorageSpoolFile?> _read(File record) async {
    try {
      if (jsonDecode(await record.readAsString())
          case {
            'owner': String owner,
            'wal': Map<String, dynamic> wal,
            'start': [int offset, int skipFrames, int frames, String packetDigest],
            'now': int now,
          }) {
        final file = File(record.path.substring(0, record.path.length - '.json'.length));
        final start = (offset: offset, skipFrames: skipFrames, frames: frames, packetDigest: packetDigest);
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

  /// Received audio belongs to the account, so it goes when the account does. The app
  /// before this one left its spool without an owner in the temporary folder. It is never
  /// made a recording, because nothing says whose it is, but it may be theirs and goes too.
  static Future<void> purge(Set<String> owners) async {
    if (owners.isEmpty) return;
    for (final spool in await _all()) {
      if (owners.contains(spool.owner)) await spool.delete();
    }
    try {
      final ownerless = File('${(await getTemporaryDirectory()).path}/littlefs_download.spool');
      if (await ownerless.exists()) await ownerless.delete();
    } catch (e) {
      // Tried again at every start. It may not keep the recordings of the others from loading.
      Logger.debug('StorageSpoolFile: could not delete the ownerless spool: $e');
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
///
/// The pendant stores audio in blocks of [blockBytes] (MAX_WRITE_SIZE in its
/// transport.c): whole frames, then the length byte of the frame that did not fit
/// and padding. It sends a file as a stream of bytes cut at the packet size of the
/// link, so on a link with small packets a frame can span two of them. Blocks are
/// put together again before anything is read from them.
class StoragePacketSpool {
  StoragePacketSpool._(this._writer, this._reader, this._cursor, this._bytes, this._resume);

  static const blockBytes = 440;

  /// The file the pendant records to can have grown since it was listed.
  static const _growth = 64 * 1024;

  /// Disk space one read of [bytes] needs.
  static int spaceFor(int bytes) => bytes + _growth + 2 * ((bytes + _growth) ~/ blockBytes + 2);

  /// Takes the space on disk before the read starts, because the pendant deletes the
  /// file however much of it could be kept here. Throws when there is not enough.
  static Future<StoragePacketSpool> open(File file, {required int bytes, StorageDownloadPosition? resume}) async {
    final capacity = spaceFor(bytes);
    await file.parent.create(recursive: true);
    final writer = await file.open(mode: FileMode.write);
    try {
      // Zeros end the records, so what was never written reads as nothing.
      final zeros = Uint8List(64 * 1024);
      for (var left = capacity; left > 0; left -= zeros.length) {
        await writer.writeFrom(zeros, 0, left < zeros.length ? left : zeros.length);
      }
      await writer.flush();
      await writer.setPosition(0);
      final reader = await file.open();
      final cursor = (readPosition: 0, offset: resume?.offset ?? 0, skipFrames: resume?.skipFrames ?? 0);
      return StoragePacketSpool._(writer, reader, cursor, bytes, resume);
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
    var misplaced = false;
    String? previous;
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
        final digest = digestPacket(packet);
        if (readPosition == 0 && start.skipFrames > 0 && start.packetDigest != digest) {
          cursor = (readPosition: 0, offset: offset, skipFrames: 0);
          frames = start.frames;
          misplaced = true;
        }
        if (digest == previous) misplaced = true;
        previous = digest;
        if (saved != null && saved.offset == offset && saved.packetDigest == digest) {
          cursor = (readPosition: readPosition, offset: offset, skipFrames: saved.skipFrames);
          savedFrames = saved.frames;
        }
        frames += _frames(packet, 0).length;
        offset += length;
        readPosition += 2 + length;
      }
      final spool = StoragePacketSpool._(null, reader, cursor, 0, null)
        ..misplaced = misplaced || offset > left.wal.storageTotalBytes;
      return (spool: spool, savedFrames: savedFrames, frames: frames);
    } catch (_) {
      await reader.close();
      rethrow;
    }
  }

  final RandomAccessFile? _writer;
  final RandomAccessFile _reader;
  _PacketCursor _cursor;

  /// Of the block a chunk ends in; empty for a part of a block, where no read can start.
  String packetDigest = '';

  /// Not simply the file from where the read began: it does not go on in the block the last
  /// read stopped in, it is too long, or a block came twice in a row, which can hide one that
  /// never came. All of it is kept, but no position in it counts and nothing is deleted for it.
  bool misplaced = false;

  /// The first of those reasons.
  bool notContinued = false;

  /// Set when a transfer ends before all it received is saved.
  bool holdsUnsaved = false;

  int get offset => _cursor.offset;
  int get skipFrames => _cursor.skipFrames;

  /// What this read should bring.
  final int _bytes;
  StorageDownloadPosition? _resume;
  final _block = Uint8List(blockBytes);
  Uint8List? _lastBlock;
  int _blockFill = 0;
  int _staged = 0;
  int _blocks = 0;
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

  /// Stages the payload of one packet and returns the frames it completed.
  int addPacket(List<int> packet) {
    _observePacket(packet.length);
    var frames = 0;
    for (var at = 4; at < packet.length;) {
      final count = math.min(blockBytes - _blockFill, packet.length - at);
      _block.setRange(_blockFill, _blockFill + count, packet, at);
      at += count;
      _blockFill += count;
      if (_blockFill == blockBytes) frames += _stageBlock();
    }
    return frames;
  }

  /// Nothing more comes: stages a last block that is not full.
  int finish() => _blockFill == 0 ? 0 : _stageBlock();

  int _stageBlock() {
    final block = Uint8List.fromList(Uint8List.sublistView(_block, 0, _blockFill));
    var frames = _frames(block, 0).length;
    if (_resume case final resume?) {
      if (digestPacket(block) == resume.packetDigest) {
        frames -= resume.skipFrames;
      } else {
        misplaced = notContinued = true;
        _cursor = (readPosition: 0, offset: resume.offset, skipFrames: 0);
      }
      _resume = null;
    }
    if (listEquals(block, _lastBlock)) misplaced = true;
    _lastBlock = block;
    _staged += _blockFill;
    if (_staged + 2 * ++_blocks > spaceFor(_bytes)) throw StateError('Storage spool capacity exhausted');
    if (_staged > _bytes) misplaced = true;
    // omi-perf-allow: sync-file-io -- One block per write. Async writes would queue packets in memory.
    _writer!.writeFromSync([_blockFill >> 8, _blockFill & 0xff, ...block]);
    _blockFill = 0;
    return frames;
  }

  void _observePacket(int length) {
    final retained = _chunkBytes + length;
    if (retained > peakRetainedFrameBytes) peakRetainedFrameBytes = retained;
  }

  // The encoder iterates twice, once to size its output and once to fill it.
  // Replay from the same cursor each time so it holds only the encoded chunk
  // and one packet, with frame views that point into that packet.
  Iterable<Uint8List> readChunk(int count) => chunksFromHere()(count);

  /// Chunks of any length that all begin where reading is now, whichever is read first.
  Iterable<Uint8List> Function(int count) chunksFromHere() {
    final here = _cursor;
    return (count) => _StorageChunk(this, here, count);
  }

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
          packetDigest = length == blockBytes ? digestPacket(packet) : '';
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
