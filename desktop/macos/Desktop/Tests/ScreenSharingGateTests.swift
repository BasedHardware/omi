import XCTest

@testable import Omi_Computer

/// One check decides whether chat, voice, and dictation may use the screen.
final class ScreenSharingGateTests: XCTestCase {
  func testSwitchOffWinsAndNeverLooksAtTheFrontApp() {
    XCTAssertEqual(
      ScreenSharingGate.currentBlock(
        sharingEnabled: false,
        frontAppName: {
          XCTFail("with sharing off not even the front app is read")
          return nil
        },
        isExcluded: { _ in false }),
      .sharingOff)
  }

  func testExcludedAppInFrontBlocksAndAnyOtherAppDoesNot() {
    let excluded: Set<String> = ["1Password"]
    XCTAssertEqual(
      ScreenSharingGate.currentBlock(
        sharingEnabled: true, frontAppName: { "1Password" }, isExcluded: excluded.contains),
      .appExcluded)
    XCTAssertNil(
      ScreenSharingGate.currentBlock(
        sharingEnabled: true, frontAppName: { "Notes" }, isExcluded: excluded.contains))
    XCTAssertNil(
      ScreenSharingGate.currentBlock(
        sharingEnabled: true, frontAppName: { nil }, isExcluded: excluded.contains))
  }

  func testTheListIsTheExcludedAppsSetting() {
    let settings = RewindSettings.shared
    let original = settings.excludedApps
    defer { settings.excludedApps = original }

    settings.excludedApps = ["Made Up App"]
    XCTAssertTrue(ScreenSharingGate.isAppExcluded("Made Up App"))
    settings.excludedApps = []
    XCTAssertFalse(ScreenSharingGate.isAppExcluded("Made Up App"))
  }

  /// Every chat, voice, and dictation picture starts in `ScreenCaptureManager`, so the switch has to
  /// hold there even for a caller that forgets to ask first.
  func testTheSavedSwitchReachesTheCaptureAndTheHistoryTools() {
    let key = DefaultsKey.chatScreenshotSharingEnabled.rawValue
    // omi-test-quality: shared-defaults -- integration: the capture and the tools read the process-wide switch
    UserDefaults.standard.set(false, forKey: key)
    // omi-test-quality: shared-defaults -- integration: restore the default (on)
    defer { UserDefaults.standard.removeObject(forKey: key) }

    XCTAssertNil(ScreenCaptureManager.captureScreenImage())
    XCTAssertNil(ScreenCaptureManager.captureScreenData())
    XCTAssertNil(ScreenCaptureManager.captureScreenJPEG())
    XCTAssertNotEqual(ChatToolExecutor.physicalExecutionPrecondition(toolName: "semantic_search"), .satisfied)
  }
}
