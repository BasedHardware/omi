import XCTest

@testable import Omi_Computer

final class PointerPollCadenceTests: XCTestCase {
  func testPollStaysFastWhileThePointerMovesAndSlowsOnceItRests() {
    var cadence = PointerPollCadence()
    for step in 0..<200 {
      XCTAssertEqual(cadence.interval(at: NSPoint(x: step, y: 0)), PointerPollCadence.moving)
    }
    let rested = NSPoint(x: 199, y: 0)
    for _ in 1..<PointerPollCadence.samplesBeforeRest {
      XCTAssertEqual(cadence.interval(at: rested), PointerPollCadence.moving)
    }
    for _ in 0..<100 { XCTAssertEqual(cadence.interval(at: rested), PointerPollCadence.resting) }

    XCTAssertEqual(
      cadence.interval(at: NSPoint(x: 199, y: 1)), PointerPollCadence.moving,
      "one move is enough to go back to the fast rate")
  }
}
