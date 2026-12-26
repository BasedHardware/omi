import XCTest

@testable import Omi_Computer

@MainActor
final class SignedOutRecordingNoticeTests: XCTestCase {
  private var defaults = UserDefaults.standard
  private var suite = ""
  private var delivered = 0
  private var withdrawn = 0
  private let start = Date(timeIntervalSince1970: 1_800_000_000)

  override func setUp() async throws {
    suite = "SignedOutRecordingNoticeTests-\(UUID().uuidString)"
    defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
  }

  override func tearDown() async throws {
    defaults.removePersistentDomain(forName: suite)
  }

  private func makeNotice() -> SignedOutRecordingNotice {
    SignedOutRecordingNotice(
      defaults: defaults, deliver: { self.delivered += 1 }, withdraw: { self.withdrawn += 1 })
  }

  func testEndedSessionNotifiesOnceAndThenOnceADay() {
    let notice = makeNotice()
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start)
    XCTAssertEqual(delivered, 1)
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(60))
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(86_399))
    XCTAssertEqual(delivered, 1)
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(86_400))
    XCTAssertEqual(delivered, 2)
  }

  func testRestartingTheAppDoesNotRepeatTheNotice() {
    makeNotice().check(phase: .needsReauth, recordingIsOn: true, now: start)
    let relaunched = makeNotice()
    relaunched.check(phase: .signedOut, recordingIsOn: true, now: start.addingTimeInterval(5))
    relaunched.check(phase: .restoring, recordingIsOn: true, now: start.addingTimeInterval(6))
    relaunched.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(60))
    XCTAssertEqual(delivered, 1)
    XCTAssertEqual(withdrawn, 0)
  }

  func testOnlyAnEndedSessionWithRecordingOnNotifies() {
    let notice = makeNotice()
    for phase in [AuthSessionPhase.signedOut, .restoring, .recoveryRequired, .authenticated] {
      notice.check(phase: phase, recordingIsOn: true, now: start)
    }
    notice.check(phase: .needsReauth, recordingIsOn: false, now: start)
    XCTAssertEqual(delivered, 0)
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(60))
    XCTAssertEqual(delivered, 1)
  }

  func testSigningInWithdrawsTheNoticeAndTheNextEndNotifiesAgain() {
    let notice = makeNotice()
    notice.check(phase: .authenticated, recordingIsOn: true, now: start)
    XCTAssertEqual(withdrawn, 0)
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start)
    notice.check(phase: .authenticated, recordingIsOn: true, now: start.addingTimeInterval(120))
    notice.check(phase: .authenticated, recordingIsOn: true, now: start.addingTimeInterval(180))
    XCTAssertEqual(withdrawn, 1)
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(240))
    XCTAssertEqual(delivered, 2)
  }

  func testOpeningTheNoticeLeadsToSignIn() {
    XCTAssertEqual(
      NotificationService.openAction(
        assistantId: SignedOutRecordingNotice.assistantID, title: SignedOutRecordingNotice.title),
      .openSignIn)
  }
}
