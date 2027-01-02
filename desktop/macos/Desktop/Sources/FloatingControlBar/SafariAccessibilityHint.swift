import AppKit
import ApplicationServices

/// Safari is captured only when Omi can read its window title through Accessibility
/// (`SafariWindowPrivacy`). Without that access, the controls that show the state of screen capture
/// say so while Safari is in front, so it never goes missing silently.
@MainActor
enum SafariAccessibilityHint {
  static let text = "Omi can't see Safari. Allow Accessibility"

  nonisolated static func isDue(app: String?, captureOn: Bool, accessibilityWorks: Bool) -> Bool {
    guard let app, captureOn, !accessibilityWorks else { return false }
    return SafariWindowPrivacy.appNames.contains(app)
  }

  static var isAccessibilityWorking: Bool {
    let appState = AppState.current
    return (AXIsProcessTrusted() || appState?.hasAccessibilityPermission == true)
      && appState?.isAccessibilityBroken != true
  }

  /// The Permissions page covers both a missing grant and one that stopped working after an update.
  static func openPermissions() {
    AppDelegate.summonWindowTarget()?.openMainAppWindow()
    OMIApp.navigate(to: .permissions)
  }
}

/// The hint under Screen Capture in the status-bar menu, which every Mac has.
@MainActor
final class SafariAccessibilityMenuBarItem: NSObject {
  static let shared = SafariAccessibilityMenuBarItem()

  /// Seams for tests.
  var isDue: () -> Bool = {
    SafariAccessibilityHint.isDue(
      app: ProactiveAssistantsPlugin.shared.currentStatus.currentApp,
      captureOn: SystemCaptureControls.isScreenCaptureOn,
      accessibilityWorks: SafariAccessibilityHint.isAccessibilityWorking)
  }
  var open: () -> Void = { SafariAccessibilityHint.openPermissions() }

  func make() -> NSMenuItem {
    let item = NSMenuItem(title: SafariAccessibilityHint.text, action: #selector(openPermissions), keyEquivalent: "")
    item.target = self
    item.isHidden = true
    return item
  }

  /// Called each time the menu opens.
  func refresh(_ menu: NSMenu) {
    menu.items.first { $0.target === self }?.isHidden = !isDue()
  }

  @objc private func openPermissions() { open() }
}
