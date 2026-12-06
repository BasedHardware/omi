import AppKit
import OmiTheme
import SwiftUI

/// Floating suggestion card. It never takes focus from the meeting app and is excluded
/// from screen sharing and screenshots, so the other side never sees the coaching.
@MainActor
final class CoachCardPanel {
  private var panel: NSPanel?

  func show(_ card: CoachCard) {
    let panel = panel ?? makePanel()
    self.panel = panel
    panel.contentView = NSHostingView(
      rootView: CoachCardView(card: card, onCopy: { Self.copy(card.text) }, onDismiss: { [weak self] in self?.hide() }))
    position(panel)
    // A card is background presentation: it must not acquire keyboard focus.
    if FloatingBarPresentationPolicy.shouldMakeKeyOnPresent(request: .background) {
      panel.makeKeyAndOrderFront(nil)
    } else {
      panel.orderFrontRegardless()
    }
  }

  func hide() {
    panel?.orderOut(nil)
  }

  private func makePanel() -> NSPanel {
    let panel = NSPanel(
      contentRect: NSRect(x: 0, y: 0, width: 340, height: 140),
      styleMask: [.nonactivatingPanel, .borderless],
      backing: .buffered, defer: true)
    panel.isFloatingPanel = true
    panel.level = .floating
    panel.becomesKeyOnlyIfNeeded = true
    panel.hidesOnDeactivate = false
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.hasShadow = true
    panel.sharingType = .none
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    return panel
  }

  private func position(_ panel: NSPanel) {
    guard let screen = NSScreen.main else { return }
    let size = panel.contentView?.fittingSize ?? NSSize(width: 340, height: 140)
    let frame = screen.visibleFrame
    panel.setFrame(
      NSRect(x: frame.maxX - size.width - 24, y: frame.maxY - size.height - 24, width: size.width, height: size.height),
      display: true)
  }

  private static func copy(_ text: String) {
    let pasteboard = NSPasteboard.general
    pasteboard.prepareForNewContents(with: .currentHostOnly)
    pasteboard.setString(text, forType: .string)
  }
}

private struct CoachCardView: View {
  let card: CoachCard
  let onCopy: () -> Void
  let onDismiss: () -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.sm) {
      Text(card.kind == .reply ? "You could say" : "You could ask")
        .scaledFont(size: OmiType.caption, weight: .semibold)
        .foregroundStyle(Ink.secondary)
      Text(card.text).scaledFont(size: OmiType.subheading)
        .foregroundStyle(Ink.primary)
        .fixedSize(horizontal: false, vertical: true)
      HStack {
        Button("Copy", action: onCopy).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
        Spacer()
        Button("Dismiss", action: onDismiss).buttonStyle(OmiButtonStyle(.secondary, size: .compact))
      }
    }
    .padding(OmiSpacing.lg)
    .frame(width: 340, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: OmiChrome.chipRadius).fill(Ink.surface))
    .overlay(RoundedRectangle(cornerRadius: OmiChrome.chipRadius).stroke(Ink.hairline))
  }
}
