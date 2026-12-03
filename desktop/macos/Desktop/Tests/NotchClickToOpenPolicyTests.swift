import XCTest

@testable import Omi_Computer

final class NotchClickToOpenPolicyTests: XCTestCase {
  // MARK: - Default (setting off): the notch still opens on hover

  func testHoverOpensMenuWhenSettingIsOff() {
    XCTAssertTrue(NotchClickToOpenPolicy.hoverDrivesMenu(opensOnClick: false, menuVisible: false))
    XCTAssertTrue(NotchClickToOpenPolicy.hoverDrivesMenu(opensOnClick: false, menuVisible: true))
  }

  func testNoPeekWhenSettingIsOff() {
    XCTAssertFalse(NotchClickToOpenPolicy.peeks(opensOnClick: false, menuVisible: false, pointerInside: true))
  }

  func testClickKeepsItsOwnActionWhenSettingIsOff() {
    XCTAssertFalse(
      NotchClickToOpenPolicy.clickExpands(
        opensOnClick: false, menuVisible: false, isVoicePresentationActive: false))
  }

  // MARK: - Setting on: hover peeks, click expands

  func testHoverOverClosedNotchPeeksInsteadOfOpening() {
    XCTAssertFalse(NotchClickToOpenPolicy.hoverDrivesMenu(opensOnClick: true, menuVisible: false))
    XCTAssertTrue(NotchClickToOpenPolicy.peeks(opensOnClick: true, menuVisible: false, pointerInside: true))
  }

  func testPeekEndsWhenPointerLeaves() {
    XCTAssertFalse(NotchClickToOpenPolicy.peeks(opensOnClick: true, menuVisible: false, pointerInside: false))
  }

  func testOpenMenuStillFollowsPointerSoLeavingClosesIt() {
    XCTAssertTrue(NotchClickToOpenPolicy.hoverDrivesMenu(opensOnClick: true, menuVisible: true))
    XCTAssertFalse(NotchClickToOpenPolicy.peeks(opensOnClick: true, menuVisible: true, pointerInside: true))
  }

  func testClickOnClosedNotchExpandsIt() {
    XCTAssertTrue(
      NotchClickToOpenPolicy.clickExpands(
        opensOnClick: true, menuVisible: false, isVoicePresentationActive: false))
  }

  func testClickOnOpenNotchRunsItsNormalAction() {
    XCTAssertFalse(
      NotchClickToOpenPolicy.clickExpands(
        opensOnClick: true, menuVisible: true, isVoicePresentationActive: false))
  }

  func testClickDuringVoiceKeepsStopAndSend() {
    XCTAssertFalse(
      NotchClickToOpenPolicy.clickExpands(
        opensOnClick: true, menuVisible: false, isVoicePresentationActive: true))
  }
}
