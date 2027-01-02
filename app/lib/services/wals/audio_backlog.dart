// Audio custody totals shared by the phone, pendant and firmware gate.
import 'dart:math';

import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/wal.dart';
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

/// Physical range observed on the current connection. Never infer a ring identity
/// from the virtual download WAL's display timestamp.
typedef RingObservation = ({
  String device,
  int? ringId,
  int start,
  int end,
  int observedAt,
  int usedBytes,
  double secondsPerRecord,
});

bool isLegacyDownloadPiece(Wal source, Wal piece) =>
    source.fileNum != -1 &&
    piece.storage == WalStorage.disk &&
    piece.originalStorage == source.storage &&
    piece.device == source.device &&
    piece.timerStart >= source.timerStart &&
    piece.timerStart < source.timerStart + source.seconds;

/// A phone backup of a saved conversation that waits only for transcript coverage
/// ([WalProcessing.phoneBackup] with a conversation). Recovery and recording-wait copies are
/// excluded: they may still hold the only copy of speech the conversation lacks.
bool walIsSavedConversationBackup(Wal wal) =>
    wal.storage == WalStorage.disk &&
    wal.status == WalStatus.miss &&
    !wal.isRingMarker &&
    wal.conversationId != null &&
    !wal.keptForTranscriptRecovery &&
    !wal.recordWaitCopy &&
    wal.processing == WalProcessing.phoneBackup;

/// Physical copies that a storage clear removes, including unuploaded
/// phone-only holds. Deduplicating these like the transfer headline would
/// understate how much audio the user is about to delete.
typedef StorageTargets = ({int phoneSeconds, int phoneCount, int deviceSeconds, int deviceCount});

class PendingStorage {
  int _phoneSeconds = 0, _phoneCount = 0, _deviceSeconds = 0, _deviceCount = 0;
  void include(Wal wal) {
    if (wal.status != WalStatus.miss || wal.isRingMarker || wal.storage == WalStorage.mem) return;
    if (wal.storage == WalStorage.disk) {
      if (walIsSavedConversationBackup(wal)) return;
      _phoneCount++;
      _phoneSeconds += max(0, wal.seconds);
    } else {
      _deviceCount++;
      _deviceSeconds += max(0, wal.seconds);
    }
  }

  StorageTargets get totals =>
      (phoneSeconds: _phoneSeconds, phoneCount: _phoneCount, deviceSeconds: _deviceSeconds, deviceCount: _deviceCount);
}

class AudioBacklog {
  const AudioBacklog._({
    required Map<CustodyState, int> seconds,
    required Map<CustodyState, int> counts,
    required Map<String, int> deviceCounts,
    required String? ringDevice,
    required double? secondsPerRecord,
    required int listedSeconds,
    required this.unprojectedRows,
    required this.pendantRecords,
    required this.isLoading,
    required this.pendantUsedBytes,
    required this.deviceBytes,
    required this.uploadedCount,
    required this.allowanceHeldCount,
    required this.allowanceHeldSeconds,
    required this.uploadedSeconds,
    required this.copySeconds,
    required this.storage,
  })  : _seconds = seconds,
        _counts = counts,
        _deviceCounts = deviceCounts,
        _ringDevice = ringDevice,
        _secondsPerRecord = secondsPerRecord,
        _listedSeconds = listedSeconds;

  static const ringFreshSeconds = 120;

  /// Fold only active rows. The provider supplies its indexed twin lookup so
  /// settled history never needs scanning on a progress notification.
  factory AudioBacklog.fromWals(
    Iterable<Wal> rows, {
    required int now,
    bool isLoading = false,
    String? ringDevice,
    RingObservation? observation,
    int? pendantUsedBytes,
    bool Function(String)? hasSettledTwin,
    bool legacy = false,
    int nativeLossCount = 0,
  }) {
    final seconds = <CustodyState, int>{}, counts = <CustodyState, int>{};
    counts[CustodyState.lost] = nativeLossCount;
    final devices = <String, int>{};
    final pendingDevice = <Wal>[], downloaded = <Wal>[];
    final saved = <Map<String, int>>[];
    final phoneIds = <String>{};
    final physical = PendingStorage();
    ringDevice ??= observation?.device;
    final ring = observation?.device == ringDevice ? observation : null;
    var listed = 0, bytes = 0, uploaded = 0, uploadedSeconds = 0, held = 0, heldSeconds = 0, copies = 0;
    for (final w in rows) {
      physical.include(w);
      if (w.isRingMarker || w.playbackCopy) continue;
      final duration = max(0, w.seconds);
      if (w.storage == WalStorage.sdcard || w.storage == WalStorage.flashPage) {
        if (w.status == WalStatus.miss) pendingDevice.add(w);
        continue;
      }
      if (w.storage != WalStorage.disk) continue;
      if (w.status != WalStatus.corrupted && w.status != WalStatus.inProgress) {
        if (w.status == WalStatus.uploaded || w.status == WalStatus.synced) phoneIds.add(w.id);
        if (w.originalStorage != null && w.originalStorage != WalStorage.disk) downloaded.add(w);
        if (ring != null &&
            ring.ringId != null &&
            ring.device == w.device &&
            w.downloadRingId == ring.ringId &&
            w.downloadSeqStart != null &&
            w.downloadSeqEnd != null &&
            (w.filePath?.isNotEmpty ?? false)) {
          saved.add({'start_seq': w.downloadSeqStart!, 'end_seq': w.downloadSeqEnd!});
        }
      }
      if (w.status == WalStatus.synced || w.status == WalStatus.inProgress) continue;
      final custody = custodyOfWal(w);
      var state = custody.state;
      if (w.status == WalStatus.uploaded) {
        uploaded++;
        uploadedSeconds += duration;
        if (w.allowanceHeldByServer) {
          held++;
          heldSeconds += duration;
        }
      }
      if (w.serverHeld || w.allowanceHeldByServer || walIsSavedConversationBackup(w)) continue;
      if (w.status == WalStatus.miss &&
          (state == CustodyState.queued || state == CustodyState.sending || state == CustodyState.waitingServer)) {
        // A conversation link is lineage only. Keep its safety copy off the
        // headline without claiming proof or changing upload eligibility.
        if (w.recordWaitCopy || (w.conversationId?.isNotEmpty ?? false)) {
          copies += duration;
          if (!w.recordWaitCopy && state != CustodyState.waitingServer) continue;
          state = CustodyState.waitingServer;
        } else if (w.syncDisplayState == WalSyncDisplayState.failed) {
          state = CustodyState.needsUser;
        }
      }
      seconds[state] = (seconds[state] ?? 0) + duration;
      counts[state] = (counts[state] ?? 0) + 1;
    }
    for (final w in pendingDevice) {
      if (!legacy && w.storage == WalStorage.sdcard && w.fileNum == -1) {
        ringDevice ??= w.device;
        final remaining = w.storageTotalBytes - w.storageOffset;
        if (remaining > 0 && ringDevice == w.device) pendantUsedBytes ??= remaining;
        continue;
      }
      if (phoneIds.contains(w.id) || (hasSettledTwin?.call(w.id) ?? false)) continue;
      var remaining = max(0, w.seconds);
      if (w.fileNum != -1 && downloaded.isNotEmpty) {
        final pieces = downloaded.where((p) => isLegacyDownloadPiece(w, p)).toList()
          ..sort((a, b) => a.timerStart.compareTo(b.timerStart));
        var frontier = w.timerStart;
        for (final piece in pieces) {
          final end = min(piece.timerStart + piece.seconds, w.timerStart + w.seconds);
          remaining -= max(0, end - max(piece.timerStart, frontier));
          frontier = max(frontier, end);
        }
        if (remaining == 0 && w.seconds > 0) continue;
      }
      devices[w.device] = (devices[w.device] ?? 0) + 1;
      listed += remaining;
      bytes += max(0, w.storageTotalBytes - w.storageOffset);
    }
    final ranges = ring == null
        ? const <PendantRange>[]
        : pendantRangesFromCheckpoint({
            'device_id': ring.device,
            'ring_id': ring.ringId ?? 0,
            'reported_read_seq': ring.start,
            'reported_write_seq': ring.end,
            'ring_ranges': saved,
          }, now: ring.observedAt);
    return AudioBacklog.project(
      seconds: seconds,
      counts: counts,
      ranges: ranges,
      pairedDevices: {if (ringDevice != null) ringDevice},
      now: now,
      isLoading: isLoading,
      pendantUsedBytes: ring != null && now >= ring.observedAt && now - ring.observedAt < ringFreshSeconds
          ? ring.usedBytes
          : pendantUsedBytes ?? ring?.usedBytes,
      secondsPerRecord: ring?.secondsPerRecord,
      deviceCounts: devices,
      listedSeconds: listed,
      deviceBytes: bytes,
      uploadedCount: uploaded,
      allowanceHeldCount: held,
      allowanceHeldSeconds: heldSeconds,
      uploadedSeconds: uploadedSeconds,
      copySeconds: copies,
      storage: physical.totals,
    );
  }

  factory AudioBacklog.project({
    required Map<CustodyState, int> seconds,
    required Iterable<PendantRange> ranges,
    required Set<String> pairedDevices,
    required int now,
    int unprojectedRows = 0,
    int freshSeconds = ringFreshSeconds,
    bool isLoading = false,
    int? pendantUsedBytes,
    double? secondsPerRecord,
    Map<CustodyState, int> counts = const {},
    Map<String, int> deviceCounts = const {},
    int listedSeconds = 0,
    int deviceBytes = 0,
    int uploadedCount = 0,
    int allowanceHeldCount = 0,
    int allowanceHeldSeconds = 0,
    int uploadedSeconds = 0,
    int copySeconds = 0,
    StorageTargets storage = (phoneSeconds: 0, phoneCount: 0, deviceSeconds: 0, deviceCount: 0),
  }) {
    final seen = <String>{};
    var records = 0;
    for (final range in ranges) {
      if (!pairedDevices.contains(range.device)) continue;
      final age = now - range.observedAt;
      if (age < 0 || age >= freshSeconds) continue;
      seen.add(range.device);
      if (range.proof == null) records += max(0, range.seqEnd - range.seqStart);
    }
    final known = seen.length == pairedDevices.length && (pairedDevices.isNotEmpty || (pendantUsedBytes ?? 0) <= 0);
    return AudioBacklog._(
      seconds: Map.unmodifiable(seconds),
      counts: Map.unmodifiable(counts),
      deviceCounts: Map.unmodifiable(deviceCounts),
      ringDevice: pairedDevices.singleOrNull,
      secondsPerRecord: secondsPerRecord,
      listedSeconds: listedSeconds,
      unprojectedRows: unprojectedRows,
      pendantRecords: known ? records : null,
      isLoading: isLoading || unprojectedRows > 0,
      pendantUsedBytes: pendantUsedBytes,
      deviceBytes: deviceBytes,
      uploadedCount: uploadedCount,
      allowanceHeldCount: allowanceHeldCount,
      allowanceHeldSeconds: allowanceHeldSeconds,
      uploadedSeconds: uploadedSeconds,
      copySeconds: copySeconds,
      storage: storage,
    );
  }

  final Map<CustodyState, int> _seconds, _counts;
  final Map<String, int> _deviceCounts;
  final String? _ringDevice;
  final double? _secondsPerRecord;
  final int _listedSeconds;
  final int deviceBytes, uploadedCount, allowanceHeldCount, allowanceHeldSeconds, uploadedSeconds, copySeconds;
  final StorageTargets storage;
  final int unprojectedRows;
  final bool isLoading;
  final int? pendantRecords, pendantUsedBytes;

  int _of(CustodyState state) => _seconds[state] ?? 0;
  int _count(CustodyState state) => _counts[state] ?? 0;

  /// Null means loading, stale, or no codec for a non-empty ring.
  int? headlineSeconds({double? secondsPerRecord}) {
    final records = pendantRecords;
    final scale = secondsPerRecord ?? _secondsPerRecord;
    if (isLoading || records == null || (records > 0 && scale == null)) return null;
    return (records * (scale ?? 0)).round() + _listedSeconds + phoneSeconds;
  }

  int get deviceSeconds => _listedSeconds + ((pendantRecords ?? 0) * (_secondsPerRecord ?? 0)).round();
  bool get hasDeviceWork => _deviceCounts.isNotEmpty || (pendantRecords ?? pendantUsedBytes ?? 0) > 0;
  int get phoneSeconds => _of(CustodyState.queued) + _of(CustodyState.sending);
  int get phoneCount => _count(CustodyState.queued) + _count(CustodyState.sending);
  int? get totalSeconds => headlineSeconds();
  int get serverProcessingSeconds => _of(CustodyState.serverProcessing);
  int get waitingServerSeconds => _of(CustodyState.waitingServer);
  int get checkingSeconds => serverProcessingSeconds + waitingServerSeconds;
  int get checkingCount => _count(CustodyState.serverProcessing) + _count(CustodyState.waitingServer);
  int get needsUserSeconds => _of(CustodyState.needsUser);
  int get needsUserCount => _count(CustodyState.needsUser);
  int get phoneOnlySeconds => _of(CustodyState.phoneOnly);
  bool get pendantUnknown => pendantRecords == null;
  bool get hasQueued => phoneCount > 0 || hasDeviceWork || knownSeconds > 0;
  bool get hasChecking => checkingCount > 0 || checkingSeconds > 0;
  bool get hasPhoneOnly => _count(CustodyState.phoneOnly) > 0 || phoneOnlySeconds > 0;
  int get knownSeconds => deviceSeconds + phoneSeconds;
  int get lostCount => _count(CustodyState.lost);
  bool get isSynced =>
      totalSeconds == 0 &&
      pendantRecords == 0 &&
      (pendantUsedBytes ?? 0) == 0 &&
      !hasQueued &&
      !hasChecking &&
      allowanceHeldCount == 0 &&
      !hasPhoneOnly &&
      needsUserCount == 0 &&
      needsUserSeconds == 0 &&
      lostCount == 0 &&
      _of(CustodyState.lost) == 0;

  /// Only this pendant's unsaved audio blocks its firmware update. The
  /// status byte count is a fallback, never stronger than fresh range proof.
  int deviceRecordings(String device) =>
      (_deviceCounts[device] ?? 0) + (device == _ringDevice && (pendantRecords ?? pendantUsedBytes ?? 0) > 0 ? 1 : 0);
}
