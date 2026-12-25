import Foundation

/// Settings the user changed on this Mac that the server has not accepted yet.
///
/// A failed push used to be logged and forgotten, so the next pull wrote the old
/// server value back over the user's choice. The changed fields are kept per owner
/// until a push succeeds: a pull skips them, and re-sends them first.
/// Screen capture is left out; `screenAnalysisHeldOffByUser` already protects it.
@MainActor
enum UnsentSettingsEdits {
  static func remember(_ settings: AssistantSettingsResponse, ownerID: String) {
    var edits = json(settings)
    if var shared = edits["shared"] as? [String: Any] {
      shared["screen_analysis_enabled"] = nil
      edits["shared"] = shared.isEmpty ? nil : shared
    }
    guard !edits.isEmpty else { return }
    store(merge(stored(ownerID), edits), ownerID: ownerID)
  }

  static func pending(ownerID: String) -> AssistantSettingsResponse? {
    let edits = stored(ownerID)
    return edits.isEmpty ? nil : response(edits)
  }

  /// The server settled `settings`. A field changed again since then stays unsent.
  static func forget(_ settings: AssistantSettingsResponse, ownerID: String) {
    let edits = stored(ownerID)
    guard !edits.isEmpty else { return }
    store(remove(json(settings), from: edits, onlyIfEqual: true), ownerID: ownerID)
  }

  static func removing(from remote: AssistantSettingsResponse, ownerID: String) -> AssistantSettingsResponse {
    let edits = stored(ownerID)
    guard !edits.isEmpty else { return remote }
    return response(remove(edits, from: json(remote), onlyIfEqual: false)) ?? remote
  }

  private static func key(_ ownerID: String) -> String { "assistantSettings.unsent.\(ownerID)" }

  private static func stored(_ ownerID: String) -> [String: Any] {
    UserDefaults.standard.data(forKey: key(ownerID))
      .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
  }

  private static func store(_ edits: [String: Any], ownerID: String) {
    let data = edits.isEmpty ? nil : try? JSONSerialization.data(withJSONObject: edits)
    UserDefaults.standard.set(data, forKey: key(ownerID))
  }

  private static func json(_ settings: AssistantSettingsResponse) -> [String: Any] {
    guard let data = try? JSONEncoder().encode(settings) else { return [:] }
    return (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
  }

  private static func response(_ json: [String: Any]) -> AssistantSettingsResponse? {
    guard let data = try? JSONSerialization.data(withJSONObject: json) else { return nil }
    return try? JSONDecoder().decode(AssistantSettingsResponse.self, from: data)
  }

  private static func merge(_ old: [String: Any], _ new: [String: Any]) -> [String: Any] {
    old.merging(new) { old, new in
      guard let old = old as? [String: Any], let new = new as? [String: Any] else { return new }
      return merge(old, new)
    }
  }

  private static func remove(_ fields: [String: Any], from base: [String: Any], onlyIfEqual: Bool) -> [String: Any] {
    var result = base
    for (name, value) in fields {
      if let section = value as? [String: Any], let current = result[name] as? [String: Any] {
        let left = remove(section, from: current, onlyIfEqual: onlyIfEqual)
        result[name] = left.isEmpty ? nil : left
      } else if !onlyIfEqual || (result[name] as? NSObject) == (value as? NSObject) {
        result[name] = nil
      }
    }
    return result
  }
}
