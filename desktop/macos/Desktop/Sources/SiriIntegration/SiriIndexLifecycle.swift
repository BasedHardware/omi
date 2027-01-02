import Foundation

@MainActor
final class SiriIndexLifecycle {
  static let shared = SiriIndexLifecycle()
  private var ownerObserver: NSObjectProtocol?
  private var preferenceObserver: NSObjectProtocol?
  private var maintenanceTimer: Timer?

  private init() {}

  func start(launchMode: String) {
    log("Siri index launch maintenance started (mode: \(launchMode))")
    guard ownerObserver == nil else { return }
    ownerObserver = NotificationCenter.default.addObserver(
      forName: .runtimeOwnerDidChange, object: nil, queue: .main
    ) { _ in
      SiriIndexHooks.ownerChanged()
    }
    preferenceObserver = NotificationCenter.default.addObserver(
      forName: .siriIndexPreferenceChanged, object: nil, queue: .main
    ) { _ in
      SiriIndexHooks.ownerChanged()
      if !SiriIntegrationSettings.isEnabled, #available(macOS 27, *) { Task { await SiriDonations.wipe() } }
    }
    maintenanceTimer = Timer.scheduledTimer(withTimeInterval: 3_600, repeats: true) { _ in
      SiriIndexHooks.ownerChanged()
      if #available(macOS 27, *) { Task { await SiriDonations.finishWipe() } }
    }
    SiriIndexHooks.ownerChanged()
    if #available(macOS 27, *) { Task { await SiriDonations.finishWipe() } }
    #if DEBUG
      if #available(macOS 27, *), ProcessInfo.processInfo.arguments.contains("-omi-siri-probe") {
        Task { await SiriDevProbe.run() }
      }
    #endif
  }

  /// An account that stays signed in because its sign-out failed gets its index back.
  func ownerTransitionFailed() {
    if ownerObserver != nil { SiriIndexHooks.ownerChanged() }
  }

  /// The system deletes its copies in its own time, which can be minutes. An
  /// account change waits only this long; the wipes go on by themselves.
  nonisolated static let wipeWait: Duration = .seconds(2)

  /// An unfinished or failed Spotlight wipe stays recorded with the previous
  /// owner. SiriIndexer completes that wipe before it can index the next owner,
  /// so sign-out remains possible without leaking across accounts. The same goes
  /// for donations.
  static func suspendForOwnerTransition() async {
    await RewindIndexer.shared.suspendForOwnerTransition()
    let isFinished = await wait(atMost: wipeWait) {
      async let index: Void = wipeIndex()
      if #available(macOS 27, *) { await SiriDonations.wipe() }
      await index
    }
    if !isFinished { log("Siri index owner wipe continues after the account change") }
  }

  private static func wipeIndex() async {
    guard #available(macOS 15.4, *) else { return }
    do { try await SiriIndexer.shared.wipe() } catch {
      log("Siri index owner wipe pending retry: \(error.localizedDescription)")
    }
  }

  /// Runs `work` to its end, but returns after `limit` at the latest.
  /// - Returns: Whether the work had finished by then.
  static func wait(atMost limit: Duration, for work: @escaping @MainActor () async -> Void) async -> Bool {
    let (outcomes, report) = AsyncStream.makeStream(of: Bool.self)
    Task {
      await work()
      report.yield(true)
    }
    let timer = Task {
      try? await Task.sleep(for: limit)
      report.yield(false)
    }
    defer { timer.cancel() }
    var iterator = outcomes.makeAsyncIterator()
    return await iterator.next() ?? false
  }
}
