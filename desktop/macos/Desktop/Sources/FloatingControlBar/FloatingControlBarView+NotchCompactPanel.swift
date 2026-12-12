import AppKit
import Combine
import OmiTheme
import SwiftUI

/// The open-on-click peek and the compact panel's open and close sequence. One value so the view
/// keeps a single piece of state for them. 0 / false is the closed notch at rest.
struct NotchSurfaceMotion: Equatable {
  /// How far the closed notch eases out when peeking. Stays inside the panel's glow margin, so
  /// the window never resizes for it.
  static let peekWidth: CGFloat = 16
  static let peekHeight: CGFloat = 6

  /// Open-on-click mode: 0 = closed notch at rest, 1 = the small hover peek.
  var peek: CGFloat = 0
  /// Compact panel open sequence (see `FloatingBarMotion.CompactPanelOpen`): the surface widens,
  /// the panel area drops, then each box fades in. 0 = closed, 1 = open.
  var surfaceWidth: CGFloat = 0
  var panelDrop: CGFloat = 0
  var listeningBoxShown = false
  var tasksBoxShown = false
  /// Counts opens, so an open's completion that lands after a close and a new open is ignored.
  /// Kept across `reset()`.
  var openGeneration = 0

  /// Back to the closed notch at rest, with no animation in flight to finish.
  mutating func reset() {
    self = NotchSurfaceMotion(openGeneration: openGeneration)
  }

  /// Every step of the compact panel sequence open or closed at once.
  mutating func setCompactPanel(open: Bool) {
    surfaceWidth = open ? 1 : 0
    panelDrop = open ? 1 : 0
    listeningBoxShown = open
    tasksBoxShown = open
  }
}

/// The notch's compact panel, its closed-notch level bars and the open-on-click peek, kept out of
/// `FloatingControlBarView.swift` so that file does not grow.
extension FloatingControlBarView {
  /// The open notch shows the compact panel (Settings > Floating Bar). Notch island only; the
  /// pill list on displays without a notch keeps its controls.
  var compactPanelActive: Bool {
    state.usesNotchIsland && shortcutSettings.notchCompactPanel
  }

  /// Width of the open hover surface. Chat keeps `notchExpandedWidth`.
  var notchHoverOpenWidth: CGFloat {
    FloatingControlBarWindow.notchHoverMenuWidth(compactPanel: compactPanelActive)
  }

  /// Anything showing below the closed notch: chat, a notice, the open panel or a status line.
  var hasExpandedSurface: Bool {
    state.showingAIConversation
      || state.currentNotification != nil
      || shouldShowNotchHoverMenu
      || showingPTTStatusBanner
  }

  /// The surface size while the hover menu opens, closes or peeks.
  var notchHoverSurfaceSize: CGSize {
    let openWidth = max(notchChromeWidth, notchHoverOpenWidth)
    // The compact panel widens and drops in separate steps; the default menu does both at once.
    let widthProgress = compactPanelActive ? surfaceMotion.surfaceWidth : notchSwitcherProgress
    let heightProgress = compactPanelActive ? surfaceMotion.panelDrop : notchSwitcherProgress
    // The peek and the open expansion overlap rather than add, so an open from a peek grows out
    // of the peeked size (see `NotchPeekHandoff`).
    return CGSize(
      width: notchChromeWidth
        + NotchPeekHandoff.extent(
          expansion: (openWidth - notchChromeWidth) * widthProgress,
          peek: NotchSurfaceMotion.peekWidth * surfaceMotion.peek),
      height: notchChromeHeight
        + NotchPeekHandoff.extent(
          expansion: notchHoverMenuHeight * heightProgress,
          peek: NotchSurfaceMotion.peekHeight * surfaceMotion.peek)
    )
  }

  /// Bottom corner radius of the black surface. The compact panel eases it from the closed
  /// notch's 18 to its own 16 as the panel drops.
  var surfaceBottomRadius: CGFloat {
    if state.showingAIConversation || state.currentNotification != nil { return 22 }
    guard compactPanelActive else { return 18 }
    return 18 + (NotchCompactPanelLayout.surfaceBottomRadius - 18) * surfaceMotion.panelDrop
  }

  // MARK: - Open panel content

  /// What the open hover menu shows under the chrome and any agent rows: the compact panel, or
  /// the shortcut legend and capture controls.
  @ViewBuilder
  var notchOpenPanelContent: some View {
    if compactPanelActive {
      // The mask reveals the panel as its area drops, so a box never paints past the surface.
      NotchCompactPanelView(
        showsListeningBox: surfaceMotion.listeningBoxShown,
        showsTasksBox: surfaceMotion.tasksBoxShown,
        onHide: hideNotchFromControls,
        onCustomAction: runCompactPanelCustomAction
      )
      .padding(.horizontal, NotchCompactPanelLayout.surfaceInset)
      .frame(width: notchChromeLayoutWidth, height: NotchCompactPanelLayout.boxHeight)
      .padding(
        .top,
        notchChromeHeight
          + FloatingControlBarWindow.notchControlPanelTopOffset(agentCount: agentPills.pills.count)
      )
      .frame(
        width: notchChromeLayoutWidth,
        height: notchChromeHeight + notchHoverMenuHeight,
        alignment: .top
      )
      .mask(alignment: .top) {
        Rectangle()
          .frame(height: notchChromeHeight + notchHoverMenuHeight * surfaceMotion.panelDrop)
      }
    } else {
      // Shortcut legend + capture controls, hugging the trailing edge of the
      // expanded surface — the notch's right side, revealed on hover.
      VStack {
        NotchSystemControlsView(progress: notchSwitcherProgress, onHide: hideNotchFromControls)
          .padding(
            .top,
            notchChromeHeight
              + FloatingControlBarWindow.notchControlPanelTopOffset(agentCount: agentPills.pills.count)
              + OmiSpacing.xs
          )
          .padding(.trailing, OmiSpacing.md)
        Spacer(minLength: 0)
      }
      .frame(
        width: notchChromeLayoutWidth,
        height: notchChromeHeight + notchHoverMenuHeight,
        alignment: .topTrailing
      )
    }
  }

  // MARK: - Closed notch level bars

  var showsClosedLevelBars: Bool {
    NotchCompactPanelLayout.ClosedLevelBars.isShown(
      compactPanelActive: compactPanelActive,
      isLiveCapturing: isLiveCapturing,
      notchIsOpen: hasExpandedSurface,
      rightSideInUse: showingNotchVoiceControl)
  }

  var liveCaptureUpdates: AnyPublisher<Bool, Never> {
    AppState.current?.isLiveCapturingPublisher ?? Just(false).eraseToAnyPublisher()
  }

  /// Level bars just past the camera housing's right edge, laid over the right lobe rather than
  /// in it so they never take its click.
  var closedLevelBars: some View {
    ZStack(alignment: .leading) {
      if showsClosedLevelBars {
        NotchCompactMicMeter(
          isLive: true,
          barCount: NotchCompactPanelLayout.ClosedLevelBars.barCount,
          fixedBarWidth: NotchCompactPanelLayout.ClosedLevelBars.barWidth,
          height: NotchCompactPanelLayout.ClosedLevelBars.maxHeight
        )
        .frame(width: NotchCompactPanelLayout.ClosedLevelBars.width)
        .padding(.leading, OmiSpacing.xs)
        .allowsHitTesting(false)
        .transition(.opacity)
      }
    }
    .omiAnimation(FloatingBarMotion.closedLevelBars, value: showsClosedLevelBars)
  }

  // MARK: - Motion

  func syncNotchSurfaceOnAppear() {
    notchSwitcherProgress = shouldShowNotchHoverMenu ? 1 : 0
    surfaceMotion.setCompactPanel(open: shouldShowNotchHoverMenu)
  }

  func notchPeekingChanged(_ peeking: Bool) {
    applyPeekUpdate(NotchPeekHandoff.peekChanged(peeking: peeking, menuOpen: state.notchHoverMenuOpen))
  }

  /// The hover menu opened or closed. Hands the peek off, and runs the compact panel's own
  /// sequence when it is on. Returns whether the compact panel took it.
  func hoverMenuChangedForCompactPanel(_ visible: Bool) -> Bool {
    applyPeekUpdate(NotchPeekHandoff.menuChanged(open: visible))
    guard compactPanelActive else { return false }
    animateCompactPanel(open: visible)
    return true
  }

  /// The setting can flip while the notch is open; snap to the matching state rather than
  /// leaving the surface sized for the other panel.
  func compactPanelSettingChanged() {
    surfaceMotion.setCompactPanel(open: shouldShowNotchHoverMenu)
    guard state.usesNotchIsland, shouldShowNotchHoverMenu else { return }
    (window as? FloatingControlBarWindow)?.resizeForAgentSwitcher(visible: true)
  }

  /// Opens in three steps (widen, drop, boxes in). Closes in one motion: the boxes fade while
  /// the surface shrinks straight back to the closed notch. The window already snapped to the
  /// open size before this runs; on close it settles once the surface has shrunk, as the
  /// default menu does.
  func animateCompactPanel(open: Bool) {
    if open {
      OmiMotion.withGated(FloatingBarMotion.CompactPanelOpen.surfaceWiden) {
        surfaceMotion.surfaceWidth = 1
        notchSwitcherProgress = 1
      }
      // The drop is the last size change, so it is the one that hands the peek off.
      let generation = beginNotchOpen()
      withAnimation(
        OmiMotion.gated(FloatingBarMotion.CompactPanelOpen.panelDrop),
        completionCriteria: .logicallyComplete
      ) {
        surfaceMotion.panelDrop = 1
      } completion: {
        finishOpenFromPeek(generation: generation)
      }
      OmiMotion.withGated(FloatingBarMotion.CompactPanelOpen.leftBox) {
        surfaceMotion.listeningBoxShown = true
      }
      OmiMotion.withGated(FloatingBarMotion.CompactPanelOpen.rightBox) {
        surfaceMotion.tasksBoxShown = true
      }
      return
    }
    OmiMotion.withGated(FloatingBarMotion.CompactPanelClose.boxes) {
      surfaceMotion.listeningBoxShown = false
      surfaceMotion.tasksBoxShown = false
    }
    withAnimation(
      OmiMotion.gated(FloatingBarMotion.CompactPanelClose.surface),
      completionCriteria: .logicallyComplete
    ) {
      surfaceMotion.panelDrop = 0
      surfaceMotion.surfaceWidth = 0
      notchSwitcherProgress = 0
    } completion: {
      guard !state.isNotchHoverMenuVisible else { return }
      (window as? FloatingControlBarWindow)?.settleNotchAgentSwitcherCollapse()
    }
  }

  func applyPeekUpdate(_ update: NotchPeekHandoff.PeekUpdate) {
    switch update {
    case .animate(let progress):
      OmiMotion.withGated(FloatingBarMotion.notchPeek) {
        surfaceMotion.peek = progress
      }
    case .snap(let progress):
      var transaction = Transaction()
      transaction.animation = nil
      withTransaction(transaction) {
        surfaceMotion.peek = progress
      }
    case .keep:
      break
    }
  }

  /// Starts an open and returns its number, for `finishOpenFromPeek(generation:)`.
  func beginNotchOpen() -> Int {
    surfaceMotion.openGeneration += 1
    return surfaceMotion.openGeneration
  }

  /// The open has grown past the peek, so the peek can go without changing the size. An earlier
  /// open finishing after a close and a reopen leaves the new open's peek alone.
  func finishOpenFromPeek(generation: Int) {
    applyPeekUpdate(
      NotchPeekHandoff.openCompleted(
        generation: generation,
        currentGeneration: surfaceMotion.openGeneration,
        menuVisible: state.isNotchHoverMenuVisible))
  }

  // MARK: - Open on click

  /// Open-on-click mode with the notch closed: a click expands it.
  var notchClickExpands: Bool {
    state.usesNotchIsland
      && NotchClickToOpenPolicy.clickExpands(
        opensOnClick: shortcutSettings.notchOpensOnClick,
        menuVisible: state.isNotchHoverMenuVisible,
        menuAllowed: state.canShowNotchHoverMenu)
  }

  /// What the idle right lobe does, for VoiceOver and its tooltip.
  var notchIdleLobeLabel: String {
    notchClickExpands ? "Open notch" : "Open Omi chat"
  }

  var notchIdleLobeHint: String {
    notchClickExpands ? "Expand the notch to show its controls" : "Open the main Omi chat window"
  }

  func expandNotchFromClick() {
    (window as? FloatingControlBarWindow)?.openNotchMenuFromClick()
  }
}
