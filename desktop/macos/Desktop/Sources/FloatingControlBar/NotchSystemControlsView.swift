import AppKit
import OmiTheme
import SwiftUI

/// The control cluster revealed on the trailing side of the notch hover surface.
///
/// Shows what Omi is looking at right now and lets the user cut its two inputs — screen
/// and audio — without going to the menu bar. Those are the same two toggles the status
/// item owns; both surfaces route through `SystemCaptureControls` so the paywall and
/// permission gates cannot drift between them.
///
/// The third control hides the notch itself. It is the same durable preference as the
/// "Show floating bar" switch in Settings — the notch stays hidden across launches until
/// the next Push-to-Talk press or the switch brings it back — so it must go through the
/// caller's hide path rather than merely ordering the window out.
struct NotchSystemControlsView: View {
  let progress: CGFloat
  /// Hides the notch and persists that preference; wired by the bar to its own hide path.
  let onHide: () -> Void

  @ObservedObject private var shortcuts = ShortcutSettings.shared
  /// Toggle state lives in UserDefaults and plugin state rather than in an observable, so
  /// it is sampled when the surface opens and after each toggle instead of being bound.
  @State private var screenCaptureOn = false
  @State private var audioRecordingOn = false
  /// The frontmost app the capture loop is currently on. Sampled with the toggles rather than
  /// observed: it used to be read off the retired Focus feature's storage, and the plugin that
  /// actually drives capture is the honest owner of "what Omi is looking at".
  @State private var currentAppName: String?

  var body: some View {
    VStack(alignment: .trailing, spacing: OmiSpacing.xs) {
      if let currentAppName {
        currentAppRow(currentAppName)
      }

      shortcutLegend

      HStack(spacing: OmiSpacing.xs) {
        // Hide leads: it acts on the notch itself, so it sits apart from the two capture
        // toggles, behind a hairline, rather than reading as a third input to switch on.
        hideButton
        Rectangle()
          .fill(NotchGlass.ink(.w12))
          .frame(width: 1, height: NotchSystemControlsLayout.dividerHeight)
          .accessibilityHidden(true)
        controlButton(
          icon: "rectangle.dashed.badge.record",
          label: "Screen",
          isOn: screenCaptureOn,
          action: toggleScreenCapture
        )
        controlButton(
          icon: "mic.fill",
          label: "Audio",
          isOn: audioRecordingOn,
          action: toggleAudioRecording
        )
      }
    }
    .opacity(progress)
    .allowsHitTesting(progress > 0.6)
    .onAppear(perform: refresh)
    .onChange(of: progress) { _, newValue in
      // Re-sample when the surface opens: the menu bar or Settings may have changed
      // either toggle while the notch was collapsed.
      if newValue > 0.6 { refresh() }
    }
  }

  /// The frontmost app as the capture loop sees it, so the notch and the assistants can never
  /// disagree about the active app.
  private static func frontmostCaptureApp() -> String? {
    let name = ProactiveAssistantsPlugin.shared.currentStatus.currentApp
    guard let name, !name.trimmingCharacters(in: .whitespaces).isEmpty else { return nil }
    return name
  }

  /// What Omi is currently looking at.
  private func currentAppRow(_ name: String) -> some View {
    HStack(spacing: OmiSpacing.xxs) {
      Circle()
        .fill(screenCaptureOn ? NotchGlass.ink(.w55) : NotchGlass.ink(.w25))
        .frame(width: 5, height: 5)
      Text(name)
        .scaledFont(size: OmiType.micro, weight: .medium)
        .foregroundColor(NotchGlass.secondary)
        .lineLimit(1)
        .truncationMode(.tail)
    }
    .accessibilityElement(children: .combine)
    .accessibilityLabel(screenCaptureOn ? "Omi is watching \(name)" : "Omi is not watching \(name)")
  }

  // MARK: - Shortcut legend

  /// What you can say/press and the keys that do it. Read-only by design: this is a
  /// legend, not a second route into chat or settings — the duplicate entry points that
  /// used to live here were removed for exactly that reason (FC-split-mutation-authority).
  private var shortcutLegend: some View {
    // One row per configurable shortcut, named the way Settings advertises it
    // ("Open Omi Shortcut"). The fixed window-summon chord is deliberately not
    // listed: two near-identical "open" rows read as a bug, not a feature.
    // One line, not a column: the column left a band of empty black above the pills.
    HStack(spacing: OmiSpacing.sm) {
      if shortcuts.pttEnabled {
        shortcutRow("Talk", keys: shortcuts.pttShortcut.displayTokens)
      }
      if shortcuts.askOmiEnabled {
        shortcutRow("Open", keys: shortcuts.askOmiShortcut.displayTokens)
      }
    }
    .accessibilityElement(children: .contain)
    .accessibilityLabel("Keyboard shortcuts")
  }

  private func shortcutRow(_ title: String, keys: [String]) -> some View {
    HStack(spacing: 3) {
      Text(title)
        .scaledFont(size: 8, weight: .semibold)
        .foregroundStyle(NotchGlass.ink(.w55))
      shortcutKeys(keys)
    }
    .accessibilityElement(children: .combine)
    .accessibilityLabel("\(title): \(keys.joined(separator: " "))")
  }

  private func shortcutKeys(_ keys: [String]) -> some View {
    ForEach(ShortcutHintLayout.visibleTokens(for: keys), id: \.self) { key in
      Text(key)
        .scaledFont(size: 8, weight: .medium)
        .foregroundStyle(NotchGlass.ink(.w75))
        .lineLimit(1)
        .minimumScaleFactor(0.7)
        .padding(.horizontal, key.count > 1 ? 3 : 0)
        .frame(minWidth: 12, minHeight: 12)
        .background(NotchGlass.fillHover)
        .cornerRadius(OmiChrome.stripRadius)
    }
    .fixedSize(horizontal: true, vertical: false)
  }

  private func controlButton(icon: String, label: String, isOn: Bool, action: @escaping () -> Void) -> some View {
    Button(action: action) {
      HStack(spacing: OmiSpacing.xxs) {
        Image(systemName: icon)
          .font(.system(size: 9, weight: .semibold))
        Text(label)
          .scaledFont(size: OmiType.micro, weight: .semibold)
        // On or off at a glance: filled when the capture runs, an empty ring when it does not.
        Circle()
          .fill(isOn ? NotchGlass.primary : Color.clear)
          .overlay(Circle().strokeBorder(isOn ? NotchGlass.primary : NotchGlass.ink(.w45), lineWidth: 1))
          .frame(width: NotchSystemControlsLayout.stateDot, height: NotchSystemControlsLayout.stateDot)
          .accessibilityHidden(true)
      }
    }
    .buttonStyle(NotchControlPillStyle(isOn: isOn))
    .accessibilityLabel("\(label) capture")
    .accessibilityValue(isOn ? "On" : "Off")
    .accessibilityHint("Toggles whether Omi captures \(label.lowercased())")
    .help("\(label) capture is \(isOn ? "on" : "off")")
  }

  /// Hides the notch. Styled as the capture toggles' quiet sibling rather than as an "on"
  /// pill: it is an action, not a state, so it never reads as lit.
  private var hideButton: some View {
    Button(action: onHide) {
      HStack(spacing: OmiSpacing.xxs) {
        Image(systemName: "eye.slash")
          .font(.system(size: 9, weight: .semibold))
        Text("Hide")
          .scaledFont(size: OmiType.micro, weight: .semibold)
      }
    }
    .buttonStyle(NotchControlPillStyle(isOn: false))
    .accessibilityLabel("Hide notch")
    .accessibilityHint("Hides the notch. Bring it back from the Omi menu bar icon, Push-to-Talk, or Settings")
    .help("Hide the notch — bring it back from the menu bar (Show Floating Bar)")
  }

  // MARK: - Actions

  private func refresh() {
    screenCaptureOn = SystemCaptureControls.isScreenCaptureOn
    currentAppName = Self.frontmostCaptureApp()
    audioRecordingOn = SystemCaptureControls.isAudioRecordingOn
  }

  private func toggleScreenCapture() {
    // Reflect the outcome, not the request: a refused enable (paywall, missing Screen
    // Recording permission) must leave the control reading OFF.
    let outcome = SystemCaptureControls.setScreenCapture(!screenCaptureOn) { started in
      screenCaptureOn = started && SystemCaptureControls.isScreenCaptureOn
    }
    screenCaptureOn = outcome.resultingIsOn
  }

  private func toggleAudioRecording() {
    let outcome = SystemCaptureControls.setAudioRecording(!audioRecordingOn)
    audioRecordingOn = outcome.resultingIsOn
  }
}

/// Sizes for the notch's control panel, shared with the window so the hover surface is only as
/// tall as what it shows.
enum NotchSystemControlsLayout {
  /// The panel under the chrome: the "watching" line, the shortcut line and the pill row, with
  /// the stack's spacing between them and above. It was 92, which left a band of empty black.
  static let panelHeight: CGFloat = 66
  /// The hairline between Hide and the two capture toggles.
  static let dividerHeight: CGFloat = 12
  /// The on or off dot on a capture toggle.
  static let stateDot: CGFloat = 5
}

/// The pills' look and feedback, on the same ladder as `NotchDismissButton`, so they read as
/// buttons: a hairline edge at rest, the fill and label step up under the pointer and again when
/// pressed, and the pointer becomes a hand. An "on" toggle keeps its lit fill.
private struct NotchControlPillStyle: ButtonStyle {
  let isOn: Bool

  func makeBody(configuration: Configuration) -> some View {
    Chrome(configuration: configuration, isOn: isOn)
  }

  /// A nested view so the hover flag is real `@State` (see `NotchDismissButtonStyle`).
  private struct Chrome: View {
    let configuration: Configuration
    let isOn: Bool
    @State private var isHovering = false

    var body: some View {
      configuration.label
        .foregroundColor(NotchGlass.controlLabel(isActive: isOn || isHovering || configuration.isPressed))
        .padding(.horizontal, OmiSpacing.sm)
        .padding(.vertical, OmiSpacing.xxs)
        .background(
          Capsule().fill(
            NotchGlass.controlFill(isActive: isOn || configuration.isPressed, isHovering: isHovering))
        )
        .overlay(Capsule().strokeBorder(NotchGlass.edge, lineWidth: 1))
        .scaleEffect(configuration.isPressed ? 0.96 : 1)
        .contentShape(Capsule())
        .pointingHandOnHover { isHovering = $0 }
        .animation(InkReduceMotion.animation(.easeOut(duration: InkMotion.press)), value: isHovering)
        .animation(
          InkReduceMotion.animation(.easeOut(duration: InkMotion.press)), value: configuration.isPressed)
    }
  }
}
