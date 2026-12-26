import Foundation

/// The app and keyword lists in the assistant settings.
///
/// The account stores each list whole, and several Macs can edit it. So a Mac never sends the list
/// it happens to hold: it remembers which entries were changed here, applies those to the account's
/// current list, and sends the result.
///
/// Exclusions are simpler: what applies here is the exclusions kept on this Mac plus the account's.
/// Reading the account never takes one away. Only removing it here does, here and in the account.
enum AppRuleList: String, CaseIterable {
  case taskApps, browserKeywords, memoryExclusions

  /// Being on this list keeps an app out; on the other two it lets one in.
  var listsExclusions: Bool { self == .memoryExclusions }

  @MainActor var shipped: [String] {
    switch self {
    case .taskApps: return TaskAssistantSettings.defaultAllowedApps.sorted()
    case .browserKeywords: return TaskAssistantSettings.defaultBrowserKeywords
    case .memoryExclusions: return []
    }
  }

  @MainActor var local: [String] {
    get {
      switch self {
      case .taskApps: return TaskAssistantSettings.shared.allowedApps.sorted()
      case .browserKeywords: return TaskAssistantSettings.shared.browserKeywords
      case .memoryExclusions: return MemoryAssistantSettings.shared.excludedApps.sorted()
      }
    }
    nonmutating set {
      guard Set(newValue) != Set(local) else { return }
      switch self {
      case .taskApps: TaskAssistantSettings.shared.allowedApps = Set(newValue)
      case .browserKeywords: TaskAssistantSettings.shared.browserKeywords = newValue
      case .memoryExclusions: MemoryAssistantSettings.shared.excludedApps = Set(newValue)
      }
    }
  }

  /// The account's list. An empty allow list means "not chosen", as it does in the local settings.
  func value(in settings: AssistantSettingsResponse) -> [String]? {
    let value: [String]?
    switch self {
    case .taskApps: value = settings.task?.allowedApps
    case .browserKeywords: value = settings.task?.browserKeywords
    case .memoryExclusions: value = settings.memory?.excludedApps
    }
    return value.flatMap { $0.isEmpty && !listsExclusions ? nil : $0 }
  }

  func set(_ value: [String]?, in settings: inout AssistantSettingsResponse) {
    switch self {
    case .taskApps: settings.task?.allowedApps = value
    case .browserKeywords: settings.task?.browserKeywords = value
    case .memoryExclusions: settings.memory?.excludedApps = value
    }
  }
}

/// What this Mac knows about one list of one account.
struct AppRuleEdits: Codable, Equatable {
  /// The account's list when it was last read or written here.
  var confirmed: [String]?
  /// Entries changed here that the account has not taken yet, and whether they are now listed.
  var changes: [String: Bool] = [:]
  /// The exclusions that apply on this Mac for this account, also while another account is signed in.
  var kept: [String]?

  mutating func change(_ entry: String, listed: Bool) {
    changes[entry] = listed
    kept?.removeAll { $0 == entry }
    if listed { kept?.append(entry) }
  }

  /// Compare with the account's current list and return the list the account should have. An account
  /// that has none yet starts from `starting`.
  mutating func merge(account: [String]?, starting: [String], in list: AppRuleList) -> [String] {
    // Let in here and shut out again before anything was sent: nothing changed, the account leads.
    // A repeated exclusion is not dropped this way, because it can only keep an app out.
    changes = changes.filter { entry, listed in
      listed == list.listsExclusions || confirmed?.contains(entry) != listed
    }
    var merged = account ?? starting
    confirmed = account
    for (entry, listed) in changes.sorted(by: { $0.key < $1.key }) {
      if !listed {
        merged.removeAll { $0 == entry }
      } else if !merged.contains(entry) {
        merged.append(entry)
      }
    }
    if merged == account { changes = [:] }
    return merged
  }

  /// The account now holds `written`. An entry changed again meanwhile stays to be sent.
  mutating func accepted(_ sent: [String: Bool], written: [String]) {
    confirmed = written
    for (entry, listed) in sent where changes[entry] == listed { changes[entry] = nil }
  }

  /// The account will never take what was sent. An app let in goes back to the account's choice; an
  /// app shut out here stays out.
  mutating func refused(_ sent: [String: Bool], in list: AppRuleList) {
    for (entry, listed) in sent where changes[entry] == listed && listed != list.listsExclusions {
      changes[entry] = nil
    }
  }
}

/// The stored edits of one account, and whose lists this Mac currently holds.
@MainActor
struct AppRuleStore {
  let ownerID: String
  private static let localOwnerKey = "assistantSettings.appRules.localOwner"
  private var key: String { "assistantSettings.appRules.\(ownerID)" }

  subscript(list: AppRuleList) -> AppRuleEdits {
    get { all[list.rawValue] ?? AppRuleEdits() }
    nonmutating set {
      var all = all
      all[list.rawValue] = newValue
      UserDefaults.standard.set(try? JSONEncoder().encode(all), forKey: key)
    }
  }

  /// Lists from before this record existed count as the signed-in account's.
  var ownsLocalLists: Bool {
    let owner = UserDefaults.standard.string(forKey: Self.localOwnerKey)
    return owner == nil || owner == ownerID
  }

  func claimLocalLists() { UserDefaults.standard.set(ownerID, forKey: Self.localOwnerKey) }

  private var all: [String: AppRuleEdits] {
    UserDefaults.standard.data(forKey: key)
      .flatMap { try? JSONDecoder().decode([String: AppRuleEdits].self, from: $0) } ?? [:]
  }
}

extension SettingsSyncManager {
  @discardableResult
  func setTaskExtractionAllowed(_ allowed: Bool, app: String) -> Task<Void, Never>? {
    let settings = TaskAssistantSettings.shared
    return changeRule(.taskApps, app, listed: allowed) {
      if allowed { settings.allowApp(app) } else { settings.disallowApp(app) }
    }
  }

  @discardableResult
  func setBrowserKeyword(_ keyword: String, listed: Bool) -> Task<Void, Never>? {
    let settings = TaskAssistantSettings.shared
    return changeRule(.browserKeywords, keyword, listed: listed) {
      if listed { settings.addBrowserKeyword(keyword) } else { settings.removeBrowserKeyword(keyword) }
    }
  }

  @discardableResult
  func setMemoryExtractionExcluded(_ excluded: Bool, app: String) -> Task<Void, Never>? {
    let settings = MemoryAssistantSettings.shared
    return changeRule(.memoryExclusions, app, listed: excluded) {
      if excluded { settings.excludeApp(app) } else { settings.includeApp(app) }
    }
  }

  private func changeRule(
    _ list: AppRuleList, _ entry: String, listed: Bool, locally change: () -> Void
  ) -> Task<Void, Never>? {
    let before = Set(list.local)
    change()
    guard Set(list.local) != before, let authorization = currentAuthorization() else { return nil }
    let store = AppRuleStore(ownerID: authorization.ownerID)
    store[list].change(entry, listed: listed)
    return enqueueWrite { await self.sendRules(authorization) }
  }

  /// Bring the account's lists and this Mac's together. Returns what the account still has to be told.
  /// `remote` must have been read while no write was under way.
  func mergeRules(from remote: AssistantSettingsResponse, ownerID: String) -> [AppRuleList: [String]] {
    let store = AppRuleStore(ownerID: ownerID)
    let ownsLocal = store.ownsLocalLists
    var unsent: [AppRuleList: [String]] = [:]
    for list in AppRuleList.allCases {
      var edits = store[list]
      let account = list.value(in: remote)
      let kept = !list.listsExclusions ? [] : ownsLocal ? list.local : edits.kept ?? []
      // Nothing chosen on either side.
      if account == nil, edits.changes.isEmpty, kept.isEmpty {
        if !ownsLocal { list.local = list.shipped }
        continue
      }
      if edits.confirmed == nil, ownsLocal, let account {
        // First meeting with this account's list. An app this Mac keeps out may be a choice that
        // was never sent, so it stays out.
        let local = list.local
        let keptOut =
          list.listsExclusions
          ? local.filter { !account.contains($0) }
          : list.shipped.filter { account.contains($0) && !local.contains($0) }
        for entry in keptOut where edits.changes[entry] == nil { edits.changes[entry] = list.listsExclusions }
      }
      let starting = list.listsExclusions ? kept : ownsLocal ? list.local : list.shipped
      var merged = edits.merge(account: account, starting: starting, in: list)
      if merged != account { unsent[list] = merged }
      if list.listsExclusions {
        merged += kept.filter { !merged.contains($0) }
        edits.kept = merged
      }
      store[list] = edits
      list.local = merged
    }
    store.claimLocalLists()
    return unsent
  }

  /// Runs in the write queue, so the lists it reads are not about to be changed by this Mac.
  func sendRules(_ authorization: RuntimeOwnerAuthorizationSnapshot) async {
    let store = AppRuleStore(ownerID: authorization.ownerID)
    guard isCurrent(authorization), AppRuleList.allCases.contains(where: { !store[$0].changes.isEmpty }) else { return }
    do {
      let remote = try await readSettings(authorization)
      guard isCurrent(authorization) else { return }
      let unsent = mergeRules(from: remote, ownerID: authorization.ownerID)
      guard !unsent.isEmpty else { return }
      var update = AssistantSettingsResponse()
      if unsent[.taskApps] != nil || unsent[.browserKeywords] != nil { update.task = TaskSettingsResponse() }
      if unsent[.memoryExclusions] != nil { update.memory = MemorySettingsResponse() }
      for (list, value) in unsent { list.set(value, in: &update) }
      let sent = unsent.keys.reduce(into: [AppRuleList: [String: Bool]]()) { $0[$1] = store[$1].changes }
      do {
        _ = try await writeSettings(update, authorization)
        for (list, value) in unsent { store[list].accepted(sent[list] ?? [:], written: value) }
      } catch  where TasksStore.isPermanentRejection(error) {
        for list in unsent.keys { store[list].refused(sent[list] ?? [:], in: list) }
        throw error
      }
    } catch {
      guard isCurrent(authorization) else { return }
      logError("SettingsSyncManager: app and keyword changes are kept until the account takes them", error: error)
    }
  }
}
