import XCTest

@testable import Omi_Computer

/// SCA-6159: Only Meetings missed an 89-minute Chrome Meet call that had an in-progress calendar
/// event with a Meet link and the call on screen, because neither the call-title nor the browser
/// microphone signal fired. An in-progress meeting-link event plus the call on screen confirms.
@MainActor
final class MeetingCalendarScreenConfirmationTests: XCTestCase {
  private var now = Date(timeIntervalSince1970: 1_000_000)
  private var killSwitch = false
  private var confirmedEdges: [Bool] = []
  private var captureEdges: [Bool] = []
  private var evidence: [MeetingDetectionEvidence] = []

  private func meeting(
    id: String = "gcp-omi-sync", title: String = "GCP // Omi Sync",
    link: String = "https://meet.google.com/abc-defg-hij", platform: String = "Google Meet",
    startOffset: TimeInterval = -60, duration: TimeInterval = 1_800
  ) -> ActiveCalendarMeeting {
    guard let url = URL(string: link) else { preconditionFailure("invalid test link \(link)") }
    return ActiveCalendarMeeting(
      calendarEventID: id, title: title, startTime: now.addingTimeInterval(startOffset),
      endTime: now.addingTimeInterval(startOffset + duration), platform: platform,
      meetingLink: url)
  }

  /// Chrome shows the call but neither holds the mic nor plays audio, so today's signals are silent.
  private func screen(_ titles: [String] = ["Meet - GCP // Omi Sync"]) -> CallAudioSnapshot {
    CallAudioSnapshot(
      processes: [], defaultInputDeviceID: 1,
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

  private func confirm(_ detector: MeetingDetector, _ meetings: [ActiveCalendarMeeting]) {
    apply(detector, screen(), meetings)
    now += MeetingDetectionTiming.confirmationPeriod
    apply(detector, screen(), meetings)
  }

  func testInProgressMeetingLinkEventWithCallOnScreenConfirmsWithoutTitleOrMicSignal() {
    XCTAssertFalse(
      MeetingCallObservation.isDetected(snapshot: screen(), mode: .onlyMeetings, processInputAPIAvailable: true),
      "precondition: the existing signals stay silent for this snapshot")
    let detector = detector()
    confirm(detector, [meeting()])
    XCTAssertTrue(detector.isMeetingActive)
    XCTAssertTrue(detector.isMeetingConfirmed)
    XCTAssertEqual(confirmedEdges, [true])
    XCTAssertEqual(evidence.map(\.calendarScreenMatched), [true])
    XCTAssertEqual(evidence.first?.properties["calendar_screen_matched"] as? Bool, true)
  }

  func testMeetCodeAndOtherProductTitlesCountAsTheCallOnScreen() {
    let meet = meeting()
    XCTAssertEqual(MeetingCalendarScreenConfirmation.meetCode(in: meet.meetingLink), "abc-defg-hij")
    for title in ["Meet - abc-defg-hij", "Meet – GCP // Omi Sync - Camera and microphone recording"] {
      XCTAssertTrue(MeetingCalendarScreenConfirmation.isOnScreen(meet, windows: screen([title]).browserWindows), title)
    }
    let teams = meeting(
      title: "Design review", link: "https://teams.microsoft.com/l/meetup-join/abc", platform: "Teams")
    XCTAssertTrue(
      MeetingCalendarScreenConfirmation.isOnScreen(
        teams, windows: screen(["Design review | Microsoft Teams"]).browserWindows))
  }

  func testInProgressEventWithoutTheCallOnScreenDoesNotConfirm() {
    let detector = detector()
    for titles in [
      [],
      ["Inbox - Gmail"],
      // Named after the meeting, but not the call: the product word only appears inside the event title.
      ["GCP // Omi Sync notes - Google Docs"],
      ["Meet - another-meet-xyz"],
    ] {
      apply(detector, screen(titles), [meeting()])
      now += 30
      apply(detector, screen(titles), [meeting()])
      XCTAssertFalse(detector.isMeetingActive, "\(titles)")
      XCTAssertFalse(detector.isMeetingConfirmed, "\(titles)")
    }
    XCTAssertTrue(confirmedEdges.isEmpty)
  }

  func testCallOnScreenWithoutAnInProgressEventFollowsExistingBehaviour() {
    let detector = detector()
    let upcoming = meeting(startOffset: 300)
    let ended = meeting(startOffset: -1_900)
    for meetings in [[], [upcoming], [ended]] {
      apply(detector, screen(), meetings)
      now += 30
      apply(detector, screen(), meetings)
      XCTAssertFalse(detector.isMeetingActive, "no audio and no in-progress event: the old rule does not fire")
    }
    XCTAssertTrue(confirmedEdges.isEmpty)

    // With Chrome audio the existing title rule still confirms, calendar or not.
    var withAudio = screen()
    withAudio.processes = [
      .init(bundleID: "com.google.chrome.helper", pid: 2, isRunningInput: true, isRunningOutput: true)
    ]
    detector.applySnapshot(withAudio)
    now += MeetingDetectionTiming.confirmationPeriod
    detector.applySnapshot(withAudio)
    XCTAssertTrue(detector.isMeetingConfirmed)
    XCTAssertEqual(evidence.map(\.calendarScreenMatched), [false])
  }

  func testKillSwitchRestoresTitleAndMicrophoneOnlyDetection() {
    killSwitch = true
    let detector = detector()
    confirm(detector, [meeting()])
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertFalse(detector.isMeetingConfirmed)

    // The switch is read on every poll: clearing it takes effect without a new detector.
    killSwitch = false
    confirm(detector, [meeting()])
    XCTAssertTrue(detector.isMeetingConfirmed)

    // Setting it mid-meeting drops calendar evidence; the ordinary off grace and hold apply.
    killSwitch = true
    apply(detector, screen(), [meeting()])
    now += 8
    apply(detector, screen(), [meeting()])
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertNotNil(detector.resumeOffAt)
  }

  func testAlwaysModeIsUnchanged() {
    XCTAssertTrue(MeetingCalendarScreenConfirmation.isEnabled(killSwitchEnabled: false))
    let detector = detector(mode: .always)
    confirm(detector, [meeting()])
    XCTAssertFalse(detector.isMeetingActive)
    XCTAssertFalse(detector.isMeetingConfirmed)
  }

  func testConfirmedCalendarCallSurvivesTabSwitchesUntilTheEventEnds() {
    let event = meeting(startOffset: -60, duration: 600)
    let detector = detector()
    confirm(detector, [event])
    // The user switches to another tab: the event is still in progress, so capture stays open.
    for _ in 0..<10 {
      now += 4
      apply(detector, screen(["Inbox - Gmail"]), [event])
      XCTAssertTrue(detector.isMeetingActive)
    }
    // Past the scheduled end the call is still on screen: it still counts.
    now = event.endTime.addingTimeInterval(60)
    apply(detector, screen(), [])
    XCTAssertTrue(detector.isMeetingActive)
    XCTAssertEqual(captureEdges, [true])

    // Event over and call gone: off grace, then the ordinary four-minute resume window.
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

  func testUnconfirmedCalendarEvidenceDoesNotLingerPastItsOnScreenEvidence() {
    let detector = detector()
    apply(detector, screen(), [meeting()])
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
}
