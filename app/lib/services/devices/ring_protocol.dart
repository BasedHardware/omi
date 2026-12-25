import 'dart:typed_data';

import 'package:omi/services/devices/connectors/device_connection.dart';

enum DeviceStorageProtocol { legacySdcard, multiFile, ringBuffer }

/// Pure-data helpers for the ring-buffer storage protocol (firmware 3.0.20+,
/// omi PR #7216). Kept free of BLE/connection state so they can be unit-tested.
///
/// Wire shapes (all multi-byte fields BE on the wire unless noted otherwise;
/// only the 16-byte status read uses LE because that's what the firmware
/// emits on the read characteristic).
///
///   Status read (storage_read_control char, 16 bytes, u32 LE x4):
///     [used_bytes][unread_packets][free_bytes][rtc_valid]
///
///   Notifications on the control char (one opcode byte + payload):
///     0x01 ACK         [0x01][status]
///     0x02 INFO        [0x02][read:u64][write:u64][cap:u32][dropped:u64][pkt_size:u16]
///     0x03 DATA        [0x03][raw_bytes...]   <-- not aligned to record boundaries
///     0x04 DONE        [0x04][status][next_seq:u64]
///     0x05 READ_BEGIN  [0x05][transfer_start_seq:u64][packet_count:u32]
///
///   Each ring record (packet_size = 444 bytes):
///     [timestamp:4 BE][audio_payload:440]
///   The 440-byte payload is packed [size:1][frame:size]... with zero padding.
class RingProtocol {
  static const int recordSize = 444;
  static const int timestampBytes = 4;
  static const int audioPayloadBytes = recordSize - timestampBytes;

  static const int notifyAck = 0x01;
  static const int notifyInfo = 0x02;
  static const int notifyData = 0x03;
  static const int notifyDone = 0x04;
  static const int notifyReadBegin = 0x05;
  static const int notifyLiveMark = 0x06;

  static const int cmdInfo = 0x10;
  static const int cmdRead = 0x11;
  static const int cmdAdvance = 0x12;
  static const int cmdClear = 0x13;
  static const int cmdCustodyEnable = 0x14;
  static const int cmdAdvanceId = 0x15;
  static const int cmdStop = 0x03;

  static const int ackOk = 0;
  static const int ackInvalidCommand = 6;
  static const int ackSeqOutOfRange = 10;
  static const int ackRingIdMismatch = 11;

  static const int capAppAckReclaim = 0x01;
  static const int capLivePersist = 0x02;
  static const int capAdvanceIdempotent = 0x04;
  static const int capRingId = 0x08;
  static const int capMaskV1 = 0x0F;
  static const int custodyContractVersion = 1;

  /// Branch and test builds report a SemVer suffix (`3.0.26+pr27714`, `3.0.20-name.22`). They speak
  /// the protocol of their base version; refusing them leaves their recordings on the pendant.
  static final _firmwarePattern = RegExp(r'^([0-9]+)\.([0-9]+)\.([0-9]+)(?:[-+][0-9A-Za-z.+-]+)?$');

  /// `3.0.20` for `3.0.20-name.22`; null for a malformed revision. Compare firmware quirks with this.
  static String? baseFirmwareVersion(String? version) {
    final match = _firmwarePattern.firstMatch(version ?? '');
    return match == null ? null : '${match[1]}.${match[2]}.${match[3]}';
  }

  /// Choose a storage protocol only after the device reports a valid revision.
  static DeviceStorageProtocol? storageProtocolForFirmware(String? version) {
    final match = _firmwarePattern.firstMatch(version ?? '');
    if (match == null) return null;
    final major = int.tryParse(match[1]!);
    final minor = int.tryParse(match[2]!);
    final patch = int.tryParse(match[3]!);
    if (major == null || minor == null || patch == null) return null;
    if (major > 3 || (major == 3 && (minor > 0 || patch >= 20))) {
      return DeviceStorageProtocol.ringBuffer;
    }
    if (major == 3 && patch >= 17) return DeviceStorageProtocol.multiFile;
    return DeviceStorageProtocol.legacySdcard;
  }

  static bool isRingBufferFirmware(String? version) =>
      storageProtocolForFirmware(version) == DeviceStorageProtocol.ringBuffer;

  /// Firmware after 3.0.26 dates audio recorded before the first time write of a
  /// boot when it is read, from the latest write. A second write then moves it.
  /// Earlier firmware never changes a date it has stored.
  static bool clockWriteMovesStoredAudio(String? version) {
    final match = _firmwarePattern.firstMatch(version ?? '');
    if (match == null || !isRingBufferFirmware(version)) return false;
    return int.parse(match[1]!) > 3 || int.parse(match[2]!) > 0 || int.parse(match[3]!) > 26;
  }

  /// Parse the 16-byte status read into a RingStatus. Returns null if the
  /// payload is too short.
  static RingStatus? parseStatus(List<int> value) {
    if (value.length < 16) return null;
    final bd = ByteData.sublistView(Uint8List.fromList(value));
    return RingStatus(
      usedBytes: bd.getUint32(0, Endian.little),
      unreadPackets: bd.getUint32(4, Endian.little),
      freeBytes: bd.getUint32(8, Endian.little),
      rtcValid: bd.getUint32(12, Endian.little),
    );
  }

  /// Parse a NOTIFY_INFO (0x02) notification into a RingInfo. Returns null if
  /// the leading opcode is wrong or the payload is truncated.
  static RingInfo? parseInfoNotification(List<int> value) {
    if (value.isEmpty || value[0] != notifyInfo || value.length < 31) return null;
    final bd = ByteData.sublistView(Uint8List.fromList(value));
    return RingInfo(
      readSeq: bd.getUint64(1, Endian.big),
      writeSeq: bd.getUint64(9, Endian.big),
      capacityPackets: bd.getUint32(17, Endian.big),
      droppedPackets: bd.getUint64(21, Endian.big),
      packetSize: bd.getUint16(29, Endian.big),
      advertisedCaps: value.length >= 32 ? bd.getUint8(31) : 0,
      contractVersion: value.length >= 33 ? bd.getUint8(32) : 0,
      ringId: value.length >= 41 ? bd.getUint64(33, Endian.big) : null,
      infoBytes: value.length,
    );
  }

  static LiveMarkNotification? parseLiveMarkNotification(List<int> value) {
    if (value.isEmpty || value[0] != notifyLiveMark || value.length < 19) return null;
    final bd = ByteData.sublistView(Uint8List.fromList(value));
    return LiveMarkNotification(
      ringId: bd.getUint64(1, Endian.big),
      ringSeq: bd.getUint64(9, Endian.big),
      liveIndex: bd.getUint16(17, Endian.big),
    );
  }

  /// Parse a NOTIFY_DONE (0x04) notification.
  /// Returns null if the leading opcode is wrong or the payload is truncated.
  static DoneNotification? parseDoneNotification(List<int> value) {
    if (value.isEmpty || value[0] != notifyDone || value.length < 10) return null;
    final bd = ByteData.sublistView(Uint8List.fromList(value));
    return DoneNotification(status: bd.getUint8(1), nextSeq: bd.getUint64(2, Endian.big));
  }

  /// Parse a NOTIFY_READ_BEGIN (0x05) notification.
  static ReadBeginNotification? parseReadBeginNotification(List<int> value) {
    if (value.isEmpty || value[0] != notifyReadBegin || value.length < 13) return null;
    final bd = ByteData.sublistView(Uint8List.fromList(value));
    return ReadBeginNotification(
      transferStartSeq: bd.getUint64(1, Endian.big),
      packetCount: bd.getUint32(9, Endian.big),
    );
  }

  /// Encode CMD_RING_READ payload: [0x11][start_seq:u64 BE](+optional [count:u32 BE]).
  /// Pass [packetCount] = null or 0 to stream everything available.
  static Uint8List encodeReadCommand(int startSeq, {int? packetCount}) {
    final hasCount = packetCount != null && packetCount > 0;
    final cmd = ByteData(hasCount ? 13 : 9);
    cmd.setUint8(0, cmdRead);
    cmd.setUint64(1, startSeq, Endian.big);
    if (hasCount) {
      cmd.setUint32(9, packetCount, Endian.big);
    }
    return cmd.buffer.asUint8List();
  }

  /// Encode CMD_RING_ADVANCE payload: [0x12][new_read_seq:u64 BE].
  static Uint8List encodeAdvanceCommand(int newReadSeq) {
    final cmd = ByteData(9);
    cmd.setUint8(0, cmdAdvance);
    cmd.setUint64(1, newReadSeq, Endian.big);
    return cmd.buffer.asUint8List();
  }

  static Uint8List encodeCustodyEnableCommand(int requestedCaps) {
    final cmd = ByteData(3);
    cmd.setUint8(0, cmdCustodyEnable);
    cmd.setUint8(1, custodyContractVersion);
    cmd.setUint8(2, requestedCaps & 0xFF);
    return cmd.buffer.asUint8List();
  }

  static Uint8List encodeAdvanceIdCommand(int ringId, int newReadSeq) {
    final cmd = ByteData(17);
    cmd.setUint8(0, cmdAdvanceId);
    cmd.setUint64(1, ringId, Endian.big);
    cmd.setUint64(9, newReadSeq, Endian.big);
    return cmd.buffer.asUint8List();
  }

  /// Bit 31 of a record timestamp marks seconds since device boot, not epoch UTC
  /// (custody firmware writes it when the RTC is unset). Legacy firmware never sets it.
  static const int recordTimestampUptimeFlag = 0x80000000;

  /// Returns true when [record] carries bit 31 (`0x80000000`) in its big-endian
  /// timestamp prefix, meaning custody firmware wrote it while the RTC was unset.
  /// Distinct from a legacy `0` sentinel timestamp (`raw == 0`).
  static bool hasUptimeFlag(List<int> record) {
    if (record.length < timestampBytes) return false;
    final raw = (record[0] << 24) | (record[1] << 16) | (record[2] << 8) | record[3];
    return (raw & recordTimestampUptimeFlag) != 0;
  }

  /// Read the 4-byte big-endian timestamp prefix of a ring record as epoch seconds,
  /// or 0 (no usable time) when the record carries the uptime flag.
  /// Caller is responsible for supplying a buffer of at least 4 bytes.
  static int readRecordTimestamp(List<int> record) {
    final raw = (record[0] << 24) | (record[1] << 16) | (record[2] << 8) | record[3];
    return raw & recordTimestampUptimeFlag != 0 ? 0 : raw;
  }

  /// Parse the 440-byte audio payload of a ring record into opus frames.
  /// Format: [size:1][frame:size]... with zero padding allowed at any point.
  /// A leading byte of 0 is a no-op padding marker; otherwise it is the
  /// length of the next frame.
  ///
  /// Boundary uses `>=` to match the firmware's overflow rule in
  /// transport.c:write_to_storage — at the boundary the firmware writes a
  /// trailing size byte without its frame (the frame goes to the next 440B
  /// block); the bytes after it are stale and must not be parsed.
  static List<List<int>> parseAudioPayload(List<int> audio) {
    final frames = <List<int>>[];
    int offset = 0;
    while (offset < audio.length - 1) {
      final size = audio[offset];
      if (size == 0) {
        offset += 1;
        continue;
      }
      if (offset + 1 + size >= audio.length) {
        break;
      }
      frames.add(audio.sublist(offset + 1, offset + 1 + size));
      offset += size + 1;
    }
    return frames;
  }
}

/// Validation of what the CV1 3.0.20/3.0.21 writer can store, used to resync a
/// legacy read after a lost or repeated DATA notification.
///
/// The encoder (firmware config.h) is Opus CELT-only, mono, 320 samples per
/// packet at 16 kHz, so every stored frame is one 20 ms frame of at most
/// [maxFrameBytes] bytes (CODEC_OUTPUT_MAX_BYTES). Its TOC byte (RFC 6716
/// section 3.1) has a CELT config (16..31) with the 20 ms size code, the mono
/// bit clear and frame-count code 0; the fielded encoder emits 0xb8.
abstract final class LegacyRingFrames {
  static const int maxFrameBytes = 160;

  /// The 3.0.21 writer refuses records without a valid RTC or earlier than
  /// this (sd_card.c process_write_data_req), so a real record never has one.
  static const int minRecordTimestamp = 1700000000;

  /// How far past the newest believable time a record timestamp may be.
  static const int futureSlackSeconds = 86400;

  static bool frameValid(int size, int toc) {
    if (size < 2 || size > maxFrameBytes) return false;
    final config = toc >> 3;
    return config >= 16 && (config & 0x3) == 3 && (toc & 0x7) == 0;
  }

  /// Number of leading [frames] that pass [frameValid].
  static int validPrefixLength(List<List<int>> frames) {
    for (var i = 0; i < frames.length; i++) {
      final frame = frames[i];
      if (frame.isEmpty || !frameValid(frame.length, frame[0])) return i;
    }
    return frames.length;
  }

  /// Whether the packed audio of the record at [start] in [bytes] walks, with
  /// the same rules as [RingProtocol.parseAudioPayload], to at least one frame
  /// and only to frames that pass [frameValid]. When [requireLeadingFrame] is
  /// true, offset 0 of the audio payload must itself start a valid frame rather
  /// than leading zero padding (the 3.0.20/3.0.21 writer always places frame 0
  /// at payload byte 0, so realignment must not anchor early on trailing zeros
  /// of a timestamp or preceding record).
  static bool audioPlausible(List<int> bytes, int start, {bool requireLeadingFrame = false}) {
    final end = start + RingProtocol.recordSize;
    var offset = start + RingProtocol.timestampBytes;
    if (requireLeadingFrame && bytes[offset] == 0) return false;
    var frames = 0;
    while (offset < end - 1) {
      final size = bytes[offset];
      if (size == 0) {
        offset += 1;
        continue;
      }
      if (offset + 1 + size >= end) break;
      if (!frameValid(size, bytes[offset + 1])) return false;
      frames++;
      offset += size + 1;
    }
    return frames > 0;
  }
}

/// One record from [LegacyRingRecordResync], with the bytes discarded since
/// the previous record (0 on an aligned stream).
class LegacyRingRecord {
  final Uint8List record;
  final int skippedBefore;

  const LegacyRingRecord(this.record, this.skippedBefore);
}

/// [RingRecordReassembler] for CV1 3.0.20/3.0.21 reads, which carry no record
/// framing: one lost or repeated DATA notification would otherwise shift every
/// later 444-byte record of the read. A window is taken as a record only when
/// its timestamp is one the firmware could have written and its packed audio
/// passes [LegacyRingFrames.audioPlausible]; otherwise the window slides one
/// byte. Clean streams yield exactly the records [RingRecordReassembler] does.
///
/// Timestamp rule. It narrows realignment and never refuses a window on the
/// stream's stride (the read's first window, or the one right after an
/// accepted record), so a pendant clock that is ahead, jumps or is unusable
/// costs no record there. While realigning, a candidate must have a usable time
/// (at least [LegacyRingFrames.minRecordTimestamp], uptime flag clear; the
/// 3.0.21 writer stores nothing else) no later than
/// [LegacyRingFrames.futureSlackSeconds] past the later of the phone clock and
/// the newest record accepted in this read. Three exceptions keep a read from
/// being refused whole: after a record with an unusable time, realignment
/// relies on the packed audio alone; a candidate with plausible packed audio
/// whose timestamp cannot anchor is confirmed immediately when the next
/// stride-aligned record ([RingProtocol.recordSize] bytes later) also has
/// plausible audio and a consistent timestamp class (recovering intact trailing
/// records even on short reads below [relaxAfterBytes]); and a realignment that
/// has skipped more than [relaxAfterBytes] drops the upper bound, then ignores
/// the timestamp after twice that. A lost or repeated notification on a read
/// with a sane clock realigns within one record, before any fallback engages.
class LegacyRingRecordResync {
  LegacyRingRecordResync({required this.phoneNowSeconds});

  final int phoneNowSeconds;
  final List<int> _buffer = [];
  static const int relaxAfterBytes = 4 * RingProtocol.recordSize;

  int _newestTimestamp = 0;
  bool _accepted = false;
  bool _lastUsable = false;
  int _skipping = 0;

  /// Bytes discarded over the whole read, and the number of separate runs.
  int skippedBytes = 0;
  int resyncs = 0;

  void append(List<int> bytes) => _buffer.addAll(bytes);

  List<LegacyRingRecord> drainRecords() {
    final out = <LegacyRingRecord>[];
    var pos = 0;
    while (_buffer.length - pos >= RingProtocol.recordSize) {
      final ts = _readTs(_buffer, pos);
      final audioOk = LegacyRingFrames.audioPlausible(_buffer, pos, requireLeadingFrame: _skipping > 0);
      if (audioOk && _timestampPlausible(ts)) {
        out.add(LegacyRingRecord(Uint8List.fromList(_buffer.sublist(pos, pos + RingProtocol.recordSize)), _skipping));
        _accepted = true;
        _lastUsable = _usable(ts);
        if (_lastUsable && ts > _newestTimestamp) _newestTimestamp = ts;
        _skipping = 0;
        pos += RingProtocol.recordSize;
        continue;
      }
      if (audioOk) {
        final nextPos = pos + RingProtocol.recordSize;
        if (_buffer.length - nextPos < RingProtocol.recordSize) {
          // Wait for the next notification so a short clock-ahead or
          // unusable-timestamp read does not skip past a real boundary.
          break;
        }
        final nextTs = _readTs(_buffer, nextPos);
        if (_stridePairConsistent(ts, nextTs) &&
            LegacyRingFrames.audioPlausible(_buffer, nextPos, requireLeadingFrame: true)) {
          out.add(LegacyRingRecord(Uint8List.fromList(_buffer.sublist(pos, nextPos)), _skipping));
          _accepted = true;
          _lastUsable = _usable(ts);
          if (_lastUsable && ts > _newestTimestamp) _newestTimestamp = ts;
          _skipping = 0;
          pos = nextPos;
          continue;
        }
      }
      if (_skipping == 0) resyncs++;
      _skipping++;
      skippedBytes++;
      pos++;
    }
    _buffer.removeRange(0, pos);
    return out;
  }

  static int _readTs(List<int> bytes, int offset) =>
      (bytes[offset] << 24) | (bytes[offset + 1] << 16) | (bytes[offset + 2] << 8) | bytes[offset + 3];

  static bool _usable(int ts) =>
      ts >= LegacyRingFrames.minRecordTimestamp && ts & RingProtocol.recordTimestampUptimeFlag == 0;

  static bool _stridePairConsistent(int ts, int nextTs) {
    final usable = _usable(ts);
    final nextUsable = _usable(nextTs);
    if (!usable && !nextUsable) return true;
    if (usable && nextUsable) {
      return nextTs >= ts && nextTs - ts <= LegacyRingFrames.futureSlackSeconds;
    }
    return false;
  }

  bool _timestampPlausible(int ts) {
    if (_skipping == 0 || (_accepted && !_lastUsable)) return true;
    if (_skipping > 2 * relaxAfterBytes) return true;
    if (!_usable(ts)) return false;
    if (_skipping > relaxAfterBytes) return true;
    final newest = phoneNowSeconds > _newestTimestamp ? phoneNowSeconds : _newestTimestamp;
    return ts <= newest + LegacyRingFrames.futureSlackSeconds;
  }

  int get pendingBytes => _buffer.length;
}

class LiveMarkNotification {
  final int ringId;
  final int ringSeq;
  final int liveIndex;

  const LiveMarkNotification({required this.ringId, required this.ringSeq, required this.liveIndex});

  @override
  String toString() => 'LiveMarkNotification(ring=$ringId, seq=$ringSeq, liveIndex=$liveIndex)';
}

/// Decoded NOTIFY_DONE payload.
class DoneNotification {
  final int status;
  final int nextSeq;

  const DoneNotification({required this.status, required this.nextSeq});

  bool get isOk => status == 0;
}

/// Decoded NOTIFY_READ_BEGIN payload.
class ReadBeginNotification {
  final int transferStartSeq;
  final int packetCount;

  const ReadBeginNotification({required this.transferStartSeq, required this.packetCount});
}

/// Reassembles unaligned NOTIFY_DATA byte chunks into 444-byte ring records.
/// Internal buffer holds bytes that don't yet form a full record. Call
/// [append] for each NOTIFY_DATA payload (with the 0x03 opcode already
/// stripped); call [drainRecords] to pull complete records.
class RingRecordReassembler {
  final List<int> _buffer = [];

  void append(List<int> bytes) {
    _buffer.addAll(bytes);
  }

  /// Pop and return all complete 444-byte records currently buffered.
  /// Leftover (incomplete) bytes remain in the buffer for the next append.
  List<Uint8List> drainRecords() {
    final out = <Uint8List>[];
    while (_buffer.length >= RingProtocol.recordSize) {
      out.add(Uint8List.fromList(_buffer.sublist(0, RingProtocol.recordSize)));
      _buffer.removeRange(0, RingProtocol.recordSize);
    }
    return out;
  }

  int get pendingBytes => _buffer.length;
}
