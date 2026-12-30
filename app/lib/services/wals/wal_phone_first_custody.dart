part of 'local_wal_sync.dart';

// Linked recordings an upgrade sent back to the upload path in this process.
final _upgradeReleases = Expando<bool>('upgradeReleases');

/// Phone-first custody (SCA-6157 C): recordings the server answered `kept_on_device` for. It
/// keeps nothing, so the phone is their only custodian until the on-device runner transcribes them
/// or the user sends them to the cloud with this month's minutes (INV-CAP-1: never discarded).
extension WalPhoneFirstCustody on LocalWalSyncImpl {
  /// Phone-first (SCA-6157 C): the server answered `kept_on_device` for [wals]. They leave every
  /// cloud drain ([Wal.onDeviceOnly]) and wait for the on-device runner, which transcribes them
  /// and uploads only the transcript. [releaseKeptAudioForUpload] sends them to the
  /// cloud again, except linked ones, which only an upgrade sends ([releaseLinkedAudioForUpgrade]).
  Future<void> keepOnPhoneForAllowance(List<Wal> wals, int generation) async {
    if (!_isCurrent(generation)) return;
    for (final wal in wals) {
      await PhoneReturn.kept(wal.filePath, _now());
    }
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

  /// The user chose "Use this month's minutes": phone-kept recordings the runner is not transcribing
  /// now return to the ordinary cloud upload path. All of them: the server charges only the speech it
  /// finds, so recorded length cannot say here what the minutes cover. Returns how many moved.
  Future<int> releaseKeptAudioForUpload() => _giveBackToCloud(keptForAllowanceWals, PhoneReturnReason.reader);

  /// The phone was to transcribe these and cannot ([phoneCannot]), or has not within
  /// [PhoneReturn.patience]: each goes to the cloud once, for this month's minutes. Not while those
  /// are known to be gone, and not while the reader keeps audio off the cloud. [only]: the ones the
  /// phone just failed on. Nobody tapped anything here, so the upload has to be started too.
  Future<int> giveBackUntranscribed({required bool phoneCannot, List<Wal>? only}) async {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null || _cloudUploadNeedsHold(prefs) || PhoneFirst.knownOutOfMinutes(_now())) return 0;
    final now = _now();
    final released = await _giveBackToCloud(
      keptForAllowanceWals
          .where((wal) => only == null || only.contains(wal))
          // The phone has its text, and the server may have it too: only sending it failed.
          .where((wal) => wal.onDeviceTranscript == null)
          .where((wal) => PhoneReturn.isDue(wal.filePath, now, phoneCannot: phoneCannot)),
      only != null
          ? PhoneReturnReason.failed
          : phoneCannot
              ? PhoneReturnReason.cannot
              : PhoneReturnReason.late,
    );
    if (released > 0) unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.phoneBacklogReady));
    return released;
  }

  Future<int> _giveBackToCloud(Iterable<Wal> kept, PhoneReturnReason reason) async {
    final generation = _sessionGeneration;
    final rows = kept.where((wal) => !_claimedForOnDevice(wal)).toList();
    if (rows.isEmpty) return 0;
    final undo = await PhoneReturn.giveBack(rows.map((wal) => wal.filePath).nonNulls, reason);
    var released = 0;
    try {
      released = await _releasePhoneRows(rows, generation);
    } finally {
      if (released == 0) await undo();
    }
    return released;
  }

  /// A paid plan can take the linked recordings the free allowance kept here (David 2026-12-01: an
  /// upgrade releases them, a new month does not). The runner still transcribes the unlinked ones.
  /// With [maxSeconds], newest first, those whose recorded length still fits. Each goes once per
  /// process, so a server that keeps one again is not asked on every plan read.
  /// [includeUnlinked]: this phone can no longer transcribe anything (an OS update can do that), so
  /// the plan takes the rest of what it kept too.
  Future<int> releaseLinkedAudioForUpgrade({int? maxSeconds, bool includeUnlinked = false}) async {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null || _cloudUploadNeedsHold(prefs)) return 0;
    var rows = _wals
        .where((wal) =>
            (wal.isLinkedAudioKept || includeUnlinked && isPhoneKeptWaiting(wal)) && _upgradeReleases[wal] != true)
        .toList()
      ..sort((a, b) => b.timerStart.compareTo(a.timerStart));
    if (maxSeconds != null) {
      var left = maxSeconds;
      rows = rows.where((wal) {
        if (wal.seconds > left) return false;
        left -= max(0, wal.seconds);
        return true;
      }).toList();
    }
    final released = await _releasePhoneRows(rows, _sessionGeneration);
    if (released > 0) {
      for (final wal in rows) {
        _upgradeReleases[wal] = true;
      }
    }
    return released;
  }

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

  /// Reclaims uploaded WALs parked behind the monthly allowance ([Wal.allowanceHeldByServer]) for
  /// local on-device transcription when the owner chooses local processing.
  ///
  /// Preserves local bytes on disk and saves each WAL's server `jobId` in
  /// [Wal.reclaimedServerJobId] without cancelling the server job yet: server copies stay intact
  /// until every sibling WAL of that `jobId` commits a confirmed local transcript. Only rows whose
  /// recorded owner is the signed-in account are taken: others, unowned ones included, and
  /// linked live safety copies (`conversationId`, `keptForTranscriptRecovery`, `recordWaitCopy`) are
  /// left as they are. Idempotent on repeat calls.
  Future<int> reclaimAllowanceHeldForOnDevice({int? generation}) async {
    final gen = generation ?? _sessionGeneration;
    if (!_isCurrent(gen)) return 0;
    // The remembered uid outlives its session. Until sign-in is settled the rows stay held for the next pass.
    final owner = AuthService.instance.cachedAccountSession?.ownerUid;
    if (owner == null) return 0;
    final eligible = <Wal>[];
    for (final wal in _wals) {
      if (wal.storage != WalStorage.disk) continue;
      if (wal.status != WalStatus.uploaded) continue;
      if (!wal.allowanceHeldByServer || wal.serverHeld || wal.isSyncing) continue;
      if (wal.onDeviceConversation != null) continue;
      if (wal.conversationId != null || wal.keptForTranscriptRecovery || wal.recordWaitCopy) continue;
      if (wal.ownerUid != owner) continue;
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
