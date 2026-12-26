// Recovers Opus frames from WALs that a misaligned CV1 3.0.20/3.0.21 legacy
// ring read stored as non-Opus pseudo-frames (SCA-6839).
//
// The legacy parser (RingProtocol.parseAudioPayload) consumes one size byte per
// pseudo-frame, and that byte equals the stored pseudo-frame's length. So
// `[len(f)] + f` over a read's refused WALs, in read order, rebuilds every byte
// the parser consumed. Real frames inside that stream are found by a strict
// chain scan; nothing else is trusted. Offline, on the firmware-packer fixture,
// this recovers 67-73% of real frames at about 98% precision; relaxing the
// next-link rule admits truncated frames that CELT still decodes.
import 'dart:isolate';
import 'dart:math';
import 'dart:typed_data';

import 'package:opus_dart/opus_dart.dart';
import 'package:opus_flutter/opus_flutter.dart' as opus_flutter;

import 'package:omi/services/wals/wal.dart' show sdcardChunkSizeSecs;

/// The only TOC the CV1 3.0.21 encoder emits: CELT-only wideband, 20 ms, one
/// frame per packet (config 23, code 0).
const cv1LegacyOpusToc = 0xb8;

/// Samples one 20 ms frame decodes to at 16 kHz mono.
const cv1FrameSamples = 320;

/// Frames per repaired WAL: the ring path's own 60 s chunk at 50 frames/s.
const cv1RepairChunkFrames = sdcardChunkSizeSecs * 50;

/// A repaired WAL with less audio than this is not written (one second).
const cv1RepairMinFrames = 50;

/// Record timestamps below this are not ones the 3.0.21 writer produces.
const cv1MinRecordTimestamp = 1700000000;

/// Start a new repaired WAL when the record clock moves further than the audio
/// accounts for, so a gap in capture never stretches a WAL's start time.
const cv1RepairClockSlackSeconds = 10;

/// Returns the decoded sample count for [frame], or a negative value when
/// libopus rejects it.
typedef Cv1FrameDecoder = int Function(Uint8List frame);

/// True when a stored WAL frame cannot be a CV1 Opus frame. One such frame is
/// the signature of a misaligned legacy read.
bool cv1FrameIsForeign(List<int> frame) => frame.length < 2 || frame[0] != cv1LegacyOpusToc;

/// Rebuilds the bytes the legacy parser consumed, or null if any frame could
/// not have come from it (its size byte caps a pseudo-frame at 255 bytes).
Uint8List? cv1RebuildConsumedBytes(Iterable<List<List<int>>> walsInReadOrder) {
  final out = BytesBuilder(copy: false);
  for (final frames in walsInReadOrder) {
    for (final frame in frames) {
      if (frame.isEmpty || frame.length > 255) return null;
      out.addByte(frame.length);
      out.add(frame);
    }
  }
  return out.takeBytes();
}

class Cv1RecoveredFrame {
  const Cv1RecoveredFrame(this.offset, this.bytes, this.recordTime);

  /// Offset of the frame's size byte in the rebuilt stream.
  final int offset;
  final Uint8List bytes;

  /// The last confirmed record timestamp at or before this frame, or 0.
  final int recordTime;
}

class Cv1RepairScan {
  const Cv1RepairScan({required this.frames, required this.scannedBytes, required this.anchors});
  final List<Cv1RecoveredFrame> frames;
  final int scannedBytes;

  /// Confirmed record timestamps found in the stream.
  final int anchors;
}

/// Strict chain scan. A frame at offset i is accepted only when
/// - `b[i] = n >= 2` and its TOC `b[i+1]` is [cv1LegacyOpusToc];
/// - the next link exists: `b[i+1+n] >= 2` and `b[i+2+n]` is the TOC too;
/// - libopus decodes it to exactly [cv1FrameSamples].
///
/// Re-parsing after plausible record timestamps finds no frame that this scan
/// misses (every frame it would accept satisfies the same TOC and link rules),
/// so timestamps only date the output. A record's payload starts with a frame,
/// so a timestamp counts when it is followed by `[n >= 2][TOC]`; that frame may
/// itself be cut by the misparse. A nearby candidate must agree within a
/// minute, which rejects the random 4-byte values that fall in the window.
Cv1RepairScan cv1ScanRebuiltStream(Uint8List b, {required Cv1FrameDecoder decode, required int nowSeconds}) {
  final accepted = <(int, Uint8List)>[];
  final candidates = <(int, int)>[]; // (offset of the frame after it, timestamp)
  final maxTs = nowSeconds + 86400;
  for (var i = 0; i + 1 < b.length; i++) {
    final n = b[i];
    if (n < 2 || b[i + 1] != cv1LegacyOpusToc) continue;
    if (i >= 4) {
      final ts = (b[i - 4] << 24) | (b[i - 3] << 16) | (b[i - 2] << 8) | b[i - 1];
      if (ts >= cv1MinRecordTimestamp && ts <= maxTs) candidates.add((i, ts));
    }
    final next = i + 1 + n;
    if (next + 1 >= b.length || b[next] < 2 || b[next + 1] != cv1LegacyOpusToc) continue;
    final frame = Uint8List.sublistView(b, i + 1, next);
    if (decode(frame) != cv1FrameSamples) continue;
    accepted.add((i, Uint8List.fromList(frame)));
  }
  // Records are 100 ms of audio, so real neighbours agree within a minute.
  final anchors = <(int, int)>[];
  for (var k = 0; k < candidates.length; k++) {
    final ts = candidates[k].$2;
    var agrees = false;
    for (var d = 1; d <= 8 && !agrees; d++) {
      if (k + d < candidates.length) {
        final step = candidates[k + d].$2 - ts;
        agrees = step >= 0 && step <= 60;
      }
      if (!agrees && k - d >= 0) {
        final step = ts - candidates[k - d].$2;
        agrees = step >= 0 && step <= 60;
      }
    }
    if (agrees) anchors.add(candidates[k]);
  }
  var time = 0, a = 0;
  final frames = <Cv1RecoveredFrame>[];
  for (final (offset, bytes) in accepted) {
    while (a < anchors.length && anchors[a].$1 <= offset) {
      time = anchors[a++].$2;
    }
    frames.add(Cv1RecoveredFrame(offset, bytes, time));
  }
  return Cv1RepairScan(frames: frames, scannedBytes: b.length, anchors: anchors.length);
}

class Cv1RepairChunk {
  const Cv1RepairChunk(this.timerStart, this.frames);

  /// Record time of the chunk's first frame, or 0 when the stream had none.
  final int timerStart;
  final List<Uint8List> frames;
}

/// Splits recovered frames into WALs of at most [cv1RepairChunkFrames], also
/// splitting where the record clock jumps beyond the audio between anchors.
/// Frames before the first anchor take a start back-dated by their duration.
List<Cv1RepairChunk> cv1RepairChunks(List<Cv1RecoveredFrame> frames) {
  final firstTimed = frames.indexWhere((f) => f.recordTime > 0);
  final chunks = <Cv1RepairChunk>[];
  var current = <Uint8List>[];
  var start = 0;
  void close() {
    if (current.length >= cv1RepairMinFrames) chunks.add(Cv1RepairChunk(start, current));
    current = <Uint8List>[];
  }

  for (var i = 0; i < frames.length; i++) {
    final f = frames[i];
    final t = f.recordTime > 0
        ? f.recordTime
        : firstTimed < 0
            ? 0
            : max(cv1MinRecordTimestamp, frames[firstTimed].recordTime - (firstTimed - i) ~/ 50);
    if (current.isNotEmpty) {
      final expected = start + current.length ~/ 50;
      final jumped = t > 0 && start > 0 && (t > expected + cv1RepairClockSlackSeconds || t < start);
      if (current.length >= cv1RepairChunkFrames || jumped) close();
    }
    if (current.isEmpty) start = t;
    current.add(f.bytes);
  }
  close();
  return chunks;
}

/// Runs the scan off the UI isolate with its own libopus binding (as
/// wal_wav_worker does). Tests pass [decode] and run inline.
Future<Cv1RepairScan?> cv1RepairScan(List<List<List<int>>> walsInReadOrder,
    {required int nowSeconds, Cv1FrameDecoder? decode}) async {
  final rebuilt = cv1RebuildConsumedBytes(walsInReadOrder);
  if (rebuilt == null) return null;
  if (decode != null) return cv1ScanRebuiltStream(rebuilt, decode: decode, nowSeconds: nowSeconds);
  return Isolate.run(() => _scanWithLibopus(rebuilt, nowSeconds));
}

Future<Cv1RepairScan> _scanWithLibopus(Uint8List rebuilt, int nowSeconds) async {
  initOpus(await opus_flutter.load());
  final decoder = SimpleOpusDecoder(sampleRate: 16000, channels: 1);
  try {
    return cv1ScanRebuiltStream(rebuilt, nowSeconds: nowSeconds, decode: (frame) {
      try {
        return decoder.decode(input: frame).length;
      } catch (_) {
        return -1;
      }
    });
  } finally {
    decoder.destroy();
  }
}
