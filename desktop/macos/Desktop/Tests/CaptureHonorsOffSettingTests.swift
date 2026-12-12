import AppKit
import XCTest

@testable import Omi_Computer

/// Capture must follow the user's screen-analysis setting: an unlock must not restart it
/// after it was turned off, and the consent-notification resume is an explicit "on".
final class CaptureHonorsOffSettingTests: XCTestCase {
  @MainActor
  func testLifecycleInjectionRefusesProductionAndNonLocalProfiles() {
    for (nonProduction, localProfile) in [(false, false), (false, true), (true, false)] {
      let result = CaptureInterruptionAutomation.post(
        event: "unlock", nonProduction: nonProduction, localProfile: localProfile,
        post: { _ in XCTFail("An unapproved profile received a lifecycle event") })
      XCTAssertNotNil(result["error"])
    }
  }

  @MainActor
  func testLocalLifecycleInjectionUsesTheProductionObserverNames() {
    var names: [Notification.Name] = []
    for event in ["lock", "unlock", "sleep"] {
      let result = CaptureInterruptionAutomation.post(
        event: event, nonProduction: true, localProfile: true,
        post: { names.append($0) })
      XCTAssertEqual(result["scope"], "this process only")
    }
    XCTAssertEqual(names, [.screenDidLock, .screenDidUnlock, NSWorkspace.willSleepNotification])
    let invalid = CaptureInterruptionAutomation.post(
      event: "other", nonProduction: true, localProfile: true,
      post: { _ in XCTFail("An invalid event was dispatched") })
    XCTAssertNotNil(invalid["error"])
  }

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

  func testWakeOrUnlockStopsCaptureStillRunningWhenSettingIsOff() {
    XCTAssertTrue(
      ProactiveAssistantsPlugin.shouldStopMonitoringAfterInterruption(
        isMonitoring: true, screenAnalysisEnabled: false))
  }

  func testWakeOrUnlockKeepsCaptureWhenSettingStillOn() {
    XCTAssertFalse(
      ProactiveAssistantsPlugin.shouldStopMonitoringAfterInterruption(
        isMonitoring: true, screenAnalysisEnabled: true))
    XCTAssertFalse(
      ProactiveAssistantsPlugin.shouldStopMonitoringAfterInterruption(
        isMonitoring: false, screenAnalysisEnabled: false))
  }

  @MainActor
  func testPermissionRetryDoesNotStartAfterTurningCaptureOff() {
    var reportedDisabled = false
    ProactiveAssistantsPlugin.retryMonitoringAfterPermissionDelay(
      authorizationIsCurrent: true,
      screenAnalysisEnabled: false,
      restart: { XCTFail("Capture restarted after being turned off") },
      completion: { success, error in
        XCTAssertFalse(success)
        XCTAssertEqual(error, "Screen recording is disabled")
        reportedDisabled = true
      })
    XCTAssertTrue(reportedDisabled)
  }

  @MainActor
  func testPermissionRetryDropsTheOldOwnersStartAndCompletion() {
    ProactiveAssistantsPlugin.retryMonitoringAfterPermissionDelay(
      authorizationIsCurrent: false,
      screenAnalysisEnabled: true,
      restart: { XCTFail("A stale permission retry restarted capture") },
      completion: { _, _ in XCTFail("A stale permission retry completed in another session") })
  }

  @MainActor
  func testPermissionRetryRestartsForTheCurrentOwnerWhenStillEnabled() {
    var restarted = false
    ProactiveAssistantsPlugin.retryMonitoringAfterPermissionDelay(
      authorizationIsCurrent: true,
      screenAnalysisEnabled: true,
      restart: { restarted = true },
      completion: { _, _ in XCTFail("The retry should leave completion to the next attempt") })
    XCTAssertTrue(restarted)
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
