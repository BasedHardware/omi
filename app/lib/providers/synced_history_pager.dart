// Offline Sync's older history (SCA-6336 PR 2). While wal_index.sqlite is the
// index, the phone ledger holds only its working set in RAM; terminal rows older
// than it are read here from SQLite, a page at a time, and listed below the
// resident rows exactly as they would have been. Counts and storage amounts come
// from one summary pass over the cold rows, off the UI isolate.
import 'package:flutter/foundation.dart';

import 'package:omi/pages/conversations/offline_recordings.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';

import 'package:omi/utils/logger.dart';

/// Rows the single-file Offline Sync page lists as synced or failed (its derived views' rules).
bool walListedSynced(Wal w) =>
    w.status == WalStatus.synced || (w.status == WalStatus.uploaded && w.serverHeld && !w.isSyncing);
bool walListedFailed(Wal w) =>
    w.status == WalStatus.corrupted ||
    w.status == WalStatus.outsideRecoveryWindow ||
    w.status == WalStatus.unsupportedAudio;

/// Rows the multi-file Offline Sync page lists under Synced.
bool walDisplaySynced(Wal w) => w.syncDisplayState == WalSyncDisplayState.synced;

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

/// Runs in a background isolate over every cold row of the session.
ColdHistorySummary summarizeColdHistory(List<Wal> rows, {String? ownerUid}) {
  final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
  final newest = List.of(rows)..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  final synced = newest.where(walListedSynced).toList();
  return ColdHistorySummary(
    rows: rows.length,
    syncedRows: synced.length,
    syncedGroups: groupOfflineRecordings(synced, nowSeconds: now).length,
    failedGroups: groupOfflineRecordings(newest.where(walListedFailed).toList(), nowSeconds: now).length,
    amounts: StorageAmounts.of(rows, ownerUid: ownerUid, nowSeconds: now),
  );
}

// Only the owner string crosses the worker boundary.
ColdHistorySummary Function(List<Wal>) _summaryFor(String? ownerUid) =>
    (rows) => summarizeColdHistory(rows, ownerUid: ownerUid);

class SyncedHistoryPager {
  SyncedHistoryPager(this._onChanged);

  final VoidCallback _onChanged;
  WalColdHistory? _source;
  String? _ownerUid;
  int _sourceRevision = -1;
  int _generation = 0;
  final List<Wal> _older = [];
  // [_older]'s rows by identity, so [holds] is O(1) per row.
  final Set<Wal> _olderSet = Set.identity();
  WalColdCursor? _next;
  bool _exhausted = false;
  bool _loading = false;
  ColdHistorySummary? _summary;
  int _pageFailures = 0;

  /// Consecutive page failures after which the list stops asking.
  static const maxPageFailures = 3;

  /// The last summary pass failed (counts cover loaded rows only).
  bool summaryFailed = false;

  /// Bumped whenever [older] or [summary] changes.
  int revision = 0;

  /// True while some of this session's history lives only in SQLite.
  bool get active => _source?.hasColdHistory == true;
  bool get hasMore => active && !_exhausted;
  bool get loading => _loading;

  /// Loaded pages, newest first; all older than every warm terminal row.
  List<Wal> get older => List.unmodifiable(_older);

  /// Whether this session may have cold rows: some loaded or counted, or not
  /// yet known to be none. Offline Sync lists history even when no row is warm.
  bool get hasRows => _older.isNotEmpty || (summary?.rows ?? (hasMore ? 1 : 0)) > 0;

  /// Whether [wal] is one of the loaded history rows (this object, not a copy).
  bool holds(Wal wal) => _olderSet.contains(wal);

  /// Totals over every cold row. Read lazily: the first read after a cold-set
  /// change starts one summary pass, so only a screen that shows totals pays for
  /// it, and nothing reads SQLite while the app is in the background.
  ColdHistorySummary? get summary {
    if (!active) return null;
    if (_summary == null && _summaryGeneration != _generation && !summaryFailed) _loadSummary();
    return _summary;
  }

  int _summaryGeneration = -1;

  /// Called on every provider refresh. A new source or a changed cold set
  /// (rows read in, evicted, deleted, another account) drops what was loaded.
  void observe(WalColdHistory? source, {String? ownerUid}) {
    final sourceRevision = source?.coldHistoryRevision ?? -1;
    if (identical(source, _source) && sourceRevision == _sourceRevision && ownerUid == _ownerUid) return;
    _ownerUid = ownerUid;
    _source = source;
    _sourceRevision = sourceRevision;
    _generation++;
    _older.clear();
    _olderSet.clear();
    _next = null;
    _exhausted = false;
    _loading = false;
    _summary = null;
    _pageFailures = 0;
    summaryFailed = false;
    _merged.clear();
    revision++;
  }

  Future<void> _loadSummary() async {
    final source = _source, generation = _generation;
    if (source == null) return;
    _summaryGeneration = generation;
    try {
      final summary = await source.coldHistorySummary(_summaryFor(_ownerUid));
      if (generation != _generation) return;
      _summary = summary;
      revision++;
      _onChanged();
    } catch (e) {
      // Totals only: counts fall back to the loaded rows, and the next cold-set change asks again.
      summaryFailed = true;
      _onChanged();
      Logger.debug('SyncedHistoryPager: summary failed: $e');
    }
  }

  /// Loads the next page; one at a time.
  Future<void> loadMore() async {
    final source = _source;
    if (source == null || !hasMore || _loading) return;
    final generation = _generation;
    _loading = true;
    try {
      final page = await source.coldHistoryPage(after: _next);
      if (generation != _generation) return;
      _older.addAll(page.rows);
      _olderSet.addAll(page.rows);
      _pageFailures = 0;
      _next = page.next;
      _exhausted = page.next == null;
    } catch (e) {
      // The spinner stays and the page is read again the next time the list end comes into view,
      // up to [maxPageFailures] times in a row; then the list ends where it is.
      if (generation == _generation && ++_pageFailures >= maxPageFailures) _exhausted = true;
      Logger.debug('SyncedHistoryPager: page failed: $e');
    } finally {
      if (generation == _generation) {
        _loading = false;
        _merged.clear();
        revision++;
        _onChanged();
      }
    }
  }

  final _merged = <Object, ({List<Wal> source, List<Wal> merged})>{};

  /// [newestFirst] followed by the loaded pages' rows that [keep] accepts, in
  /// one newest-first list. The same list instance while nothing changed, so
  /// identity-keyed caches downstream stay warm.
  List<Wal> merge(List<Wal> newestFirst, bool Function(Wal) keep) {
    if (!active || _older.isEmpty) return newestFirst;
    final cached = _merged[keep];
    if (cached != null && identical(cached.source, newestFirst)) return cached.merged;
    final older = _older.where(keep);
    final merged = <Wal>[];
    var i = 0;
    final rest = older.iterator;
    var hasRest = rest.moveNext();
    while (i < newestFirst.length || hasRest) {
      if (hasRest && (i >= newestFirst.length || rest.current.timerStart > newestFirst[i].timerStart)) {
        merged.add(rest.current);
        hasRest = rest.moveNext();
      } else {
        merged.add(newestFirst[i++]);
      }
    }
    _merged[keep] = (source: newestFirst, merged: merged);
    return merged;
  }

  ({int revision, int synced, int failed})? _loadedGroups;

  ({int synced, int failed}) _groupsLoaded(int nowSeconds) {
    final memo = _loadedGroups;
    if (memo != null && memo.revision == revision) return (synced: memo.synced, failed: memo.failed);
    final synced = groupOfflineRecordings(_older.where(walListedSynced).toList(), nowSeconds: nowSeconds).length;
    final failed = groupOfflineRecordings(_older.where(walListedFailed).toList(), nowSeconds: nowSeconds).length;
    _loadedGroups = (revision: revision, synced: synced, failed: failed);
    return (synced: synced, failed: failed);
  }

  /// Synced recordings not loaded yet, in the page's own units (grouped recordings).
  int unloadedSyncedGroups({required int nowSeconds}) {
    final summary = this.summary;
    if (summary == null) return 0;
    return (summary.syncedGroups - _groupsLoaded(nowSeconds).synced).clamp(0, summary.syncedGroups);
  }

  int unloadedFailedGroups({required int nowSeconds}) {
    final summary = this.summary;
    if (summary == null) return 0;
    return (summary.failedGroups - _groupsLoaded(nowSeconds).failed).clamp(0, summary.failedGroups);
  }
}
