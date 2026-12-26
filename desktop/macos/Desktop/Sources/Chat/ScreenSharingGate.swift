// The one check that decides whether chat, voice, and dictation may use the screen right now:
// the "Screen Sharing in Chat" switch first, then the Excluded Apps list.

import AppKit
import CoreGraphics
import Foundation

/// Why Omi may not use the screen for a chat, voice, or dictation request right now.
enum ScreenSharingBlock: Equatable, Sendable {
  /// "Screen Sharing in Chat" is off.
  case sharingOff
  /// The app in front is on the Excluded Apps list.
  case appExcluded
}

/// The one answer to "may Omi use the screen for this question?".
///
/// Every chat, floating-bar, push-to-talk, and dictation path that takes a picture goes through
/// `ScreenCaptureManager`, which asks here before touching any pixels. Rewind and meeting
/// screenshots have their own capture path and their own settings.
enum ScreenSharingGate {
  nonisolated static func currentBlock(
    sharingEnabled: Bool = ChatToolExecutor.isChatScreenshotSharingEnabled,
    frontAppName: () -> String? = { frontAppNameIgnoringOmi() },
    isExcluded: (String) -> Bool = { isAppExcluded($0) }
  ) -> ScreenSharingBlock? {
    guard sharingEnabled else { return .sharingOff }
    if let name = frontAppName(), isExcluded(name) { return .appExcluded }
    return nil
  }

  nonisolated static func isAppExcluded(_ appName: String) -> Bool {
    _ = RewindSettings.shared  // Loads the saved list on first use.
    return RewindCaptureExclusionGeneration.isExcluded(appName)
  }

  /// The Excluded Apps list, for readers of stored history: frames from before an app was excluded
  /// stay on this Mac, but chat, voice and outside agents do not get them.
  nonisolated static var excludedApps: Set<String> {
    _ = RewindSettings.shared  // Loads the saved list on first use.
    return RewindCaptureExclusionGeneration.excludedApps()
  }

  /// Called when the switch is flipped. The kernel hears it right away, so it also holds for a run
  /// that is still going. Turning it off replaces the voice session too: the old one still has the
  /// pictures and screen text it was sent earlier.
  @MainActor
  static func switchChanged(sharingEnabled: Bool = ChatToolExecutor.isChatScreenshotSharingEnabled) {
    if !sharingEnabled { NotchCardVoiceDelivery.shared.dropPendingCard() }
    Task { @MainActor in
      await AgentRuntimeProcess.shared.syncScreenSharing()
      guard !sharingEnabled, RealtimeHubController.shared.hasLiveVoiceSession else { return }
      _ = await RealtimeHubController.shared.refreshVoiceContextSnapshot()
      RealtimeHubController.shared.requestSessionHandoff(reason: .voiceContextFreshness)
    }
  }

  /// The app the user is looking at. Omi's own window can be in front when the question is typed
  /// in the main chat; the app right behind it is then the one that counts.
  nonisolated static func frontAppNameIgnoringOmi() -> String? {
    let ownPID = ProcessInfo.processInfo.processIdentifier
    if let front = NSWorkspace.shared.frontmostApplication, front.processIdentifier != ownPID {
      return front.localizedName
    }
    guard
      let windows = CGWindowListCopyWindowInfo(
        [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
    else { return nil }
    let behind = windows.first { window in
      (window[kCGWindowLayer as String] as? Int) == 0
        && (window[kCGWindowOwnerPID as String] as? Int32).map { $0 != ownPID } == true
    }
    guard let behind else { return nil }
    let pid = behind[kCGWindowOwnerPID as String] as? Int32
    return pid.flatMap { NSRunningApplication(processIdentifier: $0)?.localizedName }
      ?? behind[kCGWindowOwnerName as String] as? String
  }
}
