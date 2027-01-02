import CoreGraphics
import Foundation

/// What the left box's title says, from what Omi is really doing.
///
/// "Listening" means audio is reaching transcription right now (`AppState.isLiveCapturing`), not
/// merely that a session is armed: Only Meetings keeps a session open while it waits for a call.
/// Live audio wins over the setting, so a session started elsewhere never reads as off.
enum NotchListeningStatus: Equatable, Sendable {
  /// Audio is being transcribed right now.
  case listening
  /// Only Meetings is on and no meeting is being transcribed.
  case waitingForMeeting
  /// Always On is on but audio is not reaching transcription yet.
  case startingToListen
  /// Audio is off and screen capture is on.
  case watchingScreenOnly
  /// Audio and screen are both off.
  case off

  /// - Parameter audioMode: the audio setting as it takes effect, so `.off` while the trial has
  ///   expired.
  static func resolve(
    isLiveCapturing: Bool,
    audioMode: AssistantSettings.AudioRecordingMode,
    isScreenCaptureOn: Bool
  ) -> NotchListeningStatus {
    if isLiveCapturing { return .listening }
    switch audioMode {
    case .onlyMeetings: return .waitingForMeeting
    case .always: return .startingToListen
    case .off: return isScreenCaptureOn ? .watchingScreenOnly : .off
    }
  }

  var title: String {
    switch self {
    case .listening: return "Listening now"
    case .waitingForMeeting: return "Waiting for a meeting"
    case .startingToListen: return "Starting to listen"
    case .watchingScreenOnly: return "Mic off, watching screen"
    case .off: return "Omi is off"
    }
  }

  /// Shown instead of `title` when the full title does not fit, so it is never cut short.
  var shortTitle: String {
    switch self {
    case .listening: return "Listening"
    case .waitingForMeeting: return "Waiting"
    case .startingToListen: return "Starting"
    case .watchingScreenOnly: return "Watching screen"
    case .off: return "Omi is off"
    }
  }

  /// Whether the mic meter follows the live level. Otherwise it is drawn flat and gray.
  var isMeterLive: Bool { self == .listening }

  /// Whether the status dot is red (live) rather than gray.
  var isDotLive: Bool { self == .listening }

  /// Whether there is a conversation that the stop button could end.
  var canFinishConversation: Bool { self == .listening }
}

/// Every button in the left box, with the label that appears the moment the pointer is over it.
/// The labels live here, in one place, so a test can check that every button has one.
enum NotchPanelButton: CaseIterable, Sendable {
  case power
  case finishConversation
  case microphone
  case screen
  case custom
  case hide

  /// The power and stop buttons sit at the top of the box, so their labels go below them; the
  /// bottom row's go above.
  var labelSitsBelow: Bool {
    self == .power || self == .finishConversation
  }

  /// Buttons near the right edge grow their label to the left so it stays inside the box.
  var labelGrowsLeft: Bool {
    self == .power || self == .finishConversation || self == .hide
  }

  /// The name shown beside the icon when the listening box has the whole panel: one or two short
  /// words, so it fits its button. Nil for the round buttons beside the title, which never show
  /// one.
  func rowTitle(customAction: NotchCustomButtonAction) -> String? {
    switch self {
    case .power, .finishConversation: return nil
    case .microphone: return "Mic"
    case .screen: return "Screen"
    case .custom: return customAction.title
    case .hide: return "Hide"
    }
  }

  /// - Parameters:
  ///   - isOn: whether the button is on now; ignored by buttons without an on state.
  ///   - customAction: what the custom button is set to.
  func hoverLabel(isOn: Bool, customAction: NotchCustomButtonAction) -> String {
    switch self {
    case .power: return isOn ? "Turn Omi off" : "Turn Omi on"
    case .finishConversation: return "End and save this conversation"
    case .microphone: return isOn ? "Stop hearing your mic" : "Let Omi hear your mic"
    case .screen: return isOn ? "Stop seeing your screen" : "Let Omi see your screen"
    case .custom: return customAction.help
    case .hide: return "Hide the notch"
    }
  }
}

/// What the stop button reports after asking to finish the current conversation.
enum NotchFinishConversationNotice {
  static func message(for result: FinishConversationResult) -> String {
    switch result {
    case .saved: return "Conversation saved"
    case .discarded: return "Nothing to save yet"
    case .busy: return "Already saving, try again in a moment"
    case .error: return "Couldn't save the conversation"
    }
  }
}

/// Sizes, ordering and labels for the compact notch panel. Pure, so the window's sizing and the
/// view agree on one set of numbers and the rules can be tested without a window.
enum NotchCompactPanelLayout {
  // MARK: - Surface

  /// Width of the open notch surface when the compact panel is on.
  static let surfaceWidth: CGFloat = 400
  /// Bottom corner radius of the open surface.
  static let surfaceBottomRadius: CGFloat = 16
  /// Inset between the surface edge and the two boxes (left, right and bottom; none on top).
  static let surfaceInset: CGFloat = 8

  // MARK: - Boxes

  static let boxSpacing: CGFloat = 6
  static let boxCornerRadius: CGFloat = 12
  static let boxVerticalPadding: CGFloat = 8
  static let boxHorizontalPadding: CGFloat = 9

  // MARK: - Listening box rows

  /// The title (caption, 11pt) and the last heard line (micro, 10pt) stack on the left; the round buttons sit
  /// beside them, aligned to the top.
  static let titleLineHeight: CGFloat = 15
  static let transcriptLineHeight: CGFloat = 12
  static let titleToTranscriptSpacing: CGFloat = 1
  static let meterHeight: CGFloat = 10
  static let meterBarCount = 24
  static let meterBarSpacing: CGFloat = 2
  static let meterBarCornerRadius: CGFloat = 1
  static let controlButtonSize: CGFloat = 22
  /// Between the round buttons beside the title.
  static let titleButtonSpacing: CGFloat = 6
  /// Between the buttons in the bottom row.
  static let controlButtonSpacing: CGFloat = 4
  static let transcriptToMeterSpacing: CGFloat = 6

  // MARK: - Hover labels

  static let hoverLabelVerticalPadding: CGFloat = 3
  static let hoverLabelHorizontalPadding: CGFloat = 7
  static let hoverLabelCornerRadius: CGFloat = 6
  /// Between a label and the button it names.
  static let hoverLabelGap: CGFloat = 4

  /// A bottom-row button showing its name: space around the icon and name, and between them.
  static let rowTitleHorizontalPadding: CGFloat = 5
  static let rowTitleIconSpacing: CGFloat = 3
  /// Buttons in the bottom row.
  static let bottomRowButtonCount = 4

  /// Each bottom-row button's width once the row spreads out: the row split evenly, less the
  /// 4pt gaps between buttons.
  static func spreadButtonWidth(rowWidth: CGFloat, buttonCount: Int = bottomRowButtonCount) -> CGFloat {
    guard buttonCount > 0 else { return 0 }
    let gaps = CGFloat(buttonCount - 1) * controlButtonSpacing
    return max(controlButtonSize, (rowWidth - gaps) / CGFloat(buttonCount))
  }

  /// The bottom row's width when the listening box has the whole panel.
  static var wideRowWidth: CGFloat {
    boxWidths(wideProgress: 1).listening - boxHorizontalPadding * 2
  }
  /// Minimum gap above the bottom button row; the row is pinned to the bottom of the box.
  static let meterToButtonsSpacing: CGFloat = 8

  // MARK: - Tasks box rows

  static let maxVisibleTasks = 3
  static let headerHeight: CGFloat = 15
  static let headerToRowsSpacing: CGFloat = 4
  static let taskRowHeight: CGFloat = 20
  static let taskRowSpacing: CGFloat = 1
  static let checkboxSize: CGFloat = 13

  // MARK: - Heights

  /// The title and last line, or the round buttons beside them if those were taller.
  static var titleBlockHeight: CGFloat {
    max(titleLineHeight + titleToTranscriptSpacing + transcriptLineHeight, controlButtonSize)
  }

  /// The smallest the listening box can be; it stretches to the shared box height, with the
  /// bottom button row pinned to the bottom.
  static var listeningBoxHeight: CGFloat {
    boxVerticalPadding * 2
      + titleBlockHeight
      + transcriptToMeterSpacing + meterHeight
      + meterToButtonsSpacing + controlButtonSize
  }

  /// The tasks box always reserves room for the full three rows, so the panel does not jump
  /// when a task is completed.
  static var tasksBoxHeight: CGFloat {
    boxVerticalPadding * 2
      + headerHeight
      + headerToRowsSpacing
      + CGFloat(maxVisibleTasks) * taskRowHeight
      + CGFloat(maxVisibleTasks - 1) * taskRowSpacing
  }

  /// Both boxes share one height: the shorter one stretches to match.
  static var boxHeight: CGFloat { max(listeningBoxHeight, tasksBoxHeight) }

  /// Height of the panel below the notch chrome (and below any agent rows), including the
  /// bottom inset. The window's hover-menu height is built from this.
  static var panelHeight: CGFloat { boxHeight + surfaceInset }

  /// Width of each box inside a surface of `surfaceWidth`.
  static func boxWidth(surfaceWidth: CGFloat) -> CGFloat {
    max(0, (surfaceWidth - surfaceInset * 2 - boxSpacing) / 2)
  }

  // MARK: - One box or two

  /// The listening box takes the whole panel when there is no task to show, or when the tasks
  /// box is turned off.
  static func listeningBoxIsWide(incompleteTaskCount: Int, tasksBoxEnabled: Bool) -> Bool {
    !tasksBoxEnabled || incompleteTaskCount <= 0
  }

  struct BoxWidths: Equatable, Sendable {
    var listening: CGFloat
    var tasks: CGFloat
    var spacing: CGFloat
  }

  /// The two boxes and the gap between them as the listening box widens: 0 is two equal boxes,
  /// 1 is the listening box alone across the panel. Always adds up to the panel's inner width.
  static func boxWidths(wideProgress: CGFloat, surfaceWidth: CGFloat = surfaceWidth) -> BoxWidths {
    let progress = min(max(wideProgress, 0), 1)
    let narrow = boxWidth(surfaceWidth: surfaceWidth)
    let full = max(0, surfaceWidth - surfaceInset * 2)
    return BoxWidths(
      listening: narrow + (full - narrow) * progress,
      tasks: narrow * (1 - progress),
      spacing: boxSpacing * (1 - progress))
  }

  // MARK: - Mic meter

  /// Width of one meter bar so `meterBarCount` bars with `meterBarSpacing` gaps fill `width`.
  static func meterBarWidth(totalWidth: CGFloat, barCount: Int = meterBarCount) -> CGFloat {
    guard barCount > 0 else { return 0 }
    let gaps = CGFloat(barCount - 1) * meterBarSpacing
    return max(1, (totalWidth - gaps) / CGFloat(barCount))
  }

  // MARK: - Closed notch level bars

  /// Four small bars on the right of the closed notch while Omi is transcribing: the open meter's
  /// look (2pt wide, 2pt apart, up to 10pt tall, white).
  enum ClosedLevelBars {
    static let barCount = 4
    static let barWidth: CGFloat = 2
    static let maxHeight: CGFloat = meterHeight
    static var width: CGFloat {
      CGFloat(barCount) * barWidth + CGFloat(barCount - 1) * meterBarSpacing
    }

    /// Shown only with the compact panel on, while audio is reaching transcription, and while the
    /// notch is closed with nothing else on its right side. Otherwise hidden, not flat: when Omi
    /// is not transcribing, the right side of the closed notch is empty.
    static func isShown(
      compactPanelActive: Bool,
      isLiveCapturing: Bool,
      notchIsOpen: Bool,
      rightSideInUse: Bool
    ) -> Bool {
      compactPanelActive && isLiveCapturing && !notchIsOpen && !rightSideInUse
    }
  }

  // MARK: - Tasks

  /// Tasks ordered by due date, soonest first, then tasks with no due date. Tasks that tie keep
  /// the store's order.
  static func orderedTasks(_ tasks: [TaskActionItem]) -> [TaskActionItem] {
    tasks.enumerated()
      .sorted { lhs, rhs in
        switch (lhs.element.dueAt, rhs.element.dueAt) {
        case let (left?, right?) where left != right:
          return left < right
        case (.some, nil):
          return true
        case (nil, .some):
          return false
        default:
          return lhs.offset < rhs.offset
        }
      }
      .map(\.element)
  }

  /// The rows the tasks box shows.
  static func visibleTasks(_ tasks: [TaskActionItem]) -> [TaskActionItem] {
    Array(orderedTasks(tasks).prefix(maxVisibleTasks))
  }

  /// The header count: "N left", or "N left, M more" when not every task fits.
  static func remainingLabel(totalCount: Int) -> String {
    let total = max(0, totalCount)
    let hidden = total - maxVisibleTasks
    return hidden > 0 ? "\(total) left, \(hidden) more" : "\(total) left"
  }

  /// The due label on a task row: "Today", "Tomorrow", a short weekday for the next six days,
  /// a short date otherwise (including overdue dates), and nothing without a due date.
  static func dueLabel(
    for dueAt: Date?,
    now: Date,
    calendar: Calendar = .current,
    locale: Locale = .current
  ) -> String? {
    guard let dueAt else { return nil }
    let today = calendar.startOfDay(for: now)
    let dueDay = calendar.startOfDay(for: dueAt)
    let days = calendar.dateComponents([.day], from: today, to: dueDay).day ?? 0

    let formatter = DateFormatter()
    formatter.calendar = calendar
    formatter.timeZone = calendar.timeZone
    formatter.locale = locale
    switch days {
    case 0:
      return "Today"
    case 1:
      return "Tomorrow"
    case 2...6:
      formatter.setLocalizedDateFormatFromTemplate("EEE")
    default:
      formatter.setLocalizedDateFormatFromTemplate("MMMd")
    }
    return formatter.string(from: dueAt)
  }
}
