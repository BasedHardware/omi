import Foundation

/// Only Meetings confirmation from calendar + screen evidence (SCA-6159).
///
/// An in-progress calendar event with a conferencing link whose call is visible in an on-screen
/// browser window is a meeting, even when neither the call-title catalog nor the browser
/// microphone fires. Once such a meeting is confirmed it stays detected while its event is in
/// progress or its call is still on screen; when both are gone the detector's ordinary off grace
/// and resume window apply.
///
/// On by default. Setting the PostHog flag `meeting_calendar_screen_confirmation_kill` restores
/// the title/microphone-only behaviour on the next detector poll.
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

  /// Meetings in progress at `now` whose call is visible in one of `windows`.
  static func onScreenMeetings(
    _ meetings: [ActiveCalendarMeeting], windows: [CallAudioBrowserWindow], now: Date
  ) -> [ActiveCalendarMeeting] {
    meetings.filter { isInProgress($0, at: now) && isOnScreen($0, windows: windows) }
  }

  /// A window shows the call when its title carries the link's Meet code, or carries the event
  /// title together with the link's product name ("Meet - Weekly sync", "Weekly sync | Microsoft
  /// Teams"). The product must appear outside the event title itself, so a document named after
  /// the meeting is not the call.
  static func isOnScreen(_ meeting: ActiveCalendarMeeting, windows: [CallAudioBrowserWindow]) -> Bool {
    let code = meetCode(in: meeting.meetingLink)
    let eventTitle = normalized(meeting.title)
    let marker = productMarker(platform: meeting.platform)
    return windows.contains { window in
      let title = normalized(window.title)
      if let code, title.contains(code) { return true }
      guard let marker, !eventTitle.isEmpty, title.contains(eventTitle) else { return false }
      let remainder = title.replacingOccurrences(of: eventTitle, with: " ")
      return remainder.range(of: marker, options: .regularExpression) != nil
    }
  }

  /// `abc-defg-hij` from `https://meet.google.com/abc-defg-hij`, lowercased.
  static func meetCode(in link: URL) -> String? {
    guard link.host?.lowercased() == "meet.google.com",
      let first = link.path.split(separator: "/").first?.lowercased(),
      first.range(of: "^[a-z]{3}-[a-z]{4}-[a-z]{3}$", options: .regularExpression) != nil
    else { return nil }
    return first
  }

  /// Whole-word product name for a `conferencingIdentity` platform label.
  private static func productMarker(platform: String) -> String? {
    let word: String
    switch platform {
    case "Google Meet": word = "meet"
    case "Zoom": word = "zoom"
    case "Teams": word = "teams"
    case "Webex": word = "webex"
    default: return nil
    }
    return "(?<![a-z0-9])\(word)(?![a-z0-9])"
  }

  private static func normalized(_ value: String) -> String {
    value.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ")
  }
}
