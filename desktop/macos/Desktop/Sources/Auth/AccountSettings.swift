import Foundation
import OmiSupport
import WebKit

/// Preferences that belong to the signed-in person rather than to this Mac.
///
/// Their keys hold one account's values at a time. When a different account
/// signs in, the values in place are put aside for the account they belong to
/// and the new account gets its own back. Signing out puts only the provider
/// keys aside, and signing in again as the same person puts them back.
enum AccountSettings {
  /// The account the values in place belong to. Empty while they are exchanged.
  static let holderKey = "accountSettings.holder"
  /// The account that was using this Mac when these settings became
  /// per-account. Older single-owner storage outside `UserDefaults` is its own.
  static let firstHolderKey = "accountSettings.firstHolder"

  static func savedKey(for ownerID: String) -> String { "accountSettings.saved.\(ownerID)" }
  /// The provider keys of an account that signed out.
  static func savedProviderKeysKey(for ownerID: String) -> String { "accountSettings.savedProviderKeys.\(ownerID)" }

  /// Nothing may use these while nobody is signed in.
  static let providerKeys: Set<String> = [
    "dev_anthropic_api_key", "dev_deepgram_api_key", "dev_gemini_api_key", "dev_openai_api_key",
    "dev_openrouter_api_key", "chatlab_anthropic_api_key",
    DefaultsKey.byokLLMProvider.rawValue, DefaultsKey.byokEnrolledFingerprints.rawValue,
    DefaultsKey.byokOwnerUid.rawValue, DefaultsKey.byokOwnerResetNotice.rawValue,
  ]

  static let keys: Set<String> = providerKeys.union([
    // Connections and paired devices
    "playwrightExtensionToken", "localAgentAPIEnabled",
    DefaultsKey.gmailSelectedCookiePath.rawValue, DefaultsKey.gmailSelectedAccountLabel.rawValue,
    "onboardingAppleNotesFolderPath", DefaultsKey.onboardingMemoryImportOwnerUserId.rawValue,
    DefaultsKey.pairedDeviceId.rawValue, DefaultsKey.pairedDeviceName.rawValue,
    DefaultsKey.pairedDeviceType.rawValue, "pairedBtDevice",
    // Agent
    DefaultsKey.aiChatWorkingDirectory.rawValue, DefaultsKey.disabledSkillsJSON.rawValue,
    DefaultsKey.taskChatAgentEnabled.rawValue, DefaultsKey.taskAgentWorkingDirectory.rawValue,
    DefaultsKey.taskAgentPromptPrefix.rawValue, DefaultsKey.taskAgentDefaultPrompt.rawValue,
    // Assistants
    "memoryAnalysisPrompt", "memoryExcludedApps", "memoryExcludedHosts",
    "suggestionAnalysisPrompt", "suggestionPromptVersion", "taskAnalysisPrompt", "taskAllowedApps",
    "taskBrowserKeywords",
    "transcriptionVocabulary", "voiceAssistantLanguages",
    DefaultsKey.rewindRetentionDays.rawValue, DefaultsKey.rewindExcludedApps.rawValue,
    DefaultsKey.rewindRemovedDefaultApps.rawValue,
    DefaultsKey.preferredSummarizationAppId.rawValue,
    // Suggestions made from the person's own data
    "postOnboardingPromptSuggestions", "showPostOnboardingPromptPopup",
    "dismissedPostOnboardingPromptSuggestions",
  ])

  static let keyPrefixes = [
    "memoryExport", "appsImportConnector", "onboardingChatGPTImport", "onboardingClaudeImport", "assistantPrompt.",
  ]

  /// Keys that name their account are never exchanged.
  private static let ownerMarker = ".user."

  /// These stay in place for an account that has no settings of its own yet: it
  /// used the shared ones, and defaults could remove or record more than it chose.
  static let carriedOverKeys: Set<String> = [
    DefaultsKey.rewindRetentionDays.rawValue, DefaultsKey.rewindExcludedApps.rawValue,
    DefaultsKey.rewindRemovedDefaultApps.rawValue,
  ]

  /// Facts about the account that are loaded again after it signs in.
  static let reloadedKeys: Set<String> = [
    DefaultsKey.authGivenName.rawValue, DefaultsKey.authFamilyName.rawValue, "omiAICumulativeCostUsd",
  ]

  /// Put the settings of `nextOwner` in place. Returns whether another
  /// account's were in place before.
  @discardableResult
  static func handOver(
    from previousOwner: String?, to nextOwner: String?, sharedFolder: URL,
    defaults: UserDefaults = .standard, domain: String? = Bundle.main.bundleIdentifier,
    accountsHere: [String] = accountsWithLocalData(),
    claimsSharedFolder: Bool = AppBuild.productionFamilyBundleIdentifiers.contains(Bundle.main.bundleIdentifier ?? ""),
    otherAppsAccount: String? = accountOfOtherInstalledApp(),
    removeGrants: () -> Void = {}
  ) -> Bool {
    let holder =
      defaults.string(forKey: holderKey) ?? previousOwner ?? defaults.string(forKey: .byokOwnerUid)
      ?? presumedHolder(accountsHere: accountsHere, nextOwner: nextOwner)
    if holder != nil || nextOwner != nil, defaults.string(forKey: firstHolderKey) == nil {
      // Someone new to this app has no part in what the other app's account used.
      let isNew = holder != previousOwner && !accountsHere.contains(holder ?? "")
      defaults.set(isNew && otherAppsAccount != nil ? "" : holder ?? "", forKey: firstHolderKey)
    }
    if claimsSharedFolder { claim(sharedFolder, for: defaults.string(forKey: firstHolderKey), and: otherAppsAccount) }
    var inPlace = domain.flatMap { defaults.persistentDomain(forName: $0) }?.filter { isAccountKey($0.key) } ?? [:]
    guard let nextOwner, nextOwner != holder else {
      if let holder { defaults.set(holder, forKey: holderKey) }
      if let nextOwner {
        putBackProviderKeys(of: nextOwner, defaults: defaults)
      } else {
        putAsideProviderKeys(inPlace, of: holder ?? "unknown", defaults: defaults)
      }
      return false
    }

    if holder != "" {
      // Provider keys are bound to an account only after the exchange. Ones that name the next
      // account already were entered in an older version of the app, and are put back below.
      if defaults.string(forKey: .byokOwnerUid) == nextOwner {
        defaults.set(
          inPlace.filter { providerKeys.contains($0.key) }, forKey: savedProviderKeysKey(for: nextOwner))
        inPlace = inPlace.filter { !providerKeys.contains($0.key) }
      }
      // Values with no known owner are kept, but given to nobody.
      defaults.set(inPlace, forKey: savedKey(for: holder ?? "unknown"))
    }
    // Until the holder is set again an interrupted exchange starts over from
    // here, and what is in place by then is not saved for anyone.
    defaults.set("", forKey: holderKey)
    removeGrants()
    // Setup that the leaving account did not finish would go on with its answers.
    if holder != nil, !defaults.bool(forKey: .hasCompletedOnboarding) {
      OnboardingFlow.clearPersistedState(in: defaults)
    }
    let own = defaults.dictionary(forKey: savedKey(for: nextOwner))
    for key in Set(inPlace.keys).union(reloadedKeys) where own != nil || !carriedOverKeys.contains(key) {
      defaults.removeObject(forKey: key)
    }
    for (key, value) in own ?? [:] { defaults.set(value, forKey: key) }
    defaults.set(nextOwner, forKey: holderKey)
    defaults.removeObject(forKey: savedKey(for: nextOwner))
    putBackProviderKeys(of: nextOwner, defaults: defaults)
    return true
  }

  private static func putAsideProviderKeys(_ inPlace: [String: Any], of ownerID: String, defaults: UserDefaults) {
    let values = inPlace.filter { providerKeys.contains($0.key) }
    guard !values.isEmpty else { return }
    // Saved ones are complete: what is in place then is left from an interrupted
    // sign-out, or was stored while nobody was signed in.
    if !ownerID.isEmpty, defaults.dictionary(forKey: savedProviderKeysKey(for: ownerID)) == nil {
      defaults.set(values, forKey: savedProviderKeysKey(for: ownerID))
    }
    for key in values.keys { defaults.removeObject(forKey: key) }
  }

  private static func putBackProviderKeys(of ownerID: String, defaults: UserDefaults) {
    guard let own = defaults.dictionary(forKey: savedProviderKeysKey(for: ownerID)) else { return }
    // What was stored while nobody was signed in has no known owner.
    for key in providerKeys where own[key] == nil { defaults.removeObject(forKey: key) }
    for (key, value) in own { defaults.set(value, forKey: key) }
    defaults.removeObject(forKey: savedProviderKeysKey(for: ownerID))
  }

  /// Whose settings are in place when nothing recorded it: the only account with
  /// data on this Mac, or the first to sign in. With several nobody can tell.
  static func presumedHolder(accountsHere: [String], nextOwner: String?) -> String? {
    accountsHere.count > 1 ? nil : accountsHere.first ?? nextOwner
  }

  static func accountsWithLocalData(root: URL = DesktopLocalProfile.applicationSupportURL()) -> [String] {
    let users = root.appendingPathComponent("users", isDirectory: true)
    let names = (try? FileManager.default.contentsOfDirectory(atPath: users.path)) ?? []
    return names.filter { !$0.hasPrefix(".") && $0 != "anonymous" }
  }

  /// Clear what the app keeps for the current session in places of the whole
  /// Mac or process, before a different account starts using them.
  @MainActor
  static func clearSharedState() {
    announceChange()
    OnboardingChatPersistence.clear()
    APIKeyService.shared.clear()
    LiveTranscriptMonitor.shared.reset()
    QuickLookScratch.purge()
    URLCache.shared.removeAllCachedResponses()
    HTTPCookieStorage.shared.removeCookies(since: .distantPast)
    guard NSClassFromString("XCTestCase") == nil else { return }
    startNewLogFile()
    Task {
      await WKWebsiteDataStore.default().removeData(
        ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast)
    }
  }

  @MainActor
  static func announceChange() {
    NotificationCenter.default.post(name: .accountSettingsDidChange, object: nil)
  }

  /// Drop the settings and the stored credentials of an account that was
  /// deleted. `carriedOverKeys` stay for an account without its own.
  static func erase(_ ownerID: String, defaults: UserDefaults = .standard, sharedFolder: URL) {
    LocalAgentAPISettings.forgetToken(of: ownerID)
    let ownsSharedFolder = owner(ofSharedFolder: sharedFolder) == ownerID
    let own =
      ownsSharedFolder ? sharedFolder.appendingPathComponent("mcp.json") : ownFolder(of: ownerID, in: sharedFolder)
    do {
      if FileManager.default.fileExists(atPath: own.path) { try FileManager.default.removeItem(at: own) }
      // What people put into the shared folder themselves stays, but is nobody's now.
      if ownsSharedFolder { try Data().write(to: ownerFile(in: sharedFolder)) }
    } catch {
      logError("AccountSettings: could not remove the files of a deleted account", error: error)
    }
    defaults.removeObject(forKey: savedKey(for: ownerID))
    defaults.removeObject(forKey: savedProviderKeysKey(for: ownerID))
    let isInPlace = defaults.string(forKey: holderKey) ?? ownerID == ownerID
    for key in defaults.dictionaryRepresentation().keys {
      let namesAccount = "\(key).".contains("\(ownerMarker)\(ownerID).")
      let isInPlaceValue =
        isInPlace && !carriedOverKeys.contains(key) && (isAccountKey(key) || reloadedKeys.contains(key))
      if namesAccount || isInPlaceValue { defaults.removeObject(forKey: key) }
    }
    // Last, so that a deletion that was interrupted removes the rest when it is repeated.
    if isInPlace { defaults.set("", forKey: holderKey) }
  }

  /// The account's own part of a folder that every account used to share. The
  /// folder itself stays with the account that was using this Mac then.
  static func folder(in shared: URL, defaults: UserDefaults = .standard) -> URL {
    guard let holder = defaults.string(forKey: holderKey), let first = defaults.string(forKey: firstHolderKey),
      holder.isEmpty || holder != owner(ofSharedFolder: shared) ?? first
    else { return shared }
    return ownFolder(of: holder.isEmpty ? "unassigned" : holder, in: shared)
  }

  /// The folder names its account itself, because every Omi app on this Mac uses
  /// the same folder and each has preferences of its own. Development builds use
  /// it too, but leave it to the installed app to name the account.
  private static func ownerFile(in shared: URL) -> URL { shared.appendingPathComponent(".account") }

  private static func owner(ofSharedFolder shared: URL) -> String? {
    try? String(contentsOf: ownerFile(in: shared), encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
  }

  /// The folder goes to the account that used it in this app, else to the other app's. That one used
  /// the same files, so it goes on with a copy of them in a folder of its own.
  private static func claim(_ shared: URL, for first: String?, and other: String?) {
    let accounts = [first, other].compactMap { $0 }.filter { !$0.isEmpty }
    guard let ownerID = accounts.first, owner(ofSharedFolder: shared) == nil else { return }
    let copy = accounts.last.flatMap { $0 == ownerID ? nil : ownFolder(of: $0, in: shared) }
    do {
      // Before the folder has a name: what its account adds afterwards is its own.
      if let copy { try copyFiles(from: shared, to: copy) }
      let draft = shared.appendingPathComponent(".account-\(UUID().uuidString)")
      defer { try? FileManager.default.removeItem(at: draft) }
      try createPrivateFolder(shared)
      try Data(ownerID.utf8).write(to: draft)
      // The link appears with its content or not at all, and never replaces a file.
      try FileManager.default.linkItem(at: draft, to: ownerFile(in: shared))
    } catch CocoaError.fileWriteFileExists {
      // Another Omi app was faster, and its account keeps the folder.
      if let copy, copy.lastPathComponent == owner(ofSharedFolder: shared) {
        try? FileManager.default.removeItem(at: copy)
      }
    } catch {
      // The folder has no name yet, so the next start tries again.
      logError("AccountSettings: could not record whose folder this is", error: error)
    }
  }

  /// The account that uses the other installed Omi app: empty if nobody can tell, nil if that app
  /// was never used on this Mac.
  static func accountOfOtherInstalledApp() -> String? {
    let apps = AppBuild.productionFamilyBundleIdentifiers
    guard let this = Bundle.main.bundleIdentifier, apps.contains(this), let other = apps.first(where: { $0 != this }),
      let preferences = UserDefaults.standard.persistentDomain(forName: other), !preferences.isEmpty
    else { return nil }
    let identity = DesktopStorageIdentity(
      bundleIdentifier: other, localProfileEnabled: false, localProfileStorageName: nil)
    let root = identity.applicationSupportPathComponents.reduce(
      DesktopLocalProfile.applicationSupportURL().deletingLastPathComponent()
    ) { $0.appendingPathComponent($1, isDirectory: true) }
    return account(of: preferences, accountsThere: accountsWithLocalData(root: root))
  }

  static func account(of preferences: [String: Any], accountsThere: [String]) -> String {
    let named = [DefaultsKey.authUserId.rawValue, holderKey].compactMap { preferences[$0] as? String }
    return named.first { !$0.isEmpty } ?? (accountsThere.count == 1 ? accountsThere[0] : "")
  }

  private static func copyFiles(from source: URL, to target: URL) throws {
    let copies = [
      {
        try LocalMcpStore.copyServers(
          from: source.appendingPathComponent("mcp.json"), to: target.appendingPathComponent("mcp.json"))
      },
      { try copySkills(from: source.appendingPathComponent("skills"), into: target) },
    ]
    for copy in copies {
      do {
        try copy()
      } catch let error as CocoaError where (512..<1024).contains(error.errorCode) {
        // Could not be written, for example because the disk is full: worth another try.
        throw error
      } catch {
        logError("AccountSettings: could not copy a part of the shared files", error: error)
      }
    }
  }

  private static func copySkills(from source: URL, into own: URL) throws {
    let files = FileManager.default
    let target = own.appendingPathComponent("skills")
    guard files.fileExists(atPath: source.path), !files.fileExists(atPath: target.path) else { return }
    let draft = own.appendingPathComponent(".skills-\(UUID().uuidString)", isDirectory: true)
    defer { try? files.removeItem(at: draft) }
    try createPrivateFolder(draft)
    let inside = source.resolvingSymlinksInPath().path + "/"
    for name in try files.contentsOfDirectory(atPath: source.path) {
      let skill = source.appendingPathComponent(name)
      let copy = draft.appendingPathComponent(name)
      guard (try? files.destinationOfSymbolicLink(atPath: skill.path)) != nil else {
        try files.copyItem(at: skill, to: copy)
        continue
      }
      guard files.fileExists(atPath: skill.path) else { continue }
      // A link to another skill leads to the copy of that skill, any other link
      // to where it led before.
      let linked = skill.resolvingSymlinksInPath().path
      try files.createSymbolicLink(
        atPath: copy.path,
        withDestinationPath: linked.hasPrefix(inside) ? String(linked.dropFirst(inside.count)) : linked)
    }
    try files.moveItem(at: draft, to: target)
  }

  private static func createPrivateFolder(_ folder: URL) throws {
    try FileManager.default.createDirectory(
      at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
  }

  private static func ownFolder(of ownerID: String, in shared: URL) -> URL {
    shared.appendingPathComponent("accounts", isDirectory: true).appendingPathComponent(ownerID, isDirectory: true)
  }

  static func isAccountKey(_ key: String) -> Bool {
    keys.contains(key) || (keyPrefixes.contains { key.hasPrefix($0) } && !key.contains(ownerMarker))
  }
}

extension Notification.Name {
  /// The settings in place are another account's now, or gone. Posted inside the
  /// owner transition, also when it completes an earlier exchange.
  static let accountSettingsDidChange = Notification.Name("com.omi.desktop.accountSettingsDidChange")
}
