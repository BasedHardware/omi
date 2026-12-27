import XCTest

@testable import Omi_Computer

final class TranscriptTimestampTests: XCTestCase {
  func testOffsetsBeforeRecordingStartDisplayAsZero() {
    func segment(_ start: Double, _ end: Double) -> TranscriptSegment {
      TranscriptSegment(
        id: "line", text: "Ready?", speaker: "SPEAKER_00", isUser: false, personId: nil,
        start: start, end: end)
    }

    XCTAssertEqual(segment(-5, 3).timestampString, "00:00:00 - 00:00:03")
    XCTAssertEqual(segment(-5, -2).timestampString, "00:00:00 - 00:00:00")
    XCTAssertEqual(segment(65.9, 3665).timestampString, "00:01:05 - 01:01:05")
    XCTAssertEqual(OmiDateFormat.offset(-5), "0:00")
  }
}
