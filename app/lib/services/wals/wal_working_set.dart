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
// Per ledger: its cold shadow keys, and the boundary and list revisions they were built for.
final _coldShadowCache = Expando<({(int, WalTrackedList, int, int, int, int) key, Set<String> keys})>('coldShadowKeys');

extension _WalWorkingSet on LocalWalSyncImpl {
  int? get _coldBefore => WalFileManager.sqliteColdBefore;

  Iterable<Wal> get _ledgerRows sync* {
    yield* _retiredWals;
    yield* _foreignWals;
    yield* _wals;
  }

  /// Keys of ledger rows that a cold query would also return: rows started
  /// before the boundary (hydrated, or old rows that turned terminal this session).
  /// Rebuilt only when a row joins or leaves the ledger or changes; each row keeps
  /// its key ([walRowKey]), so a rebuild encodes only changed rows. Read-only.
  @hotPath
  Set<String> _coldShadowKeys(int before) {
    final key = (
      before,
      _activeWals,
      _activeWals.revision,
      _foreignWals.revision,
      _retiredWals.revision,
      _indexInventory.changes,
    );
    final cached = _coldShadowCache[this];
    if (cached != null && cached.key == key) return cached.keys;
    final keys = UnmodifiableSetView({
      for (final wal in _ledgerRows)
        if (wal.timerStart < before) walRowKey(wal),
    });
    _coldShadowCache[this] = (key: key, keys: keys);
    return keys;
  }

  /// Owners whose rows this session shows, as [_walAdmittedAtLoad] admits them.
  List<String?> get _sessionOwners {
    final current = _currentWalOwnerUid();
    return [null, 'legacy', current].where((owner) => !_deletedOwners.contains(owner)).toSet().toList();
  }

  /// No scan of cold history in the background (each upload pass ends in a
  /// retention sweep): sweeps keep to the working set, and a file whose cold
  /// references are then unknown is kept (deletes fail closed and retry later).
  /// Low-disk relief still reads, so capture keeps its room.
  bool get _coldScansAllowed => !_appBackground || _lowDiskRelief;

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
    WalColdRead read;
    // Existing-install retention unlinks cold files under its fence and commits their
    // reclaimed rows (file_path=null) only afterwards. A read overlapping a pass could
    // adopt a path that is already gone and write it back: wait the pass out, read again.
    while (true) {
      final pass = _existingRetentionInFlight;
      if (pass != null) await pass.then((_) {}, onError: (Object _) {});
      if (!_isCurrent(generation)) return const [];
      final passes = _existingRetentionPasses;
      try {
        read = await WalFileManager.readColdRows(query, exclude: _coldShadowKeys(before));
      } catch (e) {
        Logger.debug('LocalWalSync: cold history read failed: $e');
        rethrow;
      }
      if (passes == _existingRetentionPasses && _existingRetentionInFlight == null) break;
    }
    if (!_isCurrent(generation) || read.rows.isEmpty || before != _coldBefore) return const [];
    // The ledger may have changed while the query ran.
    final present = {..._coldShadowKeys(before)};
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
      evicted += bucket.evictWhere(evictable);
    }
    if (evicted > 0) {
      _coldChanged();
      Logger.debug('LocalWalSync: evicted $evicted cold rows from the working set');
      _notifyUpdated(_sessionGeneration);
    }
    return evicted;
  }

  /// Whether a cold row (one not in the ledger) names [fileName] ([walStoredFileKey]).
  /// Null when the count could not be read: callers keep the file.
  Future<bool?> _coldFileReferenced(String fileName) async {
    final before = _coldBefore;
    if (before == null) return false;
    final name = walStoredFileKey(fileName);
    if (!_coldReferenceCache.containsKey(name)) await _prefetchColdReferences({name});
    final count = _coldReferenceCache[name];
    return count == null ? null : count > 0;
  }

  /// One store read for every name a bulk delete will check. A hydrate or evict
  /// during the read changes which rows are cold, so the read is repeated; a
  /// name still missing from [_coldReferenceCache] afterwards is unknown, and
  /// callers treat it as referenced (never as zero).
  Future<void> _prefetchColdReferences(Iterable<String> fileNames) async {
    if (!_coldScansAllowed) return;
    for (var attempt = 0; attempt < 3; attempt++) {
      final before = _coldBefore;
      if (before == null) return;
      final names = {
        for (final name in fileNames.map(walStoredFileKey))
          if (!_coldReferenceCache.containsKey(name)) name,
      };
      if (names.isEmpty) return;
      final revision = _coldHistoryRevision;
      final counts = await WalFileManager.coldFileReferences(names, exclude: _coldShadowKeys(before));
      if (revision != _coldHistoryRevision || before != _coldBefore) continue;
      for (final name in names) {
        _coldReferenceCache[name] = counts[name] ?? 0;
      }
      return;
    }
  }

  static String _fileNameOf(Wal wal) {
    final path = wal.filePath;
    return (path != null && path.isNotEmpty) ? path.split('/').last : wal.getFileName();
  }

  /// Retention: every cold row a sweep could delete (confirmed phone copies).
  /// Not in the background ([_coldScansAllowed]): cold copies wait for the next
  /// foreground sweep, as existing-install retention does.
  Future<void> _hydrateRetentionCandidates({int? syncedAtMax}) async {
    if (!_coldScansAllowed) return;
    await _hydrateCold(WalColdQuery(
      statuses: const ['synced'],
      storage: WalStorage.disk.name,
      syncedOnly: true,
      syncedAtMax: syncedAtMax,
    ));
  }

  Future<ColdHistorySummary> _coldHistorySummary() async {
    final before = _coldBefore, owner = _currentWalOwnerUid(), revision = _coldHistoryRevision;
    if (before == null || !recordingsListed) return summarizeColdHistory(const []);
    final query = WalColdQuery(owners: _sessionOwners), exclude = _coldShadowKeys(before);
    final totals = _useSqliteWorker
        ? await WalHistoryReader.totals(query, exclude, _waitingAudio)
        : await WalFileManager.summarizeColdRows(query, summarizeColdHistory,
            exclude: exclude, skipFiles: _waitingAudio);
    if (owner != _currentWalOwnerUid() || revision != _coldHistoryRevision || !recordingsListed) {
      return summarizeColdHistory(const []);
    }
    return totals ?? summarizeColdHistory(const []);
  }

  Future<WalColdPage> _coldHistoryPage(WalColdCursor? after, int limit) async {
    final before = _coldBefore;
    if (before == null || limit <= 0 || !recordingsListed) return WalColdPage([], next: null);
    final worker = _useSqliteWorker;
    if (worker) limit = min(limit, walColdHistoryPageSize);
    final query = WalColdQuery(owners: _sessionOwners, after: after, limit: limit);
    final exclude = _coldShadowKeys(before);
    if (worker) {
      final owner = _currentWalOwnerUid(), revision = _coldHistoryRevision;
      final page = await WalHistoryReader.page(query, exclude);
      if (page == null || owner != _currentWalOwnerUid() || revision != _coldHistoryRevision) {
        return WalColdPage([], next: null);
      }
      return _withoutWaiting(page);
    }
    final read = await WalFileManager.readColdRows(query, exclude: exclude);
    return WalColdPage(read.rows.map((row) => row.$2).where(_walAdmittedAtLoad),
        next: read.scanned >= limit ? read.last : null);
  }
}

extension WalPlaybackHistory on LocalWalSyncImpl {
  /// The reader does not know the list of waiting files, which can also have grown while it read.
  WalColdPage _withoutWaiting(WalColdPage page) => WalColdPage(page.rows.where((wal) => !_waits(wal)), next: page.next);

  /// One keyset page per reply, including across equal start times. Only
  /// rollback returns the original unfiltered, unbounded SQL selection.
  Future<List<Wal>> coldPlaybackCandidates(String conversationId, String ownerUid,
      {required int startSeconds,
      required int endSeconds,
      required ({double start, double end}) window,
      void Function(WalColdPage)? onPage}) async {
    final before = _coldBefore, revision = _coldHistoryRevision;
    bool valid() =>
        recordingsListed &&
        before == _coldBefore &&
        revision == _coldHistoryRevision &&
        ownerUid.isNotEmpty &&
        ownerUid == _currentWalOwnerUid() &&
        !_deletedOwners.contains(ownerUid);
    if (before == null || !valid()) return const [];
    final exclude = _coldShadowKeys(before), worker = _useSqliteWorker;
    WalColdQuery query(WalColdCursor? after) => WalColdQuery(
        owners: [ownerUid],
        storage: WalStorage.disk.name,
        conversationId: conversationId,
        overlap: (start: startSeconds, end: endSeconds),
        unstampedOverlapOnly: worker,
        after: after);
    if (!worker) {
      final read = await WalFileManager.readColdRows(query(null), exclude: exclude);
      if (!valid()) return const [];
      final rows = read.rows.map((entry) => entry.$2).where((wal) => !_waits(wal));
      onPage?.call(WalColdPage(rows, next: null));
      return rows
          .where((wal) => LocalConversationAudio.isCandidate(wal, ownerUid, conversationId, window.start, window.end))
          .toList();
    }

    final matches = <Wal>[];
    WalColdCursor? after;
    do {
      final page = await WalHistoryReader.playback(query(after), exclude, window);
      if (page == null || !valid()) return const [];
      final admitted = _withoutWaiting(page);
      onPage?.call(admitted);
      matches.addAll(admitted.rows);
      after = page.next;
    } while (after != null);
    return List.unmodifiable(matches);
  }
}
