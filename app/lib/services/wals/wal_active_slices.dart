// The ledger rows each hot path asks for, kept current one changed row at a time.
// It is a derived view only: the tracked list and the WAL fields stay the source of truth for custody.
import 'dart:collection';

import 'package:flutter/foundation.dart';

import 'mobile_batch_buffer.dart';
import 'wal.dart';
import 'wal_index_inventory.dart';

/// Times the active-WAL slices were rebuilt (one visit of every row), for tests.
@visibleForTesting
int walSliceBuildsForTesting = 0;

/// Rows classified one at a time because they joined, left or changed, for tests.
@visibleForTesting
int walSliceRowUpdatesForTesting = 0;

/// The rows of one ledger's active list that the capture, commit and upload paths ask for.
///
/// A pendant asks on every packet, and every flush or upload changes a few rows, so a rebuild per change
/// read the whole history many times a minute (10% of a locked phone's main thread on 2026-12-22). The
/// inventory reports each row that joins, leaves or changes a persisted field; only those are classified
/// again. A replaced list is the one full pass. Slices keep join order, not list order.
class WalActiveSlices {
  WalActiveSlices(WalIndexInventory inventory) {
    inventory.onRowTouched = _touched.add;
  }

  final _touched = HashSet<Wal>.identity();
  WalTrackedList? _source;

  final mem = LinkedHashSet<Wal>.identity();
  final commitDisk = LinkedHashSet<Wal>.identity();
  final transcriptReleased = LinkedHashSet<Wal>.identity();
  final autoUpload = LinkedHashSet<Wal>.identity();
  final clockRetry = LinkedHashSet<Wal>.identity();

  // Batch audio on disk the server has not acknowledged, with the bytes each row counted for.
  final _batchBytes = HashMap<Wal, int>.identity();
  int _batchByteTotal = 0;
  String? _framesDevice;
  int? _deviceFrames;

  /// Frames of [deviceId] still in memory.
  int memFrames(String deviceId) {
    final cached = _deviceFrames;
    if (cached != null && _framesDevice == deviceId) return cached;
    _framesDevice = deviceId;
    return _deviceFrames = mem.fold<int>(0, (sum, wal) => wal.device == deviceId ? sum + wal.totalFrames : sum);
  }

  ({int files, int bytes}) get unacknowledgedBatch => (files: _batchBytes.length, bytes: _batchByteTotal);

  /// Brings every slice up to date with [active]: O(rows touched since the last call).
  void sync(WalTrackedList active) {
    if (identical(active, _source) && _touched.isEmpty) return;
    _deviceFrames = null;
    if (!identical(active, _source)) {
      walSliceBuildsForTesting++;
      for (final slice in [mem, commitDisk, transcriptReleased, autoUpload, clockRetry]) {
        slice.clear();
      }
      _batchBytes.clear();
      _batchByteTotal = 0;
      active.forEach(_classify);
      _source = active;
      _touched.clear();
      return;
    }
    for (final wal in _touched) {
      walSliceRowUpdatesForTesting++;
      if (active.containsIdentity(wal)) {
        _classify(wal);
      } else {
        for (final slice in [mem, commitDisk, transcriptReleased, autoUpload, clockRetry]) {
          slice.remove(wal);
        }
        _batchByteTotal -= _batchBytes.remove(wal) ?? 0;
      }
    }
    _touched.clear();
  }

  void _classify(Wal wal) {
    final status = wal.status;
    final disk = wal.storage == WalStorage.disk;
    final uploadable = disk && !wal.holdForUser && !wal.onDeviceOnly;
    final unacknowledged = disk && (status == WalStatus.miss || status == WalStatus.uploadRejected);
    // A linked copy the monthly allowance keeps on this phone is in no upload slice. The commit judge still
    // gets it: proof that the server holds the audio stops an upgrade from sending it.
    final commit = (uploadable || disk && !wal.holdForUser && wal.isLinkedAudioKept) &&
        !wal.playbackCopy &&
        (status == WalStatus.miss || (status == WalStatus.synced && wal.syncedAt == 0));
    _place(mem, wal, wal.storage == WalStorage.mem);
    _place(commitDisk, wal, commit);
    _place(transcriptReleased, wal, uploadable && !commit && wal.releasedByTranscriptOnly);
    _place(
        autoUpload,
        wal,
        uploadable &&
            wal.canAttemptCloudUpload &&
            (status == WalStatus.uploadRejected || wal.retryCount < walMaxAutoRetries));
    _place(clockRetry, wal, uploadable && unacknowledged);
    // Unsent and refused rows both count, whatever their start time: a refusal may be retried, so
    // neither it nor a clock rollback ever frees budget.
    final bytes =
        unacknowledged && MobileBatchBuffer.isBatchAudioPath(wal.filePath ?? '') ? wal.storageTotalBytes : null;
    _batchByteTotal += (bytes ?? 0) - (_batchBytes[wal] ?? 0);
    if (bytes == null) {
      _batchBytes.remove(wal);
    } else {
      _batchBytes[wal] = bytes;
    }
  }

  static void _place(Set<Wal> slice, Wal wal, bool member) {
    if (member) {
      slice.add(wal);
    } else {
      slice.remove(wal);
    }
  }
}
