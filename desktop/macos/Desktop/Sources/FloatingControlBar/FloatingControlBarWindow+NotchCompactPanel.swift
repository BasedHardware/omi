import AppKit

/// The notch's compact panel sizing and the open-on-click peek, kept out of
/// `FloatingControlBarWindow.swift` so that file does not grow.
extension FloatingControlBarWindow {
  /// Height of the open hover menu below the chrome. With the compact panel on, the panel
  /// (which carries its own bottom inset) replaces the control panel and its bottom margin.
  static func notchHoverMenuHeight(agentCount: Int, compactPanel: Bool) -> CGFloat {
    guard compactPanel else { return notchHoverMenuHeight(agentCount: agentCount) }
    guard NotchAgentMenuPresentation.shouldPresent(agentCount: agentCount) else { return 0 }
    return notchControlPanelTopOffset(agentCount: agentCount) + NotchCompactPanelLayout.panelHeight
  }

  /// Width of the open hover surface. Chat keeps `notchExpandedWidth` either way.
  static func notchHoverMenuWidth(compactPanel: Bool) -> CGFloat {
    compactPanel ? NotchCompactPanelLayout.surfaceWidth : notchExpandedWidth
  }

  /// Whether the open notch shows the compact panel (Settings > Floating Bar). Only the notch
  /// island has it; the pill list on displays without a notch keeps its controls.
  var notchCompactPanelActive: Bool {
    notchModeEnabled && ShortcutSettings.shared.notchCompactPanel
  }

  /// The compact panel is wider than the default menu; 0 when it is off.
  var notchCompactPanelMinWidth: CGFloat {
    notchCompactPanelActive ? NotchCompactPanelLayout.surfaceWidth : 0
  }

  /// The open hover menu's height for whichever panel is showing.
  func notchOpenMenuHeight(agentCount: Int) -> CGFloat {
    Self.notchHoverMenuHeight(agentCount: agentCount, compactPanel: notchCompactPanelActive)
  }

  /// Opens the menu for `request`. In open-on-click mode a pointer arriving at the closed notch
  /// (or its logo) only peeks it; explicit opens, such as the logo tap or Back to agent rows,
  /// always open it.
  func openNotchHoverMenu(for request: NotchClickToOpenPolicy.OpenRequest) {
    guard
      NotchClickToOpenPolicy.opensMenu(
        for: request,
        opensOnClick: ShortcutSettings.shared.notchOpensOnClick,
        menuVisible: state.isNotchHoverMenuVisible)
    else {
      setNotchPeeking(true)
      return
    }
    setNotchHoverMenuVisible(true)
  }

  /// Open-on-click mode: a click on the closed notch expands it fully. From
  /// there the pointer keeps it open and leaving closes it, as on hover.
  func openNotchMenuFromClick() {
    // Open first: the view keeps a peek that ends because the menu is open, so the open grows
    // out of the peek instead of first pulling back to the closed notch.
    setNotchHoverMenuVisible(true)
    setNotchPeeking(false)
  }

  func closeNotchHoverMenuAndPeek() {
    setNotchPeeking(false)
    setNotchHoverMenuVisible(false)
  }

  /// Pointer moves in open-on-click mode with the notch closed: hovering only peeks it. Returns
  /// whether that handled the move; otherwise hover drives the menu as usual.
  func peeksInsteadOfHovering(pointerInside: Bool) -> Bool {
    let opensOnClick = ShortcutSettings.shared.notchOpensOnClick
    guard
      NotchClickToOpenPolicy.hoverDrivesMenu(
        opensOnClick: opensOnClick, menuVisible: state.isNotchHoverMenuVisible)
    else {
      setNotchPeeking(
        NotchClickToOpenPolicy.peeks(
          opensOnClick: opensOnClick,
          menuVisible: state.isNotchHoverMenuVisible,
          pointerInside: pointerInside))
      return true
    }
    setNotchPeeking(false)
    return false
  }

  /// The notch panel state a flow asserts on, on top of `automationNotchStateSnapshot`.
  var automationNotchPanelSnapshot: [String: String] {
    var snapshot = automationNotchStateSnapshot
    snapshot["opensOnClick"] = ShortcutSettings.shared.notchOpensOnClick ? "true" : "false"
    snapshot["compactPanel"] = ShortcutSettings.shared.notchCompactPanel ? "true" : "false"
    snapshot["notchPeeking"] = state.notchPeeking ? "true" : "false"
    snapshot["hoverMenuVisible"] = state.isNotchHoverMenuVisible ? "true" : "false"
    snapshot["compactPanelShowing"] = notchCompactPanelActive && state.isNotchHoverMenuVisible ? "true" : "false"
    snapshot["agentSwitcherPinned"] = state.agentSwitcherPinned ? "true" : "false"
    snapshot["agentPillCount"] = "\(AgentPillsManager.shared.pills.count)"
    return snapshot
  }

  private func setNotchPeeking(_ peeking: Bool) {
    let allowed = peeking && notchModeEnabled && state.canShowNotchHoverMenu
    guard state.notchPeeking != allowed else { return }
    state.notchPeeking = allowed
  }
}
