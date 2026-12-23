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

      let keptChunks = TranscriptionService.shortPendingAudioBytes / 3200
      XCTAssertEqual(keptChunks, 1200)
      XCTAssertEqual(log.bytes.count, TranscriptionService.shortPendingAudioBytes)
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

    // MARK: - SCA-10544: long outages in conversation mode

    /// A conversation service whose replay pacing and reconnects the test drives itself.
    private func makeConversationService(_ log: FrameLog) throws -> TranscriptionService {
      let service = try TranscriptionService(language: "en", mode: .conversation)
      service.connectHookForTesting = {}
      service.longReconnectBuffer = true
      service.replayPacerIsManualForTesting = true
      service.reconnectDelayOverrideForTesting = 3600
      service.audioFrameSinkForTesting = acceptAll(log)
      service.shouldReconnect = true
      services.append(service)
      return service
    }

    /// `seconds` of capture, with the pacer ticking every 0.5 s as it does live.
    /// Returns the next chunk index.
    private func capture(_ service: TranscriptionService, from start: Int, seconds: Int) -> Int {
      let end = start + seconds * 10
      for i in start..<end {
        service.sendAudio(chunk(i))
        service.sendCompletionQueueForTesting.sync {}
        if i % 5 == 4 { _ = service.sendNextPacedReplay() }
      }
      return end
    }

    func testBufferCoversTheWholeReconnectSchedule() throws {
      let service = try makeConversationService(FrameLog())
      let backoff = (1...service.maxReconnectAttempts).reduce(0.0) { $0 + min(pow(2.0, Double($1)), 32.0) }
      let connectTimeouts = Double(service.maxReconnectAttempts) * 10
      XCTAssertEqual(backoff, 222)
      XCTAssertGreaterThanOrEqual(
        Double(TranscriptionService.maxPendingAudioBytes) / 32_000, backoff + connectTimeouts)
    }

    func testLongOutageReplaysOnceInOrderAheadOfLiveAudio() throws {
      for outage in [30, 180] {
        let log = FrameLog()
        let service = try makeConversationService(log)
        service.handleWebSocketOpen()
        var next = capture(service, from: 0, seconds: 1)
        service.handleDisconnection()
        next = capture(service, from: next, seconds: outage)
        service.handleWebSocketOpen()
        next = capture(service, from: next, seconds: outage + 5)
        XCTAssertEqual(log.bytes, chunks(0..<next), "outage \(outage)s")

        let sent = log.frames.count
        service.sendAudio(chunk(next))
        XCTAssertEqual(log.frames.count, sent + 1, "caught up: live audio is sent directly again")
      }
    }

    func testReplayIsPacedAtTwiceRealTime() throws {
      let log = FrameLog()
      let service = try makeConversationService(log)
      _ = capture(service, from: 0, seconds: 180)
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes.count, TranscriptionService.replayBurstBytes)
      for tick in 1...20 {
        XCTAssertTrue(service.sendNextPacedReplay())
        service.sendCompletionQueueForTesting.sync {}
        XCTAssertEqual(log.bytes.count, TranscriptionService.replayBurstBytes + tick * 32_000)
      }
    }

    func testLongBufferLimitDropsOnlyTheOldestAudio() throws {
      let log = FrameLog()
      let service = try makeConversationService(log)
      let next = capture(service, from: 0, seconds: 372)
      service.handleWebSocketOpen()
      service.stop(drainsTail: true)  // final stop: sends the rest at once
      XCTAssertEqual(log.bytes, chunks(120..<next), "12 s past the 360 s limit is dropped")
    }

    /// A conversation rotation: stops `old`, whose unfinished sends then fail because their
    /// socket is cancelled, and lets a new session send what it was given, then `seconds` of
    /// live audio. Returns the next chunk index.
    private func rotate(_ old: TranscriptionService, to log: FrameLog, from next: Int, seconds: Int) throws -> Int {
      let replay = old.stop()
      old.sendCompletionQueueForTesting.resume()
      old.sendCompletionQueueForTesting.sync {}
      let successor = try makeConversationService(log)
      successor.enqueueReplayPrefix(replay)
      successor.handleWebSocketOpen()
      return capture(successor, from: next, seconds: seconds)
    }

    func testRotationDuringReplayGivesTheUnsentAudioToTheNextConversation() throws {
      let old = FrameLog()
      let service = try makeConversationService(old)
      var next = capture(service, from: 0, seconds: 120)
      service.handleWebSocketOpen()
      next = capture(service, from: next, seconds: 10)

      service.sendCompletionQueueForTesting.sync {}
      // The uplink stalls: three more frames are handed over but never finish sending.
      service.sendCompletionQueueForTesting.suspend()
      service.audioFrameSinkForTesting = { _ in false }
      for _ in 0..<3 { XCTAssertTrue(service.sendNextPacedReplay()) }

      let new = FrameLog()
      next = try rotate(service, to: new, from: next, seconds: 130)
      XCTAssertEqual(old.bytes + new.bytes, chunks(0..<next), "nothing lost, repeated or reordered")
    }

    func testRotationWithTheLastReplayFramesStillSendingKeepsThem() throws {
      let old = FrameLog()
      let service = try makeConversationService(old)
      var next = capture(service, from: 0, seconds: 4)
      service.sendCompletionQueueForTesting.suspend()
      service.audioFrameSinkForTesting = { _ in false }
      service.handleWebSocketOpen()  // all 4 s fit the opening burst, so nothing is left to pace

      let new = FrameLog()
      next = try rotate(service, to: new, from: next, seconds: 10)
      XCTAssertEqual(old.bytes + new.bytes, chunks(0..<next))
    }

    /// A started conversation service owned by a signed-in test user.
    private func makeSignedInService(_ log: FrameLog) throws -> TranscriptionService {
      let previous = UserDefaults.standard.object(forKey: .authUserId)
      addTeardownBlock { UserDefaults.standard.set(previous, forKey: .authUserId) }
      UserDefaults.standard.set("replay-owner", forKey: .authUserId)
      let service = try makeConversationService(log)
      service.start(
        onSegments: { _ in XCTFail("no text after a stop") }, onEvent: { _ in },
        onError: { _ in XCTFail("the recording is over") })
      return service
    }

    func testFinalStopDuringReplayKeepsTheSocketOpenUntilTheTailIsSent() async throws {
      let log = FrameLog()
      let service = try makeSignedInService(log)
      let next = capture(service, from: 0, seconds: 120)
      await MainActor.run { service.handleWebSocketOpen() }
      service.sendCompletionQueueForTesting.suspend()
      service.sendAudio(Data(repeating: 0x7F, count: 100))

      XCTAssertEqual(service.stop(drainsTail: true), Data())
      XCTAssertEqual(log.bytes, chunks(0..<next) + Data(repeating: 0x7F, count: 100))
      XCTAssertTrue(service.isConnected, "closing now would throw the tail away")
      service.parseBackendResponse(#"[{"text":"hi","is_user":true,"start":0,"end":1}]"#)

      service.sendCompletionQueueForTesting.resume()
      await service.tailDelivery?.value
      XCTAssertFalse(service.isConnected)
      XCTAssertFalse(service.shouldReconnect)
    }

    /// The 10 s that finalization waits run out with nothing confirmed as sent; the connection
    /// then dies with every reconnect attempt already spent.
    func testAudioUnsentWhenTheFinalStopTimesOutIsKeptAndSentAfterAReconnect() async throws {
      let log = FrameLog()
      let service = try makeSignedInService(log)
      let next = capture(service, from: 0, seconds: 60)
      await MainActor.run { service.handleWebSocketOpen() }
      service.sendCompletionQueueForTesting.sync {}
      let sentBeforeStop = log.bytes
      service.reconnectAttempts = service.maxReconnectAttempts
      service.sendCompletionQueueForTesting.suspend()
      service.audioFrameSinkForTesting = { _ in false }
      service.stop(drainsTail: true)
      await service.tailDrain?.value  // finalization goes ahead
      XCTAssertTrue(service.isConnected, "still trying")

      service.sendCompletionQueueForTesting.resume()
      service.sendCompletionQueueForTesting.sync {}
      XCTAssertFalse(service.isConnected)
      XCTAssertEqual(service.nextReconnectDelay, 600, "a stopped recording never runs out of attempts")

      service.audioFrameSinkForTesting = acceptAll(log)
      await MainActor.run { service.handleWebSocketOpen() }
      service.sendCompletionQueueForTesting.sync {}
      XCTAssertGreaterThan(log.bytes.count, sentBeforeStop.count)
      while service.sendNextPacedReplay() { service.sendCompletionQueueForTesting.sync {} }
      await service.tailDelivery?.value
      XCTAssertEqual(log.bytes, chunks(0..<next), "everything arrives once, in order")
      XCTAssertFalse(service.shouldReconnect)
    }

    func testFinalStopDuringAnOutageKeepsTheAudioForTheNextConnection() async throws {
      let log = FrameLog()
      let service = try makeSignedInService(log)
      let next = capture(service, from: 0, seconds: 4)
      XCTAssertEqual(service.stop(drainsTail: true), Data())
      await MainActor.run { service.handleWebSocketOpen() }
      await service.tailDelivery?.value
      XCTAssertEqual(log.bytes, chunks(0..<next))
      XCTAssertFalse(service.isConnected)
    }

    func testKeptAudioIsDroppedWhenTheUserChangesOrTheServerRefusesIt() async throws {
      for drop in [
        { (_: TranscriptionService) in UserDefaults.standard.set("someone-else", forKey: .authUserId) },
        { (service: TranscriptionService) in service.noteCloseCode(.policyViolation) },
      ] {
        let log = FrameLog()
        let service = try makeSignedInService(log)
        _ = capture(service, from: 0, seconds: 4)
        service.stop(drainsTail: true)
        drop(service)
        await service.tailDelivery?.value
        await MainActor.run { service.handleWebSocketOpen() }
        XCTAssertTrue(log.frames.isEmpty)
        XCTAssertFalse(service.shouldReconnect)
      }
    }

    func testFinalStopWhenCaughtUpClosesAtOnce() throws {
      let log = FrameLog()
      let service = try makeConversationService(log)
      service.handleWebSocketOpen()
      service.sendAudio(Data(repeating: 0x7F, count: 100))
      XCTAssertEqual(service.stop(drainsTail: true), Data())
      XCTAssertEqual(log.bytes.count, 100)
      XCTAssertNil(service.tailDrain)
      XCTAssertFalse(service.isConnected)
    }

    func testStopDuringAnOutageReturnsTheHeldAudioAndStopsReplaying() throws {
      let log = FrameLog()
      let service = try makeConversationService(log)
      let next = capture(service, from: 0, seconds: 60)
      service.handleWebSocketOpen()
      service.handleDisconnection()
      let unsent = service.stop()
      XCTAssertEqual(log.bytes + unsent, chunks(0..<next))
      XCTAssertFalse(service.sendNextPacedReplay())
    }

    func testRepeatedAcceptThenCloseGivesUpAndKeepsAudioInOrder() throws {
      let log = FrameLog()
      let service = try makeConversationService(log)
      var next = capture(service, from: 0, seconds: 60)
      for attempt in 1...service.maxReconnectAttempts {
        service.handleWebSocketOpen()
        service.sendCompletionQueueForTesting.sync {}
        service.handleDisconnection()
        XCTAssertEqual(service.reconnectAttempts, attempt)
        next = capture(service, from: next, seconds: 1)
      }
      service.handleWebSocketOpen()
      service.handleDisconnection()
      XCTAssertEqual(service.reconnectAttempts, service.maxReconnectAttempts, "no attempt left: it does not loop")
      XCTAssertEqual(log.bytes + service.stop(), chunks(0..<next))
    }

    func testStableConnectionOrDeliveredTextRestoresTheReconnectBudget() throws {
      let service = try makeConversationService(FrameLog())
      service.reconnectAttempts = 7
      service.handleWebSocketOpen()
      XCTAssertEqual(service.reconnectAttempts, 7)
      service.connectedAt = Date(timeIntervalSinceNow: -TranscriptionService.stableConnectionSeconds)
      service.handleDisconnection()
      XCTAssertEqual(service.reconnectAttempts, 1)

      service.reconnectAttempts = 7
      service.parseBackendResponse(#"[{"text":"hi","is_user":true,"start":0,"end":1}]"#)
      XCTAssertEqual(service.reconnectAttempts, 0)
    }

    func testKillSwitchRestoresShortUnpacedBufferAndResetOnOpen() throws {
      let flag = { OmiFlag(key: LongReconnectBuffer.killSwitchFlag, enabled: $0) }
      XCTAssertTrue(LongReconnectBuffer.isEnabled(flag: nil))
      XCTAssertTrue(LongReconnectBuffer.isEnabled(flag: flag(false)))
      XCTAssertFalse(LongReconnectBuffer.isEnabled(flag: flag(true)))

      let log = FrameLog()
      let service = try makeConversationService(log)
      service.longReconnectBuffer = false
      let next = capture(service, from: 0, seconds: 130)
      service.reconnectAttempts = 7
      service.handleWebSocketOpen()
      XCTAssertEqual(log.bytes, chunks(100..<next), "120 s kept, sent at once")
      XCTAssertEqual(service.reconnectAttempts, 0)
    }
  }
#endif
