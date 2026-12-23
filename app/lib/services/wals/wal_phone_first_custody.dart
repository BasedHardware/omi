part of 'local_wal_sync.dart';

/// Phone-first custody (SCA-6157 C): recordings the server answered `kept_on_device` for. It
/// keeps nothing, so the phone is their only custodian until the on-device runner transcribes them
/// or the user sends them to the cloud with this month's minutes (INV-CAP-1: never discarded).
extension WalPhoneFirstCustody on LocalWalSyncImpl {
  /// Phone-first (SCA-6157 C): the server answered `kept_on_device` for [wals]. They leave every
  /// cloud drain ([Wal.onDeviceOnly]) and wait for the on-device runner, which transcribes them
  /// and uploads only the transcript. [releaseKeptAudioForUpload] sends them to
  /// the cloud again; an upgrade sends the linked ones ([releaseLinkedAudioForUpgrade]).
  Future<void> keepOnPhoneForAllowance(List<Wal> wals, int generation) async {
    if (!_isCurrent(generation)) return;
    for (final wal in wals) {
      wal.status = WalStatus.miss;
      wal.jobId = null;
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
      wal.allowanceHeldUntil = 0;
      wal.allowanceHeld = false;
      wal.onDeviceOnly = true;
      // Recording-time evidence stays "not phone-only"; a null would let the legacy import
      // repair clear [Wal.onDeviceOnly] again on the next load.
      wal.capturedOnDeviceOnly ??= false;
      wal.keptForAllowance = true;
    }
    DebugLogManager.logEvent('wal_kept_on_device', {'walIds': wals.map((w) => w.id).toList()});
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
  }

  /// Recordings the server kept on this phone that are still waiting for on-device transcription.
  List<Wal> get keptForAllowanceWals => _wals.where(isPhoneKeptWaiting).toList();

  /// The user chose "Use this month's minutes": phone-kept recordings, linked ones included, return
  /// to the ordinary cloud upload path, except any the runner is transcribing now. [maxSeconds] is
  /// what the plan has left (null: no limit). Returns how many moved.
  Future<int> releaseKeptAudioForUpload({int? maxSeconds}) =>
      _releaseKept((wal) => isPhoneKeptWaiting(wal) || wal.isLinkedAudioKept, maxSeconds);

  /// A paid plan can take the linked recordings the free allowance kept here (David 2026-12-01: an
  /// upgrade releases them, a new month does not). The runner still transcribes the unlinked ones.
  /// Each goes once per process, so a server that keeps one again is not asked on every plan read.
  Future<int> releaseLinkedAudioForUpgrade({int? maxSeconds}) async {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null || _cloudUploadNeedsHold(prefs)) return 0;
    return _releaseKept((wal) => wal.isLinkedAudioKept && _keptReleases[wal] != true, maxSeconds, upgrade: true);
  }

  /// Newest first, and only what fits in [maxSeconds] beside earlier releases still on their way.
  /// A newest recording longer than everything left goes alone, and the server decides.
  Future<int> _releaseKept(bool Function(Wal) kept, int? maxSeconds, {bool upgrade = false}) async {
    final generation = _sessionGeneration;
    var rows = _wals.where((wal) => kept(wal) && !_claimedForOnDevice(wal)).toList()
      ..sort((a, b) => b.timerStart.compareTo(a.timerStart));
    if (maxSeconds != null) {
      var left = _keptReleases.keys.where(_stillSpending).fold(maxSeconds, (left, wal) => left - max(0, wal.seconds));
      if (left <= 0) return 0;
      final fits = rows.takeWhile((wal) => (left -= max(0, wal.seconds)) >= 0).toList();
      rows = fits.isEmpty ? rows.take(1).toList() : fits;
    }
    final released = await _releasePhoneRows(rows, generation);
    if (released > 0) _keptReleases.addAll({for (final wal in rows) wal: upgrade});
    return released;
  }

  bool _stillSpending(Wal wal) => switch (wal.processing) {
        WalProcessing.cloud => !_uploadGate.isRecordingWaiting(filePath: wal.filePath),
        WalProcessing.serverProcessing => true,
        _ => false,
      };

  /// David 2026-12-01: when a fresh subscription read already says this free account has no cloud
  /// minutes left this month ([PhoneFirst.knownOutOfMinutes]), the server could only answer
  /// `kept_on_device`, so the recording is kept without uploading it. Returns whether it was kept.
  /// A recording that still [WalProcessingPolicy.needsServerRecordAnswer] uploads, and the server decides.
  Future<bool> keepIfKnownOutOfMinutes(List<Wal> wals, int generation) async {
    if (wals.isEmpty || !PhoneFirst.knownOutOfMinutes(_now())) return false;
    if (wals.any((wal) => wal.needsServerRecordAnswer)) return false;
    for (final wal in wals) {
      wal.holdForUser = false;
    }
    await keepOnPhoneForAllowance(wals, generation);
    return true;
  }

  /// Reclaims uploaded WALs parked behind the monthly allowance (`allowanceHeldUntil > 0`) for
  /// local on-device transcription when the owner chooses local processing.
  ///
  /// Preserves local bytes on disk and saves each WAL's server `jobId` in
  /// [Wal.reclaimedServerJobId] without cancelling the server job yet: server copies stay intact
  /// until every sibling WAL of that `jobId` commits a confirmed local transcript. Cross-account
  /// rows (`_foreignWals`, mismatched `ownerUid`) and linked live safety copies (`conversationId`,
  /// `keptForTranscriptRecovery`, `recordWaitCopy`) are excluded. Idempotent on repeat calls.
  Future<int> reclaimAllowanceHeldForOnDevice({int? generation}) async {
    final gen = generation ?? _sessionGeneration;
    if (!_isCurrent(gen)) return 0;
    final owner = _currentWalOwnerUid();
    final eligible = <Wal>[];
    for (final wal in _wals) {
      if (wal.storage != WalStorage.disk) continue;
      if (wal.status != WalStatus.uploaded) continue;
      if (wal.allowanceHeldUntil <= 0 || wal.serverHeld || wal.isSyncing) continue;
      if (wal.onDeviceConversation != null) continue;
      if (wal.conversationId != null || wal.keptForTranscriptRecovery || wal.recordWaitCopy) continue;
      if (owner.isNotEmpty && wal.ownerUid != null && wal.ownerUid != 'legacy' && wal.ownerUid != owner) {
        continue;
      }
      eligible.add(wal);
    }
    if (eligible.isEmpty) return 0;
    for (final wal in eligible) {
      final priorJobId = wal.jobId;
      if (priorJobId != null && priorJobId.isNotEmpty) {
        wal.reclaimedServerJobId ??= priorJobId;
      }
      wal.status = WalStatus.miss;
      wal.jobId = null;
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
      wal.allowanceHeldUntil = 0;
      wal.allowanceHeld = false;
      wal.holdForUser = false;
      wal.onDeviceOnly = true;
      wal.capturedOnDeviceOnly ??= false;
      wal.keptForAllowance = true;
    }
    DebugLogManager.logEvent('wal_reclaimed_allowance_held_on_device', {'count': eligible.length});
    await _saveWalsToFile(gen);
    _notifyUpdated(gen);
    return eligible.length;
  }
}
