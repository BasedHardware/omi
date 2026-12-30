import XCTest

@testable import Omi_Computer

/// Turning audio recording off and on again from an on/off control must bring back the mode the
/// person had, not Only Meetings.
@MainActor
final class AudioRecordingModeRestoreTests: XCTestCase {
  private let modeKey = AssistantSettings.audioRecordingModeDefaultsKey
  private let lastKey = AssistantSettings.lastEnabledAudioRecordingModeDefaultsKey
  private var savedMode: AssistantSettings.AudioRecordingMode = .onlyMeetings
  private var savedLast: String?
  private var settings: AssistantSettings { .shared }

  override func setUp() async throws {
    savedMode = settings.audioRecordingMode
    savedLast = UserDefaults.standard.string(forKey: lastKey)
  }

  override func tearDown() async throws {
    settings.audioRecordingMode = savedMode
    // omi-test-quality: shared-defaults -- integration: AssistantSettings reads standard defaults
    UserDefaults.standard.set(savedLast, forKey: lastKey)
  }

  func testAlwaysComesBackAfterOffAndOn() {
    settings.audioRecordingMode = .always
    settings.audioRecordingMode = .off
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .always)
    settings.audioRecordingMode = settings.audioRecordingModeWhenEnabled
    XCTAssertEqual(settings.audioRecordingMode, .always)
  }

  func testMenuBarAndNotchControlRestoresAlways() throws {
    try XCTSkipIf(AppState.isPaywalledEffective, "the paywall refuses before the mode is written")
    try XCTSkipIf(
      AppState.current != nil && !AudioCaptureService.checkPermission(), "would raise the microphone prompt")
    settings.audioRecordingMode = .always
    XCTAssertEqual(SystemCaptureControls.setAudioRecording(false), .disabled)
    XCTAssertEqual(settings.audioRecordingMode, .off)
    XCTAssertEqual(SystemCaptureControls.setAudioRecording(true), .enabled)
    XCTAssertEqual(settings.audioRecordingMode, .always)
  }

  func testEnablingWhileAlwaysStaysAlways() {
    settings.audioRecordingMode = .always
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .always)
  }

  func testTheLastChoiceWinsOverAnOlderAlways() {
    settings.audioRecordingMode = .always
    settings.audioRecordingMode = .onlyMeetings
    settings.audioRecordingMode = .off
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .onlyMeetings)
  }

  /// The Settings and top bar pickers write their `@AppStorage` value before the setter runs.
  func testAlwaysIsRememberedWhenAPickerTurnedItOff() {
    settings.audioRecordingMode = .always
    // omi-test-quality: shared-defaults -- integration: AssistantSettings reads standard defaults
    UserDefaults.standard.set("off", forKey: modeKey)
    settings.audioRecordingMode = .off
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .always)
  }

  /// Sign-out removes both keys, so the next account starts from Only Meetings.
  func testNothingRememberedMeansOnlyMeetings() {
    settings.audioRecordingMode = .always
    settings.audioRecordingMode = .off
    // omi-test-quality: shared-defaults -- integration: AssistantSettings reads standard defaults
    UserDefaults.standard.removeObject(forKey: lastKey)
    XCTAssertEqual(settings.audioRecordingModeWhenEnabled, .onlyMeetings)
  }
}
