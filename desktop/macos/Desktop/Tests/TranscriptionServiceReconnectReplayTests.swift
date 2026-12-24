import CryptoKit
import Foundation
import XCTest

@testable import Omi_Computer

#if DEBUG
  // omi-release-compile: this suite drives DEBUG-only test seams; the release-mode
  // notification regression step must compile the bundle without them.

  /// SCA-8952: cloud transcription keeps PCM across a websocket gap. Audio sent while the
  /// socket is down is held in a bounded replay buffer (oldest dropped past the cap) and
  /// replayed in order on the next open, before any live audio.
  final class TranscriptionServiceReconnectReplayTests: XCTestCase {
    /// Frames the service handed to the (fake) socket, in send order.
    private final class FrameLog {
      var frames: [Data] = []
      var bytes: Data { frames.reduce(into: Data()) { $0.append($1) } }
    }

    private var services: [TranscriptionService] = []

    /// A PTT service whose socket is replaced by `log`, accepting every frame.
    private func makeService(_ log: FrameLog) throws -> TranscriptionService {
      let service = try TranscriptionService(language: "en", mode: .ptt)
      service.audioFrameSinkForTesting = acceptAll(log)
      services.append(service)
      return service
    }

    private func acceptAll(_ log: FrameLog) -> (Data) -> Bool {
      { frame in
        log.frames.append(frame)
        return true
      }
    }

    /// Accepts the first `count` frames, then fails every later one.
    private func acceptFirst(_ count: Int, _ log: FrameLog) -> (Data) -> Bool {
      var accepted = 0
      return { frame in
        guard accepted < count else { return false }
        accepted += 1
        log.frames.append(frame)
        return true
      }
    }

    override func tearDown() {
      for service in services {
        service.stop(discardBufferedAudio: true)
        service.sendCompletionQueueForTesting.sync {}
      }
      services = []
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

    private func chunks(_ range: Range<Int>) -> Data {
      range.reduce(into: Data()) { $0.append(chunk($1)) }
    }

    private func newCopy(_ root: URL, budget: Int = 1 << 30) throws -> ListenRecovery {
      let key = SymmetricKey(size: .bits256)
      let copy = try ListenRecovery(root: root, owner: "synthetic", budget: budget) { _ in key }
      try copy.setEnabled(true)
      try copy.prepare()
      return copy
    }

    @MainActor
    func testStoragePauseKeepsSentTailAndFencesReconnectUntilCapacityReturns() throws {
      let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
      defer { try? FileManager.default.removeItem(at: root) }
      let copy = try newCopy(root)
      let service = try TranscriptionService()
      services.append(service)
      service.installRecoveryForTesting(copy)
      service.shouldReconnect = true
      service.isConnected = true
      let log = FrameLog()
      service.audioFrameSinkForTesting = acceptAll(log)
      service.sendAudio(chunk(0))
      service.sendCompletionQueueForTesting.sync {}
      service.parseBackendResponse(#"{"type":"listen_storage_full","version":1}"#)
      service.cleanupAndReconnect()
      service.handleDisconnection()
      service.handleWebSocketOpen()
      XCTAssertFalse(service.isConnected)
      XCTAssertNil(service.reconnectTaskForTesting)
      service.sendAudio(chunk(1))
      XCTAssertEqual(log.bytes, chunk(0))
      XCTAssertTrue(try ListenRecovery(root: root, owner: "synthetic").paused)
      XCTAssertFalse(try ListenRecovery(root: root, owner: "other").paused)
      XCTAssertFalse(try copy.confirm(status: 500, data: Data(#"{"available":true}"#.utf8)))
      XCTAssertFalse(try copy.confirm(status: 200, data: Data(#"{"available":false}"#.utf8)))
      XCTAssertTrue(copy.paused)
      XCTAssertTrue(try copy.confirm(status: 200, data: Data(#"{"available":true}"#.utf8)))
      service.handleWebSocketOpen()
      service.sendAudio(chunk(2))
      XCTAssertEqual(log.bytes, chunks(0..<3))
      copy.close()
      XCTAssertEqual(try copy.recover(XCTUnwrap(copy.clips().first).id).dropFirst(44), chunks(0..<3))
    }

    func testRecoveryStopsAtBoundWithoutEvictingSentAudio() throws {
      let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
      defer { try? FileManager.default.removeItem(at: root) }
      let copy = try newCopy(root, budget: 3232)
      try copy.append(chunk(0))
      XCTAssertThrowsError(try copy.append(chunk(1)))
      copy.close()
      XCTAssertEqual(try copy.recover(XCTUnwrap(copy.clips().first).id).dropFirst(44), chunk(0))
    }

    func testFullLocalStorageStopsBeforeSendingAndKeepsOnlyCompleteAudio() throws {
      let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
      defer { try? FileManager.default.removeItem(at: root) }
      let copy = try newCopy(root, budget: 3232)
      let log = FrameLog()
      let service = try makeService(log)
      service.installRecoveryForTesting(copy)
      service.shouldReconnect = true
      service.isConnected = true
      service.sendAudio(chunk(0))
      service.sendAudio(chunk(1))
      service.sendAudio(chunk(2))
      XCTAssertFalse(service.shouldReconnect)
      XCTAssertFalse(service.isConnected)
      XCTAssertNil(service.reconnectTaskForTesting)
      XCTAssertEqual(log.bytes, chunk(0))
      XCTAssertEqual(try copy.recover(XCTUnwrap(copy.clips().first).id).dropFirst(44), chunk(0))
    }

    func testLostNoticeAndCloseKeepAmbiguousSendLocal() throws {
      let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
      defer { try? FileManager.default.removeItem(at: root) }
      let copy = try newCopy(root)
      let log = FrameLog()
      let service = try makeService(log)
      service.installRecoveryForTesting(copy)
      service.shouldReconnect = true
      service.isConnected = true
      service.audioFrameSinkForTesting = { data in
        log.frames.append(data)
        return false
      }
      service.sendAudio(chunk(0))
      service.sendCompletionQueueForTesting.sync {}
      XCTAssertFalse(copy.paused)
      XCTAssertNotNil(service.reconnectTaskForTesting)
      service.sendAudio(chunk(1))
      service.audioFrameSinkForTesting = acceptAll(log)
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(0..<2))
      service.stop()
      XCTAssertEqual(try copy.recover(XCTUnwrap(copy.clips().first).id).dropFirst(44), chunks(0..<2))
    }

    func testAudioDuringDisconnectIsReplayedInOrderBeforeLiveAudio() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = true
      for i in 0..<3 { service.sendAudio(chunk(i)) }
      XCTAssertEqual(log.bytes, chunks(0..<3))

      service.handleDisconnection()
      XCTAssertFalse(service.isConnected)
      // 2 s of audio at 100 ms cadence while the socket is down.
      for i in 3..<23 { service.sendAudio(chunk(i)) }
      XCTAssertEqual(log.bytes.count, 3 * 3200, "nothing is sent while disconnected")

      service.handleWebSocketOpen()
      service.sendAudio(chunk(23))
      service.sendCompletionQueueForTesting.sync {}

      XCTAssertEqual(log.bytes, chunks(0..<24), "deferred audio replays in order, then live audio")
      XCTAssertTrue(log.frames.allSatisfy { $0.count <= 32_000 })
    }

    func testOutageLongerThanCapDropsOnlyTheOldestAudio() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      let chunkCount = 1300  // 130 s > 120 s cap
      for i in 0..<chunkCount { service.sendAudio(chunk(i)) }

      service.handleWebSocketOpen()

      let keptChunks = TranscriptionService.maxPendingAudioBytes / 3200
      XCTAssertEqual(keptChunks, 1200)
      XCTAssertEqual(log.bytes.count, TranscriptionService.maxPendingAudioBytes)
      XCTAssertEqual(
        log.bytes, chunks((chunkCount - keptChunks)..<chunkCount),
        "only the oldest chunks are dropped; the rest stay in order")
    }

    func testStopDiscardingBufferedAudioClearsReplay() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      for i in 0..<10 { service.sendAudio(chunk(i)) }

      let unsent = service.stop(discardBufferedAudio: true)
      service.handleWebSocketOpen()

      XCTAssertEqual(unsent, Data())
      XCTAssertTrue(log.frames.isEmpty, "discarded audio must not replay into a later open")
    }

    // MARK: - WS-1: stop returns what it could not send

    func testStopWhileDisconnectedReturnsTheReplayBuffer() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      for i in 0..<10 { service.sendAudio(chunk(i)) }

      let unsent = service.stop()

      XCTAssertEqual(unsent, chunks(0..<10))
      XCTAssertTrue(log.frames.isEmpty)
      service.handleWebSocketOpen()
      XCTAssertTrue(log.frames.isEmpty, "returned audio is not also replayed by this service")
    }

    func testStopWhileConnectedSendsThePartialChunk() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.isConnected = true
      let partial = Data(repeating: 0x7F, count: 3199)
      service.sendAudio(partial)

      let unsent = service.stop()
      service.sendCompletionQueueForTesting.sync {}

      XCTAssertEqual(unsent, Data())
      XCTAssertEqual(log.bytes, partial)
    }

    func testEnqueueReplayPrefixIsSentFirstOnOpen() throws {
      let log = FrameLog()
      let service = try makeService(log)
      XCTAssertFalse(service.shouldReconnect, "a fresh service has not started")

      service.enqueueReplayPrefix(chunks(0..<2))
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(0..<2))

      service.sendAudio(chunk(2))
      XCTAssertEqual(log.bytes, chunks(0..<3))
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(0..<3), "the prefix is sent once")
    }

    // MARK: - WS-3: a failed live frame is replayed

    func testSeveralFailedLiveFramesKeepSendOrder() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = true
      service.audioFrameSinkForTesting = { _ in false }

      // Both sends are in flight before either failure reports back.
      service.sendCompletionQueueForTesting.suspend()
      service.sendAudio(chunk(0))
      service.sendAudio(chunk(1))
      service.sendCompletionQueueForTesting.resume()
      service.sendCompletionQueueForTesting.sync {}

      service.audioFrameSinkForTesting = acceptAll(log)
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(0..<2))
    }

    func testFailedLiveFrameIsReplayedAheadOfLaterAudio() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = true
      service.audioFrameSinkForTesting = { _ in false }

      service.sendAudio(chunk(0))  // one full 3200-byte frame
      service.sendCompletionQueueForTesting.sync {}
      XCTAssertFalse(service.isConnected, "a failed send disconnects")

      service.sendAudio(chunk(1))
      service.audioFrameSinkForTesting = acceptAll(log)
      service.handleWebSocketOpen()

      XCTAssertEqual(log.bytes, chunks(0..<2))
    }

    func testReplayFramesThatFailToSendAreKeptForTheNextOpen() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      for i in 0..<30 { service.sendAudio(chunk(i)) }  // 3 s -> three 32_000-byte replay frames

      // The socket opens, the first replay frame is sent, then the socket dies.
      service.audioFrameSinkForTesting = acceptFirst(1, log)
      service.handleWebSocketOpen()
      service.sendCompletionQueueForTesting.sync {}
      XCTAssertFalse(service.isConnected, "a failed send disconnects")
      XCTAssertEqual(log.frames.count, 1)

      service.audioFrameSinkForTesting = acceptAll(log)
      service.handleWebSocketOpen()

      XCTAssertEqual(log.bytes, chunks(0..<30), "failed replay frames are resent in order on the next open")
    }

    /// F1: the close path can reconnect before the old socket reports its replay sends.
    /// The old socket's failures must neither drop their frames nor disconnect the new
    /// socket, and the new socket must send them ahead of everything captured since.
    func testLateReplayFailureFromReplacedSocketKeepsOrderOnNewSocket() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = false
      for i in 0..<30 { service.sendAudio(chunk(i)) }  // three replay frames: 0..<10, 10..<20, 20..<30

      // Old socket: frame 1 goes out, frames 2 and 3 will fail, but their callbacks are late.
      service.sendCompletionQueueForTesting.suspend()
      service.audioFrameSinkForTesting = acceptFirst(1, log)
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(0..<10))

      // The close path drops the socket and a replacement opens before those callbacks arrive.
      service.handleDisconnection()
      for i in 30..<35 { service.sendAudio(chunk(i)) }
      service.audioFrameSinkForTesting = acceptAll(log)
      service.handleWebSocketOpen()
      XCTAssertTrue(service.isConnected)
      service.sendAudio(chunk(35))
      XCTAssertEqual(log.bytes, chunks(0..<10), "new socket holds audio until the old replay settles")

      // The old socket's callbacks arrive.
      service.sendCompletionQueueForTesting.resume()
      service.sendCompletionQueueForTesting.sync {}

      XCTAssertTrue(service.isConnected, "a replaced socket's send failure must not disconnect its successor")
      service.sendAudio(chunk(36))
      XCTAssertEqual(
        log.bytes, chunks(0..<37),
        "late-failed replay frames are sent first on the new socket, then held and live audio, in order")
    }

    /// Panel F1/F2: a live send on an older socket can report failure after a replacement
    /// socket opens. The new socket must hold deferred and live audio until the old socket's
    /// live send settles so the failed live frame is restored ahead of newer audio.
    func testLateLiveFailureFromReplacedSocketKeepsOrderOnNewSocket() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = true
      service.isConnected = true

      // Old socket: live chunk 0 is in flight and will fail, but its callback is delayed.
      service.sendCompletionQueueForTesting.suspend()
      service.audioFrameSinkForTesting = { _ in false }
      service.sendAudio(chunk(0))
      XCTAssertTrue(log.frames.isEmpty)

      // Old socket closes, chunk 1 is captured during the gap, new socket opens and gets chunk 2.
      service.handleDisconnection()
      service.sendAudio(chunk(1))
      service.audioFrameSinkForTesting = acceptAll(log)
      service.handleWebSocketOpen()
      XCTAssertTrue(service.isConnected)
      service.sendAudio(chunk(2))
      XCTAssertTrue(log.frames.isEmpty, "new socket holds audio until the old live send settles")

      // Old socket's failure callback finally arrives.
      service.sendCompletionQueueForTesting.resume()
      service.sendCompletionQueueForTesting.sync {}

      XCTAssertTrue(service.isConnected, "a replaced socket's live send failure must not disconnect its successor")
      service.sendAudio(chunk(3))
      XCTAssertEqual(
        log.bytes, chunks(0..<4),
        "late-failed live frame is sent first on the new socket, ahead of deferred and new live audio")
    }

    func testAudioIsNotHeldWhenServiceWillNotReconnect() throws {
      let log = FrameLog()
      let service = try makeService(log)
      service.shouldReconnect = false
      service.isConnected = false
      for i in 0..<10 { service.sendAudio(chunk(i)) }

      service.handleWebSocketOpen()

      XCTAssertTrue(log.frames.isEmpty)
    }
  }
#endif
