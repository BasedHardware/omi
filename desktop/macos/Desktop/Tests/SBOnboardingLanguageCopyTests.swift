import XCTest

@testable import Omi_Computer

@MainActor
final class SBOnboardingLanguageCopyTests: XCTestCase {
  private let voiceLanguagesKey = "voiceAssistantLanguages"

  override func setUp() {
    super.setUp()
    // omi-test-quality: shared-defaults -- integration: AssistantSettings is a singleton over standard defaults
    UserDefaults.standard.removeObject(forKey: voiceLanguagesKey)
  }

  override func tearDown() {
    // omi-test-quality: shared-defaults -- integration: AssistantSettings is a singleton over standard defaults
    UserDefaults.standard.removeObject(forKey: voiceLanguagesKey)
    super.tearDown()
  }

  func testLanguagePickerCopyExplainsTheSpokenLanguagePreference() {
    XCTAssertEqual(SBOnboardingLanguageCopy.question, "What language should Omi listen and reply in?")
    XCTAssertEqual(SBOnboardingLanguageCopy.detectedLanguageDetail, "· detected from your Mac")
    XCTAssertEqual(SBOnboardingLanguageCopy.continueAction(for: "English"), "Continue in English")
    XCTAssertEqual(SBOnboardingLanguageCopy.changeSpokenLanguageAction, "Change spoken language")
  }

  func testDetectedLanguageDetailIsShownOnlyForAMacLocalePrefill() {
    let model = SBOnboardingModel(appState: AppState(), chatProvider: ChatProvider(), onComplete: nil)

    model.prefillDetectedLanguage(from: "es")

    XCTAssertEqual(model.languageDraft, "Spanish")
    XCTAssertTrue(model.languageIsDetectedFromMac)
  }

  func testExistingLanguageDraftIsNotRelabeledAsMacDetected() {
    let model = SBOnboardingModel(appState: AppState(), chatProvider: ChatProvider(), onComplete: nil)
    model.languageDraft = "English"

    model.prefillDetectedLanguage(from: "es")

    XCTAssertEqual(model.languageDraft, "English")
    XCTAssertFalse(model.languageIsDetectedFromMac)
  }

  func testOnboardingDefaultsToMacLanguage() {
    let model = SBOnboardingModel(appState: AppState(), chatProvider: ChatProvider(), onComplete: nil)

    model.rehydrateDrafts()
    model.prefillDetectedLanguage(from: "pt")

    XCTAssertEqual(model.languageDraft, "Portuguese")
    XCTAssertTrue(model.languageIsDetectedFromMac)
  }

  func testOnboardingPreservesExplicitLanguage() {
    AssistantSettings.shared.voiceLanguages = ["fr"]
    let model = SBOnboardingModel(appState: AppState(), chatProvider: ChatProvider(), onComplete: nil)

    model.rehydrateDrafts()
    model.prefillDetectedLanguage(from: "pt")

    XCTAssertEqual(model.languageDraft, "French")
    XCTAssertFalse(model.languageIsDetectedFromMac)
  }
}
