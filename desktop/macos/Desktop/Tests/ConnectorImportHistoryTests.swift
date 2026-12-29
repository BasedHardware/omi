import XCTest

@testable import Omi_Computer

final class ConnectorImportHistoryTests: XCTestCase {
  func testAnEarlierTaskIsRecognisedDespiteCaseAndPunctuation() {
    let history = ConnectorImportHistory(tasks: ["Send Priya the draft.", "Buy 2 tickets"])

    XCTAssertTrue(history.hasTask("send Priya the draft"))
    XCTAssertFalse(history.hasTask("Send Sam the draft"))
    XCTAssertFalse(history.hasTask("Buy 3 tickets"))
    XCTAssertEqual(
      history.knownFacts,
      ["Task already suggested: Send Priya the draft.", "Task already suggested: Buy 2 tickets"])
  }
}
