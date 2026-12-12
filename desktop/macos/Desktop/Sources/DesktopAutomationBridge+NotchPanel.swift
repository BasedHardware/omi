import Foundation

/// Notch panel automation actions (non-production): turn Open Notch on Click and the compact
/// panel on or off through the same `ShortcutSettings` values the Settings switches bind to,
/// drive a pointer entry, exit or click on the closed notch, and read back what the notch shows.
/// The `notch-compact-panel` flow uses them to exercise the click-to-open path and the open panel.
extension DesktopAutomationActionRegistry {
  func registerNotchPanelActions() {
    register(
      name: "notch_panel_settings",
      effects: [.localState],
      summary:
        "Set Open Notch on Click and Compact notch panel through ShortcutSettings (non-prod). opensOnClick, compactPanel = true|false; omitted values stay as they are",
      params: ["opensOnClick", "compactPanel"]
    ) { params in
      guard AppBuild.isNonProduction else {
        return ["error": "notch_panel_settings is disabled on production bundles"]
      }
      let opensOnClick = try Self.notchPanelFlag(params["opensOnClick"], name: "opensOnClick")
      let compactPanel = try Self.notchPanelFlag(params["compactPanel"], name: "compactPanel")
      if let opensOnClick { ShortcutSettings.shared.notchOpensOnClick = opensOnClick }
      if let compactPanel { ShortcutSettings.shared.notchCompactPanel = compactPanel }
      guard let bar = FloatingControlBarManager.shared.window else {
        return ["error": "no floating bar window"]
      }
      return bar.automationNotchPanelSnapshot
    }

    register(
      name: "notch_panel",
      effects: [.localState],
      summary:
        "Simulate a pointer entry, exit or click on the closed notch and read the notch panel state (non-prod). action=enter|exit|click|state",
      params: ["action"]
    ) { params in
      guard AppBuild.isNonProduction else {
        return ["error": "notch_panel is disabled on production bundles"]
      }
      guard let bar = FloatingControlBarManager.shared.window else {
        return ["error": "no floating bar window"]
      }
      switch params["action"] ?? "state" {
      case "enter":
        bar.automationSimulateNotchPointer(inside: true)
      case "exit":
        bar.automationSimulateNotchPointer(inside: false)
      case "click":
        // The same call the closed notch's right side makes when Open Notch on Click is on.
        bar.openNotchMenuFromClick()
      case "state":
        break
      default:
        throw DesktopAutomationActionError.invalidParams("action must be enter, exit, click, or state")
      }
      return bar.automationNotchPanelSnapshot
    }
  }

  /// nil when the flag was not passed; anything other than true or false is a harness bug.
  private static func notchPanelFlag(_ raw: String?, name: String) throws -> Bool? {
    guard let raw else { return nil }
    switch raw.lowercased() {
    case "true": return true
    case "false": return false
    default: throw DesktopAutomationActionError.invalidParams("\(name) must be true or false")
    }
  }
}
