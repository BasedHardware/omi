import XCTest

@testable import Omi_Computer

final class UploadQueueStateTests: XCTestCase {
  private typealias Service = TranscriptionRetryService
  private let now = Date(timeIntervalSince1970: 1_800_000_000)

  private func state(
    signedIn: Bool = true, gateOpen: Bool = true, online: Bool = true, timerRunning: Bool = true,
    databaseFailures: Int = 0, passAge: TimeInterval? = nil
  ) -> Service.UploadQueueState {
    Service.uploadQueueState(
      signedIn: signedIn, gateOpen: gateOpen, online: online, timerRunning: timerRunning,
      databaseFailures: databaseFailures, passStartedAt: passAge.map { now.addingTimeInterval(-$0) }, now: now)
  }

  func testEachBlockReportsItsOwnState() {
    XCTAssertEqual(state(), .running)
    XCTAssertEqual(state(passAge: 60), .running)
    XCTAssertEqual(state(signedIn: false), .signedOut)
    XCTAssertEqual(state(gateOpen: false), .accountGateClosed)
    XCTAssertEqual(state(online: false), .offline)
    XCTAssertEqual(state(timerRunning: false), .timerStopped)
    XCTAssertEqual(state(timerRunning: false, databaseFailures: 3), .databaseFailing)
    XCTAssertEqual(state(passAge: Service.stuckPassSeconds), .passStuck)
  }

  func testWaitingUploadsAreReportedAsRanges() {
    XCTAssertEqual(
      [nil, 0, 1, 9, 10, 99, 100, 5_000].map(Service.waitingUploadsBucket),
      ["unknown", "0", "1_9", "1_9", "10_99", "10_99", "100_plus", "100_plus"])
  }
}
