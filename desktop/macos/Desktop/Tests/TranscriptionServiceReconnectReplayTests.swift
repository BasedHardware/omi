import Foundation
import XCTest

@testable import Omi_Computer

/// SCA-8952: cloud transcription keeps PCM across a websocket gap. Audio sent while the
/// socket is down is held in a bounded replay buffer (oldest dropped past the cap) and
/// replayed in order on the next open, before any live audio.
final class TranscriptionServiceReconnectReplayTests: XCTestCase {
  private var service: TranscriptionService!
  private var frames: [Data] = []

  override func setUpWithError() throws {
    service = try TranscriptionService(language: "en", mode: .ptt)
    frames = []
    service.audioFrameSinkForTesting = { [unowned self] in
      self.frames.append($0)
      return true
    }
  }

  override func tearDown() {
    service.stop(discardBufferedAudio: true)
    service = nil
    super.tearDown()
  }

  /// 100 ms of 16 kHz s16le mono whose bytes encode `index`, so order is checkable.
  private func chunk(_ index: Int) -> Data {
    var data = Data(count: 3200)
    for offset in stride(from: 0, to: data.count, by: 2) {
      data[offset] = UInt8(index & 0xFF)
      data[offset + 1] = UInt8((index >> 8) & 0xFF)
    }
    return data
  }

  private var sentBytes: Data { frames.reduce(into: Data()) { $0.append($1) } }

  func testAudioDuringDisconnectIsReplayedInOrderBeforeLiveAudio() {
    service.shouldReconnect = true
    service.isConnected = true
    var expected = Data()
    for i in 0..<3 {
      service.sendAudio(chunk(i))
      expected.append(chunk(i))
    }
    XCTAssertEqual(sentBytes, expected)

    service.handleDisconnection()
    XCTAssertFalse(service.isConnected)
    // 2 s of audio at 100 ms cadence while the socket is down.
    for i in 3..<23 {
      service.sendAudio(chunk(i))
      expected.append(chunk(i))
    }
    XCTAssertEqual(sentBytes.count, 3 * 3200, "nothing is sent while disconnected")

    service.handleWebSocketOpen()
    service.sendAudio(chunk(23))
    expected.append(chunk(23))

    XCTAssertEqual(sentBytes, expected, "deferred audio replays in order, then live audio")
    XCTAssertTrue(frames.allSatisfy { $0.count <= 32_000 })
  }

  func testOutageLongerThanCapDropsOnlyTheOldestAudio() {
    service.shouldReconnect = true
    service.isConnected = false
    let chunkCount = 1300  // 130 s > 120 s cap
    for i in 0..<chunkCount { service.sendAudio(chunk(i)) }

    service.handleWebSocketOpen()

    let keptChunks = TranscriptionService.maxPendingAudioBytes / 3200
    XCTAssertEqual(keptChunks, 1200)
    var expected = Data()
    for i in (chunkCount - keptChunks)..<chunkCount { expected.append(chunk(i)) }
    XCTAssertEqual(sentBytes.count, TranscriptionService.maxPendingAudioBytes)
    XCTAssertEqual(sentBytes, expected, "only the oldest chunks are dropped; the rest stay in order")
  }

  func testStopDiscardingBufferedAudioClearsReplay() {
    service.shouldReconnect = true
    service.isConnected = false
    for i in 0..<10 { service.sendAudio(chunk(i)) }

    service.stop(discardBufferedAudio: true)
    service.handleWebSocketOpen()

    XCTAssertTrue(frames.isEmpty, "discarded audio must not replay into a later open")
  }

  func testReplayFramesThatFailToSendAreKeptForTheNextOpen() {
    service.shouldReconnect = true
    service.isConnected = false
    var expected = Data()
    for i in 0..<30 {  // 3 s -> replay frames of 32_000, 32_000, 32_000 bytes
      service.sendAudio(chunk(i))
      expected.append(chunk(i))
    }
    // The socket opens, the first replay frame is sent, then the socket dies.
    var accepted = 0
    service.audioFrameSinkForTesting = { [unowned self] frame in
      guard accepted < 1 else { return false }
      accepted += 1
      self.frames.append(frame)
      return true
    }
    service.handleWebSocketOpen()
    service.sendCompletionQueueForTesting.sync {}
    XCTAssertFalse(service.isConnected, "a failed send disconnects")
    XCTAssertEqual(frames.count, 1)

    service.audioFrameSinkForTesting = { [unowned self] in
      self.frames.append($0)
      return true
    }
    service.handleWebSocketOpen()

    XCTAssertEqual(sentBytes, expected, "failed replay frames are resent in order on the next open")
  }

  func testAudioIsNotHeldWhenServiceWillNotReconnect() {
    service.shouldReconnect = false
    service.isConnected = false
    for i in 0..<10 { service.sendAudio(chunk(i)) }

    service.handleWebSocketOpen()

    XCTAssertTrue(frames.isEmpty)
  }
}
