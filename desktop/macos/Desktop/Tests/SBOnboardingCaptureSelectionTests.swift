import XCTest

@testable import Omi_Computer

@MainActor
final class SBOnboardingCaptureSelectionTests: XCTestCase {
  func testOnlyMeetingsIsTheDefaultForSomeoneNew() {
    XCTAssertEqual(SBOnboardingModel.captureChoices(kept: nil), [.onlyMeetings, .always])
  }

  func testSomeoneWhoSignedInAgainKeepsTheirModeByDefault() {
    XCTAssertEqual(SBOnboardingModel.captureChoices(kept: .always), [.always, .onlyMeetings])
    XCTAssertEqual(SBOnboardingModel.captureChoices(kept: .onlyMeetings), [.onlyMeetings, .always])
    XCTAssertEqual(SBOnboardingModel.captureChoices(kept: .off), [.off, .onlyMeetings, .always])
  }
}
