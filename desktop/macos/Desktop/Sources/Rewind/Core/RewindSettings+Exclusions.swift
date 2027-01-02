// The apps the person keeps out of Omi, taken from both lists.
//
// The list in Settings belongs to this Mac. The one for memories belongs to the account and has had no pane of its own
// since August 2026, but what was chosen there still holds. An app in either list is kept out at every step: no
// picture, no memory made from it, and none of its memories given to a model.

import Foundation

extension RewindSettings {
  var allExcludedApps: Set<String> { excludedApps.union(MemoryAssistantSettings.storedExcludedApps) }

  /// Take an app off both lists.
  @MainActor
  func stopExcluding(_ appName: String) {
    objectWillChange.send()
    SettingsSyncManager.shared.setMemoryExtractionExcluded(false, app: appName)
    includeApp(appName)
  }

  /// Back to the apps Omi comes with, on both lists.
  @MainActor
  func resetExclusions() {
    for appName in MemoryAssistantSettings.storedExcludedApps { stopExcluding(appName) }
    resetToDefaults()
  }
}
