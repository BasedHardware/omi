/// What Settings says about the screen. Kept in one place so a test can hold each sentence against
/// what the app does.
enum ScreenPrivacyText {
  /// Under "Screen Sharing in Chat".
  static let screenSharing =
    "Let chat, voice and dictation use your screen. Omi sends a picture when you ask about it, and can also send app names and text from the screen."

  /// Under "Meeting Screenshots". The number is `MeetingFrameJudge.maxCandidatesPerRequest`.
  static let meetingScreenshots =
    "Sends up to 8 screenshots from each meeting to Omi and its AI providers to pick the best for your note. Anyone you share the note with can see them."

  /// Under "Excluded Apps". Chat, voice and dictation check the app in front, not every window.
  static let excludedApps =
    "Omi takes no pictures while one of these apps is in front. If you ask about another app, a picture of the whole screen can still show them."

  /// First line of "Privacy Guarantees".
  static let analytics =
    "Usage analytics are linked to your account, including your name and email"

  /// Second line of "Privacy Guarantees". Tasks and memories have no switch in Settings, so it offers none.
  static let assistants =
    "AI providers process your data to run Omi. On paid plans Omi finds tasks, memories and suggestions on your screen by itself. This is on by default and sends screen text and pictures."
}
