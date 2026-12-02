import Foundation

/// Only Meetings confirmation from calendar + screen evidence (SCA-6159).
///
/// An in-progress Google Meet calendar event whose call is visible in an on-screen browser window
/// is a meeting, even when the call-title catalog and the browser microphone do not fire (a muted
/// user, or a title shape the catalog misses). The window's browser must also be playing or
/// capturing audio, so an unjoined lobby, a "You left the meeting" page or a stale tab never opens
/// capture; on macOS 14.0-14.3, which cannot read process audio, the rule is off. Once confirmed,
/// the call stays detected while that browser keeps its call audio and the event is in progress or
/// the call is still on screen; when that ends the detector's ordinary off grace and resume window
/// apply.
///
/// On by default. Arming `meeting_calendar_screen_confirmation_kill` in the Omi flag store
/// (`/v1/flags`, read through `PostHogManager.isFeatureEnabled`) restores title/microphone-only
/// detection on the first detector poll after the desktop's next flag refresh.
/// A PostHog feature-flag row alone does nothing here; arm it with
/// `backend/scripts/omi_flags.py set meeting_calendar_screen_confirmation_kill --rollout 100`.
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

  /// Output continuity is required to sustain a hidden call. Browser microphone activity alone
  /// can continue after a user leaves the meeting.
  static func audioOutputBrowserFamilies(_ snapshot: CallAudioSnapshot) -> Set<String> {
    Set(
      snapshot.processes.filter(\.isRunningOutput)
        .compactMap { MeetingCallObservation.browserFamily($0.bundleID) })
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
