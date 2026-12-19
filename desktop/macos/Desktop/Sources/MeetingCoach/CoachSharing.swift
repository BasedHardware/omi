import AppKit

/// Claude has no local API this app can drive, so sharing is a copy the user pastes.
/// Nothing is put in a URL, and no connection state is claimed.
enum CoachClaudeHandoff {
  static let desktopBundleID = "com.anthropic.claudefordesktop"

  static func handoff(_ text: String) {
    let pasteboard = NSPasteboard.general
    pasteboard.prepareForNewContents(with: .currentHostOnly)
    pasteboard.setString(text, forType: .string)
    // Clipboard managers skip concealed items, so the shared text is not archived.
    pasteboard.setString("", forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
    if let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: desktopBundleID) {
      NSWorkspace.shared.openApplication(at: app, configuration: NSWorkspace.OpenConfiguration())
    } else if let web = URL(string: "https://claude.ai/new") {
      NSWorkspace.shared.open(web)
    }
  }
}
