import Foundation

/// PostHog retirement switch for the frozen client collector.
///
/// Defaults off. A missing PostHog value stays off. Retirement cannot suppress
/// `desktop_health_event`, screen-task terminals, or Device Disconnected; those stay
/// until Lane 4 voice-panel and fallback-triage parity plus a live canary receipt.
enum ClientTelemetryFlags {
  static let postHogRetirementFlagName = "client_telemetry_posthog_retirement"

  private static let lock = NSLock()
  nonisolated(unsafe) private static var retirementOverride: Bool?
  nonisolated(unsafe) private static var cachedRetirementEnabled = false
  nonisolated(unsafe) private static var didInstallRefresh = false

  static var postHogRetirementEnabled: Bool {
    lock.lock()
    defer { lock.unlock() }
    if let retirementOverride { return retirementOverride }
    return cachedRetirementEnabled
  }

  /// Infrastructure PostHog events stay. This lane does not treat the retirement
  /// flag as permission to stop them.
  static var retiresInfrastructurePostHog: Bool { false }

  @MainActor
  static func installProductionRefresh() {
    lock.lock()
    let already = didInstallRefresh
    didInstallRefresh = true
    lock.unlock()
    guard !already else { return }
    NotificationCenter.default.addObserver(
      forName: PostHogManager.featureFlagsDidLoad,
      object: nil,
      queue: .main
    ) { _ in
      Task { @MainActor in
        refreshCacheFromPostHog()
      }
    }
    Task { @MainActor in
      refreshCacheFromPostHog()
    }
  }

  @MainActor
  static func refreshCacheFromPostHog() {
    let retirement = interpret(PostHogManager.shared.getFeatureFlag(postHogRetirementFlagName))
    lock.lock()
    cachedRetirementEnabled = retirement
    lock.unlock()
  }

  static func setPostHogRetirementForTests(_ enabled: Bool?) {
    lock.lock()
    retirementOverride = enabled
    lock.unlock()
  }

  static func resetForTests() {
    lock.lock()
    retirementOverride = nil
    cachedRetirementEnabled = false
    lock.unlock()
  }

  private static func interpret(_ value: Any?) -> Bool {
    if let enabled = value as? Bool { return enabled }
    if let number = value as? NSNumber { return number.boolValue }
    if let text = value as? String { return text == "true" }
    return false
  }
}
