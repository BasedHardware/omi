import XCTest

@testable import Omi_Computer

final class ConnectionStatusTests: XCTestCase {
  func testOnlyAServerThatAnswersReadsAsConnected() {
    XCTAssertNil(McpServerProbe.Status.checking.connection)
    XCTAssertEqual(McpServerProbe.Status.running(toolCount: 2).connection, .connected)
    XCTAssertEqual(McpServerProbe.Status.configured.connection, .connected)
    XCTAssertEqual(McpServerProbe.Status.needsAuth.connection, .needsAttention(action: "Sign In"))
    XCTAssertEqual(McpServerProbe.Status.unreachable("No reply").connection, .needsAttention(action: "Manage"))
  }

  func testAnExportOnTheOldAddressNeedsAttention() {
    func status(hasConnection: Bool, needsUpdate: Bool) -> ConnectionStatus {
      MemoryExportStatus(
        exportedCount: 0,
        lastExportedAt: nil,
        detailText: nil,
        isConfigured: hasConnection,
        hasConnection: hasConnection,
        needsUpdate: needsUpdate
      ).connection
    }
    XCTAssertEqual(status(hasConnection: true, needsUpdate: false), .connected)
    XCTAssertEqual(status(hasConnection: false, needsUpdate: false), .notConnected)
    XCTAssertEqual(status(hasConnection: false, needsUpdate: true), .needsAttention(action: "Update"))
    // One row can stand for two clients; the one that stopped working wins.
    XCTAssertEqual(status(hasConnection: true, needsUpdate: true), .needsAttention(action: "Update"))
  }

  func testADeadCalendarSignInDecodesApartFromOneThatWasNeverMade() throws {
    let body = #"{"connected":false,"onboarding_completed":false,"needs_reconnect":true,"state":"needs_reconnect"}"#
    let signIn = try JSONDecoder().decode(GoogleCalendarSignIn.self, from: Data(body.utf8))
    XCTAssertFalse(signIn.connected)
    XCTAssertTrue(signIn.needsReconnect)
  }
}
