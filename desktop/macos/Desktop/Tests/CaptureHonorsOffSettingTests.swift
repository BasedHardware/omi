import XCTest

@testable import Omi_Computer

/// Capture must follow the user's screen-analysis setting: an unlock must not restart it
/// after it was turned off, and the consent-notification resume is an explicit "on".
final class CaptureHonorsOffSettingTests: XCTestCase {
  func testUnlockDoesNotRestartCaptureWhenSettingIsOff() {
    XCTAssertFalse(
      ProactiveAssistantsPlugin.shouldRestartMonitoringAfterUnlock(
        wasMonitoringBeforeLock: true, isMonitoring: false, screenAnalysisEnabled: false))
  }

  func testUnlockRestartsCaptureWhenSettingStillOn() {
    XCTAssertTrue(
      ProactiveAssistantsPlugin.shouldRestartMonitoringAfterUnlock(
        wasMonitoringBeforeLock: true, isMonitoring: false, screenAnalysisEnabled: true))
  }

  @MainActor
  func testNotificationResumeSetsIntentOnBeforeStarting() {
    var events: [String] = []
    NotificationService.resumeScreenCapture(
      setUserIntent: { events.append("intent=\($0)") },
      startMonitoring: { done in
        events.append("start")
        done(true, nil)
      },
      completion: { success, _ in events.append("done=\(success)") })
    XCTAssertEqual(events, ["intent=true", "start", "done=true"])
  }
}
