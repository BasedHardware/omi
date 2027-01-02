part of 'local_wal_sync.dart';

// Non-worker stores verify at the last yield before their generation/lease checks.
Future<FileStat?> _verifiedCopy(File file, Wal wal) async {
  final expected = wal.custodyDigest;
  bool authorized() => !wal.needsAudioProofForCleanup && expected == wal.custodyDigest;
  if (!authorized() || expected == null) return null;
  try {
    final type = await FileSystemEntity.type(file.path, followLinks: false);
    if (type == FileSystemEntityType.notFound) {
      final stamp = await file.stat();
      return stamp.type == type ? stamp : null;
    }
    if (type != FileSystemEntityType.file) return null;
    final before = await file.stat();
    final reader = await file.open();
    Digest? digest;
    try {
      final sink = sha256.startChunkedConversion(ChunkedConversionSink<Digest>.withCallback((d) => digest = d.single));
      while (true) {
        final chunk = await reader.read(65536);
        if (chunk.isEmpty) break;
        sink.add(chunk);
      }
      sink.close();
    } finally {
      await reader.close();
    }
    final after = await file.stat();
    if (!authorized() || digest.toString() != expected) return null;
    return sameWalFile(before, after) ? after : null;
  } on FileSystemException {
    return null;
  }
}

extension _WalCleanup on LocalWalSyncImpl {
  Future<bool> _deleteWal(
    Wal wal, {
    required int generation,
    bool accountPurge = false,
    bool confirmedOnly = false,
    LiveWalPurgeSnapshot? liveWalPurgeSnapshot,
  }) async {
    if (!_isCurrent(generation) || !_isTrackedWal(wal)) return false;
    final recordedFilePath = wal.filePath;
    // This name is retained only after the completed receiptless bytes were verified on disk.
    final pendingReceiptlessName = accountPurge ? _receiptlessDirectorySyncPending[wal.id] : null;
    final filePath =
        pendingReceiptlessName ?? (recordedFilePath != null && recordedFilePath.isNotEmpty ? recordedFilePath : null);
    if (filePath != null && filePath.isNotEmpty) {
      try {
        if (WalFileManager.sqliteIndexActive &&
            WalFileReservations.reserved(await WalFileManager.reservedFiles(), filePath)) {
          return false;
        }
        final fullPath = await Wal.getFilePath(filePath);
        if (fullPath == null) return false;
        if (!_isCurrent(generation) || !_isTrackedWal(wal)) return false;
        final type = await FileSystemEntity.type(fullPath, followLinks: false);
        if (!_isCurrent(generation) || !_isTrackedWal(wal)) return false;
        if (type == FileSystemEntityType.file || type == FileSystemEntityType.link) {
          // Unindexed batch recovery has its own journal/foreign-index proof. If it
          // still exists after that pass, it was not authorized for deletion.
          if (accountPurge && wal.recoveredBatchJournal && !_confirmedDurableWalKeys.contains(_durableKey(wal))) {
            return false;
          }
          final file = File(fullPath);
          if (accountPurge &&
              LiveWalReceipt.isManagedBasename(path.basename(fullPath)) &&
              !_confirmedDurableWalKeys.contains(_durableKey(wal)) &&
              pendingReceiptlessName != filePath) {
            final snapshot = liveWalPurgeSnapshot;
            if (snapshot == null ||
                !await WalFileManager.matchesPendingLiveWalPurge(
                  file,
                  wal,
                  snapshot,
                ) ||
                !_isCurrent(generation) ||
                !_isTrackedWal(wal)) {
              return false;
            }
          }
          final fileName = fullPath.split('/').last;
          // Null: the cold count is unknown. Keep the file and the row; the delete can be retried.
          bool? shared = _fileReferencedByOtherWal(wal, fileName);
          if (!shared && _coldBefore != null) {
            final cold = await _coldFileReferenced(fileName);
            // Warm rows again after the read: a row it raced into the ledger was excluded from it.
            shared = cold == null ? null : cold || _fileReferencedByOtherWal(wal, fileName);
          }
          FileStat? stamp;
          if (confirmedOnly && !wal.playbackCopy) {
            final revision = _referenceRevision;
            stamp = await _verifiedCopy(file, wal);
            if (stamp == null || revision != _referenceRevision) return false;
          }
          if (!_isCurrent(generation) || !_isTrackedWal(wal) || shared == null) return false;
          if (shared) {
            if (wal.liveFileWriteId != null && !await LiveWalReceipt.retireForSharedDeletion(file, wal)) return false;
          } else if (stamp?.type != FileSystemEntityType.notFound) {
            await withNativeBatchFileLocks([file], () async {
              await file.delete();
              if (wal.liveFileWriteId != null) await LiveWalReceipt.retireAfterFileDeletion(file, wal);
            });
            if (wal.fileBasename.startsWith('audio_omibatch')) {
              final owner = File('$fullPath.owner.json');
              if (await owner.exists()) await owner.delete();
            }
            final sidecar = File(nativeBatchGeolocationSidecarPath(fullPath));
            if (await sidecar.exists()) await sidecar.delete();
            if (!_isCurrent(generation)) return false;
          }
        } else if (type != FileSystemEntityType.notFound) {
          return false;
        }
      } catch (e) {
        Logger.debug(e.toString());
        return false;
      }
    }

    final removed = _wals.remove(wal) | _retiredWals.remove(wal) | _foreignWals.remove(wal);
    if (removed &&
        pendingReceiptlessName == filePath &&
        _receiptlessDirectorySyncPending[wal.id] == pendingReceiptlessName) {
      _receiptlessDirectorySyncPending.remove(wal.id);
    }
    if (removed && wal.holdForUser && _isCurrent(generation)) heldRevision.value++;
    return removed;
  }

  /// Playback copies are never custody, so they age out (and rows whose file is gone are dropped)
  /// under every policy, including "Always" and the legacy sweep: a policy change never strands one.
  Future<int> _prunePlaybackCopies() async {
    final generation = _sessionGeneration;
    final copies = [..._retiredWals, ..._foreignWals, ..._wals]
        .where(
          (wal) => wal.playbackCopy && !_playbackLeases.containsKey(wal.id) && !identical(wal, _playbackCopyWal),
        )
        .toList();
    if (copies.isEmpty) return 0;
    final cutoff = _now().millisecondsSinceEpoch ~/ 1000 - LocalAudioRetention.defaultDays * Duration.secondsPerDay;
    final doomed = <Wal>[];
    if (_useSqliteWorker && _playbackCopyPathOverride == null) {
      final recent = copies.where((wal) => wal.timerStart + wal.seconds > cutoff).toList();
      final present = await _probeCopies(recent, generation, existenceOnly: true);
      if (!_isCurrent(generation)) return 0;
      doomed.addAll(copies.where((wal) => !present.containsKey(wal)));
    } else {
      for (var i = 0; i < copies.length; i++) {
        if (i > 0 && i % 100 == 0) await Future<void>.delayed(Duration.zero);
        final wal = copies[i];
        if (wal.timerStart + wal.seconds <= cutoff) {
          doomed.add(wal);
          continue;
        }
        final path = await (_playbackCopyPathOverride ?? Wal.getFilePath)(
          wal.filePath,
        );
        if (!_isCurrent(generation)) return 0;
        if (path == null || !await File(path).exists()) doomed.add(wal);
      }
    }
    if (doomed.isEmpty) return 0;
    final result = await _deleteRetainedBatch(
      doomed,
      generation,
      stillDeletable: (wal) => wal.playbackCopy && !_playbackLeases.containsKey(wal.id),
    );
    return result.removed;
  }

  /// Batch the pressure and playback probes too. A failed length lookup
  /// leaves the policy's estimate intact. An unreadable cache file is not
  /// itself proof of absence.
  Future<Map<Wal, int>> _probeCopies(List<Wal> copies, int generation, {bool existenceOnly = false}) async {
    final sizes = HashMap<Wal, int>.identity();
    if (copies.isEmpty) return sizes;
    if (!existenceOnly && (!_useSqliteWorker || _walFileLengthOverride != null)) {
      for (var i = 0; i < copies.length && _isCurrent(generation); i++) {
        if (i > 0 && i % 100 == 0) await Future<void>.delayed(Duration.zero);
        final wal = copies[i];
        final length = await (_walFileLengthOverride ?? _walFileLength)(wal);
        if (length != null) sizes[wal] = length;
      }
      return sizes;
    }
    final documents = (await getApplicationDocumentsDirectory()).path;
    String? cache;
    for (var start = 0; start < copies.length && _isCurrent(generation); start += 100) {
      final batch = copies.skip(start).take(100).toList();
      final paths = <String?>[];
      for (final wal in batch) {
        final file = wal.filePath;
        if (file == null || file.isEmpty) {
          paths.add(null);
        } else if (file.startsWith('$walPlaybackCopyDirectory/')) {
          cache ??= (await getApplicationCacheDirectory()).path;
          paths.add('$cache/$walPlaybackCopyDirectory/${wal.fileBasename}');
        } else {
          paths.add('$documents/${wal.fileBasename}');
        }
      }
      final lengths = await WalFileManager.cleanupLengths(paths, existenceOnly: existenceOnly);
      for (final (i, length) in lengths.indexed) {
        if (length != null) sizes[batch[i]] = length;
      }
    }
    return sizes;
  }

  /// The ledger still owns policy, leases and receipt proofs. The worker
  /// counts names once and performs bounded unlinks at that generation. Only
  /// acknowledged removals leave the lists, together, before the usual save.
  Future<Set<Wal>> _cleanupRows(
    List<Wal> doomed,
    int generation, {
    required bool Function(Wal) eligible,
    bool purge = false,
    bool checkPending = false,
    LiveWalPurgeSnapshot? snapshot,
  }) async {
    final gone = HashSet<Wal>.identity();
    if (doomed.isEmpty || (!purge && _coldBefore != null && !_coldScansAllowed)) return gone;
    final documents = (await getApplicationDocumentsDirectory()).path;
    bool current() => _isCurrent(generation) && (purge || _accountPurges == 0);
    String? pending(Wal wal) => checkPending ? _receiptlessDirectorySyncPending[wal.id] : null;
    String name(Wal wal) => pending(wal) ?? wal.fileBasename;
    String key(Wal wal) => walStoredFileKey(name(wal));
    bool allowed(Wal wal) =>
        _isTrackedWal(wal) &&
        eligible(wal) &&
        !_liveWalWrites.contains(name(wal)) &&
        !identical(wal, _playbackCopyWal) &&
        (purge || !_onDeviceClaims.contains(wal));

    try {
      for (var attempt = 0; attempt < 4 && current(); attempt++) {
        final revision = _referenceRevision;
        final warm = <String>[], shadow = <String>[];
        for (final wal in _ledgerRows) {
          if (!gone.contains(wal)) {
            warm.add(wal.fileBasename);
            final retry = pending(wal);
            if (retry != null && !sameStoredFile(retry, wal.fileBasename)) warm.add(retry);
          }
          if (wal.filePath?.isNotEmpty == true) shadow.add(walRowKey(wal));
        }
        final plan = await WalFileManager.cleanupPlan(warm, shadow, doomed.map(key).toList());
        walReferenceCheckVisitsForTesting += plan.visits;
        if (!current()) break;
        if (revision != _referenceRevision) continue;
        for (var start = 0; start < doomed.length; start += orphanReclaimBatchSize) {
          if (start != 0) await Future<void>.delayed(Duration.zero);
          if (!current() || revision != _referenceRevision) break;
          final batch = <Wal>[];
          final keys = <String>[];
          final rows = <List<Object?>>[];
          final counts = <String, int>{};
          for (final wal in doomed.skip(start).take(orphanReclaimBatchSize)) {
            if (gone.contains(wal) || !allowed(wal)) continue;
            final filePath = pending(wal) ?? wal.filePath;
            final fileKey = key(wal);
            final refs = plan.counts[fileKey];
            if (refs == null || refs == 0) continue;
            String? fullPath;
            var authorized = true;
            if (filePath != null && filePath.isNotEmpty) {
              fullPath = '$documents/${name(wal)}';
              if (filePath.startsWith('$walPlaybackCopyDirectory/')) {
                fullPath = await (_playbackCopyPathOverride ?? Wal.getFilePath)(filePath);
                if (fullPath == null) continue;
              }
              if (checkPending && !_confirmedDurableWalKeys.contains(_durableKey(wal))) {
                if (wal.recoveredBatchJournal) {
                  authorized = false;
                } else if (LiveWalReceipt.isManagedBasename(name(wal)) && pending(wal) == null) {
                  authorized = snapshot != null &&
                      await WalFileManager.matchesPendingLiveWalPurge(File(fullPath), wal, snapshot);
                }
              }
              // A shared live receipt needs the platform directory barrier.
              // Never release its reference if the binding cannot be retired.
              if (authorized && refs > 1 && wal.liveFileWriteId != null) {
                try {
                  if (!await LiveWalReceipt.retireForSharedDeletion(File(fullPath), wal)) continue;
                } catch (_) {
                  continue;
                }
              }
            }
            batch.add(wal);
            keys.add(walRowKey(wal));
            rows.add([
              fullPath,
              fileKey,
              wal.liveFileWriteId,
              authorized,
              if (!purge && !wal.playbackCopy) ...[wal.custodyDigest, DateTime.now().microsecondsSinceEpoch]
            ]);
            counts[fileKey] = refs;
          }
          // Path resolution and receipt checks can yield to a new writer or lease.
          if (!current() || revision != _referenceRevision) break;
          if (batch.isEmpty) continue;
          if (!batch.every(allowed)) break;
          walReferenceCheckVisitsForTesting += batch.length;
          final result = await WalFileManager.cleanupBatch(plan.generation, rows, counts);
          if (result == null || !_isCurrent(generation)) break;
          plan.counts.addAll(result.remaining);
          for (final i in result.removed) {
            final wal = batch[i];
            if (!_isTrackedWal(wal) || walRowKey(wal) != keys[i] || key(wal) != rows[i][1] || !eligible(wal)) continue;
            gone.add(wal);
            if (pending(wal) != null) _receiptlessDirectorySyncPending.remove(wal.id);
          }
          for (final i in result.receipts) {
            await LiveWalReceipt.retireAfterFileDeletion(File(rows[i][0] as String), batch[i]);
          }
        }
        if (revision == _referenceRevision) break;
      }
    } catch (error) {
      // Never switch to an unfenced per-row scan after a failed count or
      // partially completed batch. The caller persists acknowledged rows.
      if (gone.isEmpty) rethrow;
      Logger.debug('WAL cleanup interrupted: $error');
    }
    if (gone.isNotEmpty && _isCurrent(generation)) {
      _wals.removeWhere(gone.contains);
      _retiredWals.removeWhere(gone.contains);
      _foreignWals.removeWhere(gone.contains);
      if (purge && gone.any((wal) => wal.holdForUser)) heldRevision.value++;
    }
    return gone;
  }
}
