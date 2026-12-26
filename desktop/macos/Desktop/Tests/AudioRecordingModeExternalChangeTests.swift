import Combine
import XCTest

@testable import Omi_Computer

/// The recording mode can be written around `AssistantSettings`, for example by `defaults write`
/// from a home automation (#27359). Capture must follow that write, not just the status icon.
@MainActor
final class AudioRecordingModeExternalChangeTests: XCTestCase {
  private let key = AssistantSettings.audioRecordingModeDefaultsKey
  private var savedMode: AssistantSettings.AudioRecordingMode = .onlyMeetings

  override func setUp() async throws {
    savedMode = AssistantSettings.shared.audioRecordingMode
  }

  override func tearDown() async throws {
    AssistantSettings.shared.audioRecordingMode = savedMode
  }

  func testModeWrittenAroundTheSetterIsAnnounced() async {
    AssistantSettings.shared.audioRecordingMode = .onlyMeetings
    let announced = expectation(forNotification: .audioRecordingModeDidChange, object: nil)

    // omi-test-quality: shared-defaults -- integration: the mode observer watches standard defaults
    UserDefaults.standard.set("off", forKey: key)

    await fulfillment(of: [announced], timeout: 5)
    XCTAssertEqual(AssistantSettings.shared.audioRecordingMode, .off)
  }

  func testSetterAnnouncesOnceEvenAfterTheBindingWroteTheSameMode() async {
    AssistantSettings.shared.audioRecordingMode = .onlyMeetings
    let count = AnnouncementCount()

    // The Settings and top bar pickers write their `@AppStorage` value, then the setter.
    // omi-test-quality: shared-defaults -- integration: the mode observer watches standard defaults
    UserDefaults.standard.set("off", forKey: key)
    AssistantSettings.shared.audioRecordingMode = .off
    await drainMainActor()

    XCTAssertEqual(count.value, 1)
  }

  func testRemovingTheKeyOnSignOutDoesNotAnnounceTheDefaultMode() async {
    AssistantSettings.shared.audioRecordingMode = .off
    let count = AnnouncementCount()

    // omi-test-quality: shared-defaults -- integration: the mode observer watches standard defaults
    UserDefaults.standard.removeObject(forKey: key)
    await drainMainActor()

    XCTAssertEqual(AssistantSettings.shared.audioRecordingMode, .onlyMeetings)
    XCTAssertEqual(count.value, 0, "A sign-out reset must not start recording")
  }

  /// Local writes deliver KVO synchronously, so the observer's main-actor task is already queued
  /// ahead of this one.
  private func drainMainActor() async {
    await Task { @MainActor in }.value
  }
}

@MainActor
private final class AnnouncementCount {
  private(set) var value = 0
  private var subscription: AnyCancellable?

  init() {
    subscription = NotificationCenter.default.publisher(for: .audioRecordingModeDidChange)
      .sink { [weak self] _ in MainActor.assumeIsolated { self?.value += 1 } }
  }
}
