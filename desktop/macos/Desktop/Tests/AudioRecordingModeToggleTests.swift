import XCTest

@testable import Omi_Computer

@MainActor
final class AudioRecordingModeToggleTests: XCTestCase {
  private func withSettings(_ body: (AudioRecordingModePreference) -> Void) {
    let suite = "AudioRecordingModeToggleTests.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    body(AudioRecordingModePreference(defaults: defaults))
  }

  func testAlwaysSurvivesOffOn() {
    withSettings { settings in
      settings.mode = .always
      settings.setEnabled(false)
      XCTAssertEqual(settings.mode, .off)
      settings.setEnabled(true)
      XCTAssertEqual(settings.mode, .always)
    }
  }

  func testExistingAlwaysSelectionIsRememberedOnFirstDisableAfterUpgrade() {
    withSettings { settings in
      settings.defaults.set("always", forKey: AudioRecordingModePreference.modeKey)
      settings.setEnabled(false)
      settings.setEnabled(true)
      XCTAssertEqual(settings.mode, .always)
    }
  }

  func testOnlyMeetingsSurvivesRepeatedDisable() {
    withSettings { settings in
      settings.mode = .onlyMeetings
      settings.setEnabled(false)
      settings.setEnabled(false)
      settings.setEnabled(true)
      XCTAssertEqual(settings.mode, .onlyMeetings)
    }
  }

  func testRepeatedDisableDoesNotForgetAlways() {
    withSettings { settings in
      settings.mode = .always
      settings.setEnabled(false)
      settings.setEnabled(false)
      settings.setEnabled(true)
      XCTAssertEqual(settings.mode, .always)
    }
  }

  func testEnableDoesNotReplaceAnActiveAlwaysSelection() {
    withSettings { settings in
      settings.mode = .always
      settings.setEnabled(true)
      XCTAssertEqual(settings.mode, .always)
    }
  }

  func testExplicitModeChangeUpdatesResumeChoice() {
    withSettings { settings in
      settings.mode = .always
      settings.mode = .onlyMeetings
      settings.setEnabled(false)
      settings.setEnabled(true)
      XCTAssertEqual(settings.mode, .onlyMeetings)
    }
  }

  func testResumeUsesPersistedChoiceWithoutAnInMemoryHistory() {
    withSettings { settings in
      // These are the preferences available to a new process launched while recording is off.
      settings.defaults.set("off", forKey: AudioRecordingModePreference.modeKey)
      settings.defaults.set("always", forKey: AudioRecordingModePreference.lastEnabledModeKey)
      let relaunched = AudioRecordingModePreference(defaults: settings.defaults)
      relaunched.setEnabled(true)
      XCTAssertEqual(relaunched.mode, .always)
    }
  }

  func testMissingOrInvalidResumeChoiceKeepsExistingDefault() {
    withSettings { settings in
      for raw in [nil, "garbage", "off"] as [String?] {
        settings.defaults.set("off", forKey: AudioRecordingModePreference.modeKey)
        if let raw {
          settings.defaults.set(raw, forKey: AudioRecordingModePreference.lastEnabledModeKey)
        } else {
          settings.defaults.removeObject(forKey: AudioRecordingModePreference.lastEnabledModeKey)
        }
        settings.setEnabled(true)
        XCTAssertEqual(settings.mode, .onlyMeetings)
      }
    }
  }

  func testResumeChoiceDoesNotEnableCaptureWhileOff() {
    withSettings { settings in
      settings.mode = .always
      settings.setEnabled(false)
      XCTAssertEqual(settings.resumedMode, .always)
      XCTAssertEqual(settings.mode, .off)
    }
  }
}
