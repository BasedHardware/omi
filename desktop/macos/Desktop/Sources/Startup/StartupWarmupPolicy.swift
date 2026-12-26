import Foundation

struct StartupWarmupScheduleState {
  private var didScheduleServiceWarmup = false
  private var didScheduleDatabaseWarmup = false

  mutating func reserveServiceWarmup() -> Bool {
    guard !didScheduleServiceWarmup else { return false }
    didScheduleServiceWarmup = true
    return true
  }

  mutating func releaseServiceWarmup() {
    didScheduleServiceWarmup = false
  }

  mutating func reserveDatabaseWarmup(dbAvailable: Bool) -> Bool {
    guard dbAvailable, !didScheduleDatabaseWarmup else { return false }
    didScheduleDatabaseWarmup = true
    return true
  }

  mutating func releaseDatabaseWarmup() {
    didScheduleDatabaseWarmup = false
  }
}

struct RetryableDelayedStartGate {
  private var isAttemptReserved = false

  mutating func reserve() -> Bool {
    guard !isAttemptReserved else { return false }
    isAttemptReserved = true
    return true
  }

  mutating func finishAttempt() {
    isAttemptReserved = false
  }
}

enum StartupWarmupTaskID: Hashable {
  case serviceWarmup
  case databaseWarmup
  case dashboardNetworkRefresh
  case chatPromptContextWarmup
  case databaseRetry
  case conversationWarmup
  case initialFileIndexing
  case proactiveAssistantsStart
}

struct StartupWarmupSessionScope: Equatable {
  let userId: String?

  func matches(currentUserId: String?, isSignedIn: Bool) -> Bool {
    isSignedIn && userId != nil && currentUserId == userId
  }
}

struct DelayedFileIndexingBackfillState {
  private var isScheduled = false
  private(set) var shouldMarkComplete = false

  mutating func reserveIfNeeded(hasCompletedBackfill: Bool) -> Bool {
    guard !hasCompletedBackfill, !isScheduled else { return false }
    isScheduled = true
    shouldMarkComplete = false
    return true
  }

  mutating func markScanCompleted() {
    isScheduled = false
    shouldMarkComplete = true
  }

  mutating func releaseReservation() {
    isScheduled = false
    shouldMarkComplete = false
  }

  /// A scan counts only when it ran to its end in its own session. Otherwise it
  /// stays due, and the next sign-in or launch schedules it again.
  mutating func recordScan(ranToItsEnd: Bool, sessionIsCurrent: Bool) {
    if ranToItsEnd && sessionIsCurrent {
      markScanCompleted()
    } else {
      releaseReservation()
    }
  }
}

enum TasksPageFirstUseLoadPolicy {
  static func shouldLoadTasks(isActiveViewLoaded: Bool, isActiveViewLoading: Bool) -> Bool {
    !isActiveViewLoaded && !isActiveViewLoading
  }
}

enum StartupWarmupPolicy {
  static let immediateWarmupDelay: TimeInterval = 0.25
  static let deferredWarmupDelay: TimeInterval = 2.0
  static let databaseRetryInitialDelay: TimeInterval = 1.0
  static let databaseRetryMaxDelay: TimeInterval = 30.0
  /// Bounds `RewindDatabase.initialize()` so a wedged open/migration (e.g. a
  /// stalled disk, an actor deadlock) can't strand the app on the "Preparing
  /// your data…" screen forever. On timeout, startup treats init as failed —
  /// the UI unblocks and the existing exponential-backoff retry loop takes
  /// over. Generous relative to typical (sub-second to low-single-digit-second)
  /// opens so it never false-trips a merely slow first-launch migration.
  static let databaseInitTimeout: Duration = .seconds(30)
  static let dashboardNetworkRefreshDelay: TimeInterval = 4.0
  static let initialSettingsSyncDelay: TimeInterval = 5.0
  static let apiKeyFetchDelay: TimeInterval = 9.0
  static let chatPromptContextWarmupDelay: TimeInterval = 10.0
  static let screenActivitySyncInitialDelay: TimeInterval = 10.0
  static let floatingBarPlanFetchDelay: TimeInterval = 0.0
  static let proactiveAssistantsStartDelay: TimeInterval = 6.0
  static let conversationWarmupDelay: TimeInterval = 6.0
  static let transcriptionRetryRecoveryDelay: TimeInterval = 8.0
  static let initialFileIndexingDelay: TimeInterval = 45.0

  /// Remaining warmup delay, measured from a launch anchor rather than from
  /// the triggering event. Warmup delays exist to keep heavy work out of the
  /// busy launch window, so late triggers must not re-pay the full delay:
  /// that compounding made the Capture pill sit "paused" for 30-60+ seconds
  /// after launch, and made conversations/tasks/memories show stale or empty
  /// data for several seconds when the main UI first appears long after
  /// launch (finishing onboarding, switching accounts). Negative elapsed
  /// values (clock changes) clamp to the full delay.
  static func remainingDelay(_ delay: TimeInterval, elapsedSinceLaunch: TimeInterval) -> TimeInterval {
    max(0, delay - max(0, elapsedSinceLaunch))
  }

  /// Remaining delay before proactive monitoring may start (launch-anchored).
  static func remainingProactiveAssistantsStartDelay(elapsedSinceLaunch: TimeInterval) -> TimeInterval {
    remainingDelay(proactiveAssistantsStartDelay, elapsedSinceLaunch: elapsedSinceLaunch)
  }
}
