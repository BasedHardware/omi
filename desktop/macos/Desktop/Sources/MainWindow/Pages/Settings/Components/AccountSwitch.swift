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

/// Where a setting's switch would be when its value could not be read. As tall as the switch, so the
/// row keeps its height.
struct SettingLoadFailure: View {
  let identifier: String
  let retry: () -> Void

  var body: some View {
    HStack(spacing: OmiSpacing.xs) {
      Text("Couldn't load")
        .scaledFont(size: OmiType.caption)
        .foregroundStyle(Ink.secondary)
      OmiIconButton("arrow.clockwise", help: GlassPageState.retryTitle, size: .compact, action: retry)
        .accessibilityIdentifier("\(identifier).retry")
    }
  }
}

/// A switch for an account setting: a spinner or a quiet retry while its value is unknown, and locked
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
      SettingLoadFailure(identifier: identifier, retry: retry)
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
      subtitle: "Allow Omi to store audio recordings of your conversations",
      errorText: savedRecordingPermissionEnabled == nil ? nil : recordingPermissionError
    ) {
      AccountSwitch(
        title: "Store Recordings",
        phase: AccountSwitchPhase(confirmed: savedRecordingPermissionEnabled, error: recordingPermissionError),
        isSaving: recordingPermissionSaving, isOn: recordingPermissionEnabled, identifier: "privacy.storerecordings",
        onTap: updateRecordingPermission, retry: reloadFailedAccountSettings)
    }
    .task { await loadRecordingPermission() }
  }

  var dailySummarySwitch: some View {
    HStack(spacing: 0) {
      AccountSwitch(
        title: "Daily Summary",
        phase: AccountSwitchPhase(confirmed: savedDailySummaryEnabled, error: dailySummaryEnabledError),
        isSaving: dailySummaryEnabledSaving, isOn: dailySummaryEnabled, identifier: "notifications.dailysummary",
        onTap: { updateDailySummarySettings(enabled: $0) }, retry: reloadFailedAccountSettings)
    }
    .task { await loadDailySummaryEnabled() }
  }

  /// The settings on this page fail together, so one retry loads every one that did.
  func reloadFailedAccountSettings() {
    if savedRecordingPermissionEnabled == nil, recordingPermissionError != nil {
      recordingPermissionError = nil
      Task { await loadRecordingPermission() }
    }
    if savedDailySummaryEnabled == nil, dailySummaryEnabledError != nil {
      dailySummaryEnabledError = nil
      Task { await loadDailySummaryEnabled() }
    }
    if privateCloudSyncPhase == .loadFailed { loadPrivateCloudSync() }
  }
}
