import Foundation

/// Background service for retrying failed transcription uploads
/// Runs a periodic timer to check for pending/failed sessions and attempt upload
class TranscriptionRetryService: @unchecked Sendable {
  static let shared = TranscriptionRetryService()

  private var retryTimer: Timer?
  private var isProcessing = false
  private let retryInterval: TimeInterval = 60  // Check every 60 seconds
  private var consecutiveDBFailures = 0
  private let maxConsecutiveDBFailures = 3
  /// Set after repeated DB failures so the fallback is reported once. The timer keeps running: its
  /// next tick is what notices that the DB works again.
  private var isDegradedByDBErrors = false

  private init() {}

  // MARK: - Service Lifecycle

  /// Start the retry service (call on app launch)
  func start() {
    guard retryTimer == nil else { return }
    scheduleRetryTimer()
  }

  private func scheduleRetryTimer() {
    log("TranscriptionRetryService: Starting retry timer (interval: \(retryInterval)s)")
    retryTimer = Timer.scheduledTimer(withTimeInterval: retryInterval, repeats: true) { [weak self] _ in
      Task {
        await self?.processRetryQueue()
      }
    }
  }

  /// Resume the retry timer after database recovery (e.g. ViewModelContainer retry).
  func resumeAfterDatabaseRecovery() {
    consecutiveDBFailures = 0
    isDegradedByDBErrors = false
    start()
  }

  /// Stop the retry service (call on app termination)
  func stop() {
    log("TranscriptionRetryService: Stopping")
    retryTimer?.invalidate()
    retryTimer = nil
  }

  // MARK: - Recovery

  /// Recover pending transcriptions on app launch
  /// Call this after database initialization
  func recoverPendingTranscriptions() async {
    log("TranscriptionRetryService: Checking for pending transcriptions...")

    do {
      // First, find any crashed sessions (status = 'recording' from previous run)
      let crashedSessions = try await TranscriptionStorage.shared.getCrashedSessions()
      if !crashedSessions.isEmpty {
        log("TranscriptionRetryService: Found \(crashedSessions.count) crashed sessions")
        for session in crashedSessions {
          // Skip sessions that are too recent - they might be actively recording
          // (race condition: recovery runs before segments arrive)
          let sessionAge = Date().timeIntervalSince(session.createdAt)
          if sessionAge < 30 {
            log(
              "TranscriptionRetryService: Skipping recent session \(session.id!) (age: \(String(format: "%.1f", sessionAge))s)"
            )
            continue
          }

          // The armed capture attempt that owned this session died with the
          // process; emit its terminal record as `pending` so the attempt
          // funnel can bound mid-flight deaths. Only the persisted join key
          // survived, so the payload deliberately carries nothing else.
          if let attemptId = session.captureAttemptId {
            Task { @MainActor in
              AnalyticsManager.shared.captureAttemptPendingOutcome(attemptId: attemptId)
            }
          }
          try await recoverUnfinishedRecordingSession(session, label: "crashed")
        }
      }

      await ConversationFinalizationService.shared.recoverPendingFinalizations()

      // Log stats
      let stats = try await TranscriptionStorage.shared.getStats()
      log(
        "TranscriptionRetryService: Stats - total=\(stats.totalSessions), pending=\(stats.pendingCount), failed=\(stats.failedCount), completed=\(stats.completedCount)"
      )

    } catch {
      logError("TranscriptionRetryService: Recovery failed", error: error)
    }
  }

  /// Delete an empty `recording` row, or queue one with segments for upload
  /// with its end taken from the captured evidence (`.crashRecovery`).
  private func recoverUnfinishedRecordingSession(_ session: TranscriptionSessionRecord, label: String) async throws {
    guard let sessionId = session.id else { return }
    let segmentCount = try await TranscriptionStorage.shared.getSegmentCount(sessionId: sessionId)
    if segmentCount == 0 {
      log("TranscriptionRetryService: Deleting empty \(label) session \(sessionId)")
      try await TranscriptionStorage.shared.deleteSession(id: sessionId)
    } else {
      // Mark as pending upload so it will be retried
      log(
        "TranscriptionRetryService: Marking \(label) session \(sessionId) as pending upload (\(segmentCount) segments)"
      )
      try await TranscriptionStorage.shared.finishSession(id: sessionId, reason: .crashRecovery)
    }
  }

  /// A row stays `recording` after its recording ended when the stop's
  /// `finishSession` failed (or a stale session creation outlived its
  /// recording). Launch recovery only sees earlier processes' rows, so without
  /// this sweep the conversation never uploads until relaunch. The live session
  /// is excluded by id, and anything active within `abandonedRecordingInactivityWindow`
  /// is left alone so a stop or rotation still finishing its row is never raced.
  static let abandonedRecordingInactivityWindow: TimeInterval = 10 * 60

  @MainActor
  func recoverAbandonedRecordingSessions(
    activeSessionId: Int64? = nil,
    createdOnOrAfter: Date? = nil,
    now: Date = Date()
  ) async throws {
    // Snapshot both sides of the stop handoff in one actor turn. Keep this
    // snapshot through the sweep even if the drain finishes during the query.
    let active = activeSessionId ?? AppState.current?.currentSessionId
    var protected = AppState.pendingCaptureStops
    if active == nil, let unbound = AppState.current?.captureAttempt?.attemptId {
      protected.insert(unbound)
    }
    let abandoned = try await TranscriptionStorage.shared.getAbandonedRecordingSessions(
      excluding: active,
      createdOnOrAfter: createdOnOrAfter ?? CaptureLaunchContext.launchedAt,
      inactiveSince: now.addingTimeInterval(-Self.abandonedRecordingInactivityWindow)
    )
    guard !abandoned.isEmpty else { return }
    log("TranscriptionRetryService: Found \(abandoned.count) abandoned recording sessions")
    for session in abandoned {
      if let attempt = session.captureAttemptId,
        protected.contains(attempt) || AppState.pendingCaptureStops.contains(attempt)
      {
        continue
      }
      do {
        try await recoverUnfinishedRecordingSession(session, label: "abandoned")
      } catch {
        logError("TranscriptionRetryService: Failed to recover abandoned session \(session.id ?? -1)", error: error)
      }
    }
  }

  // MARK: - Retry Queue Processing

  /// Process the retry queue (called periodically by timer)
  private func processRetryQueue() async {
    // Skip if user is signed out (tokens are cleared)
    guard await AuthState.shared.isSignedIn else { return }
    guard await AccountCutoverOfflineUploadAdmission.allowsUploadOffMainActor() else {
      log("TranscriptionRetryService: deferred — account cutover offline upload gate closed")
      return
    }
    guard !isProcessing else {
      log("TranscriptionRetryService: Already processing, skipping")
      return
    }

    isProcessing = true
    defer { isProcessing = false }

    do {
      _ = try await TranscriptionStorage.shared.getStats()
      if consecutiveDBFailures > 0 {
        log("TranscriptionRetryService: DB healthy again")
      }
      consecutiveDBFailures = 0
      isDegradedByDBErrors = false
      try await recoverAbandonedRecordingSessions()
      await ConversationFinalizationService.shared.recoverPendingFinalizations()

    } catch {
      consecutiveDBFailures += 1
      await RewindDatabase.shared.reportQueryError(error)
      if isDegradedByDBErrors { return }
      if consecutiveDBFailures >= maxConsecutiveDBFailures {
        isDegradedByDBErrors = true
        log(
          "TranscriptionRetryService: \(consecutiveDBFailures) consecutive DB failures, still retrying "
            + "(failure_class=db_backoff recovery_action=keep_retrying recovery_result=degraded)")
        DesktopDiagnosticsManager.shared.recordFallback(
          area: "transcription_retry",
          from: "timer_active",
          to: "timer_waiting_for_db",
          reason: "db_backoff",
          outcome: .degraded,
          extra: ["consecutive_failures": consecutiveDBFailures]
        )
      } else {
        logError(
          "TranscriptionRetryService: Queue processing failed (\(consecutiveDBFailures)/\(maxConsecutiveDBFailures))",
          error: error)
      }
    }
  }

}
