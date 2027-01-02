// "Screen Sharing in Chat" for the tools that read screen history: which tables count as the
// screen, and what the model is told when the switch is off or an app is excluded.

import CoreGraphics
import Foundation
import GRDB

/// What "Screen Sharing in Chat" means for the tools that read screen history.
extension ChatToolExecutor {
  /// Tables that hold what was on the screen, or text written from it: captured frames and their
  /// recognized words, search vectors, app and window visits, activity summaries, focus sessions.
  /// Matched by prefix so full-text shadow tables are covered too. Saved memories and tasks are
  /// not listed: once saved they belong to the user's memories and tasks, not to screen history.
  /// Staged tasks are listed: Omi found them on the screen and nobody has accepted them yet.
  private nonisolated static let screenTablePrefixes = [
    "screenshots", "ocr_", "local_embeddings", "observations", "focus_sessions",
    "proactive_extractions", "context_visits", "context_bucket", "bucket_", "staged_tasks",
  ]

  nonisolated static let screenHistoryDisabledMessage =
    "Screen Sharing in Chat is turned off, so chat and voice cannot read the screen or screen history. The user can turn on \"Screen Sharing in Chat\" in Settings → Floating Bar. Answer what you can without it and do not guess what was on the screen."

  nonisolated static func screenHistoryDisabledResult(toolName: String) -> String {
    executionPreconditionFailedMessage(
      toolName: toolName,
      reason: "screenshot_sharing_disabled",
      message: screenHistoryDisabledMessage)
  }

  /// Why a stored picture may not be handed over, or nil. Excluded Apps also covers pictures taken
  /// before the app was put on the list.
  nonisolated static func storedScreenshotRefusal(_ screenshot: Screenshot) -> String? {
    guard ScreenSharingGate.isAppExcluded(screenshot.appName) else { return nil }
    return "app_excluded: that picture shows an app on the user's Excluded Apps list, so it is not shared"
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

  private nonisolated static func screenTables(in db: Database) throws -> [String] {
    try String.fetchAll(db, sql: "SELECT name FROM sqlite_master WHERE type = 'table'").filter { table in
      screenTablePrefixes.contains { table.lowercased().hasPrefix($0) }
    }
  }

  /// The screen tables a statement reads. SQLite reports the tables a compiled statement touches,
  /// so views, joins, CTEs, and quoted names cannot hide one.
  nonisolated static func screenTables(readBy statement: Statement, in db: Database) throws -> [String] {
    try screenTables(in: db).filter {
      statement.databaseRegion.isModified(byEventsOfKind: .insert(tableName: $0))
    }
  }

  /// Names no filter is needed for: Omi leaves itself out of its own pictures.
  private nonisolated static let omiAppNames: Set<String> = ["Omi", "Omi Beta", "Omi Dev", "Omi Computer"]

  /// True when these screen tables still hold rows from an excluded app. A free-form statement
  /// cannot be filtered reliably, so it is refused while there is something to leave out. Full-text
  /// tables and search vectors carry no app name; for those every screen table counts.
  private nonisolated static func holdExcludedAppRows(_ readTables: [String], in db: Database) throws -> Bool {
    let names = ScreenSharingGate.excludedApps.subtracting(omiAppNames)
    guard !names.isEmpty else { return false }
    func appColumn(_ table: String) throws -> String? {
      try db.columns(in: table).map(\.name).first { ["appName", "sourceApp", "appOrSite"].contains($0) }
    }
    let everyTableNamesItsApp = try readTables.allSatisfy { try appColumn($0) != nil }
    for table in everyTableNamesItsApp ? readTables : try screenTables(in: db) {
      guard let app = try appColumn(table) else { continue }
      let marks = databaseQuestionMarks(count: names.count)
      let sql = "SELECT EXISTS (SELECT 1 FROM \(table.quotedDatabaseIdentifier) WHERE \(app) IN (\(marks)))"
      if try Bool.fetchOne(db, sql: sql, arguments: StatementArguments(names)) == true { return true }
    }
    return false
  }

  enum StatementAuthorization {
    case allowed(Statement)
    /// What the model is told instead of a result.
    case refused(String)
  }

  /// The statement with its arguments bound, or why it may not read screen history.
  nonisolated static func authorizedStatement(
    _ sql: String,
    parameters: [String],
    in db: Database,
    screenHistoryAllowed: Bool
  ) throws -> StatementAuthorization {
    let statement = try db.makeStatement(sql: sql)
    let screenTables = try screenTables(readBy: statement, in: db)
    if !screenTables.isEmpty {
      if !screenHistoryAllowed { return .refused(screenHistoryDisabledResult(toolName: "execute_sql")) }
      if try holdExcludedAppRows(screenTables, in: db) {
        return .refused(
          executionPreconditionFailedMessage(
            toolName: "execute_sql",
            reason: "app_excluded",
            message:
              "Screen history still holds rows from an app on the user's Excluded Apps list, so SQL cannot read the screen tables. Use search_screen_history, get_work_context or get_daily_recap, which leave those apps out."
          ))
      }
    }
    try statement.setArguments(StatementArguments(parameters))
    return .allowed(statement)
  }
}
