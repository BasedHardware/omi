import Foundation

/// Background service for retrying failed transcription uploads
/// Runs a periodic timer to check for pending/failed sessions and attempt upload
@MainActor
final class TranscriptionRetryService {
  static let shared = TranscriptionRetryService()

  private(set) var retryTimer: Timer?
  private var isProcessing = false
  private var passStartedAt: Date?
  private var waitingUploads: Int?
  private let retryInterval: TimeInterval = 60  // Check every 60 seconds
  private var consecutiveDBFailures = 0
  private let maxConsecutiveDBFailures = 3
  /// Accounts whose recordings from earlier launches were already recovered.
  private var recoveredOwners = Set<String>()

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
    start()
  }

  /// Stop the retry service (call on app termination)
  func stop() {
    log("TranscriptionRetryService: Stopping")
    retryTimer?.invalidate()
    retryTimer = nil
  }

  // MARK: - Recovery

  /// Recover the signed-in account's pending transcriptions of earlier launches.
  /// Called once at launch, after database initialization; an account that signs
  /// in later is recovered by its first retry pass.
  func recoverPendingTranscriptions() async {
    let owner = RecordingOwnerScope.binding
    guard let session = RecordingOwnerScope.session, session.ownerID == owner, RecordingOwnerScope.isAuthorized,
      RecordingOwnerScope.isCurrent
    else {
      log("TranscriptionRetryService: Recovery deferred until an account is signed in")
      return
    }
    await RecordingOwnerScope.$authorization.withValue(session) {
      await RecordingOwnerScope.$ownerID.withValue(owner) {
        if await recoverSessionsOfEarlierLaunches() { recoveredOwners.insert(owner) }
      }
    }
  }

  /// False when something is left for the next pass. One unreadable row must not
  /// keep the account's other recordings from being finished.
  private func recoverSessionsOfEarlierLaunches() async -> Bool {
    log("TranscriptionRetryService: Checking for pending transcriptions...")
    var recoveredAll = true

    do {
      // First, find any crashed sessions (status = 'recording' from previous run)
      // This launch's rows may still be recording; the abandoned-row sweep owns them.
      // The clock can step back, so the rows known to be live are excluded by id too.
      let (active, protected) = liveRecordings()
      let crashedSessions = try await TranscriptionStorage.shared.getCrashedSessions().filter { session in
        session.createdAt < CaptureLaunchContext.launchedAt
      }
      if !crashedSessions.isEmpty {
        log("TranscriptionRetryService: Found \(crashedSessions.count) crashed sessions")
        for session in crashedSessions {
          // A clock correction can make this launch's live row look old. Protect
          // both the snapshot before the read and the stop handoff since then.
          let live = liveRecordings()
          guard Date().timeIntervalSince(session.createdAt) >= 30,
            session.id != active, session.id != live.active,
            !(session.captureAttemptId.map { protected.contains($0) || live.protected.contains($0) } ?? false)
          else {
            recoveredAll = false
            continue
          }
          do {
            guard try await recoverUnfinishedRecordingSession(session, label: "crashed") else {
              recoveredAll = false
              continue
            }
          } catch is CancellationError {
            return false
          } catch {
            logError("TranscriptionRetryService: Failed to recover crashed session \(session.id ?? -1)", error: error)
            recoveredAll = false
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
      }

      await ConversationFinalizationService.shared.recoverPendingFinalizations()

      // Log stats
      let stats = try await TranscriptionStorage.shared.getStats()
      log(
        "TranscriptionRetryService: Stats - total=\(stats.totalSessions), pending=\(stats.pendingCount), failed=\(stats.failedCount), completed=\(stats.completedCount)"
      )
      return recoveredAll
    } catch is CancellationError {
      return false
    } catch {
      logError("TranscriptionRetryService: Recovery failed", error: error)
      return false
    }
  }

  /// Delete an empty `recording` row, or queue one with segments for upload
  /// with its end taken from the captured evidence (`.crashRecovery`).
  @discardableResult
  private func recoverUnfinishedRecordingSession(
    _ session: TranscriptionSessionRecord, label: String
  ) async throws -> Bool {
    guard let sessionId = session.id else { return false }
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
    // An untrustworthy end time leaves the row recording without throwing.
    return try await TranscriptionStorage.shared.getSession(id: sessionId)?.status != .recording
  }

  /// A row stays `recording` after its recording ended when the stop's
  /// `finishSession` failed (or a stale session creation outlived its
  /// recording). Launch recovery only sees earlier processes' rows, so without
  /// this sweep the conversation never uploads until relaunch. The live session
  /// is excluded by id, and anything active within `abandonedRecordingInactivityWindow`
  /// is left alone so a stop or rotation still finishing its row is never raced.
  nonisolated static let abandonedRecordingInactivityWindow: TimeInterval = 10 * 60

  func recoverAbandonedRecordingSessions(
    activeSessionId: Int64? = nil,
    createdOnOrAfter: Date? = nil,
    now: Date = Date()
  ) async throws {
    try await RecordingOwnerScope.$ownerID.withValue(RecordingOwnerScope.binding) {
      try await sweepAbandonedRecordingSessions(
        activeSessionId: activeSessionId, createdOnOrAfter: createdOnOrAfter, now: now)
    }
  }

  /// The running recording's row, and the capture attempts whose rows are still
  /// being created or finished.
  private func liveRecordings(activeSessionId: Int64? = nil) -> (active: Int64?, protected: Set<String>) {
    let active = activeSessionId ?? AppState.current?.currentSessionId
    var protected = AppState.pendingCaptureStops
    if let unbound = AppState.current?.captureAttempt?.attemptId {
      protected.insert(unbound)
    }
    return (active, protected)
  }

  private func sweepAbandonedRecordingSessions(
    activeSessionId: Int64?, createdOnOrAfter: Date?, now: Date
  ) async throws {
    // Snapshot both sides of the stop handoff in one actor turn. Keep this
    // snapshot through the sweep even if the drain finishes during the query.
    let (active, protected) = liveRecordings(activeSessionId: activeSessionId)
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

  func uploadQueueProperties() -> [String: String] {
    let state = Self.uploadQueueState(
      signedIn: AuthState.shared.isSignedIn, gateOpen: AccountCutoverOfflineUploadAdmission.allowsUpload(),
      online: NetworkReachability.shared.isOnline, timerRunning: retryTimer != nil,
      databaseFailures: consecutiveDBFailures, passStartedAt: passStartedAt, now: Date())
    return ["upload_queue": state.rawValue, "uploads_waiting": Self.waitingUploadsBucket(waitingUploads)]
  }

  // MARK: - Retry Queue Processing

  /// One retry pass over the open account's unfinished recordings. The first one
  /// for an account that signed in after launch also covers earlier launches.
  func recoverOpenAccount() async throws {
    let owner = RecordingOwnerScope.binding
    guard let session = RecordingOwnerScope.session, session.ownerID == owner else { return }
    try await RecordingOwnerScope.$authorization.withValue(session) {
      try await RecordingOwnerScope.$ownerID.withValue(owner) {
        try await recoverAbandonedRecordingSessions()
        if recoveredOwners.contains(owner) {
          await ConversationFinalizationService.shared.recoverPendingFinalizations()
        } else {
          await recoverPendingTranscriptions()
        }
      }
    }
  }

  /// Process the retry queue (called periodically by timer)
  func processRetryQueue() async {
    guard let session = RecordingOwnerScope.session else { return }
    await RecordingOwnerScope.$authorization.withValue(session) {
      await RecordingOwnerScope.$ownerID.withValue(RecordingOwnerScope.binding) {
        await processSignedInQueue()
      }
    }
  }

  private func processSignedInQueue() async {
    // Skip if user is signed out (tokens are cleared)
    guard AuthState.shared.isSignedIn else { return }
    guard AccountCutoverOfflineUploadAdmission.allowsUpload() else {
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
      try RecordingOwnerScope.requireAuthorization()
      guard RecordingOwnerScope.authorization?.ownerID == RecordingOwnerScope.binding else { return }
      _ = try await TranscriptionStorage.shared.getStats()
      if consecutiveDBFailures > 0 { log("TranscriptionRetryService: DB healthy again") }
      consecutiveDBFailures = 0
      try await recoverOpenAccount()
      let left = try await TranscriptionStorage.shared.getStats()
      waitingUploads = left.pendingCount + left.failedCount

    } catch is CancellationError {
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
