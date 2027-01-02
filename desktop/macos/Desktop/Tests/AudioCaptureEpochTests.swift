import XCTest

@testable import Omi_Computer

final class AudioCaptureEpochTests: XCTestCase {
  func testStopInvalidatesInFlightReconfigurationEvenAfterRestart() {
    let service = AudioCaptureService()
    service.enterReconfigurationForTesting()
    let epochAtStart = service.currentCaptureEpoch()
    XCTAssertTrue(AudioCaptureService.shouldRunDeferredReconfiguration(isCapturing: true, isReconfiguring: true))
    XCTAssertTrue(
      AudioCaptureService.shouldCommitReconfiguredStart(
        isCapturing: true, epochAtStart: epochAtStart, epochNow: service.currentCaptureEpoch()))
    XCTAssertFalse(
      AudioCaptureService.shouldCommitReconfiguredStart(
        isCapturing: false, epochAtStart: epochAtStart, epochNow: service.currentCaptureEpoch()))
    // Stop runs on the caller while the serial queue is still creating its proc.
    service.stopCapture()
    XCTAssertFalse(service.capturing)
    XCTAssertNotEqual(service.currentCaptureEpoch(), epochAtStart)
    XCTAssertFalse(
      AudioCaptureService.shouldCommitReconfiguredStart(
        isCapturing: true, epochAtStart: epochAtStart, epochNow: service.currentCaptureEpoch()))
  }

  func testStopAfterCommitStillOwnsLateProc() {
    for capturing in [false, true] {
      XCTAssertTrue(AudioCaptureService.shouldTearDownIOProc(isCapturing: capturing, hasProc: true))
      XCTAssertFalse(AudioCaptureService.shouldTearDownIOProc(isCapturing: capturing, hasProc: false))
    }
  }
}
