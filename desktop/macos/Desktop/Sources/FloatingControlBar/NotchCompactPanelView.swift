import Combine
import OmiTheme
import SwiftUI

/// The compact panel shown in the open notch when Settings > Floating Bar > Compact notch panel
/// is on. Two boxes side by side: what Omi is hearing (left) and the next few tasks (right).
///
/// Every control routes through the owner the rest of the app uses: capture toggles through
/// `SystemCaptureControls`, the listening mode through `CaptureListeningLogic` (the path the top
/// bar uses, writing the same setting the Settings page shows), ending a conversation through
/// `AppState.finishConversation()`, completing a task through `TasksStore.toggleTask`, and hiding
/// through the bar's own hide path. Sizes come from `NotchCompactPanelLayout`, which the window
/// also sizes itself from.
struct NotchCompactPanelView: View {
  /// Each box's entrance, driven by the bar's open and close sequence.
  let showsListeningBox: Bool
  let showsTasksBox: Bool
  /// Hides the notch and persists that preference; wired by the bar to its own hide path.
  let onHide: () -> Void
  /// Runs the custom button's chosen action; wired by the bar.
  let onCustomAction: (NotchCustomButtonAction) -> Void

  private typealias Layout = NotchCompactPanelLayout

  @ObservedObject private var shortcutSettings = ShortcutSettings.shared
  /// The audio setting itself, so the panel, Settings and the top bar read one value.
  @AppStorage(AssistantSettings.audioRecordingModeDefaultsKey) private var audioRecordingModeRaw =
    AssistantSettings.AudioRecordingMode.onlyMeetings.rawValue
  @State private var isTogglingListening = false
  /// Audio is reaching transcription right now (`AppState.isLiveCapturing`).
  @State private var isLiveCapturing = false
  /// Screen capture lives in plugin state rather than an observable, so it is sampled when the
  /// panel appears, when live audio or screen monitoring changes, and after each toggle.
  @State private var screenCaptureOn = false
  @State private var latestTranscript: String?
  @State private var tasks: [TaskActionItem] = []
  /// Tasks the user checked that the store has not removed yet. Shown checked right away.
  @State private var completingTaskIDs: Set<String> = []
  @State private var isFinishingConversation = false
  @State private var finishNotice: String?
  /// The button under the pointer, whose label shows at once.
  @State private var hoveredButton: NotchPanelButton?
  /// 0: two boxes. 1: the listening box across the whole panel (no tasks to show).
  @State private var wideProgress: CGFloat = 0
  /// The bottom row spreads across the box, and its buttons show their names.
  @State private var rowSpreads = false
  @State private var showsRowTitles = false
  /// The first task list snaps into place; only later changes animate.
  @State private var hasReceivedTasks = false

  /// There is no setting to turn the tasks box off yet, so it is always on.
  private let tasksBoxEnabled = true

  private var audioMode: AssistantSettings.AudioRecordingMode {
    CaptureListeningLogic.audioRecordingMode(raw: audioRecordingModeRaw)
  }

  /// Same rule as `SystemCaptureControls.isAudioRecordingOn`: an expired trial reads as off.
  private var audioOn: Bool {
    audioMode != .off && !AppState.isPaywalledEffective
  }

  private var status: NotchListeningStatus {
    .resolve(
      isLiveCapturing: isLiveCapturing,
      audioMode: audioOn ? audioMode : .off,
      isScreenCaptureOn: screenCaptureOn)
  }

  private var currentCapture: NotchCaptureSnapshot {
    NotchCaptureSnapshot(
      audio: audioOn || isLiveCapturing,
      screen: screenCaptureOn,
      alwaysOn: audioOn && audioMode == .always)
  }

  private var liveCaptureUpdates: AnyPublisher<Bool, Never> {
    AppState.current?.isLiveCapturingPublisher ?? Just(false).eraseToAnyPublisher()
  }

  /// Screen monitoring starting or stopping, or its setting changing, from anywhere in the app.
  private var screenCaptureUpdates: AnyPublisher<Void, Never> {
    NotificationCenter.default.publisher(for: .assistantMonitoringStateDidChange)
      .merge(with: NotificationCenter.default.publisher(for: .assistantSettingsDidChange))
      .map { _ in () }
      .receive(on: DispatchQueue.main)
      .eraseToAnyPublisher()
  }

  var body: some View {
    // Two equal boxes across the full open width, or the listening box alone when there are no
    // tasks. Never sized by their content.
    let widths = Layout.boxWidths(wideProgress: wideProgress)
    let narrowWidth = Layout.boxWidth(surfaceWidth: Layout.surfaceWidth)
    HStack(alignment: .top, spacing: widths.spacing) {
      listeningBox
        .frame(width: widths.listening)
        .modifier(CompactPanelBoxEntrance(isShown: showsListeningBox))
      // The tasks box keeps its own width and is cut down from the right as it leaves, so its
      // text never rewraps on the way out.
      tasksBox
        .frame(width: narrowWidth)
        .frame(width: widths.tasks, alignment: .leading)
        .clipped()
        .opacity(1 - wideProgress)
        .allowsHitTesting(wideProgress < 0.5)
        .accessibilityHidden(wideProgress >= 0.5)
        .modifier(CompactPanelBoxEntrance(isShown: showsTasksBox))
    }
    .frame(height: Layout.boxHeight)
    .onAppear(perform: refreshCaptureState)
    .onReceive(liveCaptureUpdates) { live in
      isLiveCapturing = live
      refreshCaptureState()
    }
    // Screen capture also changes outside the panel: Settings, the menu bar, a failed start.
    .onReceive(screenCaptureUpdates) { _ in refreshCaptureState() }
    .onReceive(LiveTranscriptMonitor.shared.$segments) { segments in
      let text = segments.last?.text.trimmingCharacters(in: .whitespacesAndNewlines)
      latestTranscript = text?.isEmpty == false ? text : nil
    }
    .onReceive(TasksStore.shared.$incompleteTasks) { incomplete in
      tasks = incomplete
      completingTaskIDs.formIntersection(incomplete.map(\.id))
      let wide = Layout.listeningBoxIsWide(
        incompleteTaskCount: incomplete.count, tasksBoxEnabled: tasksBoxEnabled)
      setWide(wide, animated: hasReceivedTasks)
      hasReceivedTasks = true
    }
    .task(id: finishNotice) {
      guard finishNotice != nil else { return }
      try? await Task.sleep(for: .seconds(2.5))
      guard !Task.isCancelled else { return }
      finishNotice = nil
    }
  }

  // MARK: - Listening box

  private var listeningBox: some View {
    VStack(alignment: .leading, spacing: 0) {
      HStack(alignment: .top, spacing: Layout.titleButtonSpacing) {
        VStack(alignment: .leading, spacing: Layout.titleToTranscriptSpacing) {
          // Never cut short: the full title, else its short form, else the short form a little
          // smaller.
          ViewThatFits(in: .horizontal) {
            Text(status.title).fixedSize()
            Text(status.shortTitle).fixedSize()
            Text(status.shortTitle).lineLimit(1).minimumScaleFactor(0.7)
          }
          .scaledFont(size: OmiType.caption, weight: .semibold)
          .foregroundColor(NotchGlass.primary)
          .frame(height: Layout.titleLineHeight)
          .accessibilityLabel(status.title)

          Text(finishNotice ?? latestTranscript ?? "")
            .scaledFont(size: OmiType.micro)
            .foregroundColor(NotchGlass.secondary)
            .lineLimit(1)
            .truncationMode(.tail)
            .frame(height: Layout.transcriptLineHeight)
            .accessibilityLabel(
              finishNotice ?? latestTranscript.map { "Last heard: \($0)" } ?? "Nothing heard yet")
        }
        .frame(maxWidth: .infinity, alignment: .leading)

        powerButton
        if status.canFinishConversation {
          finishConversationButton
        }
      }
      .frame(height: Layout.titleBlockHeight, alignment: .top)
      .accessibilityElement(children: .contain)

      NotchCompactMicMeter(isLive: status.isMeterLive)
        .padding(.top, Layout.transcriptToMeterSpacing)

      Spacer(minLength: Layout.meterToButtonsSpacing)

      bottomRow
        .frame(height: Layout.controlButtonSize)
    }
    .overlayPreferenceValue(CompactPanelButtonBounds.self) { bounds in
      GeometryReader { proxy in
        hoverLabel(bounds: bounds, in: proxy)
      }
    }
    .compactPanelBox()
  }

  /// The hovered button's label, drawn inside the box so the window never clips it.
  @ViewBuilder
  private func hoverLabel(bounds: [NotchPanelButton: Anchor<CGRect>], in proxy: GeometryProxy) -> some View {
    if let button = hoveredButton, let anchor = bounds[button] {
      let rect = proxy[anchor]
      let size = proxy.size
      let below = button.labelSitsBelow
      let growsLeft = button.labelGrowsLeft
      let alignment: Alignment =
        below
        ? (growsLeft ? .topTrailing : .topLeading)
        : (growsLeft ? .bottomTrailing : .bottomLeading)
      // Room between the button's outer edge and the far side of the box; longer labels wrap.
      let maxWidth = growsLeft ? rect.maxX : size.width - rect.minX
      Text(button.hoverLabel(isOn: isOn(button), customAction: shortcutSettings.notchCustomButton))
        .scaledFont(size: OmiType.micro)
        .foregroundColor(NotchGlass.primary)
        .multilineTextAlignment(growsLeft ? .trailing : .leading)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.vertical, Layout.hoverLabelVerticalPadding)
        .padding(.horizontal, Layout.hoverLabelHorizontalPadding)
        .background(
          RoundedRectangle(cornerRadius: Layout.hoverLabelCornerRadius, style: .continuous)
            .fill(CompactPanelInk.hoverLabelFill)
        )
        .frame(maxWidth: maxWidth, alignment: growsLeft ? .trailing : .leading)
        .frame(width: size.width, height: size.height, alignment: alignment)
        .offset(
          x: growsLeft ? rect.maxX - size.width : rect.minX,
          y: below ? rect.maxY + Layout.hoverLabelGap : rect.minY - Layout.hoverLabelGap - size.height
        )
        .allowsHitTesting(false)
        .accessibilityHidden(true)
        .transition(.opacity)
        .id(button)
    }
  }

  /// Widens the listening box over the whole panel, or gives the tasks box its half back. The
  /// names in the bottom row fade in after the widening starts, and leave first on the way back.
  private func setWide(_ wide: Bool, animated: Bool) {
    guard (wideProgress == 1) != wide || rowSpreads != wide || showsRowTitles != wide else { return }
    guard animated else {
      var transaction = Transaction()
      transaction.animation = nil
      withTransaction(transaction) {
        wideProgress = wide ? 1 : 0
        rowSpreads = wide
        showsRowTitles = wide
      }
      return
    }
    OmiMotion.withGated(FloatingBarMotion.CompactPanelWiden.boxes) {
      wideProgress = wide ? 1 : 0
      rowSpreads = wide
    }
    let titles =
      wide ? FloatingBarMotion.CompactPanelWiden.rowTitlesIn : FloatingBarMotion.CompactPanelWiden.rowTitlesOut
    OmiMotion.withGated(titles) {
      showsRowTitles = wide
    }
  }

  /// Whether a button is on now, for its label.
  private func isOn(_ button: NotchPanelButton) -> Bool {
    switch button {
    case .power: return NotchPowerControl.isOn(audio: currentCapture.audio, screen: currentCapture.screen)
    case .microphone: return audioOn
    case .screen: return screenCaptureOn
    case .finishConversation, .custom, .hide: return false
    }
  }

  private func setHovered(_ button: NotchPanelButton, _ inside: Bool) {
    // Leaving one button can arrive after entering the next; only clear our own label.
    guard inside || hoveredButton == button else { return }
    OmiMotion.withGated(FloatingBarMotion.compactPanelHoverLabel) {
      hoveredButton = inside ? button : nil
    }
  }

  /// Omi as a whole: on while it captures anything. Filled white while on.
  private var powerButton: some View {
    let isOn = NotchPowerControl.isOn(audio: currentCapture.audio, screen: currentCapture.screen)
    return Button(action: pressPower) {
      Image(systemName: "power")
        .scaledFont(size: OmiType.micro, weight: .bold)
        .foregroundColor(isOn ? Color.black : CompactPanelInk.offIcon)
        .frame(width: Layout.controlButtonSize, height: Layout.controlButtonSize)
        .background(Circle().fill(isOn ? NotchGlass.primary : Color.clear))
        .overlay(Circle().strokeBorder(isOn ? Color.clear : CompactPanelInk.offBorder, lineWidth: 1))
        .contentShape(Circle())
    }
    .buttonStyle(.plain)
    .modifier(CompactPanelHoverTarget(button: .power, onHover: setHovered))
    .accessibilityLabel("Omi")
    .accessibilityValue(isOn ? "On" : "Off")
    .accessibilityHint(NotchPanelButton.power.hoverLabel(isOn: isOn, customAction: shortcutSettings.notchCustomButton))
  }

  /// Ends the current conversation so it is saved, and keeps listening for the next one.
  private var finishConversationButton: some View {
    Button(action: finishConversation) {
      Image(systemName: "stop.fill")
        .scaledFont(size: OmiType.micro, weight: .bold)
        .foregroundColor(Ink.errorRed)
        .frame(width: Layout.controlButtonSize, height: Layout.controlButtonSize)
        .background(Circle().fill(CompactPanelInk.stopFill))
        .contentShape(Circle())
        .opacity(isFinishingConversation ? 0.5 : 1)
    }
    .buttonStyle(.plain)
    .disabled(isFinishingConversation)
    .modifier(CompactPanelHoverTarget(button: .finishConversation, onHover: setHovered))
    .accessibilityLabel("End conversation")
  }

  /// Mic, Screen and the custom button, then Hide on its own at the far right.
  private var bottomRow: some View {
    let customAction = shortcutSettings.notchCustomButton
    return HStack(spacing: 0) {
      bottomRowButton(
        .microphone,
        icon: "mic",
        style: audioOn ? .on : .off,
        label: "Microphone",
        value: audioOn ? "On" : "Off",
        action: toggleMicrophone
      )
      rowGap
      bottomRowButton(
        .screen,
        icon: "display",
        style: screenCaptureOn ? .on : .off,
        label: "Screen capture",
        value: screenCaptureOn ? "On" : "Off",
        action: toggleScreenCapture
      )
      rowGap
      bottomRowButton(
        .custom,
        icon: customAction.iconName,
        style: .custom,
        label: customAction.title,
        value: nil,
        action: { onCustomAction(customAction) }
      )
      Spacer(minLength: Layout.controlButtonSpacing)
      bottomRowButton(
        .hide,
        icon: "eye.slash",
        style: .danger,
        label: "Hide notch",
        value: nil,
        action: onHide
      )
    }
  }

  /// 4pt between buttons. Spreading out widens the buttons themselves, not the gaps.
  private var rowGap: some View {
    Color.clear.frame(width: Layout.controlButtonSpacing)
  }

  private enum BottomButtonStyle {
    /// 16% white fill and a 40% white border.
    case on
    /// No fill, a faint border and a gray icon.
    case off
    /// The custom button: an accent border so it reads as the user's own.
    case custom
    /// Hide: red icon, faint red fill and border.
    case danger
  }

  /// A 22pt circle in the bottom row, or, when the row spreads out, a 22pt-tall capsule taking an
  /// equal share of the row with the button's name beside the icon.
  private func bottomRowButton(
    _ button: NotchPanelButton,
    icon: String,
    style: BottomButtonStyle,
    label: String,
    value: String?,
    action: @escaping () -> Void
  ) -> some View {
    let iconColor: Color
    let fill: Color
    let border: Color
    switch style {
    case .on:
      (iconColor, fill, border) = (NotchGlass.primary, CompactPanelInk.onFill, CompactPanelInk.onBorder)
    case .off:
      (iconColor, fill, border) = (CompactPanelInk.offIcon, .clear, CompactPanelInk.offBorder)
    case .custom:
      (iconColor, fill, border) = (NotchGlass.primary, .clear, CompactPanelInk.accentBorder)
    case .danger:
      (iconColor, fill, border) = (Ink.errorRed, CompactPanelInk.dangerFill, CompactPanelInk.dangerBorder)
    }
    let title = showsRowTitles ? button.rowTitle(customAction: shortcutSettings.notchCustomButton) : nil
    return Button(action: action) {
      HStack(spacing: 0) {
        Image(systemName: icon)
          .scaledFont(size: OmiType.micro, weight: .semibold)
        if let title {
          // The name shows whole or not at all, never cut short: at a text size where it cannot
          // fit, the button keeps just its icon.
          ViewThatFits(in: .horizontal) {
            Text(title)
              .scaledFont(size: OmiType.micro, weight: .medium)
              .fixedSize()
              .padding(.leading, Layout.rowTitleIconSpacing)
            Color.clear.frame(width: 0, height: 0)
          }
          .transition(.opacity)
        }
      }
      .foregroundColor(iconColor)
      .padding(.horizontal, title == nil ? 0 : Layout.rowTitleHorizontalPadding)
      .frame(
        width: rowSpreads ? Layout.spreadButtonWidth(rowWidth: Layout.wideRowWidth) : Layout.controlButtonSize,
        height: Layout.controlButtonSize)
      .background(Capsule().fill(fill))
      .overlay(Capsule().strokeBorder(border, lineWidth: 1))
      .contentShape(Capsule())
    }
    .buttonStyle(.plain)
    .modifier(CompactPanelHoverTarget(button: button, onHover: setHovered))
    .accessibilityLabel(label)
    .accessibilityValue(value ?? "")
    .accessibilityHint(button.hoverLabel(isOn: isOn(button), customAction: shortcutSettings.notchCustomButton))
  }

  // MARK: - Tasks box

  private var tasksBox: some View {
    let visible = Layout.visibleTasks(tasks)
    let now = Date()
    return VStack(alignment: .leading, spacing: 0) {
      HStack(spacing: OmiSpacing.xs) {
        Text("Your tasks")
          .scaledFont(size: OmiType.caption, weight: .semibold)
          .foregroundColor(NotchGlass.primary)
          .lineLimit(1)
        Spacer(minLength: OmiSpacing.xxs)
        Text(Layout.remainingLabel(totalCount: tasks.count))
          .scaledFont(size: OmiType.micro)
          .foregroundColor(NotchGlass.secondary)
          .lineLimit(1)
      }
      .frame(height: Layout.headerHeight)

      if visible.isEmpty {
        Text("Nothing due")
          .scaledFont(size: OmiType.caption)
          .foregroundColor(NotchGlass.secondary)
          .frame(height: Layout.taskRowHeight)
          .padding(.top, Layout.headerToRowsSpacing)
      } else {
        VStack(alignment: .leading, spacing: Layout.taskRowSpacing) {
          ForEach(visible) { task in
            taskRow(task, now: now)
          }
        }
        .padding(.top, Layout.headerToRowsSpacing)
      }

      Spacer(minLength: 0)
    }
    .compactPanelBox()
  }

  private func taskRow(_ task: TaskActionItem, now: Date) -> some View {
    let isChecked = completingTaskIDs.contains(task.id)
    return HStack(spacing: OmiSpacing.xs) {
      Button {
        complete(task)
      } label: {
        ZStack {
          Circle()
            .fill(isChecked ? NotchGlass.primary : Color.clear)
          Circle()
            .strokeBorder(isChecked ? NotchGlass.primary : CompactPanelInk.checkbox, lineWidth: 1)
          if isChecked {
            Image(systemName: "checkmark")
              .scaledFont(size: OmiType.micro, weight: .bold)
              .foregroundColor(NotchGlass.ground)
          }
        }
        .frame(width: Layout.checkboxSize, height: Layout.checkboxSize)
        .contentShape(Circle())
      }
      .buttonStyle(.plain)
      .disabled(isChecked)
      .help("Mark as done")
      .accessibilityLabel("Complete \(task.description)")

      Text(task.description)
        .scaledFont(size: OmiType.caption)
        .foregroundColor(isChecked ? NotchGlass.quiet : NotchGlass.primary)
        .lineLimit(1)
        .truncationMode(.tail)

      Spacer(minLength: OmiSpacing.xxs)

      if let due = Layout.dueLabel(for: task.dueAt, now: now) {
        Text(due)
          .scaledFont(size: OmiType.micro)
          .foregroundColor(CompactPanelInk.gray)
          .lineLimit(1)
          .fixedSize()
      }
    }
    .frame(height: Layout.taskRowHeight)
  }

  // MARK: - Actions

  private func refreshCaptureState() {
    screenCaptureOn = SystemCaptureControls.isScreenCaptureOn
    isLiveCapturing = AppState.current?.isLiveCapturing ?? false
  }

  /// The audio state follows the setting itself, so a refused enable (paywall) reads off on its
  /// own; only screen capture needs its outcome applied by hand.
  private func toggleMicrophone() {
    SystemCaptureControls.setAudioRecording(!audioOn)
  }

  private func toggleScreenCapture() {
    setScreenCapture(!screenCaptureOn)
  }

  /// Reflect the outcome, not the request: a refused enable (paywall, missing Screen Recording
  /// permission) must leave the control reading off.
  @discardableResult
  private func setScreenCapture(_ enabled: Bool) -> SystemCaptureOutcome {
    let outcome = SystemCaptureControls.setScreenCapture(enabled) { started in
      screenCaptureOn = started && SystemCaptureControls.isScreenCaptureOn
    }
    screenCaptureOn = outcome.resultingIsOn
    return outcome
  }

  private func setListeningMode(_ mode: AssistantSettings.AudioRecordingMode) {
    guard let appState = AppState.current else { return }
    CaptureListeningLogic.selectListeningMode(
      mode, appState: appState,
      audioRecordingModeRaw: $audioRecordingModeRaw,
      isTogglingListening: $isTogglingListening)
  }

  /// On: turn audio and screen off, saving what was on. Off: put back what was saved, or turn
  /// both on when nothing was.
  private func pressPower() {
    let saved = NotchPowerControl.decode(
      UserDefaults.standard.stringArray(forKey: NotchPowerControl.restoreDefaultsKey))
    switch NotchPowerControl.press(current: currentCapture, saved: saved) {
    case .turnOff(let snapshot):
      NotchPendingAlwaysOn.cancel()
      UserDefaults.standard.set(
        NotchPowerControl.encode(snapshot), forKey: NotchPowerControl.restoreDefaultsKey)
      SystemCaptureControls.setAudioRecording(false)
      setScreenCapture(false)
    case .turnOn(let snapshot):
      restore(snapshot)
    }
  }

  private func restore(_ snapshot: NotchCaptureSnapshot) {
    if snapshot.audio {
      let outcome = SystemCaptureControls.setAudioRecording(true)
      // The paywall refuses screen capture for the same reason; one upgrade prompt is enough.
      guard outcome != .blockedPaywall else { return }
      // Turning audio on lands in Only Meetings and, without the mic, asks for it. Put Always On
      // back now when the mic is allowed; otherwise once it is, so there is never a second prompt
      // and the saved choice is not lost.
      if outcome == .enabled, snapshot.alwaysOn, let appState = AppState.current {
        if appState.hasMicrophonePermission {
          setListeningMode(.always)
        } else {
          NotchPendingAlwaysOn.waitForMicrophone(appState: appState)
        }
      }
    }
    if snapshot.screen {
      setScreenCapture(true)
    }
  }

  private func finishConversation() {
    guard !isFinishingConversation else { return }
    guard let appState = AppState.current else {
      finishNotice = NotchFinishConversationNotice.message(for: .error("app state unavailable"))
      return
    }
    isFinishingConversation = true
    Task {
      let result = await appState.finishConversation()
      isFinishingConversation = false
      finishNotice = NotchFinishConversationNotice.message(for: result)
    }
  }

  /// Shows the task checked at once; the row leaves when the store drops it. A refused
  /// completion puts the checkbox back.
  private func complete(_ task: TaskActionItem) {
    guard completingTaskIDs.insert(task.id).inserted else { return }
    Task {
      let completed = await TasksStore.shared.toggleTask(task)
      if !completed {
        completingTaskIDs.remove(task.id)
      }
    }
  }
}

// MARK: - Box chrome

/// The panel's colors, all from the pill's white-alpha scale, as measured on the reference.
private enum CompactPanelInk {
  /// A bottom-row button that is on: 16% white fill, 40% white border.
  static let onFill: Color = NotchGlass.ink(.w16)
  static let onBorder: Color = NotchGlass.ink(.w4)
  /// A button that is off: a faint ring (about #2C2C2E on the box) and a gray icon.
  static let offBorder: Color = NotchGlass.ink(.w07)
  static let offIcon: Color = NotchGlass.ink(.w5)
  /// Due dates.
  static let gray: Color = NotchGlass.ink(.w5)
  /// An unchecked task's ring.
  static let checkbox: Color = NotchGlass.ink(.w35)
  /// The stop button's dim red disc.
  static let stopFill: Color = Ink.errorRed.opacity(0.15)
  /// The custom button's ring. The pill's only accent is full white ink.
  static let accentBorder: Color = NotchGlass.primary
  /// The Hide button: the theme's red, faint fill and half-strength ring.
  static let dangerFill: Color = Ink.errorRed.opacity(0.12)
  static let dangerBorder: Color = Ink.errorRed.opacity(0.5)
  /// The instant hover label. No theme token matches this opaque dark gray (#3A3A3C); it has to be
  /// opaque because it sits over the meter and the last heard line.
  static let hoverLabelFill = Color(red: 0x3A / 255, green: 0x3A / 255, blue: 0x3C / 255)
}

extension View {
  /// One of the compact panel's two boxes: a dark raised fill with rounded corners, stretched
  /// to the shared box height.
  fileprivate func compactPanelBox() -> some View {
    self
      .padding(.vertical, NotchCompactPanelLayout.boxVerticalPadding)
      .padding(.horizontal, NotchCompactPanelLayout.boxHorizontalPadding)
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
      .background(
        RoundedRectangle(cornerRadius: NotchCompactPanelLayout.boxCornerRadius, style: .continuous)
          .fill(NotchGlass.fillHover)
      )
  }
}

/// Where each left-box button sits, so its hover label can be placed against it.
private struct CompactPanelButtonBounds: PreferenceKey {
  static var defaultValue: [NotchPanelButton: Anchor<CGRect>] { [:] }

  static func reduce(
    value: inout [NotchPanelButton: Anchor<CGRect>],
    nextValue: () -> [NotchPanelButton: Anchor<CGRect>]
  ) {
    value.merge(nextValue()) { _, new in new }
  }
}

/// Reports a button's bounds and when the pointer enters or leaves it.
private struct CompactPanelHoverTarget: ViewModifier {
  let button: NotchPanelButton
  let onHover: (NotchPanelButton, Bool) -> Void

  func body(content: Content) -> some View {
    content
      .anchorPreference(key: CompactPanelButtonBounds.self, value: .bounds) { [button: $0] }
      .onHover { onHover(button, $0) }
  }
}

/// A box fading in while sliding down into place and coming into focus.
private struct CompactPanelBoxEntrance: ViewModifier {
  let isShown: Bool

  func body(content: Content) -> some View {
    content
      .opacity(isShown ? 1 : 0)
      .offset(y: isShown ? 0 : -FloatingBarMotion.compactPanelBoxSlide)
      .blur(radius: isShown ? 0 : FloatingBarMotion.compactPanelBoxBlur)
      .allowsHitTesting(isShown)
  }
}

// MARK: - Mic meter

/// A row of thin bars following the microphone level, driven the same way as
/// `VoiceWaveformBars`: `TimelineView` is the clock and `WaveBarsModel` springs each bar toward
/// `AudioLevelMonitor.shared.microphoneLevel`. Flat and gray when not live. The open panel
/// spreads 24 bars across its width; the closed notch shows 4 bars of a fixed width.
struct NotchCompactMicMeter: View {
  let isLive: Bool
  private let barCount: Int
  /// Nil: the bars share the width they are given.
  private let fixedBarWidth: CGFloat?
  private let height: CGFloat

  @State private var model: WaveBarsModel

  init(
    isLive: Bool,
    barCount: Int = NotchCompactPanelLayout.meterBarCount,
    fixedBarWidth: CGFloat? = nil,
    height: CGFloat = NotchCompactPanelLayout.meterHeight
  ) {
    self.isLive = isLive
    self.barCount = barCount
    self.fixedBarWidth = fixedBarWidth
    self.height = height
    _model = State(initialValue: WaveBarsModel(barCount: barCount))
  }

  var body: some View {
    TimelineView(.animation(paused: !isLive)) { timeline in
      Canvas { context, size in
        let level = isLive ? CGFloat(AudioLevelMonitor.shared.microphoneLevel) : 0
        model.advance(to: timeline.date, level: level, active: isLive)
        draw(into: &context, size: size)
      }
    }
    .frame(height: height)
    .accessibilityHidden(true)
  }

  private func draw(into context: inout GraphicsContext, size: CGSize) {
    let count = barCount
    let barWidth =
      fixedBarWidth
      ?? NotchCompactPanelLayout.meterBarWidth(totalWidth: size.width, barCount: barCount)
    let step = barWidth + NotchCompactPanelLayout.meterBarSpacing
    let minHeight: CGFloat = 2
    let centerY = size.height / 2
    let color = isLive ? NotchGlass.primary : NotchGlass.ink(.w25)
    let cornerRadius = NotchCompactPanelLayout.meterBarCornerRadius

    for index in 0..<count {
      let value = isLive ? model.values[index] : 0
      let height = minHeight + (size.height - minHeight) * value
      let rect = CGRect(x: CGFloat(index) * step, y: centerY - height / 2, width: barWidth, height: height)
      let radius = min(cornerRadius, barWidth / 2, height / 2)
      context.fill(Path(roundedRect: rect, cornerRadius: radius), with: .color(color))
    }
  }
}

extension AppState {
  /// `isLiveCapturing` as it changes: audio reaching transcription, not an armed meeting session
  /// or one waiting for its microphone.
  var isLiveCapturingPublisher: AnyPublisher<Bool, Never> {
    Publishers.CombineLatest3($isTranscribing, $isAwaitingMeeting, $isWaitingForMicrophone)
      .map { transcribing, awaitingMeeting, waitingForMicrophone in
        transcribing && !awaitingMeeting && !waitingForMicrophone
      }
      .removeDuplicates()
      .eraseToAnyPublisher()
  }
}
