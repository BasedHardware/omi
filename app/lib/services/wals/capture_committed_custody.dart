part of 'local_wal_sync.dart';

extension CaptureCommittedCustody on LocalWalSyncImpl {
  /// The socket supplies its opening owner and session. Never attribute a late
  /// receipt to whichever account happens to be active when the queue drains.
  Future<void> recordCustodyReceipt(MessageEvent event, {required String owner, String? recordingSessionId}) {
    final generation = _sessionGeneration;
    bool current() => _isCurrent(generation) && owner == _currentWalOwnerUid();
    return _enqueueBuffer(() async {
      if (owner.isEmpty || owner == 'legacy' || !current()) return;
      final intervals = await captureCommits.record(owner, event, recordingSessionId: recordingSessionId);
      if (!current() || intervals.isEmpty) return;
      await _persistCaptureCommits(generation, affected: (wal) {
        final start = wal.sourceFrameStart!;
        return intervals.any((range) =>
            range.root == wal.captureRoot &&
            range.epoch == wal.sourceClockEpoch &&
            start < range.end &&
            range.start < start + wal.totalFrames);
      });
    });
  }

  /// The buffer queue serializes journal updates, flushes, and confirmations.
  /// Compute decisions first so a slow audit cannot expose half a batch.
  Future<void> _persistCaptureCommits(int generation, {bool Function(Wal)? affected}) async {
    final owner = _currentWalOwnerUid();
    bool current() => _isCurrent(generation) && owner == _currentWalOwnerUid();
    if (!current() || owner.isEmpty || owner == 'legacy' || _initialIndexAdmissionPending) return;
    final candidates = [
      for (final wal in _commitCandidateDiskWals())
        if (wal.ownerUid == owner &&
            !wal.isSyncing &&
            !_isDiscardedRecording(wal) &&
            wal.sourceFrameStart != null &&
            (affected == null || affected(wal)) &&
            captureEvidenceWalClaimable(wal))
          wal,
    ];
    if (candidates.isEmpty) return;

    final release = await ClientRefactorFlags.custodyRelease();
    if (!current()) return;
    final identities = [
      for (final wal in candidates) CaptureCommittedJournal.releaseIdentity(owner, wal),
    ];
    final decisions = await captureCommits.evaluateBatch(
      owner,
      candidates,
      shadow: !release,
      shouldContinue: current,
    );
    if (!current() || decisions.length != candidates.length) return;
    final verified = <Wal, Object>{};
    var agreeCovered = 0, agreePending = 0, disagree = 0, unknown = 0;
    for (var i = 0; i < candidates.length; i++) {
      final decision = decisions[i];
      if (decision.audited == null) {
        unknown++;
      } else if (decision.covered != decision.audited) {
        disagree++;
      } else if (decision.covered) {
        agreeCovered++;
        final identity = identities[i];
        if (release && identity != null) verified[candidates[i]] = identity;
      } else {
        agreePending++;
      }
    }
    // Immediately recheck membership and eligibility. In particular an uploader
    // may have reserved a row while the manifest digests were being checked.
    verified.removeWhere((wal, identity) =>
        !_activeWals.containsIdentity(wal) ||
        !_captureCommitEligible(wal) ||
        identity != CaptureCommittedJournal.releaseIdentity(owner, wal));
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    for (final wal in verified.keys) {
      wal.status = WalStatus.synced;
      wal.syncedAt = now;
      wal.keptForTranscriptRecovery = false;
    }
    if (verified.isNotEmpty) {
      try {
        if (!await _saveWalsToFile(generation)) throw StateError('WAL index admission unavailable');
      } catch (_) {
        for (final wal in verified.keys) {
          if (_isTrackedWal(wal)) _keepForTranscriptRepair(wal);
        }
        rethrow;
      }
      if (!current()) return;
      _notifyUpdated(generation);
    }
    try {
      const TypedEvents().emit(WalCustodyAudit(
          agreeCovered: agreeCovered,
          agreePending: agreePending,
          disagree: disagree,
          unknown: unknown,
          released: verified.length));
    } catch (_) {/* Analytics availability never grants custody. */}
  }

  bool _captureCommitEligible(Wal wal) =>
      !wal.playbackCopy &&
      !wal.holdForUser &&
      !wal.onDeviceOnly &&
      !wal.isSyncing &&
      !_isDiscardedRecording(wal) &&
      (wal.storage == WalStorage.disk || wal.storage == WalStorage.mem) &&
      (wal.status == WalStatus.miss || wal.status == WalStatus.synced && wal.syncedAt == 0);

  bool _keepEverythingOnDeviceEnabled() {
    if (OnDeviceTranscriptionController.instance.settings.keepEverythingOnDevice) return true;
    try {
      return SharedPreferencesUtil.rawPreferences?.getBool('onDeviceTranscription.keepEverythingOnDevice') == true;
    } catch (_) {
      return true;
    }
  }

  /// Live-captured `onDeviceOnly` chunks (from on-device live STT such as
  /// `onDeviceWhisper`) that are eligible to move into synced retention once
  /// the server has confirmed their live transcript (SCA-7508). Excludes
  /// drained pendant SD/flash audio, server `kept_on_device` allowance rows,
  /// user-held recordings, and local-only on-device conversations.
  bool _isLiveOnDeviceConfirmEligible(Wal wal, String owner) =>
      owner.isNotEmpty &&
      owner != 'legacy' &&
      !wal.playbackCopy &&
      !wal.holdForUser &&
      wal.onDeviceOnly &&
      !wal.keptForAllowance &&
      wal.onDeviceConversation == null &&
      wal.originalStorage != WalStorage.sdcard &&
      wal.originalStorage != WalStorage.flashPage &&
      !wal.isSyncing &&
      !_isDiscardedRecording(wal) &&
      wal.ownerUid == owner &&
      (wal.storage == WalStorage.disk || wal.storage == WalStorage.mem) &&
      wal.status == WalStatus.miss;

  /// Judges each stamped WAL of [conversationId] against the saved transcript: a covered WAL moves
  /// into synced retention (the `autoRemoveSyncedCopies` lifecycle) and is not uploaded — the saved
  /// text suppresses the repair upload, never deletes the copy; an uncovered WAL stays `miss`,
  /// marked `keptForTranscriptRecovery`, and uploads for repair. Without [transcriptSpans], or with
  /// an explicit [failClosedReason], every eligible stamped WAL fails closed into repair.
  ///
  /// When [allowOnDeviceLiveCoverage] is also true (live `onDeviceWhisper` sessions where the
  /// server saved the live transcript), covered live `onDeviceOnly` chunks also move to
  /// `WalStatus.synced` so synced-copy retention can reclaim them; uncovered or interrupted
  /// `onDeviceOnly` chunks stay `miss` + `onDeviceOnly` and are never uploaded to cloud.
  Future<({int released, int kept})> confirmSessionTranscription(
    int sessionStartSeconds,
    String conversationId, {
    List<(int, int)>? transcriptSpans,
    int? conversationStartSeconds,
    String? failClosedReason,
    bool allowTranscriptCoverageFallback = false,
    bool allowOnDeviceLiveCoverage = false,
  }) {
    final generation = _sessionGeneration;
    return _enqueueBuffer(() async {
      final useCommits = await ClientRefactorFlags.custodyRelease();
      if (!_isCurrent(generation)) return (released: 0, kept: 0);
      if (useCommits) await _persistCaptureCommits(generation);
      if (!_isCurrent(generation)) return (released: 0, kept: 0);
      // A stamped WAL can start before the session window — its timerStart is backdated from its
      // frame count — so the transcript evidence judges every stamped copy instead.
      final stamped = _wals.where((wal) => wal.conversationId == conversationId).toList();
      if (stamped.isEmpty) return (released: 0, kept: 0);

      final spans =
          failClosedReason == null && transcriptSpans != null && transcriptSpans.isNotEmpty ? transcriptSpans : null;
      final reason = failClosedReason ?? (spans != null ? null : 'no_spans');
      final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
      final owner = _currentWalOwnerUid();
      final canReleaseOnDeviceLive =
          allowTranscriptCoverageFallback && allowOnDeviceLiveCoverage && !_keepEverythingOnDeviceEnabled();
      final covered = <Wal>[], kept = <Wal>[];
      for (final wal in stamped) {
        if (_captureCommitEligible(wal)) {
          // Live Custom STT owns a separate, explicit transcript-confirmation contract.
          // Only the capture mode frozen at socket creation grants this fallback.
          final allowTranscript = !useCommits || allowTranscriptCoverageFallback && wal.ownerUid == owner;
          final isCovered = allowTranscript &&
              spans != null &&
              walCoveredByTranscript(wal, spans, conversationStartSeconds ?? sessionStartSeconds);
          if (isCovered) {
            wal.status = WalStatus.synced;
            wal.syncedAt = nowSeconds;
            wal.keptForTranscriptRecovery = false;
            covered.add(wal);
          } else {
            // An uncovered transport-only synced copy reclassifies to miss so
            // fail-closed recovery uploads it instead of status-skipping it.
            _keepForTranscriptRepair(wal);
            kept.add(wal);
          }
          continue;
        }
        if (canReleaseOnDeviceLive && _isLiveOnDeviceConfirmEligible(wal, owner)) {
          final isCovered =
              spans != null && walCoveredByTranscript(wal, spans, conversationStartSeconds ?? sessionStartSeconds);
          if (isCovered) {
            wal.status = WalStatus.synced;
            wal.syncedAt = nowSeconds;
            wal.keptForTranscriptRecovery = false;
            covered.add(wal);
          }
          // Uncovered onDeviceOnly chunks remain miss + onDeviceOnly without
          // waking cloud upload (cloud sync never admits onDeviceOnly WALs).
        }
      }
      if (covered.isNotEmpty || kept.isNotEmpty) {
        try {
          if (!await _saveWalsToFile(generation)) throw StateError('WAL index admission unavailable');
        } catch (_) {
          // The durable index never recorded the coverage, so covered copies fail closed too.
          if (_isCurrent(generation)) {
            for (final wal in covered.where((wal) => _wals.any((tracked) => identical(tracked, wal)))) {
              if (wal.onDeviceOnly) {
                wal.status = WalStatus.miss;
                wal.syncedAt = 0;
                wal.keptForTranscriptRecovery = false;
              } else {
                _keepForTranscriptRepair(wal);
              }
            }
          }
          rethrow;
        }
      }
      if (_isCurrent(generation) && covered.isNotEmpty) _notifyUpdated(generation);
      _emitWalTranscriptCoverage(
        generation: generation,
        phase: 'confirmation',
        covered: covered,
        kept: kept,
        failClosedReason: reason,
      );
      return (released: 0, kept: kept.length);
    });
  }

  /// Startup reconciliation for already-accumulated live `onDeviceOnly` WALs
  /// (SCA-7508) whose stamped conversation is already saved and completed in the
  /// local conversation cache with covering transcript segments. Zero network
  /// calls; fails closed if index persistence fails.
  @visibleForTesting
  Future<int> reconcileConfirmedLiveOnDeviceWals({List<ServerConversation>? cachedConversations}) =>
      _reconcileConfirmedLiveOnDeviceWals(_sessionGeneration, cachedConversations: cachedConversations);

  Future<int> _reconcileConfirmedLiveOnDeviceWals(
    int generation, {
    List<ServerConversation>? cachedConversations,
  }) async {
    if (!_isCurrent(generation)) return 0;
    if (_keepEverythingOnDeviceEnabled()) return 0;
    final owner = _currentWalOwnerUid();
    if (owner.isEmpty || owner == 'legacy') return 0;
    final candidates = [
      for (final wal in _wals)
        if (wal.conversationId != null && _isLiveOnDeviceConfirmEligible(wal, owner)) wal,
    ];
    if (candidates.isEmpty) return 0;

    List<ServerConversation> cached;
    if (cachedConversations != null) {
      cached = cachedConversations;
    } else {
      try {
        cached = SharedPreferencesUtil().cachedConversations;
      } catch (_) {
        return 0;
      }
    }
    if (cached.isEmpty) return 0;

    final spansByConversation = <String, ({int origin, List<(int, int)> spans})>{};
    for (final conv in cached) {
      if (conv.status != ConversationStatus.completed || conv.discarded || conv.startedAt == null) continue;
      final origin = conv.startedAt!.millisecondsSinceEpoch ~/ 1000;
      if (origin <= 0) continue;
      final spans = <(int, int)>[
        for (final seg in conv.transcriptSegments)
          if (seg.start.isFinite && seg.end.isFinite && seg.end > seg.start)
            (origin + seg.start.floor(), origin + seg.end.ceil()),
      ];
      if (spans.isNotEmpty) spansByConversation[conv.id] = (origin: origin, spans: spans);
    }
    if (spansByConversation.isEmpty) return 0;

    final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    final reconciled = <Wal>[];
    for (final wal in candidates) {
      final entry = spansByConversation[wal.conversationId];
      if (entry == null) continue;
      if (walCoveredByTranscript(wal, entry.spans, entry.origin)) {
        wal.status = WalStatus.synced;
        wal.syncedAt = nowSeconds;
        wal.keptForTranscriptRecovery = false;
        reconciled.add(wal);
      }
    }
    if (reconciled.isEmpty) return 0;

    try {
      if (!await _saveWalsToFile(generation)) throw StateError('WAL index admission unavailable');
    } catch (_) {
      if (_isCurrent(generation)) {
        for (final wal in reconciled.where((w) => _wals.any((t) => identical(t, w)))) {
          wal.status = WalStatus.miss;
          wal.syncedAt = 0;
        }
      }
      return 0;
    }
    if (_isCurrent(generation)) {
      _notifyUpdated(generation);
      DebugLogManager.logEvent('wal_on_device_live_reconciled', {'reconciled_count': reconciled.length});
    }
    return reconciled.length;
  }
}
