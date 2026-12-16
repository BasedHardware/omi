part of 'local_wal_sync.dart';

/// The ledger's RAM working set while wal_index.sqlite is the index (SCA-6336
/// PR 2). A load keeps every resident row plus the newest terminal rows
/// ([walWarmTerminalRows]); older terminal rows ("cold" history) stay in SQLite.
///
/// Readers that need history read it from SQLite. Paths that change or delete
/// history (retention, Manage Storage, account purge, a duplicate intake, a
/// user delete) first read the rows they act on into the ledger ([_hydrateCold]),
/// so every existing rule runs unchanged on them, and [_evictCold] later drops
/// clean terminal rows from RAM again. Deleting a hydrated row deletes its
/// stored row; evicting one never touches disk.
extension _WalWorkingSet on LocalWalSyncImpl {
  int? get _coldBefore => WalFileManager.sqliteColdBefore;

  Iterable<Wal> get _ledgerRows sync* {
    yield* _retiredWals;
    yield* _foreignWals;
    yield* _wals;
  }

  /// Keys of ledger rows that a cold query would also return: rows started
  /// before the boundary (hydrated, or old rows that turned terminal this session).
  Set<String> _coldShadowKeys(int before) => {
        for (final wal in _ledgerRows)
          if (wal.timerStart < before) walRowKey(wal),
      };

  /// Owners whose rows this session shows, as [_walAdmittedAtLoad] admits them.
  List<String?> get _sessionOwners {
    final current = _currentWalOwnerUid();
    return [null, 'legacy', current].where((owner) => !_deletedOwners.contains(owner)).toSet().toList();
  }

  void _coldChanged() {
    _coldHistoryRevision++;
    _coldReferenceCache.clear();
  }

  /// Reads the cold rows matching [query] into the ledger, each in the bucket
  /// a load would have put it in. Returns the rows read in.
  Future<List<Wal>> _hydrateCold(WalColdQuery query) async {
    final before = _coldBefore;
    if (before == null) return const [];
    final generation = _sessionGeneration;
    final WalColdRead read;
    try {
      read = await WalFileManager.readColdRows(query, exclude: _coldShadowKeys(before));
    } catch (e) {
      Logger.debug('LocalWalSync: cold history read failed: $e');
      rethrow;
    }
    if (!_isCurrent(generation) || read.rows.isEmpty || before != _coldBefore) return const [];
    // The ledger may have changed while the query ran.
    final present = _coldShadowKeys(before);
    final fresh = [
      for (final (key, wal) in read.rows)
        if (present.add(key)) wal,
    ];
    if (fresh.isEmpty) return const [];
    _indexInventory.adoptStored(fresh);
    for (final wal in fresh) {
      _reopenedWals[wal] = true;
      if (wal.storage == WalStorage.disk) _confirmedDurableWalKeys.add(_durableKey(wal));
      (_walAdmittedAtLoad(wal) ? _wals : _foreignWals).add(wal);
    }
    _coldChanged();
    return fresh;
  }

  /// Drops clean terminal rows that started before the boundary from RAM. Their
  /// stored rows are untouched; cold queries find them again.
  int _evictCold() {
    final before = _coldBefore;
    if (before == null) return 0;
    final leases = _playbackLeases;
    bool evictable(Wal wal) {
      if (wal.timerStart >= before || wal.storage == WalStorage.mem || wal.isSyncing) return false;
      if (!WalSqliteStore.terminalStatuses.contains(wal.status.name)) return false;
      if (identical(wal, _playbackCopyWal) || leases.containsKey(wal.id) || _onDeviceClaims.contains(wal)) {
        return false;
      }
      if (WalSqliteStore.residentRow(wal.toJson())) return false;
      // Source-frame ordinals never repeat for a capture root (see onFrameCaptured).
      final root = wal.captureRoot, start = wal.sourceFrameStart;
      if (root != null && start != null) {
        final epoch = wal.sourceClockEpoch ?? 0, end = start + wal.totalFrames;
        final mark = _evictedCaptureHighWater[root];
        if (mark == null || epoch > mark.epoch || (epoch == mark.epoch && end > mark.next)) {
          _evictedCaptureHighWater[root] = (epoch: epoch, next: end);
        }
      }
      return true;
    }

    var evicted = 0;
    for (final bucket in [_retiredWals, _foreignWals, _activeWals]) {
      if (bucket is WalTrackedList) evicted += bucket.evictWhere(evictable);
    }
    if (evicted > 0) {
      _coldChanged();
      Logger.debug('LocalWalSync: evicted $evicted cold rows from the working set');
      _notifyUpdated(_sessionGeneration);
    }
    return evicted;
  }

  /// True when a cold row (one not in the ledger) names [fileName], case-folded.
  Future<bool> _coldFileReferenced(String fileName) async {
    final before = _coldBefore;
    if (before == null) return false;
    final name = fileName.toLowerCase();
    final cached = _coldReferenceCache[name];
    if (cached != null) return cached > 0;
    await _prefetchColdReferences({name});
    return (_coldReferenceCache[name] ?? 0) > 0;
  }

  /// One store read for every name a bulk delete will check.
  Future<void> _prefetchColdReferences(Iterable<String> fileNames) async {
    final before = _coldBefore;
    if (before == null) return;
    final names = {
      for (final name in fileNames)
        if (!_coldReferenceCache.containsKey(name.toLowerCase())) name.toLowerCase(),
    };
    if (names.isEmpty) return;
    final revision = _coldHistoryRevision;
    final counts = await WalFileManager.coldFileReferences(names, exclude: _coldShadowKeys(before));
    if (revision != _coldHistoryRevision) return;
    for (final name in names) {
      _coldReferenceCache[name] = counts[name] ?? 0;
    }
  }

  static String _fileNameOf(Wal wal) {
    final path = wal.filePath;
    return (path != null && path.isNotEmpty) ? path.split('/').last : wal.getFileName();
  }

  /// Retention: every cold row a sweep could delete (confirmed phone copies).
  Future<void> _hydrateRetentionCandidates({int? syncedAtMax}) => _hydrateCold(WalColdQuery(
        statuses: const ['synced'],
        storage: WalStorage.disk.name,
        syncedOnly: true,
        syncedAtMax: syncedAtMax,
      ));

  Future<WalColdPage> _coldHistoryPage(WalColdCursor? after, int limit) async {
    final before = _coldBefore;
    if (before == null) return const WalColdPage([], next: null);
    final read = await WalFileManager.readColdRows(
      WalColdQuery(owners: _sessionOwners, after: after, limit: limit),
      exclude: _coldShadowKeys(before),
    );
    final rows = [
      for (final (_, wal) in read.rows)
        if (_walAdmittedAtLoad(wal)) wal,
    ];
    return WalColdPage(rows, next: read.scanned >= limit ? read.last : null);
  }
}
