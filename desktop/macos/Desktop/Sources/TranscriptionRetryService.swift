import Foundation

/// Background service for retrying failed transcription uploads
/// Runs a periodic timer to check for pending/failed sessions and attempt upload
@MainActor
class TranscriptionRetryService {
  static let shared = TranscriptionRetryService()

  private(set) var retryTimer: Timer?
  private var isProcessing = false
  private let retryInterval: TimeInterval = 60  // Check every 60 seconds
  private var consecutiveDBFailures = 0
  private let maxConsecutiveDBFailures = 3
  private var isPausedForDBErrors = false

  private init() {}

  // MARK: - Service Lifecycle

  /// Start the retry service (call on app launch)
  func start() {
    guard retryTimer == nil else { return }
    isPausedForDBErrors = false
    scheduleRetryTimer()
  }

  private func scheduleRetryTimer() {
    log("TranscriptionRetryService: Starting retry timer (interval: \(retryInterval)s)")
    retryTimer = Timer.scheduledTimer(withTimeInterval: retryInterval, repeats: true) { [weak self] _ in
      Task { await self?.processRetryQueue() }
    }
  }

  /// Resume the retry timer after database recovery (e.g. ViewModelContainer retry).
  func resumeAfterDatabaseRecovery() {
    consecutiveDBFailures = 0
    isPausedForDBErrors = false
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
    guard let account = OwnerBoundWork.accountToBind() else { return }
    await OwnerBoundWork.$account.withValue(account) { await recoverOwnedTranscriptions() }
  }

  private func recoverOwnedTranscriptions() async {
    log("TranscriptionRetryService: Checking for pending transcriptions...")

    do {
      try await recoverCrashedSessions()

      await ConversationFinalizationService.shared.recoverPendingFinalizations()

      // Log stats
      let stats = try await TranscriptionStorage.shared.getStats()
      log(
        "TranscriptionRetryService: Stats - total=\(stats.totalSessions), pending=\(stats.pendingCount), failed=\(stats.failedCount), completed=\(stats.completedCount)"
      )

    } catch is CancellationError {
      log("TranscriptionRetryService: Recovery stopped, account signed out")
    } catch {
      logError("TranscriptionRetryService: Recovery failed", error: error)
    }
  }

  /// The session whose earlier-run rows are all settled; that set can't grow while the app runs.
  private var sessionWithNoCrashedRows: RuntimeOwnerAuthorizationSnapshot?

  /// Queue the recordings an earlier run of the app left in `recording`. Launch recovery runs this
  /// first; the timer repeats it until one pass settles every row, because at launch nobody may be
  /// signed in, the account can change half-way, or a row can be seconds old.
  private func recoverCrashedSessions() async throws {
    guard sessionWithNoCrashedRows != OwnerBoundWork.account else { return }
    var settledAll = true
    for session in try await TranscriptionStorage.shared.getCrashedSessions()
    where session.createdAt < CaptureLaunchContext.launchedAt {
      guard Date().timeIntervalSince(session.createdAt) >= 30, !Self.isBeingCaptured(session) else {
        settledAll = false
        continue
      }
      do {
        guard try await recoverUnfinishedRecordingSession(session, label: "crashed") else {
          settledAll = false
          continue
        }
      } catch let error as CancellationError {
        throw error
      } catch {
        logError("TranscriptionRetryService: Failed to recover crashed session \(session.id ?? -1)", error: error)
        settledAll = false
        continue
      }
      // The armed capture attempt that owned this session died with the
      // process; emit its terminal record as `pending` so the attempt
      // funnel can bound mid-flight deaths. Only the persisted join key
      // survived, so the payload deliberately carries nothing else.
      if let attemptId = session.captureAttemptId {
        AnalyticsManager.shared.captureAttemptPendingOutcome(attemptId: attemptId)
      }
    }
    if settledAll { sessionWithNoCrashedRows = OwnerBoundWork.account }
  }

  /// The live recording, or one whose stop is still writing. Launch time alone can't tell when the
  /// system clock was set back.
  private static func isBeingCaptured(_ session: TranscriptionSessionRecord) -> Bool {
    if let id = session.id, id == AppState.current?.currentSessionId { return true }
    guard let attempt = session.captureAttemptId else { return false }
    return attempt == AppState.current?.captureAttempt?.attemptId || AppState.pendingCaptureStops.contains(attempt)
  }

  /// Delete an empty `recording` row, or queue one with segments for upload
  /// with its end taken from the captured evidence (`.crashRecovery`). Returns whether the row left
  /// `recording`: it stays when no captured end can be trusted yet, as when the clock moved back.
  @discardableResult
  private func recoverUnfinishedRecordingSession(
    _ session: TranscriptionSessionRecord, label: String
  ) async throws -> Bool {
    guard let sessionId = session.id else { return true }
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
    return try await TranscriptionStorage.shared.getSession(id: sessionId)?.status != .recording
  }

  /// A row stays `recording` after its recording ended when the stop's
  /// `finishSession` failed (or a stale session creation outlived its
  /// recording). `recoverCrashedSessions` only sees earlier processes' rows, so without
  /// this sweep the conversation never uploads until relaunch. The live session
  /// is excluded by id, and anything active within `abandonedRecordingInactivityWindow`
  /// is left alone so a stop or rotation still finishing its row is never raced.
  static let abandonedRecordingInactivityWindow: TimeInterval = 10 * 60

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
      } catch let error as CancellationError {
        throw error
      } catch {
        logError("TranscriptionRetryService: Failed to recover abandoned session \(session.id ?? -1)", error: error)
      }
    }
  }

  // MARK: - Retry Queue Processing

  /// Process the retry queue (called periodically by timer)
  func processRetryQueue() async {
    guard let account = OwnerBoundWork.accountToBind() else { return }
    await OwnerBoundWork.$account.withValue(account) { await processOwnedRetryQueue() }
  }

  private func processOwnedRetryQueue() async {
    // Skip if user is signed out (tokens are cleared)
    guard AuthState.shared.isSignedIn else { return }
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
      if consecutiveDBFailures > 0 || isPausedForDBErrors {
        log("TranscriptionRetryService: DB healthy again — resuming retry timer")
      }
      consecutiveDBFailures = 0
      if isPausedForDBErrors {
        isPausedForDBErrors = false
        start()
      }
      try await recoverCrashedSessions()
      try await recoverAbandonedRecordingSessions()
      await ConversationFinalizationService.shared.recoverPendingFinalizations()

    } catch is CancellationError {
      // The account signed out. That says nothing about the database.
      return
    } catch {
      consecutiveDBFailures += 1
      await RewindDatabase.shared.reportQueryError(error)
      if consecutiveDBFailures >= maxConsecutiveDBFailures {
        log(
          "TranscriptionRetryService: \(consecutiveDBFailures) consecutive DB failures, pausing timer "
            + "(failure_class=db_backoff recovery_action=pause_timer recovery_result=degraded)")
        DesktopDiagnosticsManager.shared.recordFallback(
          area: "transcription_retry",
          from: "timer_active",
          to: "timer_paused",
          reason: "db_backoff",
          outcome: .degraded,
          extra: ["consecutive_failures": consecutiveDBFailures]
        )
        retryTimer?.invalidate()
        retryTimer = nil
        isPausedForDBErrors = true
      } else {
        logError(
          "TranscriptionRetryService: Queue processing failed (\(consecutiveDBFailures)/\(maxConsecutiveDBFailures))",
          error: error)
      }
    }
  }

}
