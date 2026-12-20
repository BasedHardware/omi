import Foundation

/// Only Meetings confirmation from calendar + screen evidence (SCA-6159).
///
/// An in-progress Google Meet calendar event confirms when its call window is on screen and that
/// window is a joined call: the browser is capturing the microphone, or the window title itself
/// says the tab is recording or sharing. Playback from another tab in the same browser does not
/// confirm a visible Meet tab. On macOS 14.0-14.3, which cannot read process audio, the rule is
/// off. After confirmation, the call stays detected only while that call window remains on screen
/// (output from the same browser is enough to hold a visible call, including a muted user). Hiding
/// the window starts the ordinary off grace; unrelated browser audio cannot keep or reopen capture.
///
/// On by default. Arm the kill switch in the Omi flag store (`/v1/flags`, read through
/// `PostHogManager.isFeatureEnabled`). A PostHog row alone does nothing, and a new store row
/// written without `--active` stays inactive so `/v1/flags` serves `enabled=false`. Preview, set
/// it active, then preview again and confirm the row is active:
/// `backend/scripts/omi_flags.py preview meeting_calendar_screen_confirmation_kill --active --rollout 100`
/// `backend/scripts/omi_flags.py set meeting_calendar_screen_confirmation_kill --active --rollout 100 --reason "<incident>"`
/// This key is client-only, so live preflight may return `key_unread`; the Release owner handles
/// that exception through the audited procedure in `backend/docs/runbooks/omi-flags.md`. It takes
/// effect on the first detector poll after the desktop's next `/v1/flags` refresh (identify or the
/// 30-minute refresh) and restores title/microphone-only detection.
enum MeetingCalendarScreenConfirmation {
  static let killSwitchFlagName = "meeting_calendar_screen_confirmation_kill"

  @MainActor static var isEnabled: Bool {
    isEnabled(killSwitchEnabled: PostHogManager.shared.isFeatureEnabled(killSwitchFlagName))
  }

  static func isEnabled(killSwitchEnabled: Bool) -> Bool {
    !killSwitchEnabled
  }

  static func isInProgress(_ meeting: ActiveCalendarMeeting, at now: Date) -> Bool {
    meeting.startTime <= now && meeting.endTime > now
  }

  /// Windows showing `meeting`'s call. A Google Meet window shows it when its title carries the
  /// link's code, or is a Meet tab title ("Meet - <name>") that carries the event title. Other
  /// products have no title shape evidenced yet, so they never match.
  static func callWindows(_ meeting: ActiveCalendarMeeting, windows: [CallAudioBrowserWindow])
    -> [CallAudioBrowserWindow]
  {
    guard let code = meetCode(in: meeting.meetingLink) else { return [] }
    return windows.filter { window in
      if containsWholeMeetCode(code, in: window.title) { return true }
      guard !normalized(meeting.title).isEmpty,
        window.title.range(of: ConferencingApps.browserMeetTabTitlePattern, options: .regularExpression) != nil
      else { return false }
      return containsWholePhrase(meeting.title, in: window.title)
    }
  }

  static func isOnScreen(_ meeting: ActiveCalendarMeeting, windows: [CallAudioBrowserWindow]) -> Bool {
    !callWindows(meeting, windows: windows).isEmpty
  }

  /// Browser families (see `MeetingCallObservation.browserFamily`) currently playing or capturing audio.
  static func audioActiveBrowserFamilies(_ snapshot: CallAudioSnapshot) -> Set<String> {
    Set(
      snapshot.processes.filter { $0.isRunningInput || $0.isRunningOutput }
        .compactMap { MeetingCallObservation.browserFamily($0.bundleID) })
  }

  /// Browser families capturing the microphone. Playback in another tab is output-only and is not
  /// evidence that a visible Meet tab is a joined call.
  static func audioInputBrowserFamilies(_ snapshot: CallAudioSnapshot) -> Set<String> {
    Set(
      snapshot.processes.filter(\.isRunningInput)
        .compactMap { MeetingCallObservation.browserFamily($0.bundleID) })
  }

  /// Chrome writes these onto the tab that owns the capture or share, so they are evidence about
  /// that window rather than about whichever tab happens to be playing audio.
  static func showsJoinedCall(_ title: String) -> Bool {
    let lower = title.lowercased()
    let markers = [
      "camera and microphone recording",
      "microphone recording",
      "camera recording",
      "is sharing your screen",
      "is sharing a tab",
      "is sharing a window",
    ]
    return markers.contains { lower.contains($0) }
  }

  /// `abc-defg-hij` from `https://meet.google.com/abc-defg-hij`, lowercased.
  static func meetCode(in link: URL) -> String? {
    guard link.host?.lowercased() == "meet.google.com",
      let first = link.path.split(separator: "/").first?.lowercased(),
      first.range(of: "^[a-z]{3}-[a-z]{4}-[a-z]{3}$", options: .regularExpression) != nil
    else { return nil }
    return first
  }

  private static func normalized(_ value: String) -> String {
    value.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ")
  }

  private static func containsWholePhrase(_ phrase: String, in value: String) -> Bool {
    let phrase = normalized(phrase)
    let value = normalized(value)
    guard !phrase.isEmpty else { return false }
    var searchStart = value.startIndex
    while let range = value.range(of: phrase, range: searchStart..<value.endIndex) {
      let hasLeftBoundary =
        range.lowerBound == value.startIndex
        || !isAlphanumeric(value[value.index(before: range.lowerBound)])
      let hasRightBoundary =
        range.upperBound == value.endIndex
        || !isAlphanumeric(value[range.upperBound])
      if hasLeftBoundary && hasRightBoundary { return true }
      searchStart = range.upperBound
    }
    return false
  }

  private static func containsWholeMeetCode(_ code: String, in value: String) -> Bool {
    let value = normalized(value)
    var searchStart = value.startIndex
    while let range = value.range(of: code, range: searchStart..<value.endIndex) {
      let hasLeftBoundary =
        range.lowerBound == value.startIndex
        || !isMeetCodeCharacter(value[value.index(before: range.lowerBound)])
      let hasRightBoundary =
        range.upperBound == value.endIndex
        || !isMeetCodeCharacter(value[range.upperBound])
      if hasLeftBoundary && hasRightBoundary { return true }
      searchStart = range.upperBound
    }
    return false
  }

  private static func isAlphanumeric(_ character: Character) -> Bool {
    character.unicodeScalars.contains { CharacterSet.alphanumerics.contains($0) }
  }

  private static func isMeetCodeCharacter(_ character: Character) -> Bool {
    character == "-" || character == "_" || isAlphanumeric(character)
  }
}
