import Foundation

/// The transcription language belongs to the account, but this Mac read it only when Settings
/// opened. Until then the next account to sign in was transcribed in the previous one's
/// language, and in Single Language mode that loses its words. Each account's own choice is
/// read once, the first time it is seen after a different one.
@MainActor
enum AccountTranscriptionLanguage {
  struct Choice: Equatable, Sendable {
    var language: String
    var autoDetect: Bool
  }

  static let ownerKey = "transcriptionLanguageOwner"

  /// - Parameter read: The account's stored language, empty when it never chose one, and its
  ///   Single Language switch.
  static func adoptIfOwnerChanged(
    ownerID: String?,
    defaults: UserDefaults = .standard,
    supportsAutoDetect: (String) -> Bool,
    read: () async throws -> (language: String, singleLanguageMode: Bool),
    ownerIsCurrent: () -> Bool,
    current: () -> Choice,
    apply: (Choice) -> Void
  ) async {
    let previousOwner = defaults.string(forKey: ownerKey)
    guard let ownerID, ownerID != previousOwner else { return }
    let before = current()
    // Unread is not adopted: the next sync tries again.
    guard let account = try? await read(), ownerIsCurrent() else { return }
    defaults.set(ownerID, forKey: ownerKey)
    // The person changed it here while the read was under way.
    guard current() == before else { return }
    if account.language.isEmpty {
      // Without a recorded previous owner, the local choice may be this account's own.
      if previousOwner != nil { apply(Choice(language: "en", autoDetect: true)) }
      return
    }
    apply(
      Choice(
        language: account.language,
        autoDetect: !account.singleLanguageMode && supportsAutoDetect(account.language)))
  }

  /// Only reads from the account, never writes to it. A recording that is already running is
  /// restarted once, the way Settings does it, and only when the language really changed.
  static func adoptIfOwnerChanged() async {
    guard let authorization = RuntimeOwnerIdentity.captureAuthorizationSnapshot() else { return }
    let settings = AssistantSettings.shared
    var changed = false
    await adoptIfOwnerChanged(
      ownerID: authorization.ownerID,
      supportsAutoDetect: { AssistantSettings.supportsAutoDetect($0) },
      read: {
        let account = try await APIClient.shared.getTranscriptionPreferences(authorizationSnapshot: authorization)
        return (
          account.language.isEmpty ? "" : AssistantSettings.normalizeTranscriptionLanguageCode(account.language),
          account.singleLanguageMode
        )
      },
      ownerIsCurrent: { RuntimeOwnerIdentity.isAuthorizationCurrent(authorization) },
      current: { Choice(language: settings.transcriptionLanguage, autoDetect: settings.transcriptionAutoDetect) },
      apply: { choice in
        let before = settings.transcriptionLanguageSelection
        settings.transcriptionLanguage = choice.language
        settings.transcriptionAutoDetect = choice.autoDetect
        changed = settings.transcriptionLanguageSelection != before
      })
    guard changed, let appState = AppState.current else { return }
    if await appState.prepareTranscriptionRestartAfterSettingsChange(),
      RuntimeOwnerIdentity.isAuthorizationCurrent(authorization)
    {
      appState.startTranscription(userInitiated: false)
    }
  }
}
