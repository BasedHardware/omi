import Combine
import Dispatch
import XCTest

@testable import Omi_Computer

/// The top bar's screen capture icon must follow every outside change to capture, not only its own
/// clicks. Turning capture on or off in Settings posts `.assistantMonitoringStateDidChange`; the
/// header used to listen only for permission loss and engine breakage, so after a Settings change
/// the icon kept showing the old state until the window was rebuilt (the reverse direction worked,
/// because Settings listens to that notification).
@MainActor
final class ShellStatusIconsCaptureSyncTests: XCTestCase {
  func testHeaderRefreshesWhenMonitoringStateChangesElsewhere() {
    XCTAssertTrue(
      ShellStatusIcons.captureStateChangeNotifications.contains(.assistantMonitoringStateDidChange),
      "A Settings or Rewind change to capture must refresh the header icon.")
  }

  func testHeaderStillRefreshesOnPermissionAndEngineLoss() {
    let names = ShellStatusIcons.captureStateChangeNotifications
    XCTAssertTrue(names.contains(.screenCapturePermissionLost))
    XCTAssertTrue(names.contains(.screenCaptureKitBroken))
  }

  /// The view refreshes from `captureStateChanges`, so that publisher is the behaviour that matters:
  /// a monitoring change posted anywhere in the app has to come out of it.
  func testMonitoringChangeReachesTheHeaderPublisher() {
    let received = expectation(description: "monitoring change delivered")
    let subscription = ShellStatusIcons.captureStateChanges
      .filter { $0.name == .assistantMonitoringStateDidChange }
      .sink { _ in received.fulfill() }
    defer { subscription.cancel() }

    NotificationCenter.default.post(
      name: .assistantMonitoringStateDidChange, object: nil, userInfo: ["isMonitoring": true])

    wait(for: [received], timeout: 1)
  }

  /// `syncCaptureState()` writes `@State`, so a notification posted off the main thread still has to
  /// arrive on the main thread.
  func testBackgroundPostedMonitoringChangeDeliversOnMainThread() {
    let received = expectation(description: "monitoring change delivered on main thread")
    let subscription = ShellStatusIcons.captureStateChanges
      .filter { $0.name == .assistantMonitoringStateDidChange }
      .sink { _ in
        XCTAssertTrue(Thread.isMainThread)
        received.fulfill()
      }
    defer { subscription.cancel() }

    DispatchQueue.global(qos: .userInitiated).async {
      NotificationCenter.default.post(
        name: .assistantMonitoringStateDidChange, object: nil, userInfo: ["isMonitoring": true])
    }

    wait(for: [received], timeout: 1)
  }
}
