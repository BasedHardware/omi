import XCTest

@testable import Omi_Computer

/// A switch for an account setting has no value until the account answers.
final class AccountSwitchPhaseTests: XCTestCase {
  func testNothingReadYetIsNeverAValue() {
    XCTAssertEqual(AccountSwitchPhase(confirmed: nil, error: nil), .loading)
    XCTAssertEqual(AccountSwitchPhase(confirmed: nil, error: "Couldn't load this setting."), .loadFailed)
  }

  func testAConfirmedValueStaysWhenALaterSaveFails() {
    XCTAssertEqual(AccountSwitchPhase(confirmed: false, error: nil), .ready)
    XCTAssertEqual(AccountSwitchPhase(confirmed: true, error: "Couldn't save. Try again."), .ready)
  }
}
