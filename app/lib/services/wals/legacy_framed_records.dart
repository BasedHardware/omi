// Reads the records CV1 3.0.20/3.0.21 left in the ring before the pendant was
// updated. See PENDANT_RING_CUSTODY.md §10.
import 'dart:typed_data';

import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';

/// Reads a record the old way only when the custody decoder refuses it and its
/// neighbours prove that the old firmware wrote it.
///
/// The old writer ends a block with the size of a frame it stores in the next
/// block, and never clears its buffer: behind that size still stand the bytes
/// of the block before. The custody writer fills the rest with zeros. So two
/// neighbours with the same bytes there come from the old writer, and as a ring
/// runs from old to new once, so does everything before them.
class LegacyFramedRecords {
  /// The last record read, the only thing remembered.
  ({int ringId, int seq, Uint8List record})? _last;

  /// Whether [_last] came from the current read. Only then may it refuse a
  /// record or call one new. A record from an earlier read can only prove the
  /// next one old: that read may have ended with shifted bytes under its
  /// sequence numbers, and the next read starts behind what it released.
  bool _trusted = false;

  int accepted = 0;
  int refused = 0;

  void beginPass() => accepted = refused = 0;

  void beginRead() => _trusted = false;

  /// The frames of [record] and whether it is proven to be an old one. Null
  /// when the records [after] it do not settle that yet and [more] can follow.
  /// Throws [FormatException] when the record must stay on the pendant.
  ({List<List<int>> frames, bool old})? decode(
      {required int ringId,
      required int seq,
      required Uint8List record,
      required List<Uint8List> after,
      required bool more}) {
    final last = _last;
    final previous = last != null && last.ringId == ringId && last.seq == seq - 1 ? last.record : null;
    final trusted = _trusted ? previous : null;
    final audio = record.sublist(RingProtocol.timestampBytes);
    final List<List<int>> frames;
    var old = false;
    try {
      frames = decodeCustodyRingAudio(audio, reservedLastByte: true);
    } on FormatException {
      final leftover = _leftover(record);
      var proven = false;
      // A copy of the record before is a repeated notification, never the old writer.
      if (leftover != null && !(trusted != null && _same(trusted, record))) {
        proven = previous != null && _sameBuffer(previous, record);
        if (!proven) {
          final oldBehind = _oldBehind(record, after);
          if (oldBehind == null && more) return null;
          proven = oldBehind == true && _intact(previous, trusted, record, leftover, after);
        }
      }
      if (!proven) {
        refused++;
        rethrow;
      }
      accepted++;
      _remember(ringId, seq, record);
      return (frames: RingProtocol.parseAudioPayload(audio), old: true);
    }
    // A block filled to the reserved byte looks the same from both writers.
    if (_exactFit(record) && !(trusted != null && _onlyNew(trusted))) {
      final oldBehind = _oldBehind(record, after);
      if (oldBehind == null && more) return null;
      old = oldBehind == true;
    }
    _remember(ringId, seq, record);
    return (frames: frames, old: old);
  }

  void _remember(int ringId, int seq, Uint8List record) {
    _last = (ringId: ringId, seq: seq, record: record);
    _trusted = true;
  }

  static const _audio = RingProtocol.timestampBytes;
  static const _reserved = RingProtocol.recordSize - 1;
  static const _lookahead = 16;

  /// Whether the old writer filled [b] right after [a], without a restart in
  /// between. Zeros prove nothing: the custody writer leaves them too. One equal
  /// byte counts behind a block that announced [b]'s first frame, otherwise it
  /// takes eight.
  static bool _sameBuffer(Uint8List a, Uint8List b) {
    final nonZero = _keptBytes(a, b);
    return nonZero != null && nonZero >= (_leftover(a) != null ? 1 : 8);
  }

  /// The non-zero bytes [b] kept from [a] behind its leftover size, or null when
  /// [b] cannot be the block after [a]. A copy of [a] is not: the old writer
  /// overwrites the frames, and a repeated notification can deliver one.
  static int? _keptBytes(Uint8List a, Uint8List b) {
    final leftover = _leftover(b);
    final announced = _leftover(a);
    if (leftover == null || (announced == null ? !_exactFit(a) : announced.size != b[_audio])) return null;
    if (_same(a, b)) return null;
    var nonZero = 0;
    for (var i = leftover.at + 1; i < _reserved; i++) {
      if (a[i] != b[i]) return null;
      if (b[i] != 0) nonZero++;
    }
    return nonZero;
  }

  /// Whether the records behind [record] prove that the old firmware was still
  /// writing there. Null when they do not say.
  static bool? _oldBehind(Uint8List record, List<Uint8List> after) {
    var a = record;
    for (final b in after.take(_lookahead)) {
      if (_sameBuffer(a, b)) return true;
      if (_onlyNew(b)) return false;
      a = b;
    }
    return after.length < _lookahead ? null : false;
  }

  /// In the old part of the ring only damage is left to rule out: the size must
  /// stand in front of what the buffer held before, the previous block or the
  /// zeros of a restart. Without the previous block it must open the next one.
  /// Only a [trusted] previous block can say the size is in the wrong place.
  static bool _intact(
      Uint8List? previous, Uint8List? trusted, Uint8List record, ({int size, int at}) leftover, List<Uint8List> after) {
    if (_zerosFrom(record, leftover.at + 1)) return true;
    if (previous != null && _keptBytes(previous, record) != null) return true;
    if (trusted != null && _leftover(trusted)?.size == record[_audio]) return false;
    return after.first[_audio] == leftover.size;
  }

  /// The size without its frame that ends an old block, or null when [record]
  /// cannot be one.
  static ({int size, int at})? _leftover(Uint8List record) {
    if (RingProtocol.readRecordTimestamp(record) < LegacyRingFrames.minRecordTimestamp) return null;
    final end = _framesEnd(record);
    if (end == null || end == _audio || end >= _reserved) return null;
    final size = record[end];
    return size >= 2 && size <= LegacyRingFrames.maxFrameBytes ? (size: size, at: end) : null;
  }

  static bool _exactFit(Uint8List record) =>
      RingProtocol.readRecordTimestamp(record) >= LegacyRingFrames.minRecordTimestamp &&
      _framesEnd(record) == _reserved;

  /// Room left behind the last frame, or a time without a valid clock.
  static bool _onlyNew(Uint8List record) {
    final end = _framesEnd(record);
    if (end == null || end == _audio || !_zerosFrom(record, end)) return false;
    return end < _reserved || record[0] & 0x80 != 0;
  }

  static bool _same(Uint8List a, Uint8List b) {
    for (var i = 0; i < RingProtocol.recordSize; i++) {
      if (a[i] != b[i]) return false;
    }
    return true;
  }

  static bool _zerosFrom(Uint8List record, int start) {
    for (var i = start; i < RingProtocol.recordSize; i++) {
      if (record[i] != 0) return false;
    }
    return true;
  }

  /// Where the encoder frames packed from byte 0 end, or null when a size that
  /// fits has no encoder frame behind it or the reserved byte was written.
  static int? _framesEnd(Uint8List record) {
    if (record[_reserved] != 0) return null;
    var at = _audio;
    while (at < _reserved && record[at] != 0 && at + 1 + record[at] <= _reserved) {
      if (!LegacyRingFrames.frameValid(record[at], record[at + 1])) return null;
      at += 1 + record[at];
    }
    return at;
  }
}
