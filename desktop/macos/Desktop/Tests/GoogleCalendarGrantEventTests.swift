import XCTest

@testable import Omi_Computer

/// The grant path replaces a browser-cookie read that produced `CalendarEvent`
/// directly, so the wire shape has to decode into the same value — a silent
/// field drop here would quietly degrade every memory built from an event.
final class GoogleCalendarGrantEventTests: XCTestCase {
  private func decode(_ json: String) throws -> [GoogleCalendarGrantEvent] {
    try JSONDecoder().decode([GoogleCalendarGrantEvent].self, from: Data(json.utf8))
  }

  func testDecodesBackendEventIntoCalendarEvent() throws {
    let events = try decode(
      """
      [{
        "event_id": "evt-1",
        "title": "Design review",
        "attendees": ["Dana", "Ren"],
        "attendee_emails": ["dana@example.com"],
        "start_time": "2026-08-26T15:00:00Z",
        "end_time": "2026-08-26T16:00:00Z",
        "html_link": "https://calendar.google.com/event?eid=1",
        "location": "Room 4",
        "description": "Walk through the new connector flow.",
        "all_day": false
      }]
      """
    )

    let event = try XCTUnwrap(events.first).asCalendarEvent
    XCTAssertEqual(event.id, "evt-1")
    XCTAssertEqual(event.summary, "Design review")
    XCTAssertEqual(event.attendees, ["Dana", "Ren"])
    XCTAssertEqual(event.startTime, "2026-08-26T15:00:00Z")
    XCTAssertEqual(event.endTime, "2026-08-26T16:00:00Z")
    XCTAssertEqual(event.location, "Room 4")
    XCTAssertEqual(event.description, "Walk through the new connector flow.")
    XCTAssertFalse(event.isAllDay)
  }

  private func chicagoCalendar() throws -> Calendar {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try XCTUnwrap(TimeZone(identifier: "America/Chicago"))
    return calendar
  }

  /// 8 PM in Chicago is already the next day in UTC.
  private func eveningEvent(localField: String = "") throws -> CalendarEvent {
    let events = try decode(
      """
      [{
        "event_id": "evt-3", "title": "Dinner with Dana", "attendees": [],
        "start_time": "2026-08-27T01:00:00Z", "end_time": "2026-08-27T02:00:00Z",
        \(localField)
        "location": "", "description": "", "all_day": false
      }]
      """)
    return try XCTUnwrap(events.first).asCalendarEvent
  }

  func testEveningEventIsTodayAndReadsInLocalTime() throws {
    let event = try eveningEvent()
    let chicago = try chicagoCalendar()
    let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-08-26T17:00:00Z"))
    let locale = Locale(identifier: "en_GB")

    XCTAssertEqual(
      OnboardingOpenerComposer.remainingMeetingsToday(
        in: [event], now: now, calendar: chicago, locale: locale),
      [OnboardingMeetingBrief(title: "Dinner with Dana", time: "20:00")])
    XCTAssertEqual(event.startLabel(now: now, calendar: chicago, locale: locale), "20:00")
    XCTAssertTrue(
      OnboardingOpenerComposer.remainingMeetingsToday(
        in: [event], now: now.addingTimeInterval(86_400), calendar: chicago, locale: locale
      ).isEmpty,
      "the event is not on the day its UTC date names")
  }

  func testLocalStartIsOptionalAndNeverReplacesTheImportedText() throws {
    XCTAssertNil(try eveningEvent().localStartTime)
    let event = try eveningEvent(localField: #""start_time_local": "2026-08-26T20:00:00-05:00","#)
    XCTAssertEqual(event.localStartTime, "2026-08-26T20:00:00-05:00")
    XCTAssertEqual(event.startTime, "2026-08-27T01:00:00Z")
  }

  func testDecodesAllDayEvent() throws {
    let events = try decode(
      """
      [{
        "event_id": "evt-2",
        "title": "Offsite",
        "attendees": [],
        "attendee_emails": [],
        "start_time": "2026-08-26T00:00:00Z",
        "end_time": "2026-08-26T23:59:59Z",
        "location": "",
        "description": "",
        "all_day": true
      }]
      """
    )

    let event = try XCTUnwrap(events.first).asCalendarEvent
    XCTAssertTrue(event.isAllDay)
    XCTAssertEqual(event.attendees, [])
    XCTAssertEqual(event.location, "")

    let chicago = try chicagoCalendar()
    let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-08-26T17:00:00Z"))
    XCTAssertEqual(
      event.startLabel(now: now, calendar: chicago, locale: Locale(identifier: "en_GB")), "Today",
      "midnight UTC is not the evening before")
    XCTAssertTrue(
      OnboardingOpenerComposer.remainingMeetingsToday(in: [event], now: now, calendar: chicago).isEmpty)
  }
}
