// "Screen Sharing in Chat" for the tools that read screen history: which tables count as the
// screen, and what the model is told when the switch is off or the app in front is excluded.

import CoreGraphics
import Foundation
import GRDB

/// What "Screen Sharing in Chat" means for the tools that read screen history.
extension ChatToolExecutor {
  /// Tables that hold what was on the screen, or text written from it: captured frames and their
  /// recognized words, search vectors, app and window visits, activity summaries, focus sessions.
  /// Matched by prefix so full-text shadow tables are covered too. Saved memories and tasks are
  /// not listed: once saved they belong to the user's memories and tasks, not to screen history.
  private nonisolated static let screenTablePrefixes = [
    "screenshots", "ocr_", "local_embeddings", "observations", "focus_sessions",
    "proactive_extractions", "context_visits", "context_bucket", "bucket_",
  ]

  nonisolated static let screenHistoryDisabledMessage =
    "Screen Sharing in Chat is turned off, so chat and voice cannot read the screen or screen history. The user can turn on \"Screen Sharing in Chat\" in Settings → Floating Bar. Answer what you can without it and do not guess what was on the screen."

  nonisolated static func screenHistoryDisabledResult(toolName: String) -> String {
    executionPreconditionFailedMessage(
      toolName: toolName,
      reason: "screenshot_sharing_disabled",
      message: screenHistoryDisabledMessage)
  }

  /// What `capture_screen` answers while an excluded app is in front, or nil when it may look.
  static func captureRefusedForExcludedApp(context: ScreenContextTelemetryContext) -> String? {
    guard ScreenSharingGate.currentBlock() == .appExcluded else { return nil }
    ScreenContextToolTelemetry.trackToolResult(
      toolName: "capture_screen",
      context: context,
      ok: false,
      failureCode: .appExcluded,
      permissionTCCGranted: CGPreflightScreenCaptureAccess()
    )
    return executionPreconditionFailedMessage(
      toolName: "capture_screen",
      reason: ScreenContextFailureCode.appExcluded.rawValue,
      message:
        "The app in front is on the user's Excluded Apps list, so no picture was taken. Tell the user you do not look at that app because it is excluded in Settings → Rewind. Do not guess what is on the screen."
    )
  }

  /// True when the statement reads any screen table. SQLite reports the tables a compiled
  /// statement touches, so views, joins, CTEs, and quoted names cannot hide one.
  nonisolated static func readsScreenHistory(_ statement: Statement, in db: Database) throws -> Bool {
    let tables = try String.fetchAll(db, sql: "SELECT name FROM sqlite_master WHERE type = 'table'")
    return tables.contains { table in
      let name = table.lowercased()
      return screenTablePrefixes.contains { name.hasPrefix($0) }
        && statement.databaseRegion.isModified(byEventsOfKind: .insert(tableName: table))
    }
  }

  /// Statement arguments bound, or nil when it reads screen history the user keeps out of chat.
  nonisolated static func authorizedStatement(
    _ sql: String,
    parameters: [String],
    in db: Database,
    screenHistoryAllowed: Bool
  ) throws -> Statement? {
    let statement = try db.makeStatement(sql: sql)
    if !screenHistoryAllowed, try readsScreenHistory(statement, in: db) { return nil }
    try statement.setArguments(StatementArguments(parameters))
    return statement
  }
}
