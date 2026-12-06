import XCTest

@testable import Omi_Computer

/// SCA-6159: Only Meetings missed an 89-minute Chrome Meet call that had an in-progress calendar
/// event with a Meet link and the call on screen. An in-progress Meet event whose call is on screen
/// in an audible browser confirms; the confirmed call holds while that browser keeps its call audio
/// and the event is in progress or the call is on screen.
@MainActor
final class MeetingCalendarScreenConfirmationTests: XCTestCase {
  private var now = Date(timeIntervalSince1970: 1_000_000)
  private var killSwitch = false
  private var confirmedEdges: [Bool] = []
  private var captureEdges: [Bool] = []
  private var evidence: [MeetingDetectionEvidence] = []

  private func meeting(
    id: String = "weekly-sync", title: String = "Weekly sync",
    link: String = "https://meet.google.com/abc-defg-hij", platform: String = "Google Meet",
    startOffset: TimeInterval = -60, duration: TimeInterval = 1_800
  ) -> ActiveCalendarMeeting {
    guard let url = URL(string: link) else { preconditionFailure("invalid test link \(link)") }
    return ActiveCalendarMeeting(
      calendarEventID: id, title: title, startTime: now.addingTimeInterval(startOffset),
      endTime: now.addingTimeInterval(startOffset + duration), platform: platform,
      meetingLink: url)
  }

  /// Chrome windows; `audio` is a muted user in a live call (Chrome plays the call, mic idle).
  private func screen(_ titles: [String] = ["Meet - Weekly sync"], audio: Bool = true) -> CallAudioSnapshot {
    CallAudioSnapshot(
      processes: audio
        ? [.init(bundleID: "com.google.chrome.helper", pid: 2, isRunningInput: false, isRunningOutput: true)] : [],
      defaultInputDeviceID: 1,
      browserWindows: titles.map { .init(bundleID: "com.google.chrome", title: $0) })
  }

  private func detector(mode: AssistantSettings.AudioRecordingMode = .onlyMeetings) -> MeetingDetector {
    let name = "MeetingCalendarScreenConfirmationTests.\(UUID().uuidString)"
    guard let defaults = UserDefaults(suiteName: name) else {
      preconditionFailure("Could not create isolated meeting test defaults")
    }
    addTeardownBlock { UserDefaults(suiteName: name)?.removePersistentDomain(forName: name) }
    return MeetingDetector(
      mode: mode, processInputAPIAvailable: true,
      calendarScreenConfirmationEnabled: { [unowned self] in
        MeetingCalendarScreenConfirmation.isEnabled(killSwitchEnabled: killSwitch)
      },
      now: { [unowned self] in now }, audioLedgerDefaults: defaults,
      onChange: { [unowned self] in captureEdges.append($0) },
      onConfirmedChange: { [unowned self] in confirmedEdges.append($0) },
      onConfirmedEvidence: { [unowned self] in evidence.append($0) },
      onAudioSummaries: { _ in })
  }

  private func apply(
    _ detector: MeetingDetector, _ snapshot: CallAudioSnapshot, _ meetings: [ActiveCalendarMeeting]
  ) {
    detector.applySnapshot(
      snapshot, calendarEventIDs: Set(meetings.map(\.calendarEventID)), calendarMeetings: meetings)
  }

  private func confirm(
    _ detector: MeetingDetector, _ meetings: [ActiveCalendarMeeting], _ snapshot: CallAudioSnapshot? = nil
  ) {
    apply(detector, snapshot ?? screen(), meetings)
    now += MeetingDetectionTiming.confirmationPeriod
    apply(detector, snapshot ?? screen(), meetings)
  }

  func testInProgressMeetEventWithItsCallOnScreenConfirms() {
    // The code appears outside the catalog's "Meet - " title shape, so only the calendar rule sees it.
    let codeOnly = screen(["Call abc-defg-hij - Google Chrome"])
    XCTAssertFalse(
      MeetingCallObservation.isDetected(snapshot: codeOnly, mode: .onlyMeetings, processInputAPIAvailable: true),
      "precondition: the title catalog does not fire")
    let detector = detector()
    confirm(detector, [meeting()], codeOnly)
    XCTAssertTrue(detector.isMeetingActive)
    XCTAssertTrue(detector.isMeetingConfirmed)
    XCTAssertEqual(confirmedEdges, [true])
    XCTAssertEqual(evidence.map(\.calendarScreenMatched), [true])
    XCTAssertEqual(evidence.first?.properties["calendar_screen_matched"] as? Bool, true)
  }

  func testOnlyMeetCodeOrNamedMeetTabTitlesCountAsTheCall() {
    let meet = meeting()
    XCTAssertEqual(MeetingCalendarScreenConfirmation.meetCode(in: meet.meetingLink), "abc-defg-hij")
    for title in [
      "Meet - abc-defg-hij", "Meet - Weekly sync",
      "Meet – Weekly  sync - Camera and microphone recording",
    ] {
      XCTAssertTrue(MeetingCalendarScreenConfirmation.isOnScreen(meet, windows: screen([title]).browserWindows), title)
    }
    for title in [
      "Weekly sync - Meet notes - Google Docs", "Weekly sync notes - Google Docs",
      "Meet - another-meet-xyz", "Meet - Weekly Update", "Inbox - Gmail",
      "Meet - Async - Google Docs", "Meet - Weekly syncing",
      "Meet - notes for abc-defg-hij-extra",
    ] {
      XCTAssertFalse(MeetingCalendarScreenConfirmation.isOnScreen(meet, windows: screen([title]).browserWindows), title)
    }
    let teams = meeting(
      title: "Design review", link: "https://teams.microsoft.com/l/meetup-join/abc", platform: "Teams")
    XCTAssertFalse(
      MeetingCalendarScreenConfirmation.isOnScreen(
        teams, windows: screen(["Design review | Microsoft Teams"]).browserWindows),
      "no non-Meet title shape is evidenced yet")
  }

  func testSilentBrowserNeverConfirmsALobbyLeftPageOrStaleTab() {
    let detector = detector()
    confirm(detector, [meeting()], screen(["Meet - abc-defg-hij"], audio: false))
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertFalse(detector.isMeetingConfirmed)
    XCTAssertTrue(confirmedEdges.isEmpty)
  }

  func testAQuietedCallCannotResumeFromUnrelatedBrowserAudio() {
    let event = meeting()
    let detector = detector()
    confirm(detector, [event])

    // Leaving the call closes capture and breaks audio continuity while the event remains active.
    apply(detector, screen(["Inbox - Gmail"], audio: false), [event])
    now += 8
    apply(detector, screen(["Inbox - Gmail"], audio: false), [event])
    XCTAssertFalse(detector.isMeetingActive)

    // Unrelated audio in the same browser is not enough to reopen it without the call on screen.
    now += 20
    apply(detector, screen(["Inbox - Gmail"]), [event])
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertTrue(detector.isMeetingConfirmed, "the ordinary resume hold remains available")

    // A fresh visible call match can resume the same calendar-backed conversation.
    apply(detector, screen(), [event])
    XCTAssertTrue(detector.isMeetingActive)
    XCTAssertTrue(detector.isMeetingConfirmed)
    XCTAssertEqual(confirmedEdges, [true])
  }

  func testCalendarCallIdentitySurvivesEventEndForVisibleCallResume() {
    let event = meeting(startOffset: -60, duration: 120)
    let detector = detector()
    confirm(detector, [event])
    now = event.endTime.addingTimeInterval(1)

    // With the event ended and the tab away, the retained calendar context alone cannot resume.
    apply(detector, screen(["Inbox - Gmail"]), [])
    now += 8
    apply(detector, screen(["Inbox - Gmail"]), [])
    XCTAssertFalse(detector.isMeetingActive)

    // Returning to the same visible call provides fresh evidence and retains its stable identity.
    now += 20
    apply(detector, screen(), [])
    XCTAssertTrue(detector.isMeetingActive)
    XCTAssertTrue(detector.isMeetingConfirmed)
    XCTAssertEqual(confirmedEdges, [true])
  }

  func testCalendarEditsAreReflectedWhileCallTabIsHidden() {
    let event = meeting(startOffset: -60, duration: 300)
    let detector = detector()
    confirm(detector, [event])

    // An extended event remains active from the refreshed calendar snapshot.
    let extended = meeting(startOffset: -60, duration: 900)
    now += 120
    apply(detector, screen(["Inbox - Gmail"]), [extended])
    XCTAssertTrue(detector.isMeetingActive)

    // A shortened or canceled event no longer sustains a hidden call.
    let shortened = meeting(startOffset: -60, duration: 60)
    now += 1
    apply(detector, screen(["Inbox - Gmail"]), [shortened])
    now += 8
    apply(detector, screen(["Inbox - Gmail"]), [shortened])
    XCTAssertFalse(detector.isMeetingActive)
  }

  func testInProgressEventWithoutTheCallOnScreenDoesNotConfirm() {
    let detector = detector()
    for titles in [[], ["Inbox - Gmail"], ["Weekly sync - Meet notes - Google Docs"]] {
      confirm(detector, [meeting()], screen(titles))
      XCTAssertFalse(detector.isMeetingActive, "\(titles)")
      XCTAssertFalse(detector.isMeetingConfirmed, "\(titles)")
    }
    XCTAssertTrue(confirmedEdges.isEmpty)
  }

  func testCallOnScreenWithoutAnInProgressEventFollowsExistingBehaviour() {
    let detector = detector()
    let codeOnly = screen(["Call abc-defg-hij - Google Chrome"])
    for meetings in [[], [meeting(startOffset: 300)], [meeting(startOffset: -1_900)]] {
      confirm(detector, meetings, codeOnly)
      XCTAssertFalse(detector.isMeetingActive, "no in-progress event: only the existing catalog applies")
    }
    XCTAssertTrue(confirmedEdges.isEmpty)

    // A catalog title with browser audio confirms exactly as before, calendar or not.
    confirm(detector, [], screen(["Meet - abc-defg-hij"]))
    XCTAssertTrue(detector.isMeetingConfirmed)
    XCTAssertEqual(evidence.map(\.calendarScreenMatched), [false])
  }

  func testConfirmedCalendarCallHoldsThroughTabSwitchesUntilTheCallEnds() {
    let event = meeting(startOffset: -60, duration: 600)
    let detector = detector()
    confirm(detector, [event])
    // Another tab is in front; Chrome still plays the call and the event is in progress.
    for _ in 0..<10 {
      now += 4
      apply(detector, screen(["Inbox - Gmail"]), [event])
      XCTAssertTrue(detector.isMeetingActive)
    }
    // Past the scheduled end, the audible call on screen still counts.
    now = event.endTime.addingTimeInterval(60)
    apply(detector, screen(), [])
    XCTAssertTrue(detector.isMeetingActive)
    XCTAssertEqual(captureEdges, [true])

    // Event over and call off screen: off grace, then the ordinary four-minute resume window.
    apply(detector, screen(["Inbox - Gmail"]), [])
    now += 8
    apply(detector, screen(["Inbox - Gmail"]), [])
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertTrue(detector.isMeetingConfirmed, "the confirmed meeting holds for its resume window")
    let offAt = now
    now = offAt.addingTimeInterval(MeetingDetectionTiming.resumeWindow)
    apply(detector, screen(["Inbox - Gmail"]), [])
    XCTAssertFalse(detector.isMeetingConfirmed)
    XCTAssertEqual(detector.lastMeetingEndedAt, offAt)
    XCTAssertEqual(confirmedEdges, [true, false])
    XCTAssertEqual(captureEdges, [true, false])
  }

  func testLeavingTheCallEarlyClosesCaptureWhileTheEventRuns() {
    let event = meeting()
    let detector = detector()
    confirm(detector, [event])
    apply(detector, screen(["Inbox - Gmail"], audio: false), [event])
    now += 8
    apply(detector, screen(["Inbox - Gmail"], audio: false), [event])
    XCTAssertFalse(detector.isMeetingActive, "an in-progress event without the call's audio is not a call")
    XCTAssertNotNil(detector.resumeOffAt)
  }

  func testKillSwitchRestoresTheOldTabSwitchBehaviour() {
    killSwitch = true
    let detector = detector()
    confirm(detector, [meeting()], screen(["Call abc-defg-hij - Google Chrome"]))
    XCTAssertFalse(detector.isMeetingActive)

    confirm(detector, [meeting()], screen(["Meet - abc-defg-hij"]))
    XCTAssertTrue(detector.isMeetingConfirmed, "the catalog title still confirms")
    XCTAssertEqual(evidence.map(\.calendarScreenMatched), [false])
    apply(detector, screen(["Inbox - Gmail"]), [meeting()])
    now += 8
    apply(detector, screen(["Inbox - Gmail"]), [meeting()])
    XCTAssertFalse(detector.isMeetingActive, "kill switch: audio with a non-call title closes capture, as before")

    // The switch is read on every poll: clearing it holds the same call without a new detector.
    killSwitch = false
    apply(detector, screen(), [meeting()])
    XCTAssertTrue(detector.isMeetingActive)
    now += 4
    apply(detector, screen(["Inbox - Gmail"]), [meeting()])
    now += 8
    apply(detector, screen(["Inbox - Gmail"]), [meeting()])
    XCTAssertTrue(detector.isMeetingActive)
  }

  func testRuleIsOffWithoutTheProcessAudioAPI() {
    let name = "MeetingCalendarScreenConfirmationTests.\(UUID().uuidString)"
    guard let defaults = UserDefaults(suiteName: name) else {
      preconditionFailure("Could not create isolated meeting test defaults")
    }
    addTeardownBlock { UserDefaults(suiteName: name)?.removePersistentDomain(forName: name) }
    let detector = MeetingDetector(
      processInputAPIAvailable: false, calendarScreenConfirmationEnabled: { true },
      now: { [unowned self] in now }, audioLedgerDefaults: defaults, onChange: { _ in },
      onConfirmedEvidence: { _ in }, onAudioSummaries: { _ in })
    confirm(detector, [meeting()], screen(["Call abc-defg-hij - Google Chrome"], audio: false))
    XCTAssertFalse(detector.isMeetingActive, "macOS 14.0-14.3 cannot tell a live call from a lobby")
  }

  func testAlwaysModeIsUnchanged() {
    XCTAssertTrue(MeetingCalendarScreenConfirmation.isEnabled(killSwitchEnabled: false))
    let detector = detector(mode: .always)
    confirm(detector, [meeting()], screen(["Call abc-defg-hij - Google Chrome"]))
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertFalse(detector.isMeetingConfirmed)
  }

  func testUnconfirmedCalendarEvidenceDoesNotLingerPastItsOnScreenEvidence() {
    let detector = detector()
    let codeOnly = screen(["Call abc-defg-hij - Google Chrome"])
    apply(detector, codeOnly, [meeting()])
    XCTAssertTrue(detector.isMeetingActive, "capture opens provisionally on first evidence")
    now += 4
    apply(detector, screen(["Inbox - Gmail"]), [meeting()])
    now += 8
    apply(detector, screen(["Inbox - Gmail"]), [meeting()])
    XCTAssertFalse(detector.isMeetingActive, "an in-progress event alone never confirms a meeting")
    XCTAssertFalse(detector.isMeetingConfirmed)
  }
}

final class SystemCalendarActiveMeetingsTests: XCTestCase {
  private actor Provider: SystemCalendarEventProviding {
    let snapshots: [SystemCalendarEventSnapshot]
    init(_ snapshots: [SystemCalendarEventSnapshot]) { self.snapshots = snapshots }
    func authorizationState() -> SystemCalendarAuthorizationState { .allowed }
    func requestAccess() -> Bool { false }
    func events(in interval: DateInterval) -> [SystemCalendarEventSnapshot] { snapshots }
  }

  private actor WindowedProvider: SystemCalendarEventProviding {
    let snapshots: [SystemCalendarEventSnapshot]
    private(set) var reads = 0

    init(_ snapshots: [SystemCalendarEventSnapshot]) { self.snapshots = snapshots }
    func authorizationState() -> SystemCalendarAuthorizationState { .allowed }
    func requestAccess() -> Bool { false }
    func events(in interval: DateInterval) -> [SystemCalendarEventSnapshot] {
      reads += 1
      return snapshots.filter { $0.startTime < interval.end && $0.endTime > interval.start }
    }
  }

  private struct NoUpload: DesktopMeetingUploading {
    func upload(_ payload: DesktopMeetingPayload) async throws {
      XCTFail("active meeting reads never upload")
    }
  }

  func testActiveMeetingsAreInProgressEventsWithAConferencingLink() async {
    let now = Date(timeIntervalSince1970: 1_750_000_000)
    func event(_ id: String, start: TimeInterval, end: TimeInterval, candidates: [String])
      -> SystemCalendarEventSnapshot
    {
      SystemCalendarEventSnapshot(
        calendarEventID: id, title: "Title \(id)", startTime: now.addingTimeInterval(start),
        endTime: now.addingTimeInterval(end), isAllDay: false, isCanceled: false, participants: [],
        urlCandidates: candidates)
    }
    let link = "https://meet.google.com/abc-defg-hij"
    let service = SystemCalendarMeetingContextService(
      provider: Provider([
        event("meet", start: -60, end: 600, candidates: ["Join: \(link)"]),
        event("no-link", start: -60, end: 600, candidates: ["Room 4"]),
        event("later", start: 60, end: 600, candidates: [link]),
      ]),
      uploader: NoUpload())
    let meetings = await service.activeMeetings(now: now)
    XCTAssertEqual(meetings.map(\.calendarEventID), ["meet"])
    XCTAssertEqual(meetings.first?.platform, "Google Meet")
    XCTAssertEqual(meetings.first?.meetingLink.absoluteString, link)
  }

  func testActiveEventCacheIncludesEventsStartingWithinItsRefreshWindow() async {
    let now = Date(timeIntervalSince1970: 1_750_000_000)
    let soon = SystemCalendarEventSnapshot(
      calendarEventID: "soon", title: "Starting soon", startTime: now.addingTimeInterval(10),
      endTime: now.addingTimeInterval(600), isAllDay: false, isCanceled: false,
      participants: [], urlCandidates: [])
    let provider = WindowedProvider([soon])
    let service = SystemCalendarMeetingContextService(provider: provider, uploader: NoUpload())

    let beforeStart = await service.activeEventIDs(now: now)
    let afterStart = await service.activeEventIDs(now: now.addingTimeInterval(10))
    let reads = await provider.reads
    XCTAssertEqual(beforeStart, [])
    XCTAssertEqual(afterStart, ["soon"])
    XCTAssertEqual(reads, 1, "the lookahead keeps a near-start event in the shared cache")
  }
}
