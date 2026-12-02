part of 'local_wal_sync.dart';

/// Phone-first custody (SCA-6157 C): recordings the server answered `kept_on_device` for. It
/// keeps nothing, so the phone is their only custodian until the on-device runner transcribes them
/// or the user sends them to the cloud with this month's minutes (INV-CAP-1: never discarded).
extension WalPhoneFirstCustody on LocalWalSyncImpl {
  /// Phone-first (SCA-6157 C): the server answered `kept_on_device` for [wals]. They leave every
  /// cloud drain ([Wal.onDeviceOnly]) and wait for the on-device runner, which transcribes them
  /// and uploads only the transcript. Only [releaseKeptAudioForUpload] sends them to the cloud again.
  Future<void> keepOnPhoneForAllowance(List<Wal> wals, int generation) async {
    if (!_isCurrent(generation)) return;
    for (final wal in wals) {
      wal.status = WalStatus.miss;
      wal.jobId = null;
      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
      wal.allowanceHeldUntil = 0;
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

  /// The user chose "Use this month's minutes" (or upgraded): phone-kept recordings the runner is
  /// not transcribing now return to the ordinary cloud upload path. Returns how many moved.
  Future<int> releaseKeptAudioForUpload() async {
    final generation = _sessionGeneration;
    var released = 0;
    for (final wal in keptForAllowanceWals) {
      if (_onDeviceClaims.contains(wal.id)) continue;
      wal.onDeviceOnly = false;
      wal.keptForAllowance = false;
      wal.retryCount = 0;
      released++;
    }
    if (released == 0 || !_isCurrent(generation)) return 0;
    await _saveWalsToFile(generation);
    _notifyUpdated(generation);
    return released;
  }

  /// David 2026-12-01: when a fresh subscription read already says this free account has no cloud
  /// minutes left this month ([PhoneFirst.knownOutOfMinutes]), the server could only answer
  /// `kept_on_device`, so the recording is kept without uploading it. Returns whether it was kept.
  Future<bool> keepIfKnownOutOfMinutes(List<Wal> wals, int generation) async {
    if (wals.isEmpty || !PhoneFirst.knownOutOfMinutes(_now())) return false;
    for (final wal in wals) {
      wal.holdForUser = false;
    }
    await keepOnPhoneForAllowance(wals, generation);
    return true;
  }
}
