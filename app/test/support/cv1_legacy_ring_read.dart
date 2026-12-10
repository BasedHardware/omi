// Offline model of a CV1 3.0.20/3.0.21 legacy ring read, used to make the WALs
// that phones already hold. The parser and reassembler are frozen copies of the
// shipped ones (ring_protocol.dart at origin/main d152fbf25b3), so a later
// parser fix cannot change what these tests repair. Record bookkeeping and the
// chunk grouping follow RingStorageSync._syncRing for the legacy configuration
// (usesLegacyFraming=true, ringId=null, rtcValid=true, chunkFrames=3000).
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/ring_storage_sync.dart' show ringRecordClockBoundary, ringRecordGapBreakSeconds;
import 'package:omi/services/wals/wal.dart' show sdcardChunkSizeSecs;

const legacyRecordSize = 444;
const legacyTimestampBytes = 4;

/// Shipped RingProtocol.parseAudioPayload: no resync, one size byte per frame.
List<List<int>> legacyParseAudioPayload(List<int> audio) {
  final frames = <List<int>>[];
  var offset = 0;
  while (offset < audio.length - 1) {
    final size = audio[offset];
    if (size == 0) {
      offset += 1;
      continue;
    }
    if (offset + 1 + size >= audio.length) break;
    frames.add(audio.sublist(offset + 1, offset + 1 + size));
    offset += size + 1;
  }
  return frames;
}

int legacyRecordTimestamp(List<int> r) => (r[0] << 24) | (r[1] << 16) | (r[2] << 8) | r[3];

/// Firmware storage.c (3.0.21): 36-record sd_ring_read batches, each sent as
/// `bleChunk`-byte NOTIFY_DATA payloads.
List<Uint8List> legacyNotifications(Uint8List records, int bleChunk) {
  const batch = 36 * legacyRecordSize;
  final out = <Uint8List>[];
  for (var b = 0; b < records.length; b += batch) {
    final end = math.min(b + batch, records.length);
    for (var o = b; o < end; o += bleChunk) {
      out.add(Uint8List.sublistView(records, o, math.min(o + bleChunk, end)));
    }
  }
  return out;
}

/// The WALs one legacy read persists, in persist order.
List<List<List<int>>> legacyRead(List<Uint8List> notes, {required int phoneNow}) {
  final files = <List<List<int>>>[];
  final buffer = <int>[];
  final bytesData = <List<int>>[];
  final recordFrameCounts = <int>[];
  final recordBreaks = <bool>[];
  int? lastRecordTs, lastRawRecordTs;
  String? currentRun;
  const chunkFrames = sdcardChunkSizeSecs * 50;
  var seq = 0;

  void flush({required bool finalFlush}) {
    while (recordFrameCounts.isNotEmpty) {
      var framesToTake = 0, recordsToTake = 0;
      for (var i = 0; i < recordFrameCounts.length; i++) {
        if (framesToTake >= chunkFrames && recordsToTake > 0) break;
        if (recordsToTake > 0 && recordBreaks[i]) break;
        framesToTake += recordFrameCounts[i];
        recordsToTake++;
      }
      final endsAtBreak = recordsToTake < recordBreaks.length && recordBreaks[recordsToTake];
      if (!finalFlush && framesToTake < chunkFrames && !endsAtBreak) break;
      final chunk = bytesData.sublist(0, framesToTake);
      if (chunk.isEmpty) throw StateError('Empty ring records require indexed markers');
      files.add(chunk);
      recordFrameCounts.removeRange(0, recordsToTake);
      recordBreaks.removeRange(0, recordsToTake);
      bytesData.removeRange(0, framesToTake);
    }
  }

  try {
    _consume(notes, buffer, (frames, rawTs) {
      final ts = useDeviceCaptureTime(rawTs, phoneNow) ? rawTs : 0;
      final boundary =
          ringRecordClockBoundary(previousTs: lastRecordTs, ts: ts, rtcValid: true, currentRun: currentRun);
      final rawStep = lastRawRecordTs == null ? null : rawTs - lastRawRecordTs!;
      final untrustedBreak = ts == 0 &&
          ((lastRecordTs != null && lastRecordTs! > 0) ||
              (rawTs > 0 &&
                  lastRawRecordTs != null &&
                  lastRawRecordTs! > 0 &&
                  (rawStep! < 0 || rawStep > ringRecordGapBreakSeconds)));
      currentRun = untrustedBreak ? 'run$seq' : boundary.run;
      lastRecordTs = ts;
      lastRawRecordTs = rawTs;
      seq++;
      recordFrameCounts.add(frames.length);
      recordBreaks.add(boundary.breaks || untrustedBreak);
      bytesData.addAll(frames);
    }, () {
      if (bytesData.length >= chunkFrames) flush(finalFlush: false);
    });
  } on StateError {
    // The shipped app stops the read; whatever is buffered is still flushed.
  }
  try {
    flush(finalFlush: true);
  } on StateError {
    // Same abort on the final flush.
  }
  return files;
}

void _consume(List<Uint8List> notes, List<int> buffer, void Function(List<List<int>>, int) onRecord,
    void Function() afterNotification) {
  for (final payload in notes) {
    buffer.addAll(payload);
    while (buffer.length >= legacyRecordSize) {
      final record = buffer.sublist(0, legacyRecordSize);
      buffer.removeRange(0, legacyRecordSize);
      onRecord(legacyParseAudioPayload(record.sublist(legacyTimestampBytes)), legacyRecordTimestamp(record));
    }
    afterNotification();
  }
}
