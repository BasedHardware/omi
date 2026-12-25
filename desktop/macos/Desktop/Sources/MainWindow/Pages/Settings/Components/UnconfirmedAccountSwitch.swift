import OmiTheme
import SwiftUI

/// What a switch for an account setting may show. Until the account has answered there is no value,
/// and drawing the default would state a choice nobody read.
enum AccountSwitchPhase: Equatable {
  case loading
  case loadFailed
  case ready

  init(confirmed: Bool?, error: String?) {
    if confirmed != nil {
      self = .ready
    } else {
      self = error == nil ? .loading : .loadFailed
    }
  }
}

/// Stands where the switch goes while its value is unknown: a spinner, or Try Again.
struct UnconfirmedAccountSwitch: View {
  let title: String
  let phase: AccountSwitchPhase
  let identifier: String
  let retry: () -> Void

  var body: some View {
    if phase == .loadFailed {
      Button("Try Again", action: retry)
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        .accessibilityIdentifier("\(identifier).retry")
    } else {
      ProgressView()
        .controlSize(.small)
        .accessibilityLabel("Loading \(title)")
    }
  }
}

extension SettingsContentView {
  @ViewBuilder
  var storeRecordingsRow: some View {
    let title = "Store Recordings"
    let subtitle = "Allow Omi to store audio recordings of your conversations"
    let phase = AccountSwitchPhase(confirmed: savedRecordingPermissionEnabled, error: recordingPermissionError)
    if phase == .ready {
      privacyToggleRow(
        icon: "mic.fill", title: title, subtitle: subtitle, isOn: $recordingPermissionEnabled,
        errorText: recordingPermissionError
      ) { newValue in
        updateRecordingPermission(newValue)
      }
    } else {
      privacySettingRow(icon: "mic.fill", title: title, subtitle: subtitle, errorText: recordingPermissionError) {
        UnconfirmedAccountSwitch(title: title, phase: phase, identifier: "privacy.storerecordings") {
          Task { await loadRecordingPermission() }
        }
      }
    }
  }

  @ViewBuilder
  var dailySummarySwitch: some View {
    let phase = AccountSwitchPhase(confirmed: savedDailySummaryEnabled, error: dailySummaryEnabledError)
    if phase == .ready {
      Toggle("", isOn: $dailySummaryEnabled)
        .toggleStyle(OmiToggleStyle())
        .labelsHidden()
        .onChange(of: dailySummaryEnabled) { _, newValue in
          updateDailySummarySettings(enabled: newValue)
        }
    } else {
      UnconfirmedAccountSwitch(title: "Daily Summary", phase: phase, identifier: "notifications.dailysummary") {
        Task { await loadDailySummaryEnabled() }
      }
    }
  }

  func loadRecordingPermission() async {
    recordingPermissionError = nil
    do {
      let enabled = try await APIClient.shared.getRecordingPermission().enabled
      recordingPermissionEnabled = enabled
      savedRecordingPermissionEnabled = enabled
    } catch {
      logError("Settings: failed to load recording permission", error: error)
      recordingPermissionError = "Couldn't load this setting."
    }
  }

  func loadDailySummaryEnabled() async {
    dailySummaryEnabledError = nil
    do {
      let settings = try await APIClient.shared.getDailySummarySettings()
      dailySummaryHour = settings.hour
      dailySummaryTime = SettingsControlMetrics.dailySummaryDate(forHour: settings.hour, referenceDate: Date())
      savedDailySummaryDepth = settings.depth
      dailySummaryDepth = settings.depth
      dailySummaryEnabled = settings.enabled
      savedDailySummaryEnabled = settings.enabled
    } catch {
      logError("Settings: failed to load daily summary", error: error)
      dailySummaryEnabledError = "Couldn't load this setting."
    }
  }
}
