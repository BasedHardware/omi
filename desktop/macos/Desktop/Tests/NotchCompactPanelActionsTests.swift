import XCTest

@testable import Omi_Computer

final class NotchCompactPanelActionsTests: XCTestCase {
  private let nothing = NotchCaptureSnapshot(audio: false, screen: false, alwaysOn: false)

  // MARK: - Power

  func testPowerIsOnWhenAnythingCaptures() {
    XCTAssertTrue(NotchPowerControl.isOn(audio: true, screen: false))
    XCTAssertTrue(NotchPowerControl.isOn(audio: false, screen: true))
    XCTAssertTrue(NotchPowerControl.isOn(audio: true, screen: true))
    XCTAssertFalse(NotchPowerControl.isOn(audio: false, screen: false))
  }

  func testPressingWhileOnTurnsOffAndSavesWhatWasOn() {
    let current = NotchCaptureSnapshot(audio: true, screen: false, alwaysOn: true)
    XCTAssertEqual(NotchPowerControl.press(current: current, saved: nil), .turnOff(saving: current))
  }

  func testPressingWhileOffRestoresWhatWasSaved() {
    let saved = NotchCaptureSnapshot(audio: false, screen: true, alwaysOn: false)
    XCTAssertEqual(NotchPowerControl.press(current: nothing, saved: saved), .turnOn(saved))
  }

  func testPressingWhileOffWithNothingSavedTurnsAudioAndScreenOn() {
    let expected = NotchCaptureSnapshot(audio: true, screen: true, alwaysOn: false)
    XCTAssertEqual(NotchPowerControl.press(current: nothing, saved: nil), .turnOn(expected))
    XCTAssertEqual(NotchPowerControl.press(current: nothing, saved: nothing), .turnOn(expected))
  }

  func testSavedSnapshotRoundTrips() {
    let snapshots = [
      NotchCaptureSnapshot(audio: true, screen: true, alwaysOn: true),
      NotchCaptureSnapshot(audio: true, screen: false, alwaysOn: false),
      NotchCaptureSnapshot(audio: false, screen: true, alwaysOn: false),
    ]
    for snapshot in snapshots {
      XCTAssertEqual(NotchPowerControl.decode(NotchPowerControl.encode(snapshot)), snapshot)
    }
  }

  func testNothingUsableSavedDecodesToNil() {
    XCTAssertNil(NotchPowerControl.decode(nil))
    XCTAssertNil(NotchPowerControl.decode([]))
    XCTAssertNil(NotchPowerControl.decode(["alwaysOn"]))
    XCTAssertNil(NotchPowerControl.decode(["something-else"]))
  }

  func testRestoreKeyMatchesTheSpec() {
    XCTAssertEqual(NotchPowerControl.restoreDefaultsKey.rawValue, "shortcut_notchPowerRestore")
  }

  // MARK: - Always On waiting on the microphone

  func testAlwaysOnWaitsWhileTheMicIsNotAllowed() {
    XCTAssertEqual(
      NotchPendingAlwaysOn.resolve(hasMicrophonePermission: false, currentMode: .onlyMeetings), .wait)
  }

  func testAlwaysOnAppliesOnceTheMicIsAllowed() {
    XCTAssertEqual(
      NotchPendingAlwaysOn.resolve(hasMicrophonePermission: true, currentMode: .onlyMeetings), .apply)
  }

  /// Another mode means the user chose since the restore, so the saved Always On gives way.
  func testAlwaysOnGivesWayToAModeChosenSince() {
    XCTAssertEqual(NotchPendingAlwaysOn.resolve(hasMicrophonePermission: true, currentMode: .off), .drop)
    XCTAssertEqual(NotchPendingAlwaysOn.resolve(hasMicrophonePermission: true, currentMode: .always), .drop)
    XCTAssertEqual(NotchPendingAlwaysOn.resolve(hasMicrophonePermission: false, currentMode: .off), .drop)
  }

  // MARK: - Custom button

  func testCustomButtonDefaultsToAskOmi() {
    XCTAssertEqual(NotchCustomButtonAction.decode(nil), .askOmi)
    XCTAssertEqual(NotchCustomButtonAction.decode("not-an-action"), .askOmi)
    XCTAssertEqual(NotchCustomButtonAction.decode("askOmi"), .askOmi)
    XCTAssertEqual(NotchCustomButtonAction.askOmi.title, "Ask Omi")
    XCTAssertEqual(NotchCustomButtonAction.defaultsKey.rawValue, "shortcut_notchCustomButton")
  }
}
