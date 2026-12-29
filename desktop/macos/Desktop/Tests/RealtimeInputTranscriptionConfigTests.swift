import XCTest

@testable import Omi_Computer

/// whisper-1 shuts down on 2027-02-26. OpenAI realtime sessions transcribe committed input with
/// gpt-transcribe, which takes `languages` (a list) and rejects `language` alongside it.
final class RealtimeInputTranscriptionConfigTests: XCTestCase {
  func testNoLanguageSendsOnlyTheModel() {
    let config = RealtimeHubSession.openAIInputTranscription(language: nil)
    XCTAssertEqual(config["model"] as? String, "gpt-transcribe")
    XCTAssertNil(config["language"])
    XCTAssertNil(config["languages"])
  }

  func testLanguageIsSentAsAListNeverAsLanguage() {
    let config = RealtimeHubSession.openAIInputTranscription(language: "ko")
    XCTAssertEqual(config["model"] as? String, "gpt-transcribe")
    XCTAssertEqual(config["languages"] as? [String], ["ko"])
    XCTAssertNil(config["language"])
  }

  func testEmptyLanguageIsTreatedAsAutoDetect() {
    let config = RealtimeHubSession.openAIInputTranscription(language: "")
    XCTAssertNil(config["languages"])
  }
}
