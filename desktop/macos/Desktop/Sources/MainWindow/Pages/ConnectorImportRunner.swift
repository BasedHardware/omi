import Combine
import Foundation

/// Owns in-flight import connector runs so progress, success, and failure
/// survive the connector sheet being closed and reopened, and so the same
/// connector cannot be started twice while a run is in flight.
///
/// Memory-only by design: a run dies with the process, so persisting run
/// state would show progress for work that no longer exists after relaunch.
/// A failed run's state is retained until the next run for the same connector
/// starts, so an error landing while the sheet is closed still surfaces on
/// reopen. A succeeded run's state is retained only until it has been shown
/// and dismissed (see `acknowledgeSuccess`); after that the persisted
/// connector snapshot is the source of truth.
@MainActor
final class ConnectorImportRunner: ObservableObject {
  static let shared = ConnectorImportRunner()

  enum Phase: Equatable {
    case running
    case succeeded
    case failed
  }

  struct RunState: Equatable {
    var phase: Phase
    var progressTitle: String
    var progressDetail: String
    var statusMessage: String?
    var errorMessage: String?
  }

  /// Bounded, privacy-safe metrics threaded from a connector operation to the
  /// terminal telemetry emit. Only closed dimensions — never the operation's
  /// user-facing `message` (that stays in `RunState` for the UI). See
  /// ``IntegrationConnectTelemetry`` for the contract.
  struct RunMetrics: Equatable {
    var sourceCount: Int?
    var memoryCount: Int?
    var failureClass: IntegrationConnectTelemetry.ErrorClass?
    var wasFirstSync: Bool = false

    init(
      sourceCount: Int? = nil,
      memoryCount: Int? = nil,
      failureClass: IntegrationConnectTelemetry.ErrorClass? = nil,
      wasFirstSync: Bool = false
    ) {
      self.sourceCount = sourceCount
      self.memoryCount = memoryCount
      self.failureClass = failureClass
      self.wasFirstSync = wasFirstSync
    }
  }

  enum RunOutcome {
    case success(message: String, metrics: RunMetrics = RunMetrics())
    case failure(message: String, metrics: RunMetrics = RunMetrics())
  }

  /// Live progress reporting handed to a run's operation. Updates are
  /// dropped once the run they were issued for is no longer the current
  /// run, so a sink leaked past completion cannot corrupt a newer run.
  struct ProgressSink {
    fileprivate weak var runner: ConnectorImportRunner?
    fileprivate let connectorID: String
    fileprivate let runToken: UUID

    @MainActor
    func update(title: String, detail: String) {
      runner?.applyProgress(connectorID: connectorID, runToken: runToken, title: title, detail: detail)
    }
  }

  @Published private(set) var runs: [String: RunState] = [:]

  private var tasks: [String: Task<Void, Never>] = [:]
  private var runTokens: [String: UUID] = [:]
  private var runStartedAt: [String: Date] = [:]
  /// The surface that started each run. The shared runner is the sole terminal
  /// telemetry boundary for imports, so onboarding must retain its identity
  /// through completion instead of being reported as an Apps-tab import.
  private var runSurfaces: [String: IntegrationConnectTelemetry.Surface] = [:]
  private var ownerObserver: AnyCancellable?

  init() {
    // Posted on the main thread while the account changes, before the next one is let in.
    ownerObserver = NotificationCenter.default.publisher(for: .runtimeOwnerDidChange)
      .sink { [weak self] _ in
        MainActor.assumeIsolated {
          guard let self else { return }
          for connectorID in Array(self.runs.keys) { self.drop(connectorID) }
        }
      }
  }

  func isRunning(_ connectorID: String) -> Bool {
    tasks[connectorID] != nil
  }

  /// Starts a run for the connector and owns its task. Ignored when a run
  /// for the same connector is already in flight, or no account is signed in. Returns the
  /// run's task so callers (and tests) can await completion, or nil when ignored.
  @discardableResult
  func start(
    connectorID: String,
    progressTitle: String,
    progressDetail: String,
    surface: IntegrationConnectTelemetry.Surface = .apps,
    operation: @escaping @MainActor (ProgressSink) async -> RunOutcome
  ) -> Task<Void, Never>? {
    // What an import reads for one account is never saved, or shown, for the next one.
    guard tasks[connectorID] == nil, let account = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    else { return nil }

    let token = UUID()
    runTokens[connectorID] = token
    runs[connectorID] = RunState(
      phase: .running,
      progressTitle: progressTitle,
      progressDetail: progressDetail,
      statusMessage: nil,
      errorMessage: nil
    )
    runStartedAt[connectorID] = Date()
    runSurfaces[connectorID] = surface
    // Funnel numerator: one Attempted per real user-initiated connect, emitted
    // at the single authoritative start boundary so every surface (Apps tab,
    // and future onboarding callers) is measured identically.
    AnalyticsManager.shared.integrationConnectAttempted(
      integrationName: IntegrationConnectTelemetry.integrationName(forConnectorID: connectorID),
      connectorID: connectorID,
      surface: surface,
      stage: "import"
    )

    let sink = ProgressSink(runner: self, connectorID: connectorID, runToken: token)
    let task = Task { [weak self] in
      let outcome = await OwnerBoundWork.$account.withValue(account) { await operation(sink) }
      self?.finish(connectorID: connectorID, runToken: token, account: account, outcome: outcome)
    }
    tasks[connectorID] = task
    return task
  }

  /// Clears a succeeded run's retained state once the user has seen it —
  /// call when a sheet that displayed the success is dismissed. Failed runs
  /// are deliberately kept until the next start so an error that lands
  /// while the sheet is closed still surfaces on reopen.
  func acknowledgeSuccess(connectorID: String) {
    guard tasks[connectorID] == nil, runs[connectorID]?.phase == .succeeded else { return }
    runs[connectorID] = nil
    runTokens[connectorID] = nil
  }

  private func applyProgress(connectorID: String, runToken: UUID, title: String, detail: String) {
    guard runTokens[connectorID] == runToken, runs[connectorID]?.phase == .running else { return }
    runs[connectorID]?.progressTitle = title
    runs[connectorID]?.progressDetail = detail
  }

  /// Ends a run whose account left: nothing of it stays on screen or is reported.
  private func drop(_ connectorID: String) {
    tasks.removeValue(forKey: connectorID)?.cancel()
    runs[connectorID] = nil
    runTokens[connectorID] = nil
    runStartedAt[connectorID] = nil
    runSurfaces[connectorID] = nil
  }

  private func finish(
    connectorID: String, runToken: UUID, account: RuntimeOwnerAuthorizationSnapshot, outcome: RunOutcome
  ) {
    guard runTokens[connectorID] == runToken, var state = runs[connectorID] else { return }
    guard RuntimeOwnerIdentity.isAuthorizationCurrent(account) else { return drop(connectorID) }
    tasks[connectorID] = nil
    let startedAt = runStartedAt[connectorID]
    runStartedAt[connectorID] = nil
    let surface = runSurfaces[connectorID] ?? .apps
    runSurfaces[connectorID] = nil
    let durationMs = startedAt.map { max(0, Int(Date().timeIntervalSince($0) * 1000)) }
    switch outcome {
    case .success(let message, let metrics):
      state.phase = .succeeded
      state.statusMessage = message
      state.errorMessage = nil
      AnalyticsManager.shared.integrationConnectSucceeded(
        integrationName: IntegrationConnectTelemetry.integrationName(forConnectorID: connectorID),
        connectorID: connectorID,
        surface: surface,
        stage: "import",
        durationMs: durationMs,
        sourceCount: metrics.sourceCount,
        memoryCount: metrics.memoryCount,
        wasFirstSync: metrics.wasFirstSync
      )
    case .failure(let message, let metrics):
      state.phase = .failed
      state.statusMessage = nil
      state.errorMessage = message
      // Prefer the connector-native failure class threaded from the operation
      // (precise); fall back to the shared sanitizer over the user-facing
      // message for connectors without a native taxonomy.
      let errorClass =
        metrics.failureClass
        ?? IntegrationConnectTelemetry.ErrorClass.fromMessage(message)
      AnalyticsManager.shared.integrationConnectFailed(
        integrationName: IntegrationConnectTelemetry.integrationName(forConnectorID: connectorID),
        connectorID: connectorID,
        surface: surface,
        stage: "import",
        errorClass: errorClass,
        durationMs: durationMs,
        wasFirstSync: metrics.wasFirstSync
      )
    }
    runs[connectorID] = state
  }
}
