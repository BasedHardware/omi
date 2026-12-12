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
        opensOnClick: false, menuVisible: false, menuAllowed: true))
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
        opensOnClick: true, menuVisible: false, menuAllowed: true))
  }

  func testClickOnOpenNotchRunsItsNormalAction() {
    XCTAssertFalse(
      NotchClickToOpenPolicy.clickExpands(
        opensOnClick: true, menuVisible: true, menuAllowed: true))
  }

  // MARK: - Explicit opens

  /// The logo tap and Back to agent rows ask for the menu. With click-to-open on they must open
  /// it, not just peek, or the agent rows never show.
  func testExplicitOpenShowsTheMenuWithClickToOpenOn() {
    XCTAssertTrue(
      NotchClickToOpenPolicy.opensMenu(for: .explicit, opensOnClick: true, menuVisible: false))
  }

  func testPointerArrivingAtAClosedNotchOnlyPeeksWithClickToOpenOn() {
    XCTAssertFalse(
      NotchClickToOpenPolicy.opensMenu(for: .pointer, opensOnClick: true, menuVisible: false))
  }

  func testEveryOpenWorksWhenTheSettingIsOff() {
    XCTAssertTrue(
      NotchClickToOpenPolicy.opensMenu(for: .pointer, opensOnClick: false, menuVisible: false))
    XCTAssertTrue(
      NotchClickToOpenPolicy.opensMenu(for: .explicit, opensOnClick: false, menuVisible: false))
  }

  /// Voice, an open conversation or a notification all keep the menu from opening
  /// (`canShowNotchHoverMenu` false). The click must keep the lobe's own action, such as
  /// stop and send or opening the chat, instead of asking for a menu that cannot show.
  func testClickWhenTheMenuCannotOpenKeepsTheLobesAction() {
    XCTAssertFalse(
      NotchClickToOpenPolicy.clickExpands(
        opensOnClick: true, menuVisible: false, menuAllowed: false))
  }
}
