import CoreAudio
import XCTest

@testable import Omi_Computer

/// SCA-8953: on macOS `isTranscribing` stayed true while no audio was produced. A
/// microphone that reconfiguration gave up on stopped silently, and a system-audio tap that
/// died on a route change or sleep was never rebuilt because it still reported `capturing`.

/// A microphone whose driver has already conceded the device (`capturing == false`).
private final class DeadMicrophone: AudioCaptureService, @unchecked Sendable {
  override var capturing: Bool { false }
  override var activeDeviceID: AudioDeviceID { 11 }
  override func stopCapture() {}
}

/// A replacement microphone whose HAL start fails, the way `AudioDeviceStart` does when the
/// device is still gone.
private final class FailingStartMicrophone: AudioCaptureService, @unchecked Sendable {
  private let lock = NSLock()
  private var attempts = 0
  var startAttempts: Int { lock.withLock { attempts } }
  override var capturing: Bool { false }
  override var activeDeviceID: AudioDeviceID { 12 }
  override func stopCapture() {}
  override func startCapture(
    onAudioChunk: @escaping AudioChunkHandler, onAudioLevel: AudioLevelHandler? = nil
  ) async throws {
    lock.withLock { attempts += 1 }
    throw AudioCaptureError.engineStartFailed(
      NSError(domain: NSOSStatusErrorDomain, code: Int(kAudioHardwareNotRunningError)))
  }
}

@available(macOS 14.4, *)
private final class StallingSystemAudio: SystemAudioCaptureService, @unchecked Sendable {
  private let lock = NSLock()
  private var stopped = false
  let live: Bool
  init(live: Bool) { self.live = live }
  override var capturing: Bool { !lock.withLock { stopped } }
  override var hasRecentAudioFrames: Bool { capturing && live }
  override func stopCapture() { lock.withLock { stopped = true } }
}

private final class DeathCounter: @unchecked Sendable {
  private let lock = NSLock()
  private var count = 0
  var value: Int { lock.withLock { count } }
  func increment() { lock.withLock { count += 1 } }
}

final class CaptureLivenessGiveUpTests: XCTestCase {
  func testGiveUpInvokesDiedCallbackExactlyOnce() async {
    let service = AudioCaptureService()
    let deaths = DeathCounter()
    service.onCaptureDied = { deaths.increment() }
    service.enterReconfigurationForTesting()

    service.concedeUnrecoverableCapture()
    service.concedeUnrecoverableCapture()
    await drainMainQueue()

    XCTAssertEqual(deaths.value, 1)
    XCTAssertFalse(service.capturing)
  }

  func testGiveUpAfterOwnerStoppedCaptureIsNotADeath() async {
    let service = AudioCaptureService()
    let deaths = DeathCounter()
    service.onCaptureDied = { deaths.increment() }
    service.enterReconfigurationForTesting()

    service.stopCapture()
    service.concedeUnrecoverableCapture()
    await service.waitForPhysicalStop()
    await drainMainQueue()

    XCTAssertEqual(deaths.value, 0)
  }

  /// The callback is delivered with `DispatchQueue.main.async`; a later main-queue block
  /// runs after it.
  private func drainMainQueue() async {
    await withCheckedContinuation { continuation in
      DispatchQueue.main.async { continuation.resume() }
    }
  }
}

final class CaptureStreamStallTests: XCTestCase {
  private final class Clock: @unchecked Sendable {
    var value: TimeInterval = 100
  }

  func testArmedStreamWithNoFramesStallsAfterTheWindow() {
    let clock = Clock()
    let activity = CaptureStreamActivity(now: { clock.value })
    XCTAssertFalse(activity.isStalled, "a stopped driver owes nothing")
    activity.arm()
    clock.value += CaptureStreamActivity.freshnessWindow
    XCTAssertFalse(activity.isStalled, "the first frame gets the whole window")
    clock.value += 0.5
    XCTAssertTrue(activity.isStalled)
  }

  func testFramesKeepAStreamLiveAndTheirAbsenceStallsIt() {
    let clock = Clock()
    let activity = CaptureStreamActivity(now: { clock.value })
    activity.arm()
    clock.value += 4
    activity.notePCM(byteCount: 320)
    clock.value += 4
    XCTAssertFalse(activity.isStalled, "silence is PCM; a tap delivering it is live")
    clock.value += 2
    XCTAssertTrue(activity.isStalled)
    activity.reset()
    XCTAssertFalse(activity.isStalled, "a stopped driver is never stalled")
  }
}

@MainActor
final class CaptureLivenessRecoveryTests: XCTestCase {
  private func makeTranscribingState() -> AppState {
    let previousMode = AssistantSettings.shared.audioRecordingMode
    AssistantSettings.shared.audioRecordingMode = .always
    let state = AppState()
    state.servicesCoordinator.removeLifecycleObservers()
    state.notificationHealthTimer?.invalidate()
    state.isTranscribing = true
    // The capture gate starts its own detector otherwise. That one asks for another pass as soon as it has
    // looked at the calls on this Mac, so the replacement microphone would sometimes be started twice.
    state.meetingDetector = MeetingDetector(mode: .always, onChange: { _ in })
    state.meetingDetectorMode = .always
    addTeardownBlock { @MainActor in
      state.meetingDetector?.stop()
      state.meetingDetector = nil
      state.stopDictationMicSuppressionMonitor()
      AssistantSettings.shared.audioRecordingMode = previousMode
    }
    return state
  }

  /// Falsifier: after a mic give-up `isTranscribing` stays true with no restart attempt.
  /// The rebuilt microphone goes through the real capture gate; its HAL start fails, so the
  /// session must end rather than claim to record.
  func testDeadMicrophoneWithFailingReplacementEndsTheSession() async {
    let state = makeTranscribingState()
    let dead = DeadMicrophone()
    let replacement = FailingStartMicrophone()
    state.audioCaptureService = dead
    let effects = CoreAudioCaptureRecoveryEffects(
      makeMicrophone: { _ in replacement },
      armCapture: { await $0.reconcileCapture() })

    await state.handleMicrophoneCaptureDied(from: dead, effects: effects)

    XCTAssertEqual(replacement.startAttempts, 1, "the death must lead to a restart attempt")
    XCTAssertFalse(state.isTranscribing, "a microphone that cannot reopen ends the session")
  }

  /// A microphone that cannot reopen must not end a meeting whose system audio is still
  /// being captured: the session keeps recording the other party.
  func testDeadMicrophoneWithLiveSystemAudioKeepsTheSession() async throws {
    guard #available(macOS 14.4, *) else { throw XCTSkip("Core Audio taps require macOS 14.4") }
    let state = makeTranscribingState()
    let dead = DeadMicrophone()
    let replacement = FailingStartMicrophone()
    let tap = StallingSystemAudio(live: true)
    state.audioCaptureService = dead
    state.systemAudioCaptureService = tap
    let effects = CoreAudioCaptureRecoveryEffects(
      makeMicrophone: { _ in replacement },
      armCapture: { await $0.reconcileCapture() })

    await state.handleMicrophoneCaptureDied(from: dead, effects: effects)

    XCTAssertEqual(replacement.startAttempts, 1)
    XCTAssertTrue(state.isTranscribing, "a live tap keeps the session recording")
    XCTAssertTrue(state.isMicrophoneSignalMissing)
    XCTAssertTrue(tap.capturing, "the tap is an independent owner and survives the mic")
  }

  func testDeadMicrophoneIsReplacedAndRestartsAreBounded() async throws {
    let state = makeTranscribingState()
    var armed = 0
    let effects = CoreAudioCaptureRecoveryEffects(
      makeMicrophone: { _ in DeadMicrophone() },
      armCapture: { _ in armed += 1 })
    state.audioCaptureService = DeadMicrophone()

    for attempt in 1...CaptureRestartBudget.maximumRestarts {
      let previous = try XCTUnwrap(state.audioCaptureService)
      let restarted = await state.handleMicrophoneCaptureDied(from: previous, effects: effects)
      XCTAssertTrue(restarted)
      XCTAssertTrue(state.audioCaptureService !== previous, "restart \(attempt) replaces the driver")
      XCTAssertEqual(armed, attempt)
    }

    let exhausted = try XCTUnwrap(state.audioCaptureService)
    let restarted = await state.handleMicrophoneCaptureDied(from: exhausted, effects: effects)
    XCTAssertFalse(restarted)
    XCTAssertEqual(armed, CaptureRestartBudget.maximumRestarts)
    XCTAssertFalse(state.isTranscribing, "an exhausted budget stops instead of recording nothing")
  }

  func testLateDeathOfAReplacedMicrophoneIsIgnored() async {
    let state = makeTranscribingState()
    let stale = DeadMicrophone()
    let current = DeadMicrophone()
    state.audioCaptureService = current
    let effects = CoreAudioCaptureRecoveryEffects(
      makeMicrophone: { _ in
        XCTFail("a stale driver's death must not rebuild the current one")
        return DeadMicrophone()
      },
      armCapture: { _ in })

    let restarted = await state.handleMicrophoneCaptureDied(from: stale, effects: effects)

    XCTAssertFalse(restarted)
    XCTAssertTrue(state.audioCaptureService === current)
    XCTAssertEqual(state.microphoneCaptureDeathBudget.count, 0)
  }

  func testStaleSystemTapIsRebuiltOnce() async throws {
    guard #available(macOS 14.4, *) else { throw XCTSkip("Core Audio taps require macOS 14.4") }
    let state = makeTranscribingState()
    let tap = StallingSystemAudio(live: false)
    state.systemAudioCaptureService = tap
    var reconciles = 0
    let effects = SystemAudioTapRecoveryEffects(reconcile: { _ in reconciles += 1 })

    let rebuilt = await state.handleSystemAudioTapStalled(from: tap, effects: effects)
    let repeated = await state.handleSystemAudioTapStalled(from: tap, effects: effects)

    XCTAssertTrue(rebuilt)
    XCTAssertFalse(repeated, "the same stale tap is rebuilt once")
    XCTAssertEqual(reconciles, 1)
    XCTAssertFalse(tap.capturing, "the stale tap is torn down")
    XCTAssertNil(state.systemAudioCaptureService, "the gate creates a fresh tap")
    XCTAssertTrue(state.isTranscribing, "a dead tap never stops the microphone session")
  }

  func testLiveSystemTapIsNotRebuilt() async throws {
    guard #available(macOS 14.4, *) else { throw XCTSkip("Core Audio taps require macOS 14.4") }
    let state = makeTranscribingState()
    let tap = StallingSystemAudio(live: true)
    state.systemAudioCaptureService = tap
    var reconciles = 0
    let effects = SystemAudioTapRecoveryEffects(reconcile: { _ in reconciles += 1 })

    let rebuilt = await state.handleSystemAudioTapStalled(from: tap, effects: effects)

    XCTAssertFalse(rebuilt)
    XCTAssertEqual(reconciles, 0)
    XCTAssertTrue(tap.capturing)
    XCTAssertTrue((state.systemAudioCaptureService as? StallingSystemAudio) === tap)
  }

  func testStalledTapRebuildsAreBounded() async throws {
    guard #available(macOS 14.4, *) else { throw XCTSkip("Core Audio taps require macOS 14.4") }
    let state = makeTranscribingState()
    var reconciles = 0
    let effects = SystemAudioTapRecoveryEffects(reconcile: { _ in reconciles += 1 })

    for _ in 0...CaptureRestartBudget.maximumRestarts {
      let tap = StallingSystemAudio(live: false)
      state.systemAudioCaptureService = tap
      await state.handleSystemAudioTapStalled(from: tap, effects: effects)
    }

    XCTAssertEqual(reconciles, CaptureRestartBudget.maximumRestarts)
    XCTAssertTrue(
      (state.systemAudioCaptureService as? StallingSystemAudio)?.capturing == true,
      "past the budget the tap is left alone and the microphone keeps recording")
    XCTAssertTrue(state.isTranscribing)
  }
}

final class CaptureRestartBudgetTests: XCTestCase {
  func testAdmitsUpToTheMaximumInsideTheWindow() {
    var budget = CaptureRestartBudget()
    let start = Date(timeIntervalSince1970: 1_000)
    for offset in 0..<CaptureRestartBudget.maximumRestarts {
      XCTAssertTrue(budget.admit(now: start.addingTimeInterval(Double(offset) * 6)))
    }
    XCTAssertFalse(
      budget.admit(now: start.addingTimeInterval(30)),
      "a driver that flaps every few seconds is bounded even if each rebuild delivered a frame")
  }

  func testOldRestartsLeaveTheWindow() {
    var budget = CaptureRestartBudget()
    let start = Date(timeIntervalSince1970: 1_000)
    for _ in 0..<CaptureRestartBudget.maximumRestarts { XCTAssertTrue(budget.admit(now: start)) }
    XCTAssertFalse(budget.admit(now: start.addingTimeInterval(CaptureRestartBudget.window - 1)))
    XCTAssertTrue(
      budget.admit(now: start.addingTimeInterval(CaptureRestartBudget.window)),
      "a long session that sleeps and wakes again later gets a fresh restart")
  }

  /// Each microphone death costs the 300 s reconfiguration window, so back-to-back deaths
  /// arrive at most every five minutes; the fourth must still exhaust the budget.
  func testBackToBackMicrophoneDeathsStillExhaust() {
    var budget = CaptureRestartBudget()
    let start = Date(timeIntervalSince1970: 1_000)
    for death in 0..<CaptureRestartBudget.maximumRestarts {
      XCTAssertTrue(budget.admit(now: start.addingTimeInterval(Double(death) * 300)))
    }
    XCTAssertFalse(budget.admit(now: start.addingTimeInterval(Double(CaptureRestartBudget.maximumRestarts) * 300)))
  }
}
