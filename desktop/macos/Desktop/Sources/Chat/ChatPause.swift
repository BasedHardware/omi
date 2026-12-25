import Foundation

/// What a customer on the top plan is told at the chat limit: chat is paused and when it returns.
struct ChatPause: Equatable, Sendable {
  let title: String
  let body: String
  let resetLine: String

  var detail: String { "\(body) \(resetLine)" }
  var message: String { "\(title). \(detail)" }
}

extension APIClient.ChatUsageQuota {
  /// A refusal still in force. Past its reset, a saved one says nothing about the next question.
  func refuses(now: Date = Date()) -> Bool {
    !allowed && isOveragePlan != true && (resetAt.map { Double($0) > now.timeIntervalSince1970 } ?? true)
  }

  /// The text to show at the limit when there is no higher plan to offer, or nil when there is one.
  /// The caller decides whether the limit is reached.
  func topPlanPause(now: Date = Date()) -> ChatPause? {
    guard planType == omiProPlanId, chatAtCap?.upgradeLabel == nil else { return nil }
    if let chatAtCap {
      return ChatPause(title: chatAtCap.title, body: chatAtCap.body, resetLine: chatAtCap.resetLine)
    }
    return ChatPause(
      title: "Chat is paused",
      body: "You've used all the questions included in your plan this month.",
      resetLine: "\(ChatQuotaBanner.resetText(resetAt, now: now)).")
  }
}
