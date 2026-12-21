// Offline Sync counts and storage totals for the SQLite reader. Keep only
// grouping state while streaming and return aggregate values to the UI.
import 'dart:math' show max;

import 'package:omi/pages/conversations/offline_recordings.dart';
import 'package:omi/pages/conversations/recording_blocks.dart' show recordingBlockGapSeconds;
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';

/// Rows the single-file Offline Sync page lists as synced or failed (its derived views' rules).
bool walListedSynced(Wal w) =>
    w.status == WalStatus.synced || (w.status == WalStatus.uploaded && w.serverHeld && !w.isSyncing);
bool walListedFailed(Wal w) =>
    w.status == WalStatus.corrupted ||
    w.status == WalStatus.outsideRecoveryWindow ||
    w.status == WalStatus.unsupportedAudio;

/// Totals of every cold row, computed off the UI isolate.
class ColdHistorySummary {
  const ColdHistorySummary({
    required this.rows,
    required this.syncedRows,
    required this.syncedGroups,
    required this.failedGroups,
    required this.amounts,
  });
  final int rows;
  final int syncedRows;
  final int syncedGroups;
  final int failedGroups;
  final StorageAmounts amounts;
}

/// Original full-list calculation for rollback and in-memory sources.
ColdHistorySummary summarizeColdHistory(List<Wal> rows) {
  final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
  final newest = List.of(rows)..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  final synced = newest.where(walListedSynced).toList();
  return ColdHistorySummary(
    rows: rows.length,
    syncedRows: synced.length,
    syncedGroups: groupOfflineRecordings(synced, nowSeconds: now).length,
    failedGroups: groupOfflineRecordings(newest.where(walListedFailed).toList(), nowSeconds: now).length,
    amounts: StorageAmounts.of(rows, nowSeconds: now),
  );
}

/// Fold SQLite's newest-first cursor in one pass. Like groupOfflineRecordings,
/// only the preceding start for each dated stream can extend a group. The
/// status is part of walRecordingKey, so synced and failed streams never mix.
ColdHistorySummary countColdHistory(Iterable<Wal> newestFirst) {
  final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
  final open = <Object, int>{};
  var rows = 0, syncedRows = 0, syncedGroups = 0, failedGroups = 0;
  final amounts = StorageAmounts.of(newestFirst.map((wal) {
    rows++;
    final synced = walListedSynced(wal);
    if (synced) syncedRows++;
    if (synced || walListedFailed(wal)) {
      final dated = deviceCaptureTimePlausible(wal.timerStart, now);
      final key = walRecordingKey(wal);
      final previous = dated ? open[key] : null;
      if (previous == null || previous - wal.timerStart - max(0, wal.seconds) > recordingBlockGapSeconds) {
        if (synced) {
          syncedGroups++;
        } else {
          failedGroups++;
        }
      }
      if (dated) open[key] = wal.timerStart;
    }
    return wal;
  }), nowSeconds: now);
  return ColdHistorySummary(
      rows: rows, syncedRows: syncedRows, syncedGroups: syncedGroups, failedGroups: failedGroups, amounts: amounts);
}
