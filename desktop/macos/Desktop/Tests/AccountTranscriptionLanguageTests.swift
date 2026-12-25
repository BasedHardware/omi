import XCTest

@testable import Omi_Computer

@MainActor
final class AccountTranscriptionLanguageTests: XCTestCase {
  private struct Offline: Error {}
  private typealias Choice = AccountTranscriptionLanguage.Choice

  private var defaults: UserDefaults!
  private let suite = "AccountTranscriptionLanguageTests"
  private var local = Choice(language: "es", autoDetect: false)

  override func setUp() async throws {
    defaults = UserDefaults(suiteName: suite)
    defaults.removePersistentDomain(forName: suite)
    local = Choice(language: "es", autoDetect: false)
  }

  override func tearDown() async throws {
    defaults.removePersistentDomain(forName: suite)
  }

  private func sync(
    _ owner: String?, ownerIsCurrent: Bool = true,
    read: () async throws -> (language: String, singleLanguageMode: Bool)
  ) async {
    await AccountTranscriptionLanguage.adoptIfOwnerChanged(
      ownerID: owner, defaults: defaults, supportsAutoDetect: { ["en", "es"].contains($0) },
      read: read, ownerIsCurrent: { ownerIsCurrent }, current: { local }, apply: { local = $0 })
  }

  func testTheNextAccountIsTranscribedInItsOwnLanguage() async {
    await sync("first") { ("es", true) }
    XCTAssertEqual(local, Choice(language: "es", autoDetect: false))
    await sync("second") { ("en", false) }
    XCTAssertEqual(local, Choice(language: "en", autoDetect: true))
    await sync("first") { ("es", true) }
    XCTAssertEqual(local, Choice(language: "es", autoDetect: false))
  }

  func testAnAccountWithoutALanguageDoesNotInheritThePreviousOne() async {
    await sync("first") { ("es", true) }
    await sync("second") { ("", false) }
    XCTAssertEqual(local, Choice(language: "en", autoDetect: true))
  }

  func testTheFirstAccountSeenKeepsAChoiceTheServerNeverGot() async {
    await sync("first") { ("", false) }
    XCTAssertEqual(local, Choice(language: "es", autoDetect: false))
  }

  func testALanguageWithoutAutoDetectStaysSingle() async {
    await sync("first") { ("th", false) }
    XCTAssertEqual(local, Choice(language: "th", autoDetect: false))
  }

  func testAFailedReadIsTriedAgain() async {
    await sync("second") { throw Offline() }
    XCTAssertEqual(local.language, "es")
    await sync("second") { ("en", false) }
    XCTAssertEqual(local.language, "en")
  }

  func testAnAnswerForAnAccountThatLeftIsDropped() async {
    await sync("second", ownerIsCurrent: false) { ("en", false) }
    XCTAssertEqual(local.language, "es")
    XCTAssertNil(defaults.string(forKey: AccountTranscriptionLanguage.ownerKey))
  }

  func testAChoiceMadeDuringTheReadWins() async {
    await sync("second") {
      local = Choice(language: "th", autoDetect: false)
      return ("en", false)
    }
    XCTAssertEqual(local.language, "th")
  }

  func testThePreferencesAnswerCarriesTheLanguageAndItsAbsence() throws {
    func decode(_ json: String) throws -> TranscriptionPreferences {
      try JSONDecoder().decode(TranscriptionPreferences.self, from: Data(json.utf8))
    }
    XCTAssertEqual(
      try decode(#"{"language": "es", "single_language_mode": true, "vocabulary": []}"#).language, "es")
    XCTAssertEqual(try decode(#"{"language": "", "single_language_mode": false}"#).language, "")
    XCTAssertEqual(try decode(#"{"language": null}"#).language, "")
  }

  func testTheLanguageIsReadEvenWhenTheOtherSettingsCannotBe() async {
    let adopted = expectation(description: "language read")
    let authority = RuntimeOwnerAuthorizationAuthority()
    let manager = SettingsSyncManager(
      captureAuthorization: { authority.capture(ownerID: "second", expectedOwnerID: nil) },
      authorizationIsCurrent: { authority.isCurrent($0, ownerID: "second") },
      readSettings: { _ in throw Offline() }, writeSettings: { value, _ in value },
      refreshVoice: {}, adoptAccountLanguage: { adopted.fulfill() })
    await manager.syncFromServer()
    await fulfillment(of: [adopted], timeout: 5)
  }

  func testTheAccountIsReadOnce() async {
    var reads = 0
    for _ in 0..<3 {
      await sync("first") {
        reads += 1
        return ("en", false)
      }
    }
    XCTAssertEqual(reads, 1)
  }
}
