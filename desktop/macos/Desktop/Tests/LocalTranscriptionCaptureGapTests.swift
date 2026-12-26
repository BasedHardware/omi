import Foundation
import XCTest

@testable import Omi_Computer

private actor CaptureGapDecoder {
  private var counts: [Int] = []
  private let filterFirst: Bool
  private let failures: Int

  init(filterFirst: Bool = false, failures: Int = 0) {
    self.filterFirst = filterFirst
    self.failures = failures
  }

  func transcribe(_ samples: [Float]) throws -> LocalTranscriptionService.WindowTranscript {
    counts.append(samples.count)
    if counts.count <= failures { throw CocoaError(.fileReadUnknown) }
    return .init(
      text: filterFirst && counts.count == 1 ? "." : "window \(counts.count)", confidence: 1, rtfx: 1)
  }

  func sampleCounts() -> [Int] { counts }
}

/// Holds the first call until `release()`, then fails it.
private actor HeldFailingDecoder {
  private(set) var counts: [Int] = []
  private var held: CheckedContinuation<Void, Never>?

  func transcribe(_ samples: [Float]) async throws -> LocalTranscriptionService.WindowTranscript {
    counts.append(samples.count)
    if counts.count == 1 {
      await withCheckedContinuation { held = $0 }
      throw CocoaError(.fileReadUnknown)
    }
    return .init(text: "heard \(samples.count)", confidence: 1, rtfx: 1)
  }

  func release() {
    held?.resume()
    held = nil
  }
}

@MainActor
final class LocalTranscriptionCaptureGapTests: XCTestCase {
  private func speech() -> Data {
    [Int16](repeating: 1600, count: 16000).withUnsafeBufferPointer { Data(buffer: $0) }
  }

  func testFinishDeliversEveryBufferedGapWindowBeforeReturning() async {
    let decoder = CaptureGapDecoder()
    var received: [TranscriptionService.BackendSegment] = []
    // A prepared decoder exercises the real buffer/finish/delivery path without models or a pump.
    let service = LocalTranscriptionService(
      transcribeWindow: { try await decoder.transcribe($0) }, onSegments: { received += $0 })
    service.appendAudio(speech())
    let off = Date(timeIntervalSince1970: 1001)
    service.setCapturePaused(true, at: off)
    service.setCapturePaused(false, at: off.addingTimeInterval(150))
    service.appendAudio(speech())

    await service.finish()

    XCTAssertEqual(received.map(\.text), ["window 1", "window 2"])
    XCTAssertEqual(received.map(\.start), [0, 151])
    XCTAssertEqual(received.map(\.end), [1, 152])
    let counts = await decoder.sampleCounts()
    XCTAssertEqual(counts, [16000, 16000], "no synthetic silence and no dropped post-gap speech")
    service.appendAudio(speech())
    await service.finish()
    XCTAssertEqual(received.count, 2, "a retired service cannot accept or re-emit audio")
  }

  func testTransientFailureRetriesTheSameWindowBeforeAdvancing() async {
    let decoder = CaptureGapDecoder(failures: 1)
    var received: [TranscriptionService.BackendSegment] = []
    let service = LocalTranscriptionService(
      transcribeWindow: { try await decoder.transcribe($0) }, onSegments: { received += $0 })
    service.appendAudio(speech())

    await service.finish()

    XCTAssertEqual(received.map(\.start), [0])
    XCTAssertEqual(received.map(\.end), [1])
    let counts = await decoder.sampleCounts()
    XCTAssertEqual(counts, [16000, 16000])
  }

  func testExhaustedRetryReportsExactGapAndDrainsLaterSpeech() async {
    let decoder = CaptureGapDecoder(failures: 2)
    var received: [TranscriptionService.BackendSegment] = []
    var gaps: [Range<Double>] = []
    let service = LocalTranscriptionService(
      transcribeWindow: { try await decoder.transcribe($0) },
      onSegments: { received += $0 },
      onWindowGap: { gaps.append($0) })
    service.appendAudio(speech())
    let off = Date(timeIntervalSince1970: 1001)
    service.setCapturePaused(true, at: off)
    service.setCapturePaused(false, at: off.addingTimeInterval(150))
    service.appendAudio(speech())

    await service.finish()
    await service.finish()

    XCTAssertEqual(gaps, [0..<1])
    XCTAssertEqual(received.map(\.start), [151])
    XCTAssertEqual(received.map(\.end), [152])
    let counts = await decoder.sampleCounts()
    XCTAssertEqual(counts, [16000, 16000, 16000])
  }

  /// A running pump with one gap-closed window stuck in the recognizer.
  private func pumpingService(
    _ decoder: HeldFailingDecoder, onSegments: @escaping LocalTranscriptionService.SegmentsHandler
  ) async -> LocalTranscriptionService {
    let service = LocalTranscriptionService(transcribeWindow: { try await decoder.transcribe($0) })
    service.appendAudio(speech())
    let off = Date(timeIntervalSince1970: 1001)
    service.setCapturePaused(true, at: off)
    service.setCapturePaused(false, at: off.addingTimeInterval(150))
    service.start(onSegments: onSegments)
    await waitUntil { await decoder.counts.count == 1 }
    return service
  }

  private func waitUntil(_ condition: () async -> Bool) async {
    for _ in 0..<500 {
      if await condition() { return }
      // omi-test-quality: wall-clock-wait -- bounded poll for the real pump task to reach the held decoder
      try? await Task.sleep(nanoseconds: 10_000_000)
    }
    XCTFail("timed out")
  }

  /// finish() is both Stop and conversation rotation: the pump's window fails while the service is
  /// being retired, and its words must still reach the retiring conversation.
  func testFinishWhileThePumpWindowIsFailingDeliversItBeforeReturning() async {
    let decoder = HeldFailingDecoder()
    var received: [TranscriptionService.BackendSegment] = []
    let service = await pumpingService(decoder) { received += $0 }

    let finishing = Task { await service.finish() }
    // finish() cancels the pump before it first suspends; let it run that far.
    // omi-test-quality: wall-clock-wait -- finish() exposes no signal between cancelling the pump and suspending
    try? await Task.sleep(nanoseconds: 50_000_000)
    service.appendAudio(speech())  // a retired service takes no new audio
    await decoder.release()
    await finishing.value

    XCTAssertEqual(received.map(\.text), ["heard 16000"])
    XCTAssertEqual(received.map(\.start), [0])
    let counts = await decoder.counts
    XCTAssertEqual(counts, [16000, 16000])
  }

  func testStopDuringAFailureDeliversTheWindowOnce() async {
    let decoder = HeldFailingDecoder()
    var received: [TranscriptionService.BackendSegment] = []
    let service = await pumpingService(decoder) { received += $0 }

    service.stop()
    await decoder.release()
    await waitUntil { !received.isEmpty }
    await service.finish()

    XCTAssertEqual(received.map(\.text), ["heard 16000"])
    let counts = await decoder.counts
    XCTAssertEqual(counts, [16000, 16000])
  }

  func testFilteredPreGapTranscriptDoesNotStopFinalDraining() async {
    let decoder = CaptureGapDecoder(filterFirst: true)
    var received: [TranscriptionService.BackendSegment] = []
    let service = LocalTranscriptionService(
      transcribeWindow: { try await decoder.transcribe($0) }, onSegments: { received += $0 })
    service.appendAudio(speech())
    let off = Date(timeIntervalSince1970: 1001)
    service.setCapturePaused(true, at: off)
    service.setCapturePaused(false, at: off.addingTimeInterval(150))
    service.appendAudio(speech())

    await service.finish()

    XCTAssertEqual(received.map(\.text), ["window 2"])
    XCTAssertEqual(received.map(\.start), [151])
    let counts = await decoder.sampleCounts()
    XCTAssertEqual(counts, [16000, 16000])
  }
}
