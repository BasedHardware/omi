import XCTest

@testable import OmiSupport

final class OmiISO8601Tests: XCTestCase {
  /// The direct parser may only be faster: same acceptance and same instant as the formatters.
  private func assertMatchesFormatter(_ string: String, line: UInt = #line) {
    // Exact on purpose: one bit of difference makes a cached memory look older than the same server row.
    XCTAssertEqual(OmiISO8601.date(from: string), OmiISO8601.formatterDate(from: string), string, line: line)
  }

  func testMatchesTheFormatterAcrossYearsOffsetsAndFractions() {
    let suffixes = [
      "Z", "+00:00", "-08:00", "+05:45", ".1Z", ".159Z", ".159249Z", ".100007Z", ".734Z", ".999999+00:00",
      ".000001-03:30",
    ]
    var parsedDirectly = 0
    for step in 0..<1_500 {
      let day = Date(timeIntervalSince1970: Double(step) * 1_000_003 - 200_000_000)
      let base = String(ISO8601DateFormatter().string(from: day).dropLast())
      var string = base + suffixes[step % suffixes.count]
      assertMatchesFormatter(string)
      if string.withUTF8(OmiISO8601.parseWireInstant) != nil { parsedDirectly += 1 }
    }
    XCTAssertEqual(parsedDirectly, 1_500, "every wire shape must take the direct path")
  }

  func testOtherSpellingsKeepTheFormatterAnswer() {
    for string in [
      "", "2026", "2026-01-25", "not a date at all, longer", "2026-01-25T22:51:07", "2026-01-25 22:51:07Z",
      "2026-01-25T22:51:07+0000", "2026-01-25T22:51:07.Z", "2026-01-25T22:51:07.1234567890Z",
      "2024-02-29T00:00:00Z", "2025-02-29T00:00:00Z", "2026-13-01T00:00:00Z", "2026-04-31T00:00:00Z",
      "2026-01-25T24:00:00Z", "2026-01-25T23:59:60Z", "2026-01-25T22:51:07Z trailing", "2026-01-25T22:51:07+00:0",
      "2026-1-25T22:51:07.000Z", "२०२६-01-25T22:51:07Z",
    ] {
      assertMatchesFormatter(string)
    }
  }
}
