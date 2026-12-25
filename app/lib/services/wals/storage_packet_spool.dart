import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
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
        'start': [start.offset, start.skipFrames, start.frames],
        'now': nowSeconds,
      });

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

  /// The app before this one kept its only spool here, without owner or date.
  static const _earlierSuffix = '.earlier';

  /// Moves that spool out of the temporary folder, which the system empties. It can
  /// be the only copy of a recording: the pendant deletes a file it has sent.
  static Future<void> keepEarlier() async {
    final file = File('${(await getTemporaryDirectory()).path}/littlefs_download.spool');
    if (!await file.exists()) return;
    if (await file.length() == 0) {
      await file.delete();
      return;
    }
    final directory = await StorageDownloadCheckpoint.directory();
    await directory.create(recursive: true);
    final modified = await file.lastModified();
    final kept = File('${directory.path}/${modified.millisecondsSinceEpoch}$_earlierSuffix');
    await file.copy('${kept.path}.tmp');
    await File('${kept.path}.tmp').setLastModified(modified);
    await File('${kept.path}.tmp').rename(kept.path);
    await file.delete();
  }

  static Future<List<File>> _earlier() async {
    final directory = await StorageDownloadCheckpoint.directory();
    if (!await directory.exists()) return [];
    return [
      await for (final entry in directory.list(followLinks: false))
        if (entry is File && entry.path.endsWith(_earlierSuffix)) entry,
    ];
  }

  /// Makes a kept spool a recording of [owner] once the pendant has no file it could
  /// be a part of ([largestFile] bytes at most). Otherwise the pendant sends that file
  /// again, and the kept part would become a second, wrongly dated recording.
  static Future<void> adoptEarlier(
      {required String owner, required String device, required BleAudioCodec codec, required int largestFile}) async {
    for (final file in await _earlier()) {
      final packets = <Uint8List>[];
      final bytes = await file.readAsBytes();
      for (var at = 0; at + 2 < bytes.length;) {
        final end = at + 2 + (bytes[at] << 8 | bytes[at + 1]);
        if (end == at + 2 || end > bytes.length) break;
        packets.add(Uint8List.sublistView(bytes, at + 2, end));
        at = end;
      }
      final size = packets.fold(0, (total, packet) => total + packet.length);
      if (largestFile >= size) continue;
      final now = (await file.lastModified()).millisecondsSinceEpoch ~/ 1000;
      final wal = Wal(
          timerStart: 0,
          codec: codec,
          seconds: 0,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          storageTotalBytes: size,
          device: device);
      final adopted = StorageSpoolFile._(await _fileFor(owner, wal), wal, owner, _fromStart, now);
      final spool = await StoragePacketSpool.open(adopted.file, bytes: size);
      try {
        for (final packet in packets) {
          spool.addPacket([0, 0, 0, 0, ...packet]);
        }
        spool.finish();
      } finally {
        await spool.close();
      }
      await adopted._writeRecord();
      await file.delete();
    }
  }

  /// Received audio belongs to the account, so it goes when the account does. A spool
  /// without an owner may be theirs and goes too.
  static Future<void> purge(Set<String> owners) async {
    if (owners.isEmpty) return;
    for (final file in await _earlier()) {
      await file.delete();
    }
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

/// The first block of a continued read is not the one the last read stopped in.
class StorageResumeMismatch implements Exception {}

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
  StoragePacketSpool._(this._writer, this._reader, this._cursor, this._capacity, this._resume);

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
      return StoragePacketSpool._(writer, reader, cursor, capacity, resume);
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
      return (spool: StoragePacketSpool._(null, reader, cursor, 0, null), savedFrames: savedFrames, frames: frames);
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
  StorageDownloadPosition? _resume;
  final _block = Uint8List(blockBytes);
  int _blockFill = 0;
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

  /// The file ended: stages a last block that is not full.
  int finish() => _blockFill == 0 ? 0 : _stageBlock();

  int _stageBlock() {
    final block = Uint8List.sublistView(_block, 0, _blockFill);
    var frames = _frames(block, 0).length;
    if (_resume case final resume?) {
      if (digestPacket(block) != resume.packetDigest) throw StorageResumeMismatch();
      frames -= resume.skipFrames;
      _resume = null;
    }
    final recordBytes = 2 + _blockFill;
    if (_stagedBytes + recordBytes > _capacity) throw StateError('Storage spool capacity exhausted');
    _stagedBytes += recordBytes;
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
