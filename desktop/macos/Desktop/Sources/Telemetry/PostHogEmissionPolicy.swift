import Foundation

/// Suppress unchanged profiles and noisy silent-mic transitions at the PostHog boundary.
/// PostHogManager keeps this state on the main actor and discards it on SDK reset.
struct PostHogEmissionPolicy {
  private var owner: String?
  private var profile: [String: AnyHashable] = [:]
  private var hour: Int?
  private var reported: Set<[String]> = []

  private mutating func select(_ id: String) {
    if owner != id {
      self = Self()
      owner = id
    }
  }

  mutating func shouldIdentify(_ id: String, properties: [String: Any]) -> Bool {
    select(id)
    var changed = false
    for (key, value) in properties {
      guard let scalar = value as? AnyHashable else {
        profile.removeValue(forKey: key)
        changed = true
        continue
      }
      if profile.updateValue(scalar, forKey: key) != scalar { changed = true }
    }
    return changed
  }

  /// Only repeated silent-mic recovery attempts are noisy. Keep each transition once
  /// per UTC hour, leaving exhausted outcomes, voice turns and other events intact.
  mutating func shouldReportHealth(_ id: String, properties: [String: Any], now: Date) -> Bool {
    guard properties["health_event"] as? String == "fallback_triggered",
      properties["area"] as? String == "silent_mic",
      let outcome = properties["outcome"] as? String, outcome == "degraded" || outcome == "recovered",
      let reason = properties["reason"] as? String,
      let from = properties["from"] as? String, let to = properties["to"] as? String
    else { return true }
    select(id)
    let current = Int(now.timeIntervalSince1970) / 3600
    if hour != current {
      hour = current
      reported.removeAll()
    }
    return reported.insert([from, to, reason, outcome]).inserted
  }
}
