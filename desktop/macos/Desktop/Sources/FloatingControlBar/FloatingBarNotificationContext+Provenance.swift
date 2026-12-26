import Foundation

extension FloatingBarNotificationContext {
  /// What the model is told about where a card came from. The app, window, and activity were read
  /// off the screen, and the reasoning describes it, so all of that is left out while "Screen
  /// Sharing in Chat" is off. The card's own text stays: the user has already seen it.
  func provenanceLines(
    sharingEnabled: Bool = ChatToolExecutor.isChatScreenshotSharingEnabled
  ) -> [String] {
    let fromTheScreen = [
      ("source_app", sourceApp),
      ("window_title", windowTitle),
      ("context_summary", contextSummary),
      ("current_activity", currentActivity),
      ("reasoning", reasoning),
    ]
    let fields =
      [("notification_title", sourceTitle), ("assistant_id", assistantId)]
      + (sharingEnabled ? fromTheScreen : [])
      + [("detail", detail), ("provenance_ref", provenanceRef)]
    return [
      "If the user asks why they received the notification or what it was based on, start from this exact notification provenance instead of guessing:"
    ]
      + fields.compactMap { name, value in
        value.flatMap { $0.isEmpty ? nil : "\(name): \($0)" }
      }
  }
}
