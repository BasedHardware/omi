import GRDB
import XCTest

@testable import Omi_Computer

/// The recap used to count every screenshot as ten seconds, whatever the capture rate was.
final class AppUsageSQLTests: XCTestCase {
  func testMinutesComeFromTheTimeBetweenScreenshots() throws {
    let queue = try DatabaseQueue()
    let start = Date(timeIntervalSince1970: 1_700_000_000)
    var rows: [(app: String, seconds: Double)] = []
    // Ten minutes of typing, captured every 3 seconds.
    for index in 0..<200 { rows.append(("Editor", Double(index * 3))) }
    // Ten minutes on a page that does not change, captured every 30 seconds.
    for index in 0..<20 { rows.append(("Reader", Double(600 + index * 30))) }
    // Back after an hour away: the gap itself is not time spent in Reader.
    rows += [("Editor", 4_800), ("Editor", 4_803)]
    let minutes = try queue.write { db -> [String: Double] in
      try db.execute(sql: "CREATE TABLE screenshots (id INTEGER PRIMARY KEY, timestamp DATETIME, appName TEXT)")
      for row in rows {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName) VALUES (?, ?)",
          arguments: [start.addingTimeInterval(row.seconds), row.app])
      }
      let usage = try Row.fetchAll(
        db, sql: DesktopChatTimestampFormat.appUsageSQL(from: "'2023-01-01'", to: "'2024-01-01'"))
      XCTAssertEqual(usage.map { $0["appName"] as String }.sorted(), ["Editor", "Reader"])
      return Dictionary(uniqueKeysWithValues: usage.map { ($0["appName"], $0["minutes"]) })
    }
    XCTAssertEqual(try XCTUnwrap(minutes["Editor"]), 10, accuracy: 0.2)
    XCTAssertEqual(try XCTUnwrap(minutes["Reader"]), 10.5, accuracy: 0.2)
  }

  /// Time in an excluded app is left out, and is not handed to the app that was in front before it.
  func testExcludedAppIsLeftOutWithoutMovingItsTimeToAnother() throws {
    let start = Date(timeIntervalSince1970: 1_700_000_000)
    let usage = try DatabaseQueue().write { db -> [Row] in
      try db.execute(sql: "CREATE TABLE screenshots (id INTEGER PRIMARY KEY, timestamp DATETIME, appName TEXT)")
      // Half a minute in Editor, half a minute in the excluded app, then Editor again.
      for (app, seconds) in [("Editor", 0.0), ("Private", 30), ("Editor", 60)] {
        try db.execute(
          sql: "INSERT INTO screenshots (timestamp, appName) VALUES (?, ?)",
          arguments: [start.addingTimeInterval(seconds), app])
      }
      return try Row.fetchAll(
        db,
        sql: DesktopChatTimestampFormat.appUsageSQL(
          from: "'2023-01-01'", to: "'2024-01-01'", excludedAppMarks: "?"),
        arguments: ["Private"])
    }
    XCTAssertEqual(usage.map { $0["appName"] as String }, ["Editor"])
    XCTAssertEqual(try XCTUnwrap(usage.first?["minutes"] as Double?), 0.5, accuracy: 0.05)
  }
}
