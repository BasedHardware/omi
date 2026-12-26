import Foundation

/// What of the screen rides along with a typed question without being asked for. All of it obeys
/// "Screen Sharing in Chat".
enum ChatTurnScreenPolicy {
  /// The block and picture kept with a notification card, for a question that follows it.
  static func notificationMaterial(
    of card: ChatMessage?,
    sharingEnabled: Bool = ChatToolExecutor.isChatScreenshotSharingEnabled
  ) -> (context: String?, picture: Data?) {
    guard sharingEnabled, let card, let context = card.notificationContext else { return (nil, nil) }
    return (context, card.notificationScreenshot)
  }

  /// With the switch off nothing about the screen goes along with an ordinary question. A question
  /// about the screen still gets its reason, so the answer can say that sharing is off.
  static func mayAttachScreen(
    explicitRequest: Bool,
    sharingEnabled: Bool = ChatToolExecutor.isChatScreenshotSharingEnabled
  ) -> Bool {
    explicitRequest || sharingEnabled
  }
}
