// End checkpoint: an End is a barrier in the audio, not a moment in time. The phone marks the
// last pendant packet that belongs to the ended conversation, and the server finalizes only once
// the audio up to that packet is transcribed (backend/docs/listen_pusher_pipeline/changes/
// 2026-11-30-end-checkpoint.md). This file holds the barrier itself; CaptureController routes
// frames through it and tells the server which lane carried the audio.
import 'dart:async';

import 'package:uuid/uuid.dart';

/// How the closing packet was chosen; logged on both sides so a run shows which path each End took.
enum EndBarrier {
  /// The pendant named its last packet before the tap (12-byte double-tap notify).
  pendantMarker('pendant_marker'),

  /// The last packet received when the End arrived, plus [EndCheckpoint.fallbackPackets].
  estimate('estimate'),

  /// No pendant audio: the End closes at once.
  immediate('immediate');

  const EndBarrier(this.wire);
  final String wire;
}

/// How the ended conversation's last audio reaches the server.
enum EndLane {
  /// Streamed on the live transcription socket; an `end_checkpoint` frame follows it.
  live('live'),

  /// Held in a batch file on the phone; the file is sealed at the barrier and uploaded at once.
  batch('batch'),

  /// Audio may arrive later. Finalize now and retain the End cut for repair.
  pending('pending'),

  /// No audio was pending.
  none('none');

  const EndLane(this.wire);
  final String wire;
}

/// One End: its id, its instant and the pendant packet that closes it.
class EndCheckpoint {
  EndCheckpoint({required this.endedAt, this.targetPacket, this.barrier = EndBarrier.immediate, String? endId})
      : endId = endId ?? const Uuid().v4();

  /// Picks the closing packet for an End: the pendant's marker, else an estimate, else none.
  factory EndCheckpoint.at(DateTime endedAt, {int? pendantMarker, int? lastReceivedPacket}) => EndCheckpoint(
        endedAt: endedAt,
        targetPacket: target(pendantMarker: pendantMarker, lastReceivedPacket: lastReceivedPacket),
        barrier: pendantMarker != null
            ? EndBarrier.pendantMarker
            : lastReceivedPacket != null
                ? EndBarrier.estimate
                : EndBarrier.immediate,
      );

  final EndBarrier barrier;

  /// How long the phone waits for the closing packet before ending at whatever it has.
  static const barrierTimeout = Duration(milliseconds: 1500);

  /// Without a pendant marker, the End closes this many packets (20 ms each) after the last one
  /// received when the tap arrived: the pendant's own send lag at rest.
  static const fallbackPackets = 15;

  final String endId;
  final DateTime endedAt;

  /// The 16-bit transport index of the last packet of the ended conversation; null when no pendant
  /// audio is involved (the barrier then resolves at once).
  final int? targetPacket;

  final Completer<EndLane> _reached = Completer<EndLane>();
  EndLane? _lane;

  /// Completes with the lane that carried the closing packet.
  Future<EndLane> get reached => _reached.future;
  bool get isReached => _reached.isCompleted;

  /// The lane, once [reached] has completed.
  EndLane? get lane => _lane;

  /// True once [packetIndex] is at or past the closing packet (16-bit wrap aware).
  bool closedBy(int packetIndex) => targetPacket == null || packetAtOrAfter(packetIndex, targetPacket!);

  void complete(EndLane lane) {
    if (_reached.isCompleted) return;
    _lane = lane;
    _reached.complete(lane);
  }

  /// The text frame sent on the live socket right after the closing packet.
  Map<String, Object?> socketFrame({String? captureRoot, int? sourceFrame}) => {
        'type': 'end_checkpoint',
        'version': 1,
        'end_id': endId,
        'barrier': barrier.wire,
        'ended_at': endedAt.millisecondsSinceEpoch / 1000.0,
        'capture_root': captureRoot,
        'source_frame': sourceFrame,
      };

  /// The closing packet for an End: the pendant's own marker when it sent one, else the last
  /// packet received plus [fallbackPackets]. Null without pendant audio.
  static int? target({int? pendantMarker, int? lastReceivedPacket}) {
    if (pendantMarker != null) return pendantMarker;
    if (lastReceivedPacket == null) return null;
    return (lastReceivedPacket + fallbackPackets) & 0xFFFF;
  }

  /// `a` is the same packet as `b` or one after it, within half the 16-bit range.
  static bool packetAtOrAfter(int a, int b) => ((a - b) & 0xFFFF) < 0x8000;

  /// The end marker in a 12-byte double-tap notify (bytes 8-11, uint32 little-endian:
  /// `0x00010000 | packet index`). Null for an 8-byte payload (older firmware) or a zero marker.
  static int? markerFromButtonPayload(List<int> payload) {
    if (payload.length < 12) return null;
    final value = payload[8] | (payload[9] << 8) | (payload[10] << 16) | (payload[11] << 24);
    if (value & 0x00010000 == 0) return null;
    return value & 0xFFFF;
  }
}

/// Batch files sealed at an End, by file path, so the upload names the End it closes. In memory
/// only: after a restart the server's bounded wait and the late-tail re-summary cover the file.
abstract final class EndCheckpointUploads {
  static final Map<String, String> _endIdByFile = {};

  static bool tag(String filePath, String endId) {
    if (filePath.isEmpty || _endIdByFile.containsKey(filePath)) return false;
    _endIdByFile[filePath] = endId;
    // A long-running session seals many files; keep only recent tags.
    if (_endIdByFile.length > 64) _endIdByFile.remove(_endIdByFile.keys.first);
    return true;
  }

  static bool get hasTaggedFiles => _endIdByFile.isNotEmpty;

  /// The End an upload of [path] closes, if it was sealed for one.
  static String? endIdForPath(String? path) {
    if (path == null || path.isEmpty || _endIdByFile.isEmpty) return null;
    final exact = _endIdByFile[path];
    if (exact != null) return exact;
    for (final entry in _endIdByFile.entries) {
      final key = entry.key;
      final offset = path.length - key.length;
      if (offset > 0 && path.codeUnitAt(offset - 1) == 0x2F && path.startsWith(key, offset)) {
        return entry.value;
      }
    }
    return null;
  }

  /// The End an upload of [paths] closes, if one of them was sealed for it.
  static String? endIdFor(Iterable<String> paths) {
    if (_endIdByFile.isEmpty) return null;
    for (final path in paths) {
      final found = endIdForPath(path);
      if (found != null) return found;
    }
    return null;
  }

  static void forget(String filePath) => _endIdByFile.remove(filePath);

  static void clearForTesting() => _endIdByFile.clear();
}
