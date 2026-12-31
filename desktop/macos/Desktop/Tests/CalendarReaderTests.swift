import XCTest

@testable import Omi_Computer

final class CalendarReaderTests: XCTestCase {
  func testConnectionStatusIsConnectedHelper() {
    XCTAssertTrue(CalendarConnectionStatus.connected(verifiedAt: Date()).isConnected)
    XCTAssertFalse(CalendarConnectionStatus.needsSignIn(message: "x").isConnected)
    XCTAssertFalse(CalendarConnectionStatus.error(message: "x").isConnected)
  }

  func testFetchParameterNormalizationClampsProbeBoundaries() {
    XCTAssertEqual(
      CalendarFetchParameters.normalized(daysBack: -7, daysForward: -1, maxResults: 0),
      CalendarFetchParameters(daysBack: 0, daysForward: 0, maxResults: 1)
    )
    XCTAssertEqual(
      CalendarFetchParameters.normalized(daysBack: 9999, daysForward: 9999, maxResults: 9999),
      CalendarFetchParameters(daysBack: 3650, daysForward: 3650, maxResults: 2500)
    )
  }

  /// Google answers oldest first and stops at the limit.
  private func googleAnswer(_ window: CalendarFetchParameters, eventDays: [Int]) -> [CalendarEvent] {
    eventDays.sorted()
      .filter { $0 >= -window.daysBack && $0 <= window.daysForward }
      .prefix(window.maxResults)
      .map {
        CalendarEvent(
          id: "day\($0)", summary: "", startTime: String(format: "%05d", 10_000 + $0), endTime: "", attendees: [],
          location: "", description: "", isAllDay: false)
      }
  }

  private func orderedStarts(_ starts: [String], allDay: String, zone: String) throws -> [String] {
    let events = starts.map {
      CalendarEvent(
        id: $0, summary: "", startTime: $0, endTime: "", attendees: [],
        location: "", description: "", isAllDay: $0 == allDay)
    }
    let timeZone = try XCTUnwrap(TimeZone(identifier: zone))
    return CalendarReaderService.newestFirst(events, timeZone: timeZone).map(\.startTime)
  }

  func testAllDayStartsAtLocalMidnightInNewYork() throws {
    let evening = "2026-12-27T21:00:00-05:00"
    for day in ["2026-12-28", "2026-12-28T00:00:00Z"] {
      XCTAssertEqual(try orderedStarts([evening, day], allDay: day, zone: "America/New_York"), [day, evening])
    }
  }

  func testAllDayStartsAtLocalMidnightInTokyo() throws {
    let morning = "2026-12-28T08:00:00+09:00"
    for day in ["2026-12-28", "2026-12-28T00:00:00Z"] {
      XCTAssertEqual(try orderedStarts([day, morning], allDay: day, zone: "Asia/Tokyo"), [morning, day])
    }
  }

  func testRepeatedHourIsOrderedByInstant() throws {
    let firstHour = "2026-11-01T01:50:00-04:00"
    let secondHour = "2026-11-01T01:10:00-05:00"
    let allDay = "2026-11-01"
    XCTAssertEqual(
      try orderedStarts([firstHour, allDay, secondHour], allDay: allDay, zone: "America/New_York"),
      [secondHour, firstHour, allDay])
  }

  func testABusyCalendarKeepsItsNewestEvents() async throws {
    let days = Array(-365...30)
    let events = try await CalendarReaderService.newestEvents(
      in: CalendarFetchParameters(daysBack: 365, daysForward: 30, maxResults: 100), pageLimit: 40
    ) { self.googleAnswer($0, eventDays: days) }
    XCTAssertEqual(events.map(\.id), days.suffix(100).reversed().map { "day\($0)" })
  }

  func testACalendarWithinTheLimitIsReadOnce() async throws {
    var reads = 0
    let events = try await CalendarReaderService.newestEvents(
      in: CalendarFetchParameters(daysBack: 365, daysForward: 30, maxResults: 100), pageLimit: 500
    ) { window in
      reads += 1
      return self.googleAnswer(window, eventDays: [-300, -2, 5])
    }
    XCTAssertEqual(events.map(\.id), ["day5", "day-2", "day-300"])
    XCTAssertEqual(reads, 1)
  }
}
