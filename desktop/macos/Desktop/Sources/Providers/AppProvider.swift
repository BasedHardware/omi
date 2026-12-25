import OmiSupport
import SwiftUI

/// The lifecycle of the currently selected marketplace filter query. `filteredApps == nil`
/// is not enough to distinguish a query that has not produced a result from a completed
/// query with no matches.
enum AppFilterResultsQueryState: Equatable {
  case unknown
  case loading
  case completed
  case failed
}

/// State management for apps/plugins functionality
@MainActor
class AppProvider: ObservableObject {
  @Published var apps: [OmiApp] = []
  @Published var popularApps: [OmiApp] = []  // Featured apps (is_popular=true)
  @Published var integrationApps: [OmiApp] = []  // Apps with external_integration capability
  @Published var chatApps: [OmiApp] = []  // Apps with chat capability
  @Published var summaryApps: [OmiApp] = []  // Apps with memories capability
  @Published var notificationApps: [OmiApp] = []  // Apps with proactive_notification capability
  @Published var enabledApps: [OmiApp] = []
  @Published var localSkills: [LocalSkillsStore.Skill] = []  // User-authored skills on disk
  @Published var localMcpServers: [LocalMcpStore.Entry] = []  // ~/.omi/mcp.json entries
  @Published var mcpCatalog: [ExtensionCatalog.Entry] = []  // Marketplace MCP servers
  @Published var skillCatalog: [ExtensionCatalog.Entry] = []  // Marketplace skills
  @Published var isLoadingMcpCatalog = false
  @Published var isLoadingSkillCatalog = false
  @Published var mcpStatuses: [String: McpServerProbe.Status] = [:]
  private var mcpCatalogCache: [String: [ExtensionCatalog.Entry]] = [:]
  private var skillCatalogCache: [String: [ExtensionCatalog.Entry]] = [:]
  @Published var categories: [OmiAppCategory] = []
  @Published var capabilities: [OmiAppCapability] = []

  @Published var isLoading = false
  @Published var isSearching = false
  @Published var appLoadingStates: [String: Bool] = [:]

  @Published var searchQuery = "" {
    didSet {
      guard searchQuery != oldValue else { return }
      invalidateFilteredAppsQuery()
    }
  }
  @Published var selectedCategory: String? {
    didSet {
      guard selectedCategory != oldValue else { return }
      invalidateFilteredAppsQuery()
    }
  }
  @Published var selectedCapability: String? {
    didSet {
      guard selectedCapability != oldValue else { return }
      invalidateFilteredAppsQuery()
    }
  }
  @Published var showInstalledOnly = false {
    didSet {
      guard showInstalledOnly != oldValue else { return }
      invalidateFilteredAppsQuery()
    }
  }

  @Published var errorMessage: String?
  @Published var filteredApps: [OmiApp]?
  @Published private(set) var filteredAppsQueryState: AppFilterResultsQueryState = .unknown
  @Published var hasMoreFilteredApps = false
  @Published var isLoadingMore = false

  private var filteredAppsOffset = 0
  private let filteredAppsPageSize = 50
  private let filteredAppsCacheLimit = 20
  private var marketplaceApps: [OmiApp] = []
  private var filteredAppsCache: [FilterKey: FilterCacheEntry] = [:]
  private var filteredAppsCacheOrder: [FilterKey] = []

  private let apiClient = APIClient.shared

  var hasActiveFilters: Bool {
    normalizedSearchQuery != nil || selectedCategory != nil || selectedCapability != nil || showInstalledOnly
  }

  private var normalizedSearchQuery: String? {
    let normalizedQuery = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
    return normalizedQuery.isEmpty ? nil : normalizedQuery
  }

  private var currentFilterKey: FilterKey? {
    guard hasActiveFilters else { return nil }
    return FilterKey(
      query: normalizedSearchQuery,
      category: selectedCategory,
      capability: selectedCapability,
      installedOnly: showInstalledOnly
    )
  }

  private struct FilterKey: Hashable {
    let query: String?
    let category: String?
    let capability: String?
    let installedOnly: Bool
  }

  private struct FilterCacheEntry {
    var apps: [OmiApp]
    var offset: Int
    var hasMore: Bool
  }

  // MARK: - Session Lifecycle

  func resetSessionState() {
    apps = []
    popularApps = []
    integrationApps = []
    chatApps = []
    summaryApps = []
    notificationApps = []
    enabledApps = []
    categories = []
    capabilities = []
    marketplaceApps = []
    filteredAppsCache = [:]
    filteredAppsCacheOrder = []

    isLoading = false
    isSearching = false
    appLoadingStates = [:]

    searchQuery = ""
    selectedCategory = nil
    selectedCapability = nil
    showInstalledOnly = false

    errorMessage = nil
    filteredApps = nil
    filteredAppsQueryState = .unknown
    hasMoreFilteredApps = false
    isLoadingMore = false
    filteredAppsOffset = 0
  }

  // MARK: - Fetch Methods

  /// Fetch only chat-capable apps for startup chat picker warmup.
  /// The full Apps page still loads categories, capabilities, ratings, and all groups on first use.
  func fetchChatAppsForStartup() async {
    do {
      let v2Response = try await apiClient.getAppsV2()
      let chat = v2Response.groups.first { $0.capability.id == "chat" }?.data ?? []
      chatApps = chat
      log("Fetched \(chatApps.count) chat apps for startup")
    } catch {
      logError("Failed to fetch startup chat apps", error: error)
    }
  }

  /// Fetch all apps data using v2/apps endpoint (grouped by capability, matching Flutter)
  func fetchApps() async {
    isLoading = true
    errorMessage = nil
    // Owner fence: capture the account this fetch belongs to. An account switch
    // (resetStartupState → resetSessionState) can land mid-fetch; without this
    // the in-flight response would repopulate the previous account's apps and
    // per-user enabled flags over the reset state.
    let ownerID = RuntimeOwnerIdentity.currentOwnerId()
    defer {
      isLoading = false
      NotificationCenter.default.post(name: .appsPageDidLoad, object: nil)
    }

    do {
      // Fetch grouped apps and metadata in parallel
      async let v2AppsTask = apiClient.getAppsV2()
      async let categoriesTask = apiClient.getAppCategories()
      async let capabilitiesTask = apiClient.getAppCapabilities()

      let (v2Response, fetchedCategories, fetchedCapabilities) = try await (
        v2AppsTask,
        categoriesTask,
        capabilitiesTask
      )

      // Process groups off main thread
      let processed = await Task.detached(priority: .utility) {
        var dedupedApps: [OmiApp] = []
        var popular: [OmiApp] = []
        var integration: [OmiApp] = []
        var chat: [OmiApp] = []
        var summary: [OmiApp] = []
        var notification: [OmiApp] = []
        var allApps: [OmiApp] = []

        for group in v2Response.groups {
          allApps.append(contentsOf: group.data)
          switch group.capability.id {
          case "popular":
            popular = group.data
          case "external_integration":
            integration = group.data
          case "chat":
            chat = group.data
          case "memories":
            summary = group.data
          case "proactive_notification":
            notification = group.data
          default:
            break
          }
        }

        // Remove duplicates
        var seenIds = Set<String>()
        dedupedApps = allApps.filter { app in
          if seenIds.contains(app.id) { return false }
          seenIds.insert(app.id)
          return true
        }

        return (dedupedApps, popular, integration, chat, summary, notification)
      }.value

      // Owner fence: drop the response if the account switched while fetching.
      guard RuntimeOwnerIdentity.currentOwnerId() == ownerID else { return }

      // Batch-assign all @Published properties on main actor
      apps = processed.0
      marketplaceApps = processed.0
      filteredApps = nil
      popularApps = processed.1
      integrationApps = processed.2
      chatApps = processed.3
      summaryApps = processed.4
      notificationApps = processed.5
      categories = fetchedCategories
      capabilities = fetchedCapabilities

      updateDerivedLists()

      log(
        "Fetched \(apps.count) apps via v2: \(popularApps.count) featured, \(integrationApps.count) integrations, \(chatApps.count) chat, \(summaryApps.count) summary, \(notificationApps.count) notifications"
      )

      // Enrich ratings + enabled state in background.
      // v2/apps returns rating_avg=0 and may not include per-user enabled state.
      // v1/apps is user-specific and has real ratings + correct enabled field.
      Task {
        do {
          let ratedApps = try await self.apiClient.getAppsWithRatings()
          // Owner fence: the ratings/enabled enrichment must not write the
          // previous account's per-user enabled flags after an account switch.
          guard RuntimeOwnerIdentity.currentOwnerId() == ownerID else { return }
          // Build a map of id → full app (for ratings AND enabled state).
          // The API can return duplicate app ids; use last-write-wins.
          let v1Map = Dictionary(lastWriteWins: ratedApps.map { ($0.id, $0) })
          func enrich(_ list: inout [OmiApp]) {
            for index in list.indices {
              guard let v1App = v1Map[list[index].id] else { continue }
              if v1App.ratingCount > 0 {
                list[index].ratingAvg = v1App.ratingAvg
                list[index].ratingCount = v1App.ratingCount
              }
              // Sync enabled state from user-specific v1/apps response
              list[index].enabled = v1App.enabled
            }
          }
          enrich(&self.apps)
          enrich(&self.marketplaceApps)
          enrich(&self.popularApps)
          enrich(&self.integrationApps)
          enrich(&self.chatApps)
          enrich(&self.summaryApps)
          enrich(&self.notificationApps)
          self.updateDerivedLists()
        } catch {
          // silently fail — ratings are supplementary
        }
      }
    } catch {
      logError("Failed to fetch apps", error: error)
      errorMessage = "Failed to load apps: \(error.localizedDescription)"
    }
  }

  /// Search apps with current filters
  func searchApps() async {
    guard hasActiveFilters else {
      // Reset to default view
      filteredAppsOffset = 0
      hasMoreFilteredApps = false
      if !marketplaceApps.isEmpty {
        apps = marketplaceApps
        filteredApps = nil
        filteredAppsQueryState = .unknown
        updateDerivedLists()
        return
      }
      await fetchApps()
      return
    }

    guard let cacheKey = currentFilterKey else { return }

    if let cached = cachedFilteredApps(for: cacheKey) {
      filteredApps = cached.apps
      filteredAppsOffset = cached.offset
      hasMoreFilteredApps = cached.hasMore
      filteredAppsQueryState = .completed
      return
    }

    isSearching = true
    filteredAppsQueryState = .loading
    errorMessage = nil
    defer { isSearching = false }

    do {
      filteredAppsOffset = 0
      let results = try await apiClient.searchApps(
        query: normalizedSearchQuery,
        category: selectedCategory,
        capability: selectedCapability,
        installedOnly: showInstalledOnly,
        limit: filteredAppsPageSize,
        offset: 0
      )
      guard currentFilterKey == cacheKey else { return }
      filteredApps = results
      hasMoreFilteredApps = results.count >= filteredAppsPageSize
      filteredAppsQueryState = .completed
      cacheFilteredApps(
        FilterCacheEntry(
          apps: results,
          offset: filteredAppsOffset,
          hasMore: hasMoreFilteredApps
        ),
        for: cacheKey
      )
    } catch {
      guard currentFilterKey == cacheKey else { return }
      logError("Failed to search apps", error: error)
      errorMessage = "Search failed: \(error.localizedDescription)"
      hasMoreFilteredApps = false
      filteredAppsQueryState = .failed
    }
  }

  /// Load more apps for the current search/filter set.
  func loadMoreFilteredApps() async {
    guard hasActiveFilters,
      hasMoreFilteredApps,
      !isLoadingMore,
      let cacheKey = currentFilterKey
    else { return }

    isLoadingMore = true
    let newOffset = filteredAppsOffset + filteredAppsPageSize
    defer { isLoadingMore = false }

    do {
      let results = try await apiClient.searchApps(
        query: normalizedSearchQuery,
        category: selectedCategory,
        capability: selectedCapability,
        installedOnly: showInstalledOnly,
        limit: filteredAppsPageSize,
        offset: newOffset
      )
      guard currentFilterKey == cacheKey else { return }
      if !results.isEmpty {
        var updatedResults = filteredApps ?? []
        updatedResults.append(contentsOf: results)
        filteredApps = updatedResults
        filteredAppsOffset = newOffset
        hasMoreFilteredApps = results.count >= filteredAppsPageSize
        cacheFilteredApps(
          FilterCacheEntry(
            apps: updatedResults,
            offset: filteredAppsOffset,
            hasMore: hasMoreFilteredApps
          ),
          for: cacheKey
        )
        log("Loaded \(results.count) more filtered apps")
      } else {
        hasMoreFilteredApps = false
        if var cached = cachedFilteredApps(for: cacheKey) {
          cached.hasMore = false
          cacheFilteredApps(cached, for: cacheKey)
        }
      }
    } catch {
      logError("Failed to load more filtered apps", error: error)
    }
  }

  /// Clear category filter results
  func clearCategoryFilter() {
    selectedCategory = nil
    filteredApps = nil
    filteredAppsOffset = 0
    hasMoreFilteredApps = false
    filteredAppsQueryState = .unknown
  }

  /// Fetch user's enabled apps
  func fetchEnabledApps() async {
    do {
      enabledApps = try await apiClient.getEnabledApps()
      chatApps = enabledApps.filter { $0.worksWithChat }
    } catch {
      logError("Failed to fetch enabled apps", error: error)
    }
  }

  /// Re-scan the user's local skills and MCP servers under ~/.omi.
  func fetchUserExtensions() async {
    localSkills = LocalSkillsStore.listSkills()
    localMcpServers = LocalMcpStore.listServers()
  }

  /// Ask every configured server whether it actually answers. Probes run concurrently and publish
  /// as they land, so one slow server does not hold the others' status.
  func refreshMcpStatuses() async {
    let servers = LocalMcpStore.readAllServers()
    let names = servers.keys.sorted()
    for name in names where mcpStatuses[name] == nil { mcpStatuses[name] = .checking }
    // A server removed since the last pass must not keep a stale badge.
    mcpStatuses = mcpStatuses.filter { servers[$0.key] != nil }

    let targets = names.compactMap { name -> (String, McpServerProbe.Target)? in
      guard let entry = servers[name] as? [String: Any] else { return nil }
      return (name, McpServerProbe.Target(entry: entry))
    }
    await withTaskGroup(of: (String, McpServerProbe.Status).self) { group in
      for (name, target) in targets {
        group.addTask { (name, await McpServerProbe.probe(target)) }
      }
      for await (name, status) in group { mcpStatuses[name] = status }
    }
  }

  /// Marketplace catalogs. The service is fail-open, so a failure lands here as an empty list and
  /// the installed sections above it are unaffected.
  ///
  /// Results are held for the session and keyed by query: browsing away from the tab and back
  /// otherwise re-ran dozens of requests — the catalogs each resolve one detail fetch per entry —
  /// for a list the user just looked at.
  func fetchMcpCatalog(search: String) async {
    let key = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if let cached = mcpCatalogCache[key] {
      mcpCatalog = cached
      return
    }
    isLoadingMcpCatalog = true
    let entries = await ExtensionCatalogService.mcpEntries(search: search)
    isLoadingMcpCatalog = false
    // An empty result is a failed or unreachable catalog as often as it is a genuine miss, and
    // caching that would keep the section empty for the rest of the session.
    if !entries.isEmpty { mcpCatalogCache[key] = entries }
    mcpCatalog = entries
  }

  func fetchSkillCatalog(search: String) async {
    let key = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if let cached = skillCatalogCache[key] {
      skillCatalog = cached
      return
    }
    isLoadingSkillCatalog = true
    let entries = await ExtensionCatalogService.skillEntries(search: search)
    isLoadingSkillCatalog = false
    if !entries.isEmpty { skillCatalogCache[key] = entries }
    skillCatalog = entries
  }

  // MARK: - App Management

  /// Toggle app enabled state
  func toggleApp(_ app: OmiApp) async {
    appLoadingStates[app.id] = true
    defer { appLoadingStates[app.id] = false }

    do {
      let newEnabled = !app.enabled
      if app.enabled {
        try await apiClient.disableApp(appId: app.id)
        // Track app disabled
        AnalyticsManager.shared.appDisabled(appId: app.id, appName: app.name)
      } else {
        try await apiClient.enableApp(appId: app.id)
        // Track app enabled
        AnalyticsManager.shared.appEnabled(appId: app.id, appName: app.name)
      }

      // Update local state across all lists
      setEnabled(newEnabled, for: app.id, in: &apps)
      setEnabled(newEnabled, for: app.id, in: &marketplaceApps)
      setEnabled(newEnabled, for: app.id, in: &popularApps)
      setEnabled(newEnabled, for: app.id, in: &integrationApps)
      setEnabled(newEnabled, for: app.id, in: &chatApps)
      setEnabled(newEnabled, for: app.id, in: &summaryApps)
      setEnabled(newEnabled, for: app.id, in: &notificationApps)
      setEnabled(newEnabled, for: app.id, in: &filteredApps)
      updateCachedEnabledState(appId: app.id, enabled: newEnabled)

      updateDerivedLists()
      if showInstalledOnly && !newEnabled {
        await searchApps()
      }

      log("Toggled app \(app.id) to enabled=\(!app.enabled)")
    } catch {
      logError("Failed to toggle app", error: error)
      OmiToastCenter.shared.notice(
        "Couldn't \(app.enabled ? "turn off" : "install") \(app.name). Try again.",
        systemImage: "exclamationmark.triangle")
    }
  }

  /// Enable an app
  func enableApp(_ app: OmiApp) async {
    guard !app.enabled else { return }
    await toggleApp(app)
  }

  /// Disable an app
  func disableApp(_ app: OmiApp) async {
    guard app.enabled else { return }
    await toggleApp(app)
  }

  // MARK: - Helpers

  /// Check if an app is currently loading
  func isAppLoading(_ appId: String) -> Bool {
    appLoadingStates[appId] ?? false
  }

  /// Update derived lists from main apps list
  private func updateDerivedLists() {
    enabledApps = apps.filter { $0.enabled }
    // Note: chatApps is populated from v2 response, but we also include enabled chat apps
    // that might not be in the original chatApps list
    let enabledChatApps = enabledApps.filter { $0.worksWithChat }
    let existingChatIds = Set(chatApps.map { $0.id })
    for app in enabledChatApps {
      if !existingChatIds.contains(app.id) {
        chatApps.append(app)
      }
    }
  }

  private func setEnabled(_ enabled: Bool, for appId: String, in list: inout [OmiApp]) {
    guard let index = list.firstIndex(where: { $0.id == appId }) else { return }
    list[index].enabled = enabled
  }

  private func setEnabled(_ enabled: Bool, for appId: String, in list: inout [OmiApp]?) {
    guard var updatedList = list else { return }
    setEnabled(enabled, for: appId, in: &updatedList)
    list = updatedList
  }

  private func invalidateFilteredAppsQuery() {
    filteredApps = nil
    filteredAppsOffset = 0
    hasMoreFilteredApps = false
    filteredAppsQueryState = .unknown
  }

  private func cachedFilteredApps(for key: FilterKey) -> FilterCacheEntry? {
    guard let cached = filteredAppsCache[key] else { return nil }
    filteredAppsCacheOrder.removeAll { $0 == key }
    filteredAppsCacheOrder.append(key)
    return cached
  }

  private func cacheFilteredApps(_ entry: FilterCacheEntry, for key: FilterKey) {
    filteredAppsCache[key] = entry
    filteredAppsCacheOrder.removeAll { $0 == key }
    filteredAppsCacheOrder.append(key)

    while filteredAppsCacheOrder.count > filteredAppsCacheLimit {
      let staleKey = filteredAppsCacheOrder.removeFirst()
      filteredAppsCache[staleKey] = nil
    }
  }

  private func removeCachedFilteredApps(for key: FilterKey) {
    filteredAppsCache[key] = nil
    filteredAppsCacheOrder.removeAll { $0 == key }
  }

  private func updateCachedEnabledState(appId: String, enabled: Bool) {
    for key in Array(filteredAppsCache.keys) {
      if key.installedOnly {
        removeCachedFilteredApps(for: key)
        continue
      }

      guard var cached = filteredAppsCache[key],
        let index = cached.apps.firstIndex(where: { $0.id == appId })
      else { continue }
      cached.apps[index].enabled = enabled
      cacheFilteredApps(cached, for: key)
    }
  }

  /// Get apps filtered by category (supports special section IDs)
  func apps(forCategory category: String) -> [OmiApp] {
    switch category {
    case "featured":
      return popularApps
    case "integrations":
      return integrationApps
    case "notifications":
      return notificationApps
    default:
      return apps.filter { $0.category == category }
    }
  }

  /// Get apps filtered by capability
  func apps(forCapability capability: String) -> [OmiApp] {
    apps.filter { $0.capabilities.contains(capability) }
  }

  /// Clear all marketplace filter/search state. Fresh catalog presentations
  /// (the Home popup) call this so they open on the unfiltered sections
  /// instead of whatever filters an earlier visit left behind. Results from
  /// searches still in flight are discarded by their `currentFilterKey`
  /// guard once this runs.
  func clearFilters() {
    searchQuery = ""
    selectedCategory = nil
    selectedCapability = nil
    showInstalledOnly = false
    filteredApps = nil
    filteredAppsOffset = 0
    hasMoreFilteredApps = false
    filteredAppsQueryState = .unknown
  }
}
