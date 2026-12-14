// Reads the records CV1 3.0.20/3.0.21 left in the ring before the pendant was
// updated. See PENDANT_RING_CUSTODY.md §10.
import 'dart:typed_data';

import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';

enum _Writer { legacy, custody, unknown }

typedef _Consumed = ({int ringId, int seq, Uint8List record, _Writer writer, int? leftover});

/// Decides per record whether audio the custody decoder refuses was written by
/// the old firmware.
///
/// The old writer ends a block with the size of a frame it stores in the next
/// block, and never clears its buffer. The custody writer stores no size
/// without its frame and fills the rest with zeros. Both leave the last byte 0.
/// A size whose frame would cross the block end is therefore the old writer or
/// damage, and only the neighbouring records can tell which.
class LegacyFramedRecords {
  /// The last record consumed, kept across reads and reconnects so a read that
  /// resumes behind it can still compare against it.
  _Consumed? _previous;

  int accepted = 0;
  int refused = 0;

  void beginPass() => accepted = refused = 0;

  /// The frames of [record], or null when only the record after it can settle
  /// the question and [next] is not at hand. Throws [FormatException] when the
  /// record must stay on the pendant.
  List<List<int>>? decode(
      {required int ringId, required int seq, required Uint8List record, required Uint8List? next}) {
    final last = _previous;
    final previous = last != null && last.ringId == ringId && last.seq == seq - 1 ? last : null;
    final audio = record.sublist(RingProtocol.timestampBytes);
    try {
      final frames = decodeCustodyRingAudio(audio, reservedLastByte: true);
      // Only a block filled to the reserved byte looks the same from both writers.
      final writer = !_exactFit(record)
          ? _Writer.custody
          : _follows(previous, record)
              ? _Writer.legacy
              : _Writer.unknown;
      _previous = (ringId: ringId, seq: seq, record: record, writer: writer, leftover: null);
      return frames;
    } on FormatException {
      final leftover = _leftover(record);
      // The ring runs old to new once, so nothing behind a custody record is old.
      if (leftover == null || previous?.writer == _Writer.custody) {
        refused++;
        rethrow;
      }
      if (!_uncleared(previous, record, leftover)) {
        if (next == null) return null;
        if (!_sound(next) || !(_continues(leftover.size, next) || _onlyBlockBetweenRestarts(record, leftover, next))) {
          refused++;
          rethrow;
        }
      }
      accepted++;
      _previous = (ringId: ringId, seq: seq, record: record, writer: _Writer.legacy, leftover: leftover.size);
      return RingProtocol.parseAudioPayload(audio);
    }
  }

  /// Whether the record decoded last is known to come from the old writer.
  bool get lastWasOld => _previous?.writer == _Writer.legacy;

  static const _audio = RingProtocol.timestampBytes;
  static const _reserved = RingProtocol.recordSize - 1;
  static const _provingBytes = 8;

  /// [next] opens with the frame whose size ended this record and is itself a
  /// block the old writer could have filled.
  static bool _continues(int size, Uint8List next) =>
      next[_audio] == size && (_leftover(next) != null || _exactFit(next));

  /// [record] continues an old record without a pause: the first new record
  /// comes after the reboot into the new firmware.
  static bool _follows(_Consumed? previous, Uint8List record) {
    if (previous == null || previous.writer != _Writer.legacy) return false;
    if (previous.leftover != null && previous.leftover != record[_audio]) return false;
    final step = RingProtocol.readRecordTimestamp(record) - RingProtocol.readRecordTimestamp(previous.record);
    return step >= 0 && step <= 2;
  }

  /// The old writer never clears its buffer: behind the leftover size stand the
  /// bytes the previous old record has there. This needs no record behind it,
  /// so the last old record is read even when the ring ends with it.
  static bool _uncleared(_Consumed? previous, Uint8List record, ({int size, int at}) leftover) {
    if (previous == null || previous.writer == _Writer.custody) return false;
    final announced = previous.leftover;
    if (announced != null && announced != record[_audio]) return false;
    // A few equal bytes may be chance. They count only for a block that was
    // announced and follows at once.
    if (_reserved - leftover.at - 1 < _provingBytes && (announced == null || !_follows(previous, record))) {
      return false;
    }
    for (var i = leftover.at + 1; i < RingProtocol.recordSize; i++) {
      if (record[i] != previous.record[i]) return false;
    }
    return true;
  }

  /// A single block between two restarts has no neighbour to vouch for it. A
  /// restart clears the buffer, so only zeros stand behind the leftover size:
  /// the block holds no byte of audio beyond the frames read from it. The clock
  /// must show the restart, or a cut frame could pass for a leftover size, and
  /// an old record behind it must place it in the old part of the ring. The
  /// very last old block has none: alone after a restart, it stays refused.
  static bool _onlyBlockBetweenRestarts(Uint8List record, ({int size, int at}) leftover, Uint8List next) {
    if (_leftover(next) == null) return false;
    for (var i = leftover.at + 1; i < RingProtocol.recordSize; i++) {
      if (record[i] != 0) return false;
    }
    final step = RingProtocol.readRecordTimestamp(next) - RingProtocol.readRecordTimestamp(record);
    return step < 0 || step >= 2;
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

  static bool _exactFit(Uint8List record) => _framesEnd(record) == _reserved;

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

  /// Whether [record] is aligned: after a lost or repeated notification the
  /// records behind it are shifted and fail here.
  static bool _sound(Uint8List record) {
    if (_leftover(record) != null) return true;
    final end = _framesEnd(record);
    if (end == null) return false;
    for (var i = end; i < RingProtocol.recordSize; i++) {
      if (record[i] != 0) return false;
    }
    return RingProtocol.readRecordTimestamp(record) >= LegacyRingFrames.minRecordTimestamp || record[0] & 0x80 != 0;
  }
}
