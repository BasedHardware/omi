import Foundation

/// The app and keyword lists in the assistant settings. Each change goes to the account at once,
/// because the next pull writes the account's list over this Mac's.
extension SettingsSyncManager {
  @discardableResult
  func setTaskExtractionAllowed(_ allowed: Bool, app: String) -> Task<Void, Never>? {
    let settings = TaskAssistantSettings.shared
    if allowed { settings.allowApp(app) } else { settings.disallowApp(app) }
    return pushPartialUpdate(
      AssistantSettingsResponse(task: TaskSettingsResponse(allowedApps: settings.allowedApps.sorted())))
  }

  @discardableResult
  func setBrowserKeyword(_ keyword: String, listed: Bool) -> Task<Void, Never>? {
    let settings = TaskAssistantSettings.shared
    if listed { settings.addBrowserKeyword(keyword) } else { settings.removeBrowserKeyword(keyword) }
    return pushPartialUpdate(
      AssistantSettingsResponse(task: TaskSettingsResponse(browserKeywords: settings.browserKeywords)))
  }

  @discardableResult
  func setMemoryExtractionExcluded(_ excluded: Bool, app: String) -> Task<Void, Never>? {
    let settings = MemoryAssistantSettings.shared
    if excluded { settings.excludeApp(app) } else { settings.includeApp(app) }
    return pushPartialUpdate(
      AssistantSettingsResponse(memory: MemorySettingsResponse(excludedApps: settings.excludedApps.sorted())))
  }
}
