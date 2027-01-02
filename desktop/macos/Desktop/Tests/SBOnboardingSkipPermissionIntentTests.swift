import XCTest

@testable import Omi_Computer

/// Skip must be a durable off for the skipped capability's automatic path.
///
/// Regression coverage for the "skipped/denied macOS onboarding permissions must not
/// auto-reprompt" contract (#12695): the mic skip writes `audioRecordingMode == .off`
/// so launch/restore never starts (and prompts), the screen skip writes
/// `screenAnalysisEnabled == false` so completion stops force-enabling Rewind, and the
/// accessibility skip records a marker the sidebar reads instead of pulsing a
/// deliberate skip as "denied".
@MainActor
final class SBOnboardingSkipPermissionIntentTests: XCTestCase {
  private var savedDefaults: [String: Any?] = [:]

  override func setUp() async throws {
    let defaults = UserDefaults.standard
    for key in [
      AssistantSettings.audioRecordingModeDefaultsKey,
      AssistantSettings.lastEnabledAudioRecordingModeDefaultsKey,
      AssistantSettings.recordingModeHolderDefaultsKey, AssistantSettings.keptRecordingModesDefaultsKey,
      DefaultsKey.screenAnalysisEnabled.rawValue,
      DefaultsKey.screenAnalysisHeldOffByUser.rawValue,
      DefaultsKey.onboardingAccessibilitySkipped.rawValue,
      DefaultsKey.onboardingSystemAudioSkipped.rawValue,
      DefaultsKey.disableSystemAudioCapture.rawValue,
      DefaultsKey.onboardingMicTurnedRecordingOff.rawValue,
      DefaultsKey.hasCompletedOnboarding.rawValue, OnboardingFlow.completionOwnerKey, "onboardingJustCompleted",
      "postOnboardingPromptSuggestions", "showPostOnboardingPromptPopup", "dismissedPostOnboardingPromptSuggestions",
    ] {
      savedDefaults[key] = defaults.object(forKey: key)
      defaults.removeObject(forKey: key)
    }
  }

  override func tearDown() async throws {
    let defaults = UserDefaults.standard
    for (key, value) in savedDefaults {
      if let value {
        defaults.set(value, forKey: key)
      } else {
        defaults.removeObject(forKey: key)
      }
    }
  }

  private let appState = AppState()

  private func makeModel() -> SBOnboardingModel {
    // These tests exercise onboarding's persisted intent, not the app-wide
    // observer that starts capture when that intent changes. Remove it from
    // this fixture so allowing the mic cannot reach real TCC/CoreAudio APIs.
    if let observer = appState.audioRecordingModeObserver {
      NotificationCenter.default.removeObserver(observer)
      appState.audioRecordingModeObserver = nil
    }

    // The model holds `appState` unowned, so the test must keep the AppState
    // alive for the model's whole lifetime.
    return SBOnboardingModel(appState: appState, chatProvider: ChatProvider(), onComplete: nil)
  }

  // MARK: - Microphone skip

  func testSkipMicWritesDurableOffForTheAutomaticListeningPath() {
    let model = makeModel()
    model.step = .mic
    model.micState = .ask

    model.answerMic()

    XCTAssertEqual(
      AssistantSettings.shared.audioRecordingMode, .off,
      "A mic skip must leave the persisted listening intent off so no automatic restore starts (and prompts)")
    XCTAssertFalse(
      PersistedCaptureLaunchPolicy.shouldStartTranscription(
        intentEnabled: AssistantSettings.shared.audioRecordingMode != .off,
        isTranscribing: false,
        micPermissionAuthorized: false),
      "Restore policy must not attempt a start after a mic skip")
  }

  func testAllowMicAfterAnEarlierSkipRestoresANonOffMode() {
    let model = makeModel()
    AssistantSettings.shared.audioRecordingMode = .always
    model.step = .mic
    model.micState = .ask
    model.answerMic()
    XCTAssertEqual(AssistantSettings.shared.audioRecordingMode, .off)
    model.step = .mic
    model.micState = .on

    model.answerMic()

    XCTAssertEqual(
      AssistantSettings.shared.audioRecordingMode, .always,
      "Going Back and allowing the mic must not leave an earlier skip's durable off in place")
  }

  func testAllowMicKeepsAnOffChosenAfterAnEarlierSkip() {
    let model = makeModel()
    AssistantSettings.shared.audioRecordingMode = .always
    model.step = .mic
    model.micState = .ask
    model.answerMic()
    // In the menu bar, while setup is still open.
    AssistantSettings.shared.audioRecordingMode = .onlyMeetings
    AssistantSettings.shared.audioRecordingMode = .off
    model.step = .mic
    model.micState = .on

    model.answerMic()

    XCTAssertEqual(AssistantSettings.shared.audioRecordingMode, .off)
  }

  func testAnOffFromASkipStaysOnceSetupIsFinished() {
    let model = makeModel()
    AssistantSettings.shared.audioRecordingMode = .always
    model.step = .mic
    model.micState = .ask
    model.answerMic()

    model.finishOnboardingHandoff(clearOnboardingChatFlag: true)

    XCTAssertEqual(AssistantSettings.shared.audioRecordingMode, .off)
    XCTAssertFalse(UserDefaults.standard.bool(forKey: .onboardingMicTurnedRecordingOff), "A later setup can't undo it")
  }

  func testAllowMicKeepsAnOffFromBeforeThisSetup() {
    let model = makeModel()
    AssistantSettings.shared.audioRecordingMode = .off
    for micState in [SBOnboardingModel.PermState.on, .ask, .on] {
      model.step = .mic
      model.micState = micState

      model.answerMic()

      XCTAssertEqual(
        AssistantSettings.shared.audioRecordingMode, .off,
        "The microphone was granted long before; nobody asked to record")
    }
  }

  func testSkippingSetupNamesTheModeOnceTheWindowCanBeRead() {
    let model = makeModel()
    let settings = AssistantSettings.shared
    for (mode, line) in [
      (AssistantSettings.AudioRecordingMode.onlyMeetings, "Audio recording: Only Meetings"),
      (.always, "Audio recording: Always On"), (.off, "Audio recording: Off"),
    ] {
      settings.audioRecordingMode = mode
      let before = OmiToastCenter.shared.current
      model.skip()
      XCTAssertEqual(OmiToastCenter.shared.current, before, "The window is still invisible")

      OmiToastCenter.shared.tellRecordingModeIfOwed()
      XCTAssertEqual(OmiToastCenter.shared.current?.message, line)

      let told = OmiToastCenter.shared.current
      OmiToastCenter.shared.tellRecordingModeIfOwed()
      XCTAssertEqual(OmiToastCenter.shared.current, told, "Once")
    }
  }

  func testSetupThatIsResetLaterDoesNotOfferTheModeFromTheLastSignIn() async {
    let owner = RuntimeOwnerAuthorityTestFixture()
    await owner.establish(authOwnerID: "a")
    let model = makeModel()
    let settings = AssistantSettings.shared
    settings.audioRecordingMode = .always
    settings.handOverAudioRecordingMode(from: "a", to: nil)
    settings.handOverAudioRecordingMode(from: nil, to: "a")
    XCTAssertEqual(model.keptRecordingMode, .always)

    model.finishOnboardingHandoff(clearOnboardingChatFlag: true)

    XCTAssertNil(model.keptRecordingMode)
    XCTAssertEqual(settings.audioRecordingMode, .always, "The mode in place stays")
    settings.audioRecordingMode = .onlyMeetings
    settings.handOverAudioRecordingMode(from: "a", to: nil)
    XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .onlyMeetings, "The next sign-out keeps the newest one")
    await owner.restore()
  }

  // MARK: - Screen skip

  func testSkipScreenLeavesScreenAnalysisIntentOff() {
    let model = makeModel()
    model.step = .screen
    model.scrState = .ask

    model.answerScreen()

    XCTAssertFalse(
      AssistantSettings.shared.screenAnalysisEnabled,
      "A screen skip must record a durable off, not a forced-on capture intent")
  }

  func testAllowScreenKeepsScreenAnalysisIntentOn() {
    let model = makeModel()
    model.step = .screen
    model.scrState = .on

    model.answerScreen()

    XCTAssertTrue(AssistantSettings.shared.screenAnalysisEnabled)
  }

  func testScreenSkipSurvivesRemoteSyncAndAllowReleasesHold() {
    let model = makeModel()
    model.step = .screen
    model.scrState = .ask
    model.answerScreen()
    SettingsSyncManager.shared.applyRemoteSettings(
      AssistantSettingsResponse(shared: SharedAssistantSettingsResponse(screenAnalysisEnabled: true)))
    XCTAssertFalse(AssistantSettings.shared.screenAnalysisEnabled)
    XCTAssertFalse(SettingsSyncManager.shared.restoreScreenAnalysisDefaultForMigration())
    model.step = .screen
    model.scrState = .on
    model.answerScreen()
    XCTAssertFalse(SettingsSyncManager.shared.isScreenAnalysisHeldOffByUser)
    for enabled in [false, true] {
      SettingsSyncManager.shared.applyRemoteSettings(
        AssistantSettingsResponse(shared: SharedAssistantSettingsResponse(screenAnalysisEnabled: enabled)))
      XCTAssertEqual(AssistantSettings.shared.screenAnalysisEnabled, enabled)
    }
  }

  func testCompletionNeverForcesScreenAnalysisOnForASkippedGrant() {
    XCTAssertEqual(
      SBOnboardingModel.screenAnalysisIntentAtCompletion(
        intentEnabled: false, screenRecordingGranted: true),
      false,
      "A pre-existing TCC grant must not overwrite the user's explicit skip")
    XCTAssertEqual(
      SBOnboardingModel.screenAnalysisIntentAtCompletion(
        intentEnabled: true, screenRecordingGranted: false),
      false,
      "Intent alone cannot start capture without a live grant")
    XCTAssertEqual(
      SBOnboardingModel.screenAnalysisIntentAtCompletion(
        intentEnabled: true, screenRecordingGranted: true),
      true)
  }

  // MARK: - System audio skip

  func testExistingInstallWithoutSystemAudioSkipKeepsCaptureAvailable() {
    XCTAssertNil(UserDefaults.standard.object(forKey: DefaultsKey.onboardingSystemAudioSkipped.rawValue))
    XCTAssertTrue(appState.shouldCaptureSystemAudio)
    UserDefaults.standard.set(true, forKey: .disableSystemAudioCapture)
    XCTAssertFalse(appState.shouldCaptureSystemAudio)
  }

  func testSkipSystemAudioDisablesLaterAutomaticTapAttempts() {
    let model = makeModel()
    model.step = .systemAudio
    model.sysState = .ask

    model.answerSystemAudio()

    XCTAssertTrue(UserDefaults.standard.bool(forKey: .onboardingSystemAudioSkipped))
    XCTAssertFalse(appState.shouldCaptureSystemAudio)
  }

  func testAllowSystemAudioClearsAnEarlierSkip() {
    let model = makeModel()
    UserDefaults.standard.set(true, forKey: .onboardingSystemAudioSkipped)
    model.step = .systemAudio
    model.sysState = .on

    model.answerSystemAudio()

    XCTAssertFalse(UserDefaults.standard.bool(forKey: .onboardingSystemAudioSkipped))
    XCTAssertTrue(appState.shouldCaptureSystemAudio)
  }

  // MARK: - Files skip

  func testSkipFilesDoesNotStartAProtectedFolderScan() {
    var scanCalls = 0
    let model = SBOnboardingModel(
      appState: appState,
      chatProvider: ChatProvider(),
      fileScanRunner: { _ in
        scanCalls += 1
        return .complete(fileCount: 1, memoryCount: 1, deniedFolders: [])
      },
      onComplete: nil)
    model.step = .files
    model.fdaState = .ask

    model.answerFiles()

    XCTAssertEqual(scanCalls, 0)
    XCTAssertNil(model.localFileScanTask)
    // answerFiles guards on fdaState == .on and otherwise advances to .accessibility.
    // Asserting only that the step changed would pass on a wrong destination, or on a
    // restart back at .promise.
    XCTAssertEqual(model.step, .accessibility)
  }

  // MARK: - Accessibility skip marker

  func testSkipAccessibilityRecordsTheDurableSkipMarker() {
    let model = makeModel()
    model.step = .accessibility
    model.accState = .ask

    model.answerAccessibility()

    XCTAssertTrue(
      UserDefaults.standard.bool(forKey: .onboardingAccessibilitySkipped),
      "The sidebar needs a durable record that this user skipped, not lost, accessibility")
    XCTAssertFalse(
      SBOnboardingPermissionIntentPolicy.accessibilityDenied(
        hasCompletedOnboarding: true, accessibilityUsable: false, skippedInOnboarding: true),
      "A deliberate skip must not read as denied")
  }

  func testAllowAccessibilityClearsTheSkipMarker() {
    let model = makeModel()
    UserDefaults.standard.set(true, forKey: .onboardingAccessibilitySkipped)
    model.step = .accessibility
    model.accState = .on

    model.answerAccessibility()

    XCTAssertFalse(UserDefaults.standard.bool(forKey: .onboardingAccessibilitySkipped))
  }

  // MARK: - Sidebar denied projection

  func testScreenRecordingDeniedRequiresCaptureIntentOn() {
    // Intent on + grant missing = the user wants Rewind and macOS hasn't delivered.
    XCTAssertTrue(
      SBOnboardingPermissionIntentPolicy.screenRecordingDenied(
        hasCompletedOnboarding: true, screenAnalysisIntentEnabled: true, permissionGranted: false))
    // Skipped (intent off): not denied — the user's standing choice is off.
    XCTAssertFalse(
      SBOnboardingPermissionIntentPolicy.screenRecordingDenied(
        hasCompletedOnboarding: true, screenAnalysisIntentEnabled: false, permissionGranted: false))
    // Granted: never denied.
    XCTAssertFalse(
      SBOnboardingPermissionIntentPolicy.screenRecordingDenied(
        hasCompletedOnboarding: true, screenAnalysisIntentEnabled: true, permissionGranted: true))
    // Before onboarding completes there is no "denied" to report.
    XCTAssertFalse(
      SBOnboardingPermissionIntentPolicy.screenRecordingDenied(
        hasCompletedOnboarding: false, screenAnalysisIntentEnabled: true, permissionGranted: false))
  }

  func testAccessibilityDeniedKeepsLegacyMissingReadWithoutSkipMarker() {
    // Absent marker (pre-marker completions) keeps the previous missing-as-denied
    // read, so existing installs do not silently lose their sidebar warning.
    XCTAssertTrue(
      SBOnboardingPermissionIntentPolicy.accessibilityDenied(
        hasCompletedOnboarding: true, accessibilityUsable: false, skippedInOnboarding: false))
    XCTAssertFalse(
      SBOnboardingPermissionIntentPolicy.accessibilityDenied(
        hasCompletedOnboarding: true, accessibilityUsable: true, skippedInOnboarding: false))
  }
}
