import XCTest

@testable import Omi_Computer

@MainActor
final class SignedOutRecordingNoticeTests: XCTestCase {
  private var defaults = UserDefaults.standard
  private var suite = ""
  private var delivered = 0
  private var withdrawn = 0
  private var canShow = true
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
      defaults: defaults,
      deliver: { shown in
        guard self.canShow else { return }
        self.delivered += 1
        shown()
      }, withdraw: { self.withdrawn += 1 })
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

  func testANoticeThatCouldNotBeShownIsTriedAgainAndDoesNotUseUpTheDay() {
    let notice = makeNotice()
    canShow = false
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start)
    canShow = true
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(60))
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start.addingTimeInterval(120))
    XCTAssertEqual(delivered, 1)
  }

  func testSigningInAlsoWithdrawsANoticeThatStillWaits() {
    let notice = makeNotice()
    canShow = false
    notice.check(phase: .needsReauth, recordingIsOn: true, now: start)
    notice.check(phase: .authenticated, recordingIsOn: true, now: start.addingTimeInterval(60))
    notice.check(phase: .authenticated, recordingIsOn: true, now: start.addingTimeInterval(120))
    XCTAssertEqual(withdrawn, 1)
  }

  func testNothingRecordsBeforeSetupIsFinished() {
    let isOn = SignedOutRecordingNotice.recordingIsOn(setupFinished:mode:isRecording:)
    XCTAssertFalse(isOn(false, .always, false))
    XCTAssertTrue(isOn(true, .always, false))
    XCTAssertTrue(isOn(true, .off, true))
    XCTAssertFalse(isOn(true, .off, false))
  }

  func testWithdrawingRemovesTheCardWhetherItShowsOrWaits() throws {
    let manager = FloatingControlBarManager.shared
    let previousWindow = manager.window
    let saved = [DefaultsKey.authUserId, .automationOwnerOverride].map {
      ($0, UserDefaults.standard.object(forKey: $0))
    }
    let window = FloatingControlBarWindow(
      contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    defer {
      manager.resetOwnerProjection()
      manager.window = previousWindow
      window.close()
      // omi-test-quality: shared-defaults -- integration: the bar manager reads the owner from standard defaults
      for (key, value) in saved { UserDefaults.standard.set(value, forKey: key) }
    }
    // omi-test-quality: shared-defaults -- integration: the bar manager reads the owner from standard defaults
    UserDefaults.standard.removeObject(forKey: .automationOwnerOverride)
    // omi-test-quality: shared-defaults -- integration: the bar manager reads the owner from standard defaults
    UserDefaults.standard.set("owner-a", forKey: .authUserId)
    manager.window = window
    manager.resetOwnerProjection()
    let show = {
      manager.showNotification(
        ownerID: "owner-a", title: SignedOutRecordingNotice.title,
        message: SignedOutRecordingNotice.message, assistantId: SignedOutRecordingNotice.assistantID,
        sound: .none, kind: .general, action: .openSignIn,
        notificationID: SignedOutRecordingNotice.notificationID)
    }

    XCTAssertEqual(show(), .presented)
    manager.withdrawNotification(SignedOutRecordingNotice.notificationID)
    XCTAssertNil(window.state.currentNotification)

    window.state.showingAIConversation = true
    XCTAssertEqual(show(), .queued)
    manager.withdrawNotification(SignedOutRecordingNotice.notificationID)
    window.state.showingAIConversation = false
    manager.flushQueuedNotificationsIfPossible()
    XCTAssertNil(window.state.currentNotification)
  }

  func testOpeningTheNoticeLeadsToSignIn() {
    XCTAssertEqual(
      NotificationService.openAction(
        assistantId: SignedOutRecordingNotice.assistantID, title: SignedOutRecordingNotice.title),
      .openSignIn)
  }
}
