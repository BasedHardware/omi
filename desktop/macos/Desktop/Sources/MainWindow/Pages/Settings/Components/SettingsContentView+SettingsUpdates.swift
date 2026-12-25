import Sparkle
import SwiftUI
import UniformTypeIdentifiers
import WebKit

extension SettingsContentView {
  func openURLInDefaultBrowser(_ url: URL) {
    if let appURL = NSWorkspace.shared.urlForApplication(toOpen: url) {
      let configuration = NSWorkspace.OpenConfiguration()
      configuration.activates = true
      NSWorkspace.shared.open([url], withApplicationAt: appURL, configuration: configuration) {
        _, error in
        if let error {
          NSLog(
            "OMI SETTINGS: Failed to open browser URL %@: %@", url.absoluteString,
            error.localizedDescription)
          NSWorkspace.shared.open(url)
        }
      }
      return
    }

    NSWorkspace.shared.open(url)
  }

  /// The sign-in a save was tapped in. A tap while the account is changing has none, and must fail.
  private func signIn(
    _ authorization: RuntimeOwnerAuthorizationSnapshot?
  ) throws -> RuntimeOwnerAuthorizationSnapshot {
    guard let authorization else { throw AuthError.userChangedDuringRequest }
    return authorization
  }

  func updateDailySummarySettings(enabled: Bool? = nil, hour: Int? = nil) {
    let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    guard let enabled else {
      Task {
        do {
          try await APIClient.shared.updateDailySummarySettings(
            hour: hour, authorizationSnapshot: signIn(authorization))
          savedDailySummaryHour = hour
        } catch {
          logError("Failed to update daily summary settings", error: error)
          // A newer choice has its own save, and the next account has its own hour.
          guard let saved = savedDailySummaryHour, hour == dailySummaryHour,
            RuntimeOwnerIdentity.captureAuthorizationSnapshot() == authorization
          else { return }
          dailySummaryHour = saved
          dailySummaryTime = SettingsControlMetrics.dailySummaryDate(forHour: saved, referenceDate: Date())
          OmiToastCenter.shared.notice(
            "Couldn't save the recap time. Try again.", systemImage: "exclamationmark.triangle")
        }
      }
      return
    }

    dailySummaryEnabledError = nil
    dailySummaryEnabled = enabled
    dailySummaryEnabledSaving = true
    let save = AccountSwitchSync.dailySummary.save { isLatest in
      let outcome = await BooleanSettingSaver.save(
        enabled,
        description: "daily summary settings",
        lastConfirmed: { savedDailySummaryEnabled },
        write: {
          try await APIClient.shared.updateDailySummarySettings(
            enabled: $0, hour: hour, authorizationSnapshot: signIn(authorization))
        }
      )
      switch outcome {
      case .saved(let stored):
        savedDailySummaryEnabled = stored
      case .failed(let restore):
        guard isLatest() else { return }
        if let restore { dailySummaryEnabled = restore }
        dailySummaryEnabledError = "Couldn't save. Try again."
      }
    }
    Task {
      await save.value
      dailySummaryEnabledSaving = false
    }
  }

  func updateDailySummaryDepth(_ depth: DailySummaryDepth) {
    guard depth != savedDailySummaryDepth, !dailySummaryDepthSaving else { return }
    dailySummaryDepthSaving = true
    dailySummaryDepthRevision += 1
    dailySummaryDepthError = nil
    let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    Task {
      do {
        try await APIClient.shared.updateDailySummarySettings(
          depth: depth, authorizationSnapshot: signIn(authorization))
        savedDailySummaryDepth = depth
      } catch {
        logError("Failed to update daily summary depth", error: error)
        dailySummaryDepth = savedDailySummaryDepth
        dailySummaryDepthError = "Couldn't save recap depth. Choose a depth again."
      }
      dailySummaryDepthSaving = false
    }
  }

  func updateNotificationSettings(enabled: Bool? = nil, frequency: Int? = nil) {
    if let enabled {
      // Mirror locally so NotificationService suppresses/resumes proactive notifications
      // immediately when the master toggle flips, even before the backend round-trip completes.
      UserDefaults.standard.set(enabled, forKey: NotificationService.masterEnabledDefaultsKey)
    }
    if let frequency {
      // Mirror locally so NotificationService picks up the new throttle level immediately,
      // even before the backend round-trip completes.
      UserDefaults.standard.set(frequency, forKey: NotificationService.frequencyDefaultsKey)
    }
    let syncRevision = NotificationService.beginNotificationSettingsSync()
    // Preserve request order and always send the complete locally desired state.
    // If an earlier partial mutation fails, a later successful mutation must also
    // repair that field before it is allowed to clear the pending-sync journal.
    NotificationSettingsSyncCoordinator.shared.enqueue(
      enabled: NotificationService.areNotificationsEnabled(),
      frequency: NotificationService.currentFrequencyLevel(),
      revision: syncRevision)
  }

  func updateRecordingPermission(_ enabled: Bool) {
    recordingPermissionError = nil
    recordingPermissionEnabled = enabled
    recordingPermissionSaving = true
    let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot()
    let save = AccountSwitchSync.storeRecordings.save { isLatest in
      let outcome = await BooleanSettingSaver.save(
        enabled,
        description: "recording permission",
        lastConfirmed: { savedRecordingPermissionEnabled },
        write: {
          try await APIClient.shared.setRecordingPermission(
            enabled: $0, authorizationSnapshot: signIn(authorization))
        }
      )
      switch outcome {
      case .saved(let stored):
        savedRecordingPermissionEnabled = stored
      case .failed(let restore):
        guard isLatest() else { return }
        if let restore { recordingPermissionEnabled = restore }
        recordingPermissionError = "Couldn't save. Try again."
      }
    }
    Task {
      await save.value
      recordingPermissionSaving = false
    }
  }

  /// Reads the switch on its own: another setting that fails to load must not leave it showing Off.
  func loadRecordingPermission() async {
    do {
      try await AccountSwitchSync.storeRecordings.load {
        try await APIClient.shared.getRecordingPermission().enabled
      } apply: { enabled in
        savedRecordingPermissionEnabled = enabled
        recordingPermissionEnabled = enabled
        recordingPermissionError = nil
      }
    } catch {
      guard !Task.isCancelled else { return }
      logError("Settings: failed to load recording permission", error: error)
      guard savedRecordingPermissionEnabled == nil else { return }
      recordingPermissionError = "Couldn't load this setting."
    }
  }

  func loadDailySummaryEnabled() async {
    do {
      try await AccountSwitchSync.dailySummary.load {
        try await APIClient.shared.getDailySummarySettings()
      } apply: { settings in
        // The time and depth appear with the switch. Once shown they may hold a newer choice.
        if savedDailySummaryEnabled == nil {
          dailySummaryHour = settings.hour
          savedDailySummaryHour = settings.hour
          dailySummaryTime = SettingsControlMetrics.dailySummaryDate(forHour: settings.hour, referenceDate: Date())
          savedDailySummaryDepth = settings.depth
          dailySummaryDepth = settings.depth
        }
        savedDailySummaryEnabled = settings.enabled
        dailySummaryEnabled = settings.enabled
        dailySummaryEnabledError = nil
      }
    } catch {
      guard !Task.isCancelled else { return }
      logError("Settings: failed to load daily summary", error: error)
      guard savedDailySummaryEnabled == nil else { return }
      dailySummaryEnabledError = "Couldn't load this setting."
    }
  }

  func updateTranscriptionPreferences(
    singleLanguageMode: Bool? = nil, vocabulary: String? = nil
  ) {
    guard let vocabulary else {
      Task {
        do {
          let _ = try await APIClient.shared.updateTranscriptionPreferences(singleLanguageMode: singleLanguageMode)
        } catch {
          logError("Failed to update transcription preferences", error: error)
        }
      }
      return
    }

    let terms = vocabulary.split(separator: ",")
      .map { $0.trimmingCharacters(in: .whitespaces) }
      .filter { !$0.isEmpty }
    // `saveVocabulary()` has already put this list in the pane and the local copy. Any later write to
    // the local copy (another edit, a Settings load) moves the revision on.
    let vocabularyRevision = AssistantSettings.shared.transcriptionVocabularyRevision
    vocabularySaveError = nil
    Task {
      let outcome = await TranscriptionVocabularySaver.save(
        terms,
        lastConfirmed: { savedVocabularyList },
        isLatestEdit: { AssistantSettings.shared.transcriptionVocabularyRevision == vocabularyRevision },
        write: {
          try await APIClient.shared.updateTranscriptionPreferences(
            singleLanguageMode: singleLanguageMode, vocabulary: $0
          ).vocabulary
        }
      )
      switch outcome {
      case .saved(let stored):
        savedVocabularyList = stored
      case .failed(let restore):
        if let restore {
          vocabularyList = restore
          AssistantSettings.shared.transcriptionVocabulary = restore
        }
        vocabularySaveError = TranscriptionVocabularySaver.failureMessage
      case .superseded:
        break
      }
    }
  }

  func deleteAccountAndData() {
    guard !isDeletingAccount else { return }

    deleteAccountError = nil
    isDeletingAccount = true
    AnalyticsManager.shared.deleteAccountConfirmed()

    Task {
      do {
        guard let deletionOwner = RuntimeOwnerIdentity.currentOwnerId() else {
          throw AuthError.notSignedIn
        }
        try await APIClient.shared.deleteAccount()
        // The backend has durably admitted deletion. Persist the cleanup owner
        // before any local transition so a crash/relaunch cannot restore this
        // accepted account and migrate its local Rewind data into a new UID.
        UserDefaults.standard.set(deletionOwner, forKey: .acceptedAccountDeletionOwnerId)
        await MainActor.run {
          appState.stopTranscription()
          ProactiveAssistantsPlugin.shared.stopMonitoring(reason: .accountDeleted)
        }
        do {
          try await AuthService.shared.signOut(acceptedAccountDeletion: true)
          isDeletingAccount = false
        } catch {
          deleteAccountError = "Your account was deleted, but Omi couldn't sign you out. Quit and reopen Omi."
          isDeletingAccount = false
        }
      } catch {
        await MainActor.run {
          deleteAccountError = UserFacingErrorPresentation.message(for: error, while: .accountDeletion)
          isDeletingAccount = false
        }
      }
    }
  }

}

/// Custom-vocabulary saves, which the pane shows before the account has stored them.
///
/// `saveVocabulary()` puts an edit in the pane and in the local copy (`AssistantSettings`), then sends
/// the whole list to `PATCH /v1/users/transcription-preferences`. A failed PATCH (offline, a server
/// error, an expired session) used to be only logged, so the pane and the local copy kept a list the
/// account never stored: the word looked saved, live transcription (which reads the account's list)
/// never used it, and the next Settings load quietly dropped it.
///
/// So a failed save puts back the list the account last confirmed and says the change was not saved.
@MainActor
enum TranscriptionVocabularySaver {
  static let failureMessage = "Couldn't save your vocabulary change. Try again."

  enum Outcome: Equatable {
    /// The account stored the list; `stored` is the list it now holds.
    case saved(stored: [String])
    /// The account did not store the list. Show `restore`, the list it last confirmed, again (`nil`
    /// when Settings has not read the account's list yet), and say the change was not saved.
    case failed(restore: [String]?)
    /// The save failed, but a newer edit was made while it ran. That edit's save sends the whole list
    /// again, this change included, so its outcome decides what the pane shows.
    case superseded
  }

  /// Stores `terms` as the account's whole vocabulary through `write`, which returns the list the
  /// account then holds.
  ///
  /// `isLatestEdit` and `lastConfirmed` are read only once the save has failed, so they see an edit
  /// made, or a save confirmed, while it ran.
  static func save(
    _ terms: [String],
    lastConfirmed: () -> [String]?,
    isLatestEdit: () -> Bool,
    write: ([String]) async throws -> [String]
  ) async -> Outcome {
    do {
      let stored = try await write(terms)
      return .saved(stored: stored)
    } catch {
      logError("Settings: failed to save custom vocabulary", error: error)
      guard isLatestEdit() else { return .superseded }
      return .failed(restore: lastConfirmed())
    }
  }
}

/// Save-with-rollback for a Settings toggle backed by a boolean the account confirms or refuses
/// (Daily Summary, Store Recordings). Mirrors `TranscriptionVocabularySaver` for
/// a plain boolean instead of a list.
///
/// These toggles bind straight to the switch shown on screen, so a failed save used to be only
/// logged: the switch stayed on the side the user picked while the account kept its old value, and
/// the next Settings load quietly flipped it back with no message.
@MainActor
enum BooleanSettingSaver {
  enum Outcome: Equatable {
    /// The account stored the value.
    case saved(Bool)
    /// The account did not store the value. Show `restore`, the value it last confirmed (`nil` when
    /// Settings has not read it yet), and say the change was not saved.
    case failed(restore: Bool?)
  }

  /// Stores `value` through `write`. `lastConfirmed` is read only once the save has failed.
  static func save(
    _ value: Bool,
    description: String,
    lastConfirmed: () -> Bool?,
    write: (Bool) async throws -> Void
  ) async -> Outcome {
    do {
      try await write(value)
      return .saved(value)
    } catch {
      logError("Settings: failed to save \(description)", error: error)
      return .failed(restore: lastConfirmed())
    }
  }
}
