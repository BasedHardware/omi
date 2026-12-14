import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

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

  final RandomAccessFile _writer;
  final RandomAccessFile _reader;
  _PacketCursor _cursor;
  String packetDigest = '';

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
    _writer.writeByteSync(length >> 8);
    _writer.writeByteSync(length & 0xff);
    // omi-perf-allow: sync-file-io -- One BLE packet per write. Async writes would queue packets in memory.
    _writer.writeFromSync(packet, 4);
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
      await _writer.close();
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
