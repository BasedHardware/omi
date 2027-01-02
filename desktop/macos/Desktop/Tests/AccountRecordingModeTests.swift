import Combine
import XCTest

@testable import Omi_Computer

/// The recording mode belongs to the account. Signing out and in again must not quietly turn
/// Always On into Only Meetings, and nobody gets the mode another account chose.
@MainActor
final class AccountRecordingModeTests: XCTestCase {
  private static let keys = [
    AssistantSettings.audioRecordingModeDefaultsKey, AssistantSettings.lastEnabledAudioRecordingModeDefaultsKey,
    AssistantSettings.recordingModeHolderDefaultsKey, AssistantSettings.keptRecordingModesDefaultsKey,
    DefaultsKey.hasCompletedOnboarding.rawValue, OnboardingFlow.completionOwnerKey,
    DefaultsKey.onboardingMicTurnedRecordingOff.rawValue, DefaultsKey.acceptedAccountDeletionOwnerId.rawValue,
  ]
  // omi-test-quality: shared-defaults -- integration: AssistantSettings reads standard defaults
  private let defaults = UserDefaults.standard
  private var saved: [String: Any] = [:]
  private var settings: AssistantSettings { .shared }

  override func setUp() async throws {
    for key in Self.keys {
      saved[key] = defaults.persistentValue(forKey: key)
      defaults.removeObject(forKey: key)
    }
  }

  override func tearDown() async throws {
    for key in Self.keys { defaults.set(saved[key], forKey: key) }
    saved = [:]
  }

  private func change(_ previousOwner: String?, _ nextOwner: String?) {
    settings.handOverAudioRecordingMode(from: previousOwner, to: nextOwner)
  }

  func testEachAccountGetsItsOwnModeBack() {
    change("a", "a")
    settings.audioRecordingMode = .always
    change("a", nil)
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings, "nobody is signed in")

    change(nil, "b")
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings, "the second account has not chosen yet")
    XCTAssertNil(settings.keptAudioRecordingMode(of: "b"))
    settings.audioRecordingMode = .off
    change("b", nil)

    change(nil, "a")
    XCTAssertEqual(settings.audioRecordingMode, .always)
    change("a", "b")
    XCTAssertEqual(settings.audioRecordingMode, .off, "without a sign-out in between")
  }

  func testAnOnOffControlStillKnowsTheModeInUseBefore() {
    settings.audioRecordingMode = .always
    settings.audioRecordingMode = .off
    change("a", nil)
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .onlyMeetings)

    change(nil, "a")
    XCTAssertEqual(settings.audioRecordingMode, .off)
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .always)
  }

  func testAModeFromBeforeAccountsHadTheirOwnStaysWithWhoChoseIt() {
    // The session of the first account ended in an earlier version, which kept its mode in place.
    settings.audioRecordingMode = .always
    defaults.set(true, forKey: DefaultsKey.hasCompletedOnboarding.rawValue)
    OnboardingFlow.markCompleted(for: "a")

    change(nil, "b")
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings)
    change("b", nil)
    change(nil, "a")
    XCTAssertEqual(settings.audioRecordingMode, .always)
  }

  func testAModeOfNobodyKnownIsGivenToNobody() {
    settings.audioRecordingMode = .always
    change(nil, "a")
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings)
    XCTAssertNil(settings.keptAudioRecordingMode(of: "a"))
  }

  func testAnInterruptedChangeIsFinishedAtTheNextStart() {
    change("a", "a")
    settings.audioRecordingMode = .always
    // The app quit after the second account was saved and before the modes were exchanged.
    change("b", "b")
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings)
    XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .always)
  }

  func testAnExchangeCutShortAnywhereLosesNoMode() {
    for target in ["b", nil] {
      change("b", "b")
      settings.audioRecordingMode = .off
      change("b", "a")
      settings.audioRecordingMode = .always

      // What a quit after each of the writes would leave behind.
      var left: [[String: Any]] = []
      let changes = NotificationCenter.default.publisher(for: UserDefaults.didChangeNotification)
      let watching = changes.sink { [defaults] _ in
        left.append(Self.keys.reduce(into: [:]) { $0[$1] = defaults.persistentValue(forKey: $1) })
      }
      change("a", target)
      watching.cancel()
      XCTAssertGreaterThan(left.count, 2)

      for state in left {
        for next in ["a", "b", nil] {
          for key in Self.keys { defaults.set(state[key], forKey: key) }
          change(next, next)
          change(next, nil)
          XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .always)
          XCTAssertEqual(settings.keptAudioRecordingMode(of: "b"), .off)
        }
      }
    }
  }

  func testAfterAnUpdateTheModeStaysWithWhoFinishedSetup() {
    for windowCameFirst in [false, true] {
      for key in Self.keys { defaults.removeObject(forKey: key) }
      settings.audioRecordingMode = .always
      defaults.set(true, forKey: DefaultsKey.hasCompletedOnboarding.rawValue)
      OnboardingFlow.markCompleted(for: "a")

      // The window notices that setup belongs to another account, and forgets whose it was.
      if windowCameFirst { OnboardingFlow.reconcileCompletionOwner(currentOwnerID: "b") }
      change("b", "b")

      XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings, "the first account chose Always On")
      XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .always)
      XCTAssertNil(settings.keptAudioRecordingMode(of: "b"))
    }
  }

  func testAfterAnUpdateAnAccountStillInSetupTakesOverNoRecording() {
    settings.audioRecordingMode = .always  // Perhaps of an account that was here before.
    change("b", "b")
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings)
  }

  func testAfterAnUpdateAnAccountStillInSetupKeepsOnlyAnOff() {
    settings.audioRecordingMode = .always  // Perhaps of an account that was here before.
    settings.audioRecordingMode = .off
    change("b", "b")
    XCTAssertEqual(settings.audioRecordingMode, .off)
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .onlyMeetings)
  }

  func testSetupLeftHalfwayKeepsTheModeFromBeforeItAndDoesNotReachTheNextAccount() {
    change("b", "b")
    settings.audioRecordingMode = .off
    change("b", "a")
    settings.audioRecordingMode = .always
    // The first account skips the microphone, and its session ends before setup does.
    settings.audioRecordingMode = .off
    defaults.set(true, forKey: DefaultsKey.onboardingMicTurnedRecordingOff.rawValue)
    change("a", "b")

    XCTAssertEqual(settings.audioRecordingMode, .off)
    XCTAssertFalse(
      defaults.bool(forKey: DefaultsKey.onboardingMicTurnedRecordingOff.rawValue),
      "The second account turned recording off by itself")
    XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .always)
  }

  func testAnAccountThatFinishedSetupHasNoOldModeToOfferLater() {
    defaults.set(true, forKey: DefaultsKey.hasCompletedOnboarding.rawValue)
    OnboardingFlow.markCompleted(for: "a")
    change("a", "a")
    settings.audioRecordingMode = .always
    change("a", "b")
    XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .always)
    change("b", "a")
    XCTAssertEqual(settings.audioRecordingMode, .always)
    XCTAssertNil(settings.keptAudioRecordingMode(of: "a"))
  }

  func testADeletedAccountLeavesNoMode() {
    settings.audioRecordingMode = .always
    change("a", nil)
    XCTAssertEqual(settings.keptAudioRecordingMode(of: "a"), .always)
    change(nil, "a")
    defaults.set("a", forKey: DefaultsKey.acceptedAccountDeletionOwnerId.rawValue)
    change("a", nil)
    XCTAssertNil(settings.keptAudioRecordingMode(of: "a"))
    defaults.removeObject(forKey: DefaultsKey.acceptedAccountDeletionOwnerId.rawValue)
    change(nil, "a")
    XCTAssertEqual(settings.audioRecordingMode, .onlyMeetings)
    XCTAssertEqual(defaults.dictionary(forKey: AssistantSettings.keptRecordingModesDefaultsKey)?.count, 0)
  }

  func testAChangeOfAccountDoesNotStartRecording() async {
    settings.audioRecordingMode = .always
    change("a", nil)
    await Task { @MainActor in }.value
    let announced = expectation(forNotification: .audioRecordingModeDidChange, object: nil)
    announced.isInverted = true

    change(nil, "a")

    await fulfillment(of: [announced], timeout: 0.3)
    XCTAssertEqual(settings.audioRecordingMode, .always)
  }

  func testTheOwnerTransitionExchangesTheModes() async throws {
    let userDir = try await RewindStorageTestIsolation.setUp(userIdPrefix: "recording-mode").userDir
    let owner = RuntimeOwnerAuthorityTestFixture()
    await owner.establish(authOwnerID: "a")
    change("a", "a")
    settings.audioRecordingMode = .always

    for next in ["b", "a"] {
      let publish: @Sendable (UserDefaults) -> Void = { $0.set(next, forKey: .authUserId) }
      try await RuntimeOwnerIdentity.performEffectiveOwnerTransition(
        plannedNextOwner: { _, _ in next },
        quiesceCapture: {}, quiesceVoice: { _, _ in }, revokeKernelOwner: { _, _ in },
        prepareLocalStorageTransition: { _, _ in }, ownerDidChange: {}, publish)
      XCTAssertEqual(settings.audioRecordingMode, next == "a" ? .always : .onlyMeetings)
    }

    await owner.restore()
    await RewindStorageTestIsolation.tearDown(userDir: userDir)
  }
}

extension UserDefaults {
  /// Without the registered defaults.
  fileprivate func persistentValue(forKey key: String) -> Any? {
    CFPreferencesCopyValue(
      key as CFString, kCFPreferencesCurrentApplication, kCFPreferencesCurrentUser, kCFPreferencesAnyHost)
  }
}
