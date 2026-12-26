part of 'local_wal_sync.dart';

// Per ledger: whether a full pass has judged every row since it opened, and the
// rows a pass could not settle (still uploading, or an index save that failed).
// A flush judges only these plus the rows it made durable, never the backlog.
final _captureCommitSwept = Expando<bool>('captureCommitSwept');
final _captureCommitRetry = Expando<Set<Wal>>('captureCommitRetry');

extension CaptureCommittedCustody on LocalWalSyncImpl {
  /// The flush's capture-commit pass. Receipts judge their own intervals and
  /// startup judges every row, so a flush judges only [durableWals] (newly on
  /// disk) and rows an earlier pass left unsettled. A ledger with no full pass
  /// yet runs one first.
  Future<void> _persistFlushedCaptureCommits(int generation, List<Wal> durableWals) async {
    if (_captureCommitSwept[this] != true) {
      await _persistCaptureCommits(generation);
      return;
    }
    final rows = Set<Wal>.identity()..addAll(durableWals);
    final retry = _captureCommitRetry[this];
    if (retry != null && retry.isNotEmpty) {
      for (final wal in retry.toList()) {
        if (!_isTrackedWal(wal)) {
          retry.remove(wal);
        } else if (!wal.isSyncing) {
          retry.remove(wal);
          rows.add(wal);
        }
      }
    }
    if (rows.isEmpty) return;
    // A pass that went stale or could not read the journal settled nothing: keep every row (retried and newly durable).
    if (!await _persistCaptureCommits(generation, affected: rows.contains)) {
      for (final wal in rows) {
        if (_isTrackedWal(wal)) _retryCaptureCommit(wal);
      }
    }
  }

  void _retryCaptureCommit(Wal wal) => (_captureCommitRetry[this] ??= Set<Wal>.identity()).add(wal);

  /// The socket supplies its opening owner and session. Never attribute a late
  /// receipt to whichever account happens to be active when the queue drains.
  Future<void> recordCustodyReceipt(MessageEvent event, {required String owner, String? recordingSessionId}) {
    final generation = _sessionGeneration;
    bool current() => _isCurrent(generation) && owner == _currentWalOwnerUid();
    return _enqueueBuffer(() async {
      if (owner.isEmpty || owner == 'legacy' || !current()) return;
      final intervals = await captureCommits.record(owner, event, recordingSessionId: recordingSessionId);
      if (!current() || intervals.isEmpty) return;
      await _persistCaptureCommits(generation, includeReleased: true, affected: (wal) {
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
  ///
  /// [includeReleased]: copies the saved transcript already released are judged only for new evidence (a receipt, or the
  /// journal at startup): proof changes how long retention keeps them, never their release.
  ///
  /// False when the pass went stale or could not read the journal, so it settled nothing.
  Future<bool> _persistCaptureCommits(int generation,
      {bool Function(Wal)? affected, bool includeReleased = false}) async {
    final owner = _currentWalOwnerUid();
    bool current() => _isCurrent(generation) && owner == _currentWalOwnerUid();
    if (!current() || owner.isEmpty || owner == 'legacy' || _initialIndexAdmissionPending) return false;
    // A row outside every stream the journal proves can only evaluate to
    // unknown: skip it before claim validation, so even an unscoped pass
    // costs one set lookup per unrelated row.
    final streams = await captureCommits.activeStreams(owner);
    // An unread journal proves nothing yet: the next flush runs the full pass again.
    if (!current() || streams == null) return false;
    if (streams.isEmpty) {
      if (affected == null) _captureCommitSwept[this] = true;
      return true;
    }
    // Each candidate is validated once here; its identity is revalidated after
    // every await below before any custody change.
    final identities = <Object?>[];
    List<Wal> judgeable(Iterable<Wal> rows) {
      final judged = <Wal>[];
      for (final wal in rows) {
        final root = wal.captureRoot, epoch = wal.sourceClockEpoch;
        if (wal.ownerUid != owner ||
            wal.sourceFrameStart == null ||
            root == null ||
            epoch == null ||
            !streams.contains((root, epoch)) ||
            (affected != null && !affected(wal))) {
          continue;
        }
        if (wal.isSyncing) {
          // An upload holds the row: judge it on the first flush after it ends.
          _retryCaptureCommit(wal);
          continue;
        }
        if (_isDiscardedRecording(wal)) continue;
        final identity = CaptureCommittedJournal.releaseIdentity(owner, wal);
        if (identity == null && !captureEvidenceWalClaimable(wal)) continue;
        judged.add(wal);
        identities.add(identity);
      }
      return judged;
    }

    final pending = judgeable(_commitCandidateDiskWals());
    final candidates = [...pending, if (includeReleased) ...judgeable(_transcriptReleasedWals())];
    if (candidates.isEmpty) {
      if (affected == null) _captureCommitSwept[this] = true;
      return true;
    }

    final release = await ClientRefactorFlags.custodyRelease();
    if (!current()) return false;
    var journalUnavailable = false;
    final auditedDigests = <Wal, String>{};
    final decisions = await captureCommits.evaluateBatch(
      owner,
      candidates,
      shadow: !release && !pending.any((wal) => wal.transcriptMatchedAfter503 == true),
      shouldContinue: current,
      releaseIdentities: identities,
      auditedDigests: auditedDigests,
      onJournalUnavailable: () => journalUnavailable = true,
    );
    if (!current() || journalUnavailable || decisions.length != candidates.length) return false;
    if (affected == null) _captureCommitSwept[this] = true;
    final verified = <Wal, Object>{};
    var evidenceChanged = false;
    for (var i = 0; i < candidates.length; i++) {
      final decision = decisions[i];
      final wal = candidates[i];
      final identity = identities[i];
      if (!decision.covered || decision.audited != true || identity == null) continue;
      // The journal forgets receipts after some minutes of audio, so proof is recorded on the row
      // while it is still there. It changes no custody by itself.
      if (_activeWals.containsIdentity(wal) &&
          identity == CaptureCommittedJournal.releaseIdentity(owner, wal) &&
          auditedDigests[wal] != null &&
          wal.needsAudioProofForCleanup) {
        wal.custodyDigest = auditedDigests[wal];
        wal.audioEvidence = WalAudioEvidence.serverAudio;
        evidenceChanged = true;
      }
      // A late proof completes a saved transcript match. Proof alone still needs the release flag.
      final matched = wal.transcriptMatchedAfter503 == true &&
          !wal.needsAudioProofForCleanup &&
          wal.custodyDigest == auditedDigests[wal];
      if ((release || matched) && i < pending.length) {
        verified[wal] = identity;
      }
    }
    // Immediately recheck membership and eligibility. In particular an uploader
    // may have reserved a row while the manifest digests were being checked.
    verified.removeWhere((wal, identity) =>
        !_activeWals.containsIdentity(wal) ||
        !_captureCommitEligible(wal) ||
        identity != CaptureCommittedJournal.releaseIdentity(owner, wal));
    // An upload that started while this pass awaited holds the row (no
    // verified row is syncing): judge it on the first flush after it ends.
    for (final wal in pending) {
      if (wal.isSyncing) _retryCaptureCommit(wal);
    }
    final now = _now().millisecondsSinceEpoch ~/ 1000;
    final retries = <Wal, WalRetryState>{};
    for (final wal in verified.keys) {
      if (wal.retryState case final state?) retries[wal] = state;
      wal.status = WalStatus.synced;
      wal.syncedAt = now;
      wal.keptForTranscriptRecovery = false;
    }
    if (verified.isNotEmpty) {
      try {
        if (!await _saveWalsToFile(generation)) throw StateError('WAL index admission unavailable');
      } catch (_) {
        for (final wal in verified.keys) {
          if (_isTrackedWal(wal)) {
            _keepForTranscriptRepair(wal);
            wal.restoreRetryState(retries[wal]);
            _retryCaptureCommit(wal);
          }
        }
        rethrow;
      }
      if (!current()) return false;
      if (evidenceChanged) await _refreshWatchCoverageFor(candidates);
      _notifyUpdated(generation);
    } else if (evidenceChanged && includeReleased) {
      // Persist newly proved audio before the bounded receipt journal drops it.
      // Custody did not change, so a failed save leaves retention conservative.
      var saved = false;
      try {
        saved = await _saveWalsToFile(generation);
      } catch (_) {}
      if (!current()) return false;
      if (saved) await _refreshWatchCoverageFor(candidates);
    }
    return true;
  }

  bool _captureCommitEligible(Wal wal) =>
      !wal.playbackCopy &&
      !wal.holdForUser &&
      !wal.onDeviceOnly &&
      !wal.isSyncing &&
      !_isDiscardedRecording(wal) &&
      (wal.storage == WalStorage.disk || wal.storage == WalStorage.mem) &&
      (wal.status == WalStatus.miss || wal.status == WalStatus.synced && wal.syncedAt == 0);

  static const String _liveOnDevicePhoneAnchorPrefsKey = 'liveOnDevicePhoneAnchorV1';
  static const int _maxLiveOnDevicePhoneAnchors = 64;

  bool _keepEverythingOnDeviceEnabled() {
    if (OnDeviceTranscriptionController.instance.settings.keepEverythingOnDevice) return true;
    // Use raw get() instead of getBool() so a corrupt/quarantined non-bool preference
    // fails closed without throwing TypeError during WAL initialization.
    final raw = SharedPreferencesUtil.rawPreferences?.get('onDeviceTranscription.keepEverythingOnDevice');
    return raw != null && raw != false;
  }

  Map<String, int> _loadLiveOnDevicePhoneAnchors() {
    final raw = SharedPreferencesUtil.rawPreferences?.get(_liveOnDevicePhoneAnchorPrefsKey);
    if (raw is! String || raw.isEmpty) return {};
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return {};
      return {
        for (final entry in decoded.entries)
          if (entry.key is String && entry.value is int && (entry.value as int) > 0) entry.key: entry.value as int,
      };
    } catch (_) {
      return {};
    }
  }

  void _saveLiveOnDevicePhoneAnchors(Map<String, int> anchors) {
    final prefs = SharedPreferencesUtil.rawPreferences;
    if (prefs == null) return;
    while (anchors.length > _maxLiveOnDevicePhoneAnchors) {
      anchors.remove(anchors.keys.first);
    }
    unawaited(prefs.setString(_liveOnDevicePhoneAnchorPrefsKey, jsonEncode(anchors)).catchError((_) => false));
  }

  void _recordLiveOnDevicePhoneAnchor(String owner, String conversationId, int anchorSeconds) {
    if (owner.isEmpty || owner == 'legacy' || conversationId.isEmpty || anchorSeconds <= 0) return;
    final anchors = _loadLiveOnDevicePhoneAnchors();
    final key = '$owner:$conversationId';
    if (anchors[key] == anchorSeconds) return;
    anchors.remove(key);
    anchors[key] = anchorSeconds;
    _saveLiveOnDevicePhoneAnchors(anchors);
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
  /// into synced retention and is not uploaded. Synced retention deletes files later, and coverage
  /// tolerates gaps of [walTranscriptPauseToleranceSeconds], so a copy the server has not proved it
  /// holds is marked [WalAudioEvidence.transcriptOnly]: `LocalAudioRetention` keeps it until audio
  /// proof arrives. A refused POST (503) also needs proof before a match can stop retries.
  /// An uncovered WAL stays `miss`, marked `keptForTranscriptRecovery`, and
  /// uploads for repair. Without [transcriptSpans], or with an explicit [failClosedReason], every
  /// eligible stamped WAL fails closed into repair.
  ///
  /// When [allowOnDeviceLiveCoverage] and [hasValidatedPhoneAnchor] are also true (live
  /// on-device STT sessions where the server saved the live transcript and [conversationStartSeconds]
  /// was anchored on the phone clock via live segment arrivals), strictly covered live
  /// `onDeviceOnly` chunks (evaluated against unrounded [exactTranscriptSpans] with zero gap
  /// tolerance) also move to `WalStatus.synced` so synced-copy retention can reclaim them after
  /// the confirmation grace period; uncovered, gapped, unanchored, or interrupted `onDeviceOnly`
  /// chunks stay `miss` + `onDeviceOnly` and are never uploaded to cloud.
  Future<({int released, int kept})> confirmSessionTranscription(
    int sessionStartSeconds,
    String conversationId, {
    List<(int, int)>? transcriptSpans,
    List<(double, double)>? exactTranscriptSpans,
    int? conversationStartSeconds,
    String? failClosedReason,
    bool allowTranscriptCoverageFallback = false,
    bool allowOnDeviceLiveCoverage = false,
    bool hasValidatedPhoneAnchor = false,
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
      final exactSpans = failClosedReason == null && exactTranscriptSpans != null && exactTranscriptSpans.isNotEmpty
          ? exactTranscriptSpans
          : null;
      final reason = failClosedReason ?? (spans != null ? null : 'no_spans');
      final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
      final owner = _currentWalOwnerUid();
      final validatedAnchor =
          hasValidatedPhoneAnchor && conversationStartSeconds != null && conversationStartSeconds > 0
              ? conversationStartSeconds
              : null;
      final canReleaseOnDeviceLive = allowTranscriptCoverageFallback &&
          allowOnDeviceLiveCoverage &&
          validatedAnchor != null &&
          !_keepEverythingOnDeviceEnabled();
      if (canReleaseOnDeviceLive && stamped.any((wal) => _isLiveOnDeviceConfirmEligible(wal, owner))) {
        _recordLiveOnDevicePhoneAnchor(owner, conversationId, validatedAnchor);
      }
      // A receipt can precede a 503. Verify the same file before letting a transcript stop retries.
      final proven = <Wal, Object>{};
      for (final wal in stamped) {
        if (spans == null ||
            wal.transcriptMatchedAfter503 == null ||
            wal.needsAudioProofForCleanup ||
            !_captureCommitEligible(wal)) {
          continue;
        }
        final identity = CaptureCommittedJournal.releaseIdentity(owner, wal);
        if (identity == null) continue;
        final path = await Wal.getFilePath(wal.filePath);
        if (path != null && (await _verifiedCopy(File(path), wal))?.type == FileSystemEntityType.file) {
          proven[wal] = identity;
        }
        if (!_isCurrent(generation) || owner != _currentWalOwnerUid()) return (released: 0, kept: 0);
      }
      final covered = <Wal>[], kept = <Wal>[];
      final retries = <Wal, WalRetryState>{};
      for (final wal in stamped) {
        if (wal.conversationId != conversationId || !_activeWals.containsIdentity(wal)) continue;
        if (_captureCommitEligible(wal)) {
          // Live Custom STT owns a separate, explicit transcript-confirmation contract.
          // Only the capture mode frozen at socket creation grants this fallback.
          final allowTranscript = !useCommits || allowTranscriptCoverageFallback && wal.ownerUid == owner;
          final isCovered = allowTranscript &&
              spans != null &&
              walCoveredByTranscript(wal, spans, conversationStartSeconds ?? sessionStartSeconds);
          final refused = wal.transcriptMatchedAfter503 != null;
          if (isCovered &&
              (!refused ||
                  proven.containsKey(wal) && proven[wal] == CaptureCommittedJournal.releaseIdentity(owner, wal))) {
            if (wal.retryState case final state?) retries[wal] = state;
            wal.status = WalStatus.synced;
            wal.syncedAt = nowSeconds;
            wal.audioEvidence ??= WalAudioEvidence.transcriptOnly;
            wal.keptForTranscriptRecovery = false;
            covered.add(wal);
          } else {
            if (refused) wal.transcriptMatchedAfter503 = isCovered;
            // An uncovered transport-only synced copy reclassifies to miss so
            // fail-closed recovery uploads it instead of status-skipping it.
            _keepForTranscriptRepair(wal);
            kept.add(wal);
          }
          continue;
        }
        if (canReleaseOnDeviceLive && _isLiveOnDeviceConfirmEligible(wal, owner)) {
          // Sole-copy live onDeviceOnly WALs require strict zero-tolerance coverage on
          // unrounded double spans so neither pause tolerance nor floor/ceil rounding
          // can hide gaps or un-transcribed audio.
          final isCovered = exactSpans != null && walStrictlyCoveredByTranscript(wal, exactSpans);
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
                wal.restoreRetryState(retries[wal]);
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

  /// Startup reconciliation for live `onDeviceOnly` WALs (SCA-7508) whose stamped
  /// conversation is already saved and completed in the local conversation cache
  /// AND carries a persisted phone-clock conversation anchor derived from live
  /// segment arrivals. Never compares phone WAL times against server `startedAt`;
  /// requires strict zero-tolerance coverage and fails closed if persistence fails.
  @visibleForTesting
  Future<int> reconcileConfirmedLiveOnDeviceWals({
    List<ServerConversation>? cachedConversations,
    Map<String, int>? phoneAnchors,
  }) =>
      _reconcileConfirmedLiveOnDeviceWals(
        _sessionGeneration,
        cachedConversations: cachedConversations,
        phoneAnchors: phoneAnchors,
      );

  Future<int> _reconcileConfirmedLiveOnDeviceWals(
    int generation, {
    List<ServerConversation>? cachedConversations,
    Map<String, int>? phoneAnchors,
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

    final persistedAnchors = phoneAnchors == null ? _loadLiveOnDevicePhoneAnchors() : null;
    int? anchorFor(String conversationId) {
      if (phoneAnchors != null) return phoneAnchors[conversationId];
      return persistedAnchors?['$owner:$conversationId'];
    }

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

    final spansByConversation = <String, List<(double, double)>>{};
    for (final conv in cached) {
      if (conv.status != ConversationStatus.completed || conv.discarded) continue;
      final origin = anchorFor(conv.id);
      if (origin == null || origin <= 0) continue;
      final exactSpans = <(double, double)>[
        for (final seg in conv.transcriptSegments)
          if (seg.start.isFinite && seg.end.isFinite && seg.end > seg.start) (origin + seg.start, origin + seg.end),
      ];
      if (exactSpans.isNotEmpty) spansByConversation[conv.id] = exactSpans;
    }
    if (spansByConversation.isEmpty) return 0;

    final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    final reconciled = <Wal>[];
    for (final wal in candidates) {
      final exactSpans = spansByConversation[wal.conversationId];
      if (exactSpans == null) continue;
      if (walStrictlyCoveredByTranscript(wal, exactSpans)) {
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
    if (persistedAnchors != null) {
      var pruned = false;
      for (final convId in reconciled.map((w) => w.conversationId).whereType<String>().toSet()) {
        final stillPending = _wals.any((w) => w.conversationId == convId && _isLiveOnDeviceConfirmEligible(w, owner));
        if (!stillPending && persistedAnchors.remove('$owner:$convId') != null) {
          pruned = true;
        }
      }
      if (pruned) _saveLiveOnDevicePhoneAnchors(persistedAnchors);
    }
    if (_isCurrent(generation)) {
      _notifyUpdated(generation);
      DebugLogManager.logEvent('wal_on_device_live_reconciled', {'reconciled_count': reconciled.length});
    }
    return reconciled.length;
  }
}
