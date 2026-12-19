import XCTest

@testable import Omi_Computer

final class NotchCompactPanelLayoutTests: XCTestCase {
  private var calendar: Calendar {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "UTC") ?? .current
    return calendar
  }

  private let locale = Locale(identifier: "en_US_POSIX")

  /// Wednesday 2026-12-02 10:00 UTC.
  private var now: Date { date(2026, 12, 2, hour: 10) }

  private func date(_ year: Int, _ month: Int, _ day: Int, hour: Int = 9) -> Date {
    calendar.date(from: DateComponents(year: year, month: month, day: day, hour: hour)) ?? Date()
  }

  private func task(_ id: String, due: Date?) -> TaskActionItem {
    TaskActionItem(
      id: id,
      description: "Task \(id)",
      completed: false,
      createdAt: date(2026, 11, 1),
      dueAt: due)
  }

  // MARK: - Listening status

  private func status(
    live: Bool = false, audio: AssistantSettings.AudioRecordingMode, screen: Bool
  ) -> NotchListeningStatus {
    .resolve(isLiveCapturing: live, audioMode: audio, isScreenCaptureOn: screen)
  }

  private func assertQuiet(_ status: NotchListeningStatus, file: StaticString = #filePath, line: UInt = #line) {
    XCTAssertFalse(status.isMeterLive, file: file, line: line)
    XCTAssertFalse(status.isDotLive, file: file, line: line)
    XCTAssertFalse(status.canFinishConversation, file: file, line: line)
  }

  func testTranscribingReadsAsListeningWithLiveMeter() {
    for mode in [AssistantSettings.AudioRecordingMode.always, .onlyMeetings] {
      let listening = status(live: true, audio: mode, screen: false)
      XCTAssertEqual(listening, .listening)
      XCTAssertEqual(listening.title, "Listening now")
      XCTAssertTrue(listening.isMeterLive)
      XCTAssertTrue(listening.isDotLive)
      XCTAssertTrue(listening.canFinishConversation)
    }
  }

  func testOnlyMeetingsWithoutLiveAudioWaitsForAMeeting() {
    for screen in [false, true] {
      let waiting = status(audio: .onlyMeetings, screen: screen)
      XCTAssertEqual(waiting, .waitingForMeeting)
      XCTAssertEqual(waiting.title, "Waiting for a meeting")
      assertQuiet(waiting)
    }
  }

  func testAlwaysOnWithoutLiveAudioIsStartingToListen() {
    let starting = status(audio: .always, screen: false)
    XCTAssertEqual(starting, .startingToListen)
    XCTAssertEqual(starting.title, "Starting to listen")
    assertQuiet(starting)
  }

  func testAudioOffScreenOnReadsAsWatchingScreen() {
    let watching = status(audio: .off, screen: true)
    XCTAssertEqual(watching, .watchingScreenOnly)
    XCTAssertEqual(watching.title, "Mic off, watching screen")
    assertQuiet(watching)
  }

  func testAudioAndScreenOffReadsAsOmiIsOff() {
    let off = status(audio: .off, screen: false)
    XCTAssertEqual(off, .off)
    XCTAssertEqual(off.title, "Omi is off")
    assertQuiet(off)
  }

  func testEveryStatusHasAShortTitleNoLongerThanItsTitle() {
    let statuses: [NotchListeningStatus] = [
      .listening, .waitingForMeeting, .startingToListen, .watchingScreenOnly, .off,
    ]
    for status in statuses {
      XCTAssertFalse(status.shortTitle.isEmpty, "\(status)")
      XCTAssertLessThanOrEqual(status.shortTitle.count, status.title.count, "\(status)")
    }
  }

  func testLiveAudioWinsOverAnOffSetting() {
    XCTAssertEqual(status(live: true, audio: .off, screen: false), .listening)
  }

  // MARK: - Hover labels

  func testEveryButtonHasAHoverLabelOnAndOff() {
    for button in NotchPanelButton.allCases {
      for isOn in [false, true] {
        let label = button.hoverLabel(isOn: isOn, customAction: .askOmi)
        XCTAssertFalse(label.trimmingCharacters(in: .whitespaces).isEmpty, "\(button) isOn=\(isOn)")
      }
    }
  }

  func testToggleLabelsSayWhatAClickWillDo() {
    for button in [NotchPanelButton.power, .microphone, .screen] {
      XCTAssertNotEqual(
        button.hoverLabel(isOn: true, customAction: .askOmi),
        button.hoverLabel(isOn: false, customAction: .askOmi),
        "\(button)")
    }
  }

  func testCustomButtonLabelFollowsItsAction() {
    XCTAssertEqual(
      NotchPanelButton.custom.hoverLabel(isOn: false, customAction: .askOmi), NotchCustomButtonAction.askOmi.help)
  }

  func testTopButtonsLabelBelowAndBottomRowLabelsAbove() {
    XCTAssertTrue(NotchPanelButton.power.labelSitsBelow)
    XCTAssertTrue(NotchPanelButton.finishConversation.labelSitsBelow)
    for button in [NotchPanelButton.microphone, .screen, .custom, .hide] {
      XCTAssertFalse(button.labelSitsBelow, "\(button)")
    }
  }

  func testRightEdgeButtonsGrowTheirLabelLeft() {
    let growsLeft = NotchPanelButton.allCases.filter(\.labelGrowsLeft)
    XCTAssertEqual(Set(growsLeft), [.power, .finishConversation, .hide])
  }

  // MARK: - One box or two

  func testListeningBoxIsWideOnlyWithoutTasksOrWithTheTasksBoxOff() {
    XCTAssertTrue(NotchCompactPanelLayout.listeningBoxIsWide(incompleteTaskCount: 0, tasksBoxEnabled: true))
    XCTAssertFalse(NotchCompactPanelLayout.listeningBoxIsWide(incompleteTaskCount: 1, tasksBoxEnabled: true))
    XCTAssertFalse(NotchCompactPanelLayout.listeningBoxIsWide(incompleteTaskCount: 7, tasksBoxEnabled: true))
    XCTAssertTrue(NotchCompactPanelLayout.listeningBoxIsWide(incompleteTaskCount: 7, tasksBoxEnabled: false))
  }

  func testBoxWidthsGoFromTwoEqualBoxesToOneFullBox() {
    let two = NotchCompactPanelLayout.boxWidths(wideProgress: 0)
    XCTAssertEqual(two, .init(listening: 189, tasks: 189, spacing: 6))
    let one = NotchCompactPanelLayout.boxWidths(wideProgress: 1)
    XCTAssertEqual(one, .init(listening: 384, tasks: 0, spacing: 0))
  }

  func testBoxWidthsAlwaysFillThePanelSoTheHeightAndEdgesNeverMove() {
    for step in 0...20 {
      let widths = NotchCompactPanelLayout.boxWidths(wideProgress: CGFloat(step) / 20)
      XCTAssertEqual(widths.listening + widths.spacing + widths.tasks, 384, accuracy: 0.0001)
    }
    let layout = NotchCompactPanelLayout.self
    XCTAssertEqual(layout.boxWidths(wideProgress: -1), layout.boxWidths(wideProgress: 0))
    XCTAssertEqual(layout.boxWidths(wideProgress: 2), layout.boxWidths(wideProgress: 1))
  }

  func testSpreadButtonsShareTheWideRowEvenly() {
    XCTAssertEqual(NotchCompactPanelLayout.wideRowWidth, 366)
    let width = NotchCompactPanelLayout.spreadButtonWidth(rowWidth: NotchCompactPanelLayout.wideRowWidth)
    XCTAssertEqual(width, 88.5)
    // Four buttons and three gaps fill the row exactly, leaving the spacer before Hide at its 4pt.
    XCTAssertEqual(width * 4 + 3 * 4, 366)
    XCTAssertEqual(NotchCompactPanelLayout.spreadButtonWidth(rowWidth: 10), 22, "never narrower than a circle")
  }

  func testEveryBottomRowButtonHasANameAndTheTitleButtonsDoNot() {
    let names = [NotchPanelButton.microphone, .screen, .custom, .hide].map {
      $0.rowTitle(customAction: .askOmi)
    }
    XCTAssertEqual(names, ["Mic", "Screen", "Ask Omi", "Hide"])
    for name in names.compactMap({ $0 }) {
      XCTAssertLessThanOrEqual(name.split(separator: " ").count, 2, name)
    }
    XCTAssertNil(NotchPanelButton.power.rowTitle(customAction: .askOmi))
    XCTAssertNil(NotchPanelButton.finishConversation.rowTitle(customAction: .askOmi))
  }

  // MARK: - Finish conversation notice

  func testEveryFinishResultHasAMessage() {
    XCTAssertEqual(NotchFinishConversationNotice.message(for: .saved), "Conversation saved")
    XCTAssertEqual(NotchFinishConversationNotice.message(for: .discarded), "Nothing to save yet")
    XCTAssertEqual(
      NotchFinishConversationNotice.message(for: .busy), "Already saving, try again in a moment")
    XCTAssertEqual(
      NotchFinishConversationNotice.message(for: .error("socket closed")), "Couldn't save the conversation")
  }

  // MARK: - Heights

  func testPanelHeightIsTheTallerBoxPlusTheBottomInset() {
    XCTAssertEqual(NotchCompactPanelLayout.titleBlockHeight, 28)
    // 8 padding + 28 title block + 6 + 10 meter + 8 + 22 button row + 8 padding.
    XCTAssertEqual(NotchCompactPanelLayout.listeningBoxHeight, 90)
    XCTAssertEqual(NotchCompactPanelLayout.tasksBoxHeight, 97)
    XCTAssertEqual(NotchCompactPanelLayout.boxHeight, 97)
    XCTAssertEqual(NotchCompactPanelLayout.panelHeight, 105)
  }

  func testCompactHoverMenuHeightStacksPanelUnderAgentRows() {
    for count in [0, 1, 3, 8, 12] {
      XCTAssertEqual(
        FloatingControlBarWindow.notchHoverMenuHeight(agentCount: count, compactPanel: true),
        FloatingControlBarWindow.notchControlPanelTopOffset(agentCount: count)
          + NotchCompactPanelLayout.panelHeight,
        "agent count \(count)")
    }
  }

  func testSettingOffKeepsTheExistingHoverMenuSize() {
    for count in [0, 1, 3, 8] {
      XCTAssertEqual(
        FloatingControlBarWindow.notchHoverMenuHeight(agentCount: count, compactPanel: false),
        FloatingControlBarWindow.notchControlPanelTopOffset(agentCount: count)
          + FloatingControlBarWindow.notchControlPanelHeight
          + FloatingControlBarWindow.notchHoverMenuBottomMargin,
        "agent count \(count)")
    }
    XCTAssertEqual(
      FloatingControlBarWindow.notchHoverMenuWidth(compactPanel: false),
      FloatingControlBarWindow.notchExpandedWidth)
    XCTAssertEqual(FloatingControlBarWindow.notchHoverMenuWidth(compactPanel: true), 400)
  }

  func testBoxesSplitTheSurfaceEvenly() {
    let width = NotchCompactPanelLayout.boxWidth(surfaceWidth: 400)
    XCTAssertEqual(width, 189)
    XCTAssertEqual(width * 2 + NotchCompactPanelLayout.boxSpacing + 16, 400)
  }

  func testMeterBarsFillTheWidth() {
    let barWidth = NotchCompactPanelLayout.meterBarWidth(totalWidth: 171)
    let total = barWidth * 24 + 2 * 23
    XCTAssertEqual(total, 171, accuracy: 0.001)
  }

  // MARK: - Closed notch level bars

  func testClosedNotchBarsMatchTheOpenMetersLook() {
    typealias Bars = NotchCompactPanelLayout.ClosedLevelBars
    XCTAssertEqual(Bars.barCount, 4)
    XCTAssertEqual(Bars.barWidth, 2)
    XCTAssertEqual(NotchCompactPanelLayout.meterBarSpacing, 2)
    XCTAssertEqual(Bars.maxHeight, 10)
    XCTAssertEqual(Bars.width, 14, "4 bars and 3 gaps")
  }

  func testClosedNotchBarsFitBesideTheCameraHousing() {
    // 6pt in from the housing's edge, inside the narrowest right side the closed notch uses.
    let rightSide = FloatingControlBarWindow.notchCompactSideWidth
    XCTAssertLessThanOrEqual(6 + NotchCompactPanelLayout.ClosedLevelBars.width, rightSide)
  }

  func testClosedNotchBarsShowOnlyWhileTranscribingWithTheNotchClosed() {
    func shown(panel: Bool = true, live: Bool = true, open: Bool = false, busy: Bool = false) -> Bool {
      NotchCompactPanelLayout.ClosedLevelBars.isShown(
        compactPanelActive: panel, isLiveCapturing: live, notchIsOpen: open, rightSideInUse: busy)
    }
    XCTAssertTrue(shown())
    XCTAssertFalse(shown(live: false), "hidden, not flat, when Omi is not transcribing")
    XCTAssertFalse(shown(panel: false), "only with the compact panel setting on")
    XCTAssertFalse(shown(open: true), "the open panel has its own meter")
    XCTAssertFalse(shown(busy: true), "push to talk owns the right side")
  }

  func testMeterBarWidthSplitsAnyBarCount() {
    XCTAssertEqual(NotchCompactPanelLayout.meterBarWidth(totalWidth: 14, barCount: 4), 2)
    XCTAssertEqual(NotchCompactPanelLayout.meterBarWidth(totalWidth: 14, barCount: 0), 0)
  }

  // MARK: - Task order

  func testTasksSortSoonestFirstThenUndated() {
    let tasks = [
      task("undated", due: nil),
      task("friday", due: date(2026, 12, 4)),
      task("today", due: date(2026, 12, 2)),
      task("overdue", due: date(2026, 11, 28)),
    ]
    XCTAssertEqual(
      NotchCompactPanelLayout.orderedTasks(tasks).map(\.id),
      ["overdue", "today", "friday", "undated"])
  }

  func testTiesKeepTheStoreOrder() {
    let sameDay = date(2026, 12, 3)
    let tasks = [
      task("b", due: nil),
      task("x", due: sameDay),
      task("a", due: nil),
      task("y", due: sameDay),
    ]
    XCTAssertEqual(NotchCompactPanelLayout.orderedTasks(tasks).map(\.id), ["x", "y", "b", "a"])
  }

  func testOnlyThreeTasksAreVisible() {
    let tasks = (0..<5).map { task("t\($0)", due: date(2026, 12, 3 + $0)) }
    XCTAssertEqual(NotchCompactPanelLayout.visibleTasks(tasks).map(\.id), ["t0", "t1", "t2"])
  }

  func testRemainingLabel() {
    XCTAssertEqual(NotchCompactPanelLayout.remainingLabel(totalCount: 0), "0 left")
    XCTAssertEqual(NotchCompactPanelLayout.remainingLabel(totalCount: 3), "3 left")
    XCTAssertEqual(NotchCompactPanelLayout.remainingLabel(totalCount: 5), "5 left, 2 more")
  }

  // MARK: - Due labels

  private func dueLabel(_ due: Date?) -> String? {
    NotchCompactPanelLayout.dueLabel(for: due, now: now, calendar: calendar, locale: locale)
  }

  func testNoDueDateHasNoLabel() {
    XCTAssertNil(dueLabel(nil))
  }

  func testTodayAndTomorrow() {
    XCTAssertEqual(dueLabel(date(2026, 12, 2, hour: 23)), "Today")
    XCTAssertEqual(dueLabel(date(2026, 12, 3, hour: 0)), "Tomorrow")
  }

  func testNextSixDaysUseAShortWeekday() {
    XCTAssertEqual(dueLabel(date(2026, 12, 4)), "Fri")
    XCTAssertEqual(dueLabel(date(2026, 12, 8)), "Tue")
  }

  func testLaterAndOverdueUseAShortDate() {
    XCTAssertEqual(dueLabel(date(2026, 12, 9)), "Dec 9")
    XCTAssertEqual(dueLabel(date(2026, 11, 28)), "Nov 28")
  }
}
