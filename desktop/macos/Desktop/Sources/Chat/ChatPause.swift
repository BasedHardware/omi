// Owns the chat-limit text for customers on the top plan, who have nothing to upgrade to: chat is
// paused, and when it returns. The refused send, transcript row, popup, banner and Settings use it.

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
  func topPlanPause(timeZone: TimeZone = .current) -> ChatPause? {
    guard planType == omiProPlanId, chatAtCap?.upgradeLabel == nil else { return nil }
    if let chatAtCap {
      return ChatPause(title: chatAtCap.title, body: chatAtCap.body, resetLine: chatAtCap.resetLine)
    }
    return ChatPause(
      title: "Chat is paused",
      body: "You've used all the questions included in your plan this month.",
      resetLine: "Chat is back \(returnDay(in: timeZone)).")
  }

  /// The reader's own date, because the text stays in the transcript. The month ends at midnight UTC.
  private func returnDay(in timeZone: TimeZone) -> String {
    guard let resetAt else { return "next month" }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = timeZone
    formatter.dateFormat = "MMMM d"
    return "on \(formatter.string(from: Date(timeIntervalSince1970: TimeInterval(resetAt))))"
  }
}
