// One answer to "how much audio has the server still to receive?" (SCA-9544). Pure. Stage 1 only
// counts with it; every screen and the firmware gate keep their own legacy figure until Stage 2.
import 'package:omi/services/wals/custody_state_machine.dart';

/// One stretch of a pendant's ring, `[seqStart, seqEnd)` in ring records. [proof] null is audio only
/// the pendant holds. A drained ring is one empty range, so "seen empty" and "never seen" differ.
typedef PendantRange = ({String device, int ringId, int seqStart, int seqEnd, String? proof, int observedAt});

const pendantRangeOnPhone = 'phone';

/// The ring a custody checkpoint describes: what the pendant still stores, split into ranges the
/// phone has saved and ranges it has not. Empty when the checkpoint names no ring.
List<PendantRange> pendantRangesFromCheckpoint(Map<String, dynamic> checkpoint, {required int now}) {
  final device = checkpoint['device_id'], ring = checkpoint['ring_id'];
  final write = checkpoint['reported_write_seq'], read = checkpoint['reported_read_seq'];
  if (device is! String || ring is! int || write is! int || read is! int) return const [];
  PendantRange range(int start, int end, String? proof) =>
      (device: device, ringId: ring, seqStart: start, seqEnd: end, proof: proof, observedAt: now);

  final durable = checkpoint['durable_seq'];
  final saved = <(int, int)>[
    if (durable is int) (read, durable),
    for (final key in const ['ring_ranges', 'live_ranges'])
      if (checkpoint[key] case final List<dynamic> ranges)
        for (final r in ranges)
          if (r is Map && r['start_seq'] is int && r['end_seq'] is int) (r['start_seq'] as int, r['end_seq'] as int),
  ]..sort((a, b) => a.$1.compareTo(b.$1));

  final result = <PendantRange>[];
  var at = read;
  for (final (start, end) in saved) {
    final from = start > at ? start : at, to = end < write ? end : write;
    if (to <= from) continue;
    if (from > at) result.add(range(at, from, null));
    if (result.isNotEmpty && result.last.proof != null && result.last.seqEnd == from) {
      result.add(range(result.removeLast().seqStart, to, pendantRangeOnPhone));
    } else {
      result.add(range(from, to, pendantRangeOnPhone));
    }
    at = to;
  }
  if (at < write) result.add(range(at, write, null));
  return result.isEmpty ? [range(write, write, null)] : result;
}

class AudioBacklog {
  const AudioBacklog._(this._seconds, this.unprojectedRows, this.pendantRecords);

  /// [seconds] sums recording length per state. [pairedDevices] must all have a range observed
  /// within [freshSeconds]; otherwise the pendant's share is unknown, never zero.
  factory AudioBacklog.project({
    required Map<CustodyState, int> seconds,
    required Iterable<PendantRange> ranges,
    required Set<String> pairedDevices,
    required int now,
    int unprojectedRows = 0,
    int freshSeconds = 15 * 60,
  }) {
    final seen = <String>{};
    var records = 0;
    for (final range in ranges) {
      if (!pairedDevices.contains(range.device)) continue;
      final age = now - range.observedAt;
      if (age < 0 || age > freshSeconds) continue;
      seen.add(range.device);
      if (range.proof == null) records += range.seqEnd - range.seqStart;
    }
    return AudioBacklog._(
        Map.unmodifiable(seconds), unprojectedRows, seen.length == pairedDevices.length ? records : null);
  }

  final Map<CustodyState, int> _seconds;

  /// Recordings the shadow has not read yet. While there are any, the phone's share is unknown too.
  final int unprojectedRows;

  /// Ring records only the pendant holds; null when no fresh observation says.
  final int? pendantRecords;

  int _of(CustodyState state) => _seconds[state] ?? 0;

  /// The headline: audio still to be sent, from the pendant and the phone. Null means unknown.
  /// The pendant counts records, so the caller supplies what one holds for its codec.
  int? headlineSeconds({required double secondsPerRecord}) {
    final pendant = pendantRecords;
    if (pendant == null || unprojectedRows > 0) return null;
    return (pendant * secondsPerRecord).round() + phoneSeconds;
  }

  int get phoneSeconds => _of(CustodyState.queued) + _of(CustodyState.sending);

  // Never part of the headline; each is its own line.
  int get serverProcessingSeconds => _of(CustodyState.serverProcessing);
  int get waitingServerSeconds => _of(CustodyState.waitingServer);
  int get needsUserSeconds => _of(CustodyState.needsUser);
  int get phoneOnlySeconds => _of(CustodyState.phoneOnly);
}
