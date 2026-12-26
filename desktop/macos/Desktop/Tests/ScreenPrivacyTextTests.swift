import XCTest

@testable import Omi_Computer

/// The sentences people decide on. Each test names the claim that has to stay, so a rewrite that
/// drops one, or brings an old promise back, fails here.
final class ScreenPrivacyTextTests: XCTestCase {
  private func subtitle(_ settingId: String) throws -> String {
    try XCTUnwrap(SettingsSearchItem.allSearchableItems.first { $0.settingId == settingId }).subtitle
  }

  func testScreenSharingNamesEverythingTheSwitchCovers() throws {
    let text = ScreenPrivacyText.screenSharing
    XCTAssertTrue(text.contains("chat, voice and dictation"), text)
    XCTAssertTrue(text.contains("a picture when you ask about it"), text)
    XCTAssertTrue(text.contains("app names and text from the screen"), text)
    XCTAssertEqual(try subtitle("floatingbar.screenshare"), "Let chat, voice and dictation use your screen")
  }

  func testMeetingScreenshotsSayHowManyAreSentAndWhoSeesThem() throws {
    let text = ScreenPrivacyText.meetingScreenshots
    XCTAssertTrue(text.contains("up to \(MeetingFrameJudge.maxCandidatesPerRequest) screenshots"), text)
    XCTAssertTrue(text.contains("Omi and its AI providers"), text)
    XCTAssertFalse(text.contains("OpenAI"), "own-key users have another provider")
    XCTAssertTrue(text.contains("Anyone you share the note with can see them"), text)
    XCTAssertTrue(try subtitle("rewind.meetingnotescreenshots").hasPrefix("Send screenshots"))
  }

  func testExcludedAppsPromiseTheFrontAppOnly() throws {
    let text = ScreenPrivacyText.excludedApps
    XCTAssertTrue(text.contains("no pictures while one of these apps is in front"), text)
    XCTAssertTrue(text.contains("whole screen can still show them"), text)
    XCTAssertEqual(
      try subtitle("rewind.excludedapps"), "Omi takes no pictures while one of these apps is in front")
  }

  func testPrivacyGuaranteesDiscloseAnalyticsAndTheAssistants() {
    XCTAssertTrue(ScreenPrivacyText.analytics.contains("linked to your account, including your name and email"))
    let text = ScreenPrivacyText.assistants
    XCTAssertTrue(
      text.contains("On paid plans Omi finds tasks, memories and suggestions on your screen by itself"), text)
    XCTAssertTrue(text.contains("on by default and sends screen text and pictures"), text)
    for promise in ["Anonymous", "never sold", "Opt out", "No personal info"] {
      XCTAssertFalse((ScreenPrivacyText.analytics + text).contains(promise), promise)
    }
  }
}
