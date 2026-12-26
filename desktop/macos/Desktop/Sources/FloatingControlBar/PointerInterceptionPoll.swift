import AppKit

/// How often a click-through window re-checks the pointer.
///
/// Mouse monitors already report almost every move. The timer covers what they miss: moves over
/// this app's own window while it is inactive, and content that changes under a still pointer. It
/// needs to be fast only while the pointer is moving.
struct PointerPollCadence {
  static let moving: TimeInterval = 1.0 / 30.0
  static let resting: TimeInterval = 1.0 / 4.0
  /// One second of unchanged samples at the moving rate.
  static let samplesBeforeRest = 30

  private var lastLocation: NSPoint?
  private var stillSamples = 0

  mutating func interval(at location: NSPoint) -> TimeInterval {
    if location == lastLocation {
      stillSamples = min(stillSamples + 1, Self.samplesBeforeRest)
    } else {
      lastLocation = location
      stillSamples = 0
    }
    return stillSamples < Self.samplesBeforeRest ? Self.moving : Self.resting
  }
}

/// The timer behind `PointerPollCadence`, shared by the floating bar and the shell window.
@MainActor
final class PointerInterceptionPoll {
  private var cadence = PointerPollCadence()
  private nonisolated(unsafe) var timer: Timer?
  private let reconcile: @MainActor @Sendable () -> Void

  /// `reconcile` must call `update` again, which is what lets the rate follow the pointer.
  init(reconcile: @escaping @MainActor @Sendable () -> Void) {
    self.reconcile = reconcile
  }

  deinit {
    timer?.invalidate()
  }

  func update(isActive: Bool, pointer: NSPoint) {
    guard isActive else {
      timer?.invalidate()
      timer = nil
      return
    }
    let interval = cadence.interval(at: pointer)
    guard timer?.timeInterval != interval else { return }
    timer?.invalidate()
    let timer = Timer(timeInterval: interval, repeats: true) { [reconcile] _ in
      MainActor.assumeIsolated { reconcile() }
    }
    timer.tolerance = interval / 5
    RunLoop.main.add(timer, forMode: .common)
    self.timer = timer
  }
}
