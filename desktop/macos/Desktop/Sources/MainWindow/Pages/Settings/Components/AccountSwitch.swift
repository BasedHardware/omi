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

/// A switch for an account setting: a spinner or Try Again while its value is unknown, and locked
/// while a save runs, so two taps can never be two saves on their way at once.
struct AccountSwitch: View {
  let title: String
  let phase: AccountSwitchPhase
  let isSaving: Bool
  let isOn: Bool
  let identifier: String
  /// The person's own tap. A value that a read or a failed save puts back never comes through here.
  let onTap: (Bool) -> Void
  let retry: () -> Void

  var body: some View {
    switch phase {
    case .loading:
      ProgressView()
        .controlSize(.small)
        .accessibilityLabel("Loading \(title)")
    case .loadFailed:
      Button("Try Again", action: retry)
        .buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        .accessibilityIdentifier("\(identifier).retry")
    case .ready:
      Toggle("", isOn: Binding(get: { isOn }, set: { if !isSaving { onTap($0) } }))
        .toggleStyle(OmiToggleStyle())
        .labelsHidden()
        .disabled(isSaving)
        .accessibilityLabel(title)
    }
  }
}

extension SettingsContentView {
  var storeRecordingsRow: some View {
    privacySettingRow(
      icon: "mic.fill", title: "Store Recordings",
      subtitle: "Allow Omi to store audio recordings of your conversations", errorText: recordingPermissionError
    ) {
      AccountSwitch(
        title: "Store Recordings",
        phase: AccountSwitchPhase(confirmed: savedRecordingPermissionEnabled, error: recordingPermissionError),
        isSaving: recordingPermissionSaving, isOn: recordingPermissionEnabled, identifier: "privacy.storerecordings",
        onTap: updateRecordingPermission
      ) {
        recordingPermissionError = nil
        Task { await loadRecordingPermission() }
      }
    }
    .task { await loadRecordingPermission() }
  }

  var dailySummarySwitch: some View {
    HStack(spacing: 0) {
      AccountSwitch(
        title: "Daily Summary",
        phase: AccountSwitchPhase(confirmed: savedDailySummaryEnabled, error: dailySummaryEnabledError),
        isSaving: dailySummaryEnabledSaving, isOn: dailySummaryEnabled, identifier: "notifications.dailysummary",
        onTap: { updateDailySummarySettings(enabled: $0) }
      ) {
        dailySummaryEnabledError = nil
        Task { await loadDailySummaryEnabled() }
      }
    }
    .task { await loadDailySummaryEnabled() }
  }
}
