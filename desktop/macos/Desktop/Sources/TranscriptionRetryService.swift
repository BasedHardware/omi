import Foundation

/// Background service for retrying failed transcription uploads
/// Runs a periodic timer to check for pending/failed sessions and attempt upload
@MainActor
class TranscriptionRetryService {
  static let shared = TranscriptionRetryService()

  private(set) var retryTimer: Timer?
  private var isProcessing = false
  private var passStartedAt: Date?
  private var waitingUploads: Int?
  private let retryInterval: TimeInterval = 60  // Check every 60 seconds
  private var consecutiveDBFailures = 0
  private let maxConsecutiveDBFailures = 3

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
      Task { await self?.processRetryQueue() }
    }
  }

  /// Resume the retry timer after database recovery (e.g. ViewModelContainer retry).
  func resumeAfterDatabaseRecovery() {
    consecutiveDBFailures = 0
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

  // MARK: - Queue State

  /// Why recordings on this Mac are, or are not, on their way to the account.
  enum UploadQueueState: String {
    case running
    case signedOut = "signed_out"
    case accountGateClosed = "account_gate_closed"
    case offline
    case databaseFailing = "database_failing"
    case timerStopped = "timer_stopped"
    case passStuck = "pass_stuck"
  }

  nonisolated static let stuckPassSeconds: TimeInterval = 30 * 60

  nonisolated static func uploadQueueState(
    signedIn: Bool, gateOpen: Bool, online: Bool, timerRunning: Bool, databaseFailures: Int,
    passStartedAt: Date?, now: Date
  ) -> UploadQueueState {
    if !signedIn { return .signedOut }
    if let passStartedAt, now.timeIntervalSince(passStartedAt) >= stuckPassSeconds { return .passStuck }
    if databaseFailures > 0 { return .databaseFailing }
    if !timerRunning { return .timerStopped }
    if !gateOpen { return .accountGateClosed }
    return online ? .running : .offline
  }

  /// Closed ranges only, so the count says how stuck a Mac is without describing the person.
  nonisolated static func waitingUploadsBucket(_ count: Int?) -> String {
    switch count {
    case nil: "unknown"
    case .some(0): "0"
    case .some(1...9): "1_9"
    case .some(10...99): "10_99"
    default: "100_plus"
    }
  }

  @MainActor
  func uploadQueueProperties() -> [String: String] {
    let state = Self.uploadQueueState(
      signedIn: AuthState.shared.isSignedIn, gateOpen: AccountCutoverOfflineUploadAdmission.allowsUpload(),
      online: NetworkReachability.shared.isOnline, timerRunning: retryTimer != nil,
      databaseFailures: consecutiveDBFailures, passStartedAt: passStartedAt, now: Date())
    return ["upload_queue": state.rawValue, "uploads_waiting": Self.waitingUploadsBucket(waitingUploads)]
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
    passStartedAt = Date()
    defer {
      isProcessing = false
      passStartedAt = nil
    }

    do {
      _ = try await TranscriptionStorage.shared.getStats()
      if consecutiveDBFailures > 0 { log("TranscriptionRetryService: DB healthy again") }
      consecutiveDBFailures = 0
      try await recoverCrashedSessions()
      try await recoverAbandonedRecordingSessions()
      await ConversationFinalizationService.shared.recoverPendingFinalizations()
      let left = try await TranscriptionStorage.shared.getStats()
      waitingUploads = left.pendingCount + left.failedCount

    } catch is CancellationError {
      // The account signed out. That says nothing about the database.
      return
    } catch {
      waitingUploads = nil
      consecutiveDBFailures += 1
      await RewindDatabase.shared.reportQueryError(error)
      // The timer keeps running: nothing restarts it before the next launch, and each
      // tick only repeats this one cheap read until the database answers again.
      if consecutiveDBFailures == maxConsecutiveDBFailures {
        log(
          "TranscriptionRetryService: \(consecutiveDBFailures) consecutive DB failures, uploads wait "
            + "(failure_class=db_backoff recovery_action=retry_next_tick recovery_result=degraded)")
        DesktopDiagnosticsManager.shared.recordFallback(
          area: "transcription_retry",
          from: "timer_active",
          to: "waiting_for_db",
          reason: "db_backoff",
          outcome: .degraded,
          extra: ["consecutive_failures": consecutiveDBFailures]
        )
      } else if consecutiveDBFailures < maxConsecutiveDBFailures {
        logError(
          "TranscriptionRetryService: Queue processing failed (\(consecutiveDBFailures)/\(maxConsecutiveDBFailures))",
          error: error)
      }
    }
  }

}
