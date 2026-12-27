part of 'local_wal_sync.dart';

extension _WalJobCompletion on LocalWalSyncImpl {
  Future<SyncLocalFilesResponse> _reconcileUploadedWals(
      {Map<String, SyncJobFetch>? receipts, bool Function()? dispatchHeld}) async {
    final generation = _sessionGeneration;
    final resp = SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);

    final completed = <SyncLocalFilesResponse>[];
    bool changed = false;
    bool heldChanged = false;
    var polledJobs = 0, transientJobs = 0, throttledJobs = 0, missingConfirmationJobs = 0;
    final nowSecs = _now().millisecondsSinceEpoch ~/ 1000;
    // A restored uploaded row with no job handle cannot ever be polled.
    // Retained audio re-enters the normal deduplicated upload path; missing
    // audio remains visible as unavailable. Neither is a successful sync.
    // Iterate a snapshot: a recording admitted during a file check must not
    // break the pass, and each row is re-read after the check before it moves.
    final orphans = _indexInventory.uploaded.where((w) => _stillUploadedUnder(w, null)).toList();
    for (final w in orphans) {
      final exists = await _localFileExists(w);
      if (!_isCurrent(generation)) return resp;
      if (!_stillUploadedUnder(w, null)) continue;
      changed = true;
      heldChanged |= w.holdForUser;
      if (exists) {
        w.status = WalStatus.miss;
        w.jobId = null;
        w.lastRetryAt = nowSecs;
      } else {
        w.markCorrupted();
      }
      DebugLogManager.logEvent('reconcile_revert', {
        'walId': w.id,
        'outcome': 'missing_job_id',
        'fileExists': exists,
        'newStatus': w.status.name,
      });
    }

    // A deleted recording's job is asked to cancel first; while that is unanswered its
    // remaining rows wait (never acknowledged or re-uploaded under a job being cancelled).
    final cancelling = (await _drainServerCancels(generation)).pending;
    if (!_isCurrent(generation)) return resp;
    final byJob = <String, List<Wal>>{};
    for (final w in _indexInventory.uploaded) {
      if (_activeWals.containsIdentity(w) && w.jobId != null && w.jobId!.isNotEmpty && !cancelling.contains(w.jobId)) {
        byJob.putIfAbsent(w.jobId!, () => []).add(w);
      }
    }
    // Serial requests let a 429 stop this pass before another request escapes.
    const maxConcurrent = 1;
    // Fresh uploads and old handles alternate; a dead backlog cannot starve them.
    final uploadedAt = {for (final e in byJob.entries) e.key: e.value.map((w) => w.uploadedAt).reduce(max)};
    // Off, no waiter exists and `receipts` is never passed: every job is polled.
    final longPoll = ReliabilityExperiments.enabled('receipt_long_poll');
    final waited = longPoll ? receipts : null;
    // A lost note or wake is recovered by polling a waiting job once it is at least a minute old.
    bool polledHere(String id) =>
        _receiptWaiter?.handles(id) != true || (nowSecs - (uploadedAt[id] ?? 0) >= ReceiptWaiter.backstop.inSeconds);
    final ids = waited != null
        ? waited.keys.where(byJob.containsKey)
        : _jobPoller.dueForPass(
            longPoll ? byJob.keys.where(polledHere) : byJob.keys,
            uploadedAtSeconds: uploadedAt,
          );
    final entries = ids.map((id) => MapEntry(id, byJob[id]!)).toList();

    for (var i = 0; i < entries.length; i += maxConcurrent) {
      final slice = entries.sublist(i, min(i + maxConcurrent, entries.length));
      if (SyncRateLimiter.instance.isLimited || !_isCurrent(generation)) break;
      // Parking can begin during cancellation or a previous GET. Finish applying received receipts
      // and persist earlier results below, but leave unpolled jobs due for the next window.
      if (waited == null && dispatchHeld?.call() == true) break;
      final fetched =
          await Future.wait(slice.map((e) async => (e.key, e.value, waited?[e.key] ?? await _jobStatusFetcher(e.key))));
      if (!_isCurrent(generation)) return resp;

      for (final (watchedId, members, fetch) in fetched) {
        if (!fetch.pollAdmitted) continue;
        polledJobs++;
        if (longPoll && waited == null && _receiptWaiter?.handles(watchedId) == true) {
          // Keeps a longer server hint: defer only ever moves a deadline later.
          _jobPoller.defer(watchedId, ReceiptWaiter.backstop.inMilliseconds);
        }
        // Bind every poll to the requested handle, even if a row changed jobs during the GET.
        final jobId = watchedId;
        if (!members.any((w) => _stillUploadedUnder(w, jobId))) continue;
        if (fetch.outcome == SyncJobFetchOutcome.ok && fetch.status?.jobId != jobId) continue;
        final memberWalIds = members.map((w) => w.id).toList();
        switch (fetch.outcome) {
          case SyncJobFetchOutcome.throttled:
            throttledJobs++;
            if (!SyncRateLimiter.instance.isLimited) {
              final limit = fetch.rateLimit;
              SyncRateLimiter.instance.markLimited(
                retryAfterSeconds: limit?.retryAfterSeconds,
                reason: limit?.kind.cooldownReason ?? RateLimitReason.edgeThrottle,
              );
            }
            break; // 429 rate limit cooldown installed; stop reconcile pass below (#21279).
          case SyncJobFetchOutcome.transient:
            if (fetch.missingConfirmationPending) {
              missingConfirmationJobs++;
            } else {
              transientJobs++;
            }
            // Network/5xx — leave as `uploaded`, retry on the next pass.
            DebugLogManager.logEvent('reconcile_poll', {
              'jobId': jobId,
              'memberWalIds': memberWalIds,
              'outcome': fetch.missingConfirmationPending ? 'missing_confirmation' : 'transient',
            });
            break;
          case SyncJobFetchOutcome.notFound:
            // Job expired or unknown. Recover from the retained local file.
            for (final w in members) {
              final hadJob = w.jobId;
              final fileExists = await _localFileExists(w);
              if (!_isCurrent(generation)) return resp;
              if (!_stillUploadedUnder(w, jobId)) continue;
              changed = true;
              heldChanged |= w.holdForUser;
              w.jobId = null;
              if (fileExists) {
                w.status = WalStatus.miss; // re-upload next sync (dedup-safe)
                // Expiry is not an audio failure. Recovery is already paced by
                // two missing reads separated by five minutes.
                w.lastRetryAt = nowSecs;
              } else {
                w.markCorrupted(); // nothing left to recover
              }
              DebugLogManager.logEvent('reconcile_revert', {
                'walId': w.id,
                'jobId': hadJob,
                'outcome': 'not_found',
                'fileExists': fileExists,
                'newStatus': w.status.name,
                'retryCount': w.retryCount,
              });
            }
            break;
          case SyncJobFetchOutcome.ok:
            final s = fetch.status!;
            if (s.keptOnDevice) {
              // Phone-first (SCA-6157 C): over this month's cloud minutes, the server kept nothing.
              // The recording stays on the phone for on-device transcription; never re-uploaded.
              final kept = members.where((w) => _stillUploadedUnder(w, jobId)).toList();
              if (kept.isNotEmpty) {
                heldChanged |= kept.any((w) => w.holdForUser);
                for (final w in kept) {
                  w.holdForUser = false;
                }
                await keepOnPhoneForAllowance(kept, generation);
                if (!_isCurrent(generation)) return resp;
              }
              DebugLogManager.logEvent('reconcile_poll', {
                'jobId': jobId,
                'memberWalIds': memberWalIds,
                'outcome': 'kept_on_device',
              });
              break;
            }
            final terminalPolicy = syncJobTerminalPolicy(status: s.status, isTerminal: s.isTerminal);
            if (terminalPolicy == SyncJobTerminalPolicy.wait) {
              // Only an authoritative pending reply renews the card's span.
              // Transient/missing replies retain custody without claiming active work.
              // Parked behind the monthly allowance. The current server sends no `retry_after`
              // with it, so the reason alone marks the hold; any later answer without it clears it.
              final allowanceHeld = s.reasonCode == 'allowance_held';
              final heldUntil = allowanceHeld && (s.retryAfter ?? 0) > 0 ? nowSecs + s.retryAfter! : 0;
              // Held for good on the server: the phone keeps its copy and this handle, and the
              // recording stops reading as waiting. Any other pending answer clears the mark.
              final serverHeld = s.serverHeld;
              for (final w in members) {
                if (!_stillUploadedUnder(w, jobId)) continue;
                if (w.serverHeld != serverHeld) {
                  w.serverHeld = serverHeld;
                  changed = true;
                }
                if (nowSecs - w.jobPendingConfirmedAt >= 60) {
                  w.jobPendingConfirmedAt = nowSecs;
                  changed = true;
                }
                if ((w.allowanceHeldUntil - heldUntil).abs() > 3600 ||
                    (heldUntil == 0) != (w.allowanceHeldUntil == 0)) {
                  w.allowanceHeldUntil = heldUntil;
                  changed = true;
                }
                if (w.allowanceHeld != allowanceHeld) {
                  w.allowanceHeld = allowanceHeld;
                  changed = true;
                }
              }
              DebugLogManager.logEvent('reconcile_poll', {
                'jobId': jobId,
                'memberWalIds': memberWalIds,
                'outcome': 'non_terminal',
                'serverStatus': s.status,
                if (s.reasonCode != null) 'reasonCode': s.reasonCode,
                'processedSegments': s.processedSegments,
                'totalSegments': s.totalSegments,
              });
              break; // still queued/processing — check later
            }
            if (s.result != null) {
              resp.newConversationIds.addAll(
                s.result!.newConversationIds.where((id) => !resp.newConversationIds.contains(id)),
              );
              resp.updatedConversationIds.addAll(
                s.result!.updatedConversationIds.where(
                  (id) => !resp.updatedConversationIds.contains(id) && !resp.newConversationIds.contains(id),
                ),
              );
            }
            if (terminalPolicy == SyncJobTerminalPolicy.acknowledge) {
              // Processing, transcript output and legacy empty results alone cannot release original audio.
              final verifiedBundle = s.reasonCode == 'original_stored' &&
                  RegExp(r'^bp_wh_[0-9a-f]{64}$').hasMatch(jobId) &&
                  s.totalFiles == members.length &&
                  s.failedSegments == 0 &&
                  s.error == null &&
                  s.result != null &&
                  !s.result!.heldAudio &&
                  s.result!.failedSegments == 0 &&
                  s.result!.errors.isEmpty &&
                  members.every((w) => _stillUploadedUnder(w, jobId) && w.custodyDigest?.length == 64);
              if (s.result != null) completed.add(s.result!);
              DebugLogManager.logEvent('reconcile_poll', {
                'jobId': jobId,
                'memberWalIds': memberWalIds,
                'outcome': 'completed',
                'newConversations': s.result?.newConversationIds.length ?? 0,
                'updatedConversations': s.result?.updatedConversationIds.length ?? 0,
              });
              try {
                ClientTelemetry.instance.observeUploadDurableCompleted(jobId: jobId, confirmedAt: _now());
              } catch (_) {
                // Completion telemetry must not change WAL acknowledgement.
              }
              for (final w in members) {
                if (!_stillUploadedUnder(w, jobId)) continue;
                if ((s.result?.newConversationIds.length ?? 0) == 0 &&
                    (s.result?.updatedConversationIds.length ?? 0) == 0) {
                  DebugLogManager.logEvent('reconcile_completed_empty', {
                    'jobId': w.jobId,
                    'walId': w.id,
                    'walKey': _durableKey(w),
                    'newConversations': s.result?.newConversationIds.length ?? 0,
                    'updatedConversations': s.result?.updatedConversationIds.length ?? 0,
                    'processedSegments': s.processedSegments,
                    'totalSegments': s.totalSegments,
                    'retryCount': w.retryCount,
                    'capacityLimited': false,
                    'retryCountBumped': false,
                  });
                }
                changed = true;
                heldChanged |= w.holdForUser;
                if (s.result?.speechDetectedNoText == true) w.markSpeechDetectedNoText();
                w.status = WalStatus.synced;
                if (verifiedBundle) w.audioEvidence = WalAudioEvidence.serverAudio;
                w.holdForUser = false;
                w.jobId = null;
                if (w.syncedAt == 0) w.syncedAt = _now().millisecondsSinceEpoch ~/ 1000;
                unawaited(_uploadGate.settleFailedHold(w.filePath));
                if (_isCurrent(generation)) listener.onWalSynced(w);
              }
            } else {
              // status='failed' with totalSegments==0 can only come from the
              // backend stale guard (mark_job_completed only sets 'failed'
              // when total>0). String hint is a fallback if the structural
              // signal ever becomes ambiguous.
              final capacityLimited = syncJobIsBackendBusy(s);
              final admissionPaced = capacityLimited || isPacedSyncAdmissionReasonCode(s.reasonCode);
              if (admissionPaced) {
                SyncRateLimiter.instance.markLimited(
                  retryAfterSeconds: s.retryAfter ?? 600,
                  reason: RateLimitReason.backendBusy,
                );
              }
              // A verdict the audio itself caused cannot change on the next pass,
              // and it cannot change for a manual retry either — the bytes are the
              // same. Spending the auto budget only made the row read "Failed — tap
              // Retry" forever: every tap re-uploaded, re-earned the same verdict,
              // and re-spent the budget, with the needs-attention banner never
              // clearing. Retire it to a terminal state instead, the way an
              // out-of-window rejection already does. The file stays on disk.
              final permanentInput = !admissionPaced && syncJobFailureIsPermanent(s);
              final exhausted = <String?>[];
              for (final w in members) {
                if (!_stillUploadedUnder(w, jobId)) continue;
                changed = true;
                heldChanged |= w.holdForUser;
                final hadJob = w.jobId;
                final failedHold = w.allowanceHeld || w.allowanceHeldUntil > 0 || _uploadGate.failedHold(w.filePath);
                if (permanentInput) {
                  w.markUnsupportedAudio();
                  w.lastRetryAt = nowSecs;
                } else {
                  w.status = WalStatus.miss;
                  w.jobId = null;
                  if (!admissionPaced) {
                    // The daily wait paces a failed hold, so it spends no quick retries.
                    if (failedHold) {
                      unawaited(_uploadGate.deferFailedHold(w.filePath));
                    } else {
                      w.retryCount += 1;
                      if (w.retryCount >= walMaxAutoRetries) exhausted.add(w.filePath);
                    }
                    w.lastRetryAt = nowSecs;
                  }
                }
                DebugLogManager.logEvent('reconcile_revert', {
                  'walId': w.id,
                  'jobId': hadJob,
                  'outcome': s.status,
                  'serverError': s.error,
                  'reasonCode': s.reasonCode,
                  'failedSegments': s.failedSegments,
                  'totalSegments': s.totalSegments,
                  'retryCount': w.retryCount,
                  'capacityLimited': capacityLimited,
                  'admissionPaced': admissionPaced,
                  'permanentInput': permanentInput,
                  'failedHold': failedHold,
                  'retryCountBumped': !admissionPaced && !failedHold,
                });
              }
              if (exhausted.isNotEmpty) {
                await _uploadGate.deferExhaustedJob(exhausted);
                if (!_isCurrent(generation)) return resp;
              }
            }
            break;
        }
        if (SyncRateLimiter.instance.isLimited) break;
      }
      if (SyncRateLimiter.instance.isLimited) break;
    }

    if (_isCurrent(generation)) {
      _backlogTelemetry.reconcilePass(
          backlogJobs: byJob.length,
          polledJobs: polledJobs,
          transientJobs: transientJobs,
          throttledJobs: throttledJobs,
          missingConfirmationJobs: missingConfirmationJobs);
    }
    if (changed) {
      if (await _saveWalsToFile(generation)) {
        await _refreshWatchCoverageFor(_wals);
      }
      _notifyUpdated(generation);
    }
    if (heldChanged && _isCurrent(generation)) heldRevision.value++;
    _publishConversationCompletions(completed, generation);
    return resp;
  }
}
